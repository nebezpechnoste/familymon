"""The child's to-do list. Until a parent has approved all of it, the day stays in
school time.

Parents keep a list of tasks: repeating ones ("unload the dishwasher", on some
weekdays) and one-off ones ("buy bananas"). Whether the list holds the day is
worked out anew at every look, never stored: a missed tick, a late sync or a
restart corrects itself. "Free time" and the YouTube button are the parent's way
past it; they know nothing of this file, so they work when it is damaged.

The child can only *claim* a task: "done, please look". A claim opens nothing,
only a parent's approval does. Everything said belongs to a day, so what arrives
late cannot open another one.

  repeating   due on its weekdays, each day by itself. One that was not done is
              not carried over.
  one-off     due from its day on, every day until a parent approves it.

What was said is kept as a log and never changed: who, when and about which day.
Each entry has an id made by the sender, so that a phone or a server may send it
twice. Nothing here reads the clock or knows Chrome: the callers do.
"""

import contextlib
import fcntl
import json
import os
import secrets
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from familymon.policy.enforcement import PolicyError
from familymon.storage.perms import secure

CLAIM: Final = "claim"
APPROVE: Final = "approve"
SEND_BACK: Final = "send_back"
Said = Literal["claim", "approve", "send_back"]

OPEN: Final = "open"
CLAIMED: Final = "claimed"
APPROVED: Final = "approved"
State = Literal["open", "claimed", "approved"]

STORE_NAME = "todo.json"
VERSION = 1
KEEP_DAYS = 400
TITLE_MAX = 120
TASKS_MAX = 100
_ZWJ = "\u200d"  # joins emoji
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")  # letters and signs that show nothing


class TodoError(ValueError):
    """A change that makes no sense, or a list that cannot be read; the message
    is for the parent."""


def parse_todo(policy: dict[str, Any]) -> bool:
    """The `todo` section of policy.yaml: does the list hold the day?"""
    node = policy.get("todo")
    if node is None or node is False:
        return False
    if not isinstance(node, dict) or set(node) != {"enabled"} or type(node["enabled"]) is not bool:
        raise PolicyError("todo must be {enabled: true} or {enabled: false}")
    return node["enabled"]


def list_holds(policy: dict[str, Any], path: Path, day: date) -> tuple[bool, str | None]:
    """Does the list hold `day`, and what is wrong with it, if anything.

    Never raises: the lesson rules must go on whatever happened to the list.
    One that cannot be read holds, or damaging it would open the day; free time
    switched on by hand is the way out."""
    try:
        return parse_todo(policy) and TodoStore(path).load().holds(day), None
    except Exception as e:  # broad on purpose, see docstring
        return True, str(e) or type(e).__name__


def clean_title(text: str) -> str:
    """One line of plain text that can be seen. Titles end up in notifications
    and on pages, which must still escape them, and one day come from the school."""
    # Cf: invisible marks, some of which turn the text around or hide some in it.
    kept = (c for c in text if c == _ZWJ or c.isspace() or unicodedata.category(c)[0] != "C")
    line = " ".join("".join(kept).split())
    if not any(unicodedata.category(c)[0] in "LNPS" and c not in _BLANK for c in line):
        raise TodoError("a task needs a title")
    if len(line) > TITLE_MAX:
        raise TodoError(f"the title is too long: {TITLE_MAX} characters at most")
    return line


def _only(d: dict[str, Any], needed: str, maybe: str = "") -> None:
    """Refuse a misspelt or newer field, which the next save would drop."""
    keys = set(d)
    if not set(needed.split()) <= keys <= {*needed.split(), *maybe.split()}:
        raise ValueError(f"unexpected or missing fields: {sorted(keys)}")


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"not a text: {value!r}")
    return value


def _weekdays(days: Iterable[int]) -> tuple[int, ...]:
    got = list(days)
    if not all(type(d) is int and 0 <= d <= 6 for d in got):
        raise TodoError("weekdays are numbers from 0 (Monday) to 6 (Sunday)")
    return tuple(sorted(set(got)))


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    start: date  # the first day it is on the list
    # The first day it can hold. Later than `start` when it was added to a day
    # that had opened: that one is not closed again.
    holds_from: date
    weekdays: tuple[int, ...] = ()  # 0 is Monday; empty: a one-off task
    ended: date | None = None  # taken off the list: the first day it no longer counts

    @property
    def repeats(self) -> bool:
        return bool(self.weekdays)

    def on_list(self, day: date) -> bool:
        """Leaves aside that an approved one-off is over: that is in the log."""
        if day < self.start or (self.ended is not None and day >= self.ended):
            return False
        return not self.repeats or day.weekday() in self.weekdays

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "start": self.start.isoformat(),
            "holds_from": self.holds_from.isoformat(),
            "weekdays": list(self.weekdays),
        }
        if self.ended is not None:
            d["ended"] = self.ended.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Task:
        _only(d, "id title start holds_from weekdays", "ended")
        return cls(
            _text(d["id"]),
            _text(d["title"]),
            date.fromisoformat(d["start"]),
            date.fromisoformat(d["holds_from"]),
            _weekdays(d["weekdays"]),
            date.fromisoformat(d["ended"]) if "ended" in d else None,
        )


@dataclass(frozen=True)
class Entry:
    """Something said about a task for one day."""

    id: str
    said: Said
    task: str
    day: date
    at: datetime  # with its offset: phones may be in another time zone
    by: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "said": self.said,
            "task": self.task,
            "day": self.day.isoformat(),
            "at": self.at.isoformat(timespec="seconds"),
            "by": self.by,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Entry:
        _only(d, "id said task day at by")
        said, at = d["said"], datetime.fromisoformat(d["at"])
        if said not in (CLAIM, APPROVE, SEND_BACK) or at.tzinfo is None:
            raise ValueError(f"bad entry {d!r}")
        day = date.fromisoformat(d["day"])
        return cls(_text(d["id"]), said, _text(d["task"]), day, at, _text(d["by"]))


@dataclass(frozen=True)
class Due:
    """A task as it stands on one day."""

    task: Task
    state: State
    holds: bool


@dataclass(frozen=True)
class TodoList:
    """Never changed in place: each change returns the new list, and the same
    one when there was nothing to change."""

    tasks: tuple[Task, ...] = ()
    log: tuple[Entry, ...] = ()

    def task(self, task_id: str) -> Task:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise TodoError(f"there is no task {task_id!r}")

    def _standing(self) -> dict[tuple[str, date | None], tuple[State, date]]:
        """How each task stands after all that was said, and for which day:
        repeating tasks by day, one-off ones under None."""
        repeats = {t.id: t.repeats for t in self.tasks}
        out: dict[tuple[str, date | None], tuple[State, date]] = {}
        for e in self.log:
            key = (e.task, e.day if repeats.get(e.task) else None)
            if e.said == SEND_BACK:
                out.pop(key, None)
            elif e.said == APPROVE:
                if out.get(key, (OPEN, e.day))[0] != APPROVED:
                    out[key] = (APPROVED, e.day)
            else:
                out.setdefault(key, (CLAIMED, e.day))
        return out

    def due(self, day: date) -> tuple[Due, ...]:
        """The list of `day`, in the parents' order."""
        standing = self._standing()
        out = []
        for t in self.tasks:
            if not t.on_list(day):
                continue
            state, since = standing.get((t.id, day if t.repeats else None), (OPEN, day))
            if state == APPROVED and since < day:
                continue  # a one-off, over since an earlier day
            if since > day:
                state = OPEN  # it was not yet, on that day
            out.append(Due(t, state, state != APPROVED and t.holds_from <= day))
        return tuple(out)

    def holds(self, day: date) -> bool:
        """Does `day` stay in school time? An empty list holds nothing."""
        return any(d.holds for d in self.due(day))

    # -- by a parent ---------------------------------------------------------

    def add(
        self,
        title: str,
        start: date,
        weekdays: Iterable[int] = (),
        *,
        holds_from: date | None = None,
        task_id: str | None = None,
    ) -> TodoList:
        """`task_id` comes from a sender that may send the same task again."""
        if task_id is not None and any(t.id == task_id for t in self.tasks):
            return self
        over = {
            task for (task, day), (s, _) in self._standing().items() if not day and s == APPROVED
        }
        if sum(1 for t in self.tasks if t.ended is None and t.id not in over) >= TASKS_MAX:
            raise TodoError(f"the list is full: {TASKS_MAX} tasks at most")
        task = Task(
            task_id or secrets.token_hex(8),
            clean_title(title),
            start,
            max(start, holds_from or start),
            _weekdays(weekdays),
        )
        return replace(self, tasks=(*self.tasks, task))

    def remove(self, task_id: str, day: date) -> TodoList:
        """Off the list from `day` on; earlier days keep it."""
        gone = self.task(task_id)
        if gone.ended is not None and gone.ended <= day:
            return self
        ended = replace(gone, ended=day)
        return replace(self, tasks=tuple(ended if t is gone else t for t in self.tasks))

    def say(
        self,
        said: Said,
        task_id: str,
        day: date,
        *,
        now: datetime,
        by: str,
        entry_id: str | None = None,
    ) -> TodoList:
        """Write down a claim, an approval ("done", whether or not it was
        claimed) or a "not done after all", which takes back either. Who may say
        what is for the caller to check: a child only claims."""
        if entry_id is not None and any(e.id == entry_id for e in self.log):
            return self  # sent twice
        task = self.task(task_id)
        now = now.replace(microsecond=0).astimezone()
        if day > now.date():
            raise TodoError("that day has not come yet")
        state, _ = self._standing().get((task_id, day if task.repeats else None), (OPEN, day))
        same = state == {CLAIM: CLAIMED, APPROVE: APPROVED, SEND_BACK: OPEN}[said]
        if entry_id is None and (same or (said == CLAIM and state == APPROVED)):
            # It stands like that already. With an id it is written down all the
            # same: sent again after a "not done", it would count as new.
            return self
        if said != SEND_BACK and not task.on_list(day):
            raise TodoError(f"{task.title!r} is not on the list of {day:%d.%m.%Y}")
        entry = Entry(entry_id or secrets.token_hex(8), said, task_id, day, now, by)
        return replace(self, log=(*self.log, entry))

    # ------------------------------------------------------------------------

    def pruned(self, today: date) -> TodoList:
        """Without what is older than KEEP_DAYS. A one-off goes together with its
        approval, without which it would be due again. Counted from the newest
        entry when `today` is far past it: a wrong clock must not delete."""
        if not self.log:
            return self
        newest = max(e.day for e in self.log)
        oldest = min(today, newest + timedelta(days=1)) - timedelta(days=KEEP_DAYS)
        once = {t.id for t in self.tasks if not t.repeats}
        over = {t.id for t in self.tasks if t.ended is not None and t.ended < oldest}
        over |= {
            task
            for (task, _), (state, since) in self._standing().items()
            if task in once and state == APPROVED and since < oldest
        }
        return replace(
            self,
            tasks=tuple(t for t in self.tasks if t.id not in over),
            log=tuple(
                e for e in self.log if e.task not in over and (e.task in once or e.day >= oldest)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "tasks": [t.to_dict() for t in self.tasks],
            "log": [e.to_dict() for e in self.log],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TodoList:
        _only(d, "version tasks log")
        if d["version"] != VERSION:
            raise ValueError(f"version {d['version']!r}, this familymon knows {VERSION}")
        if not isinstance(d["tasks"], list) or not isinstance(d["log"], list):
            raise ValueError("tasks and log must be lists")
        tasks = tuple(Task.from_dict(t) for t in d["tasks"])
        log = tuple(Entry.from_dict(e) for e in d["log"])
        for what in (tasks, log):
            if len({x.id for x in what}) != len(what):
                raise ValueError("an id is there twice")
        return cls(tasks, log)


class TodoStore:
    """`todo.json`, written by root only and readable by the dashboard's group."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> TodoList:
        """No file is an empty list. A damaged one is an error and not an empty
        list, which would open the day without a word."""
        try:
            return TodoList.from_dict(json.loads(self.path.read_text()))
        except FileNotFoundError:
            return TodoList()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            raise TodoError(f"{self.path} cannot be read: {e!r}") from None

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path.with_name(f".{self.path.name}.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def change(self, how: Callable[[TodoList], TodoList], today: date) -> TodoList:
        """The one way to write: load, change and save with nobody in between.
        A damaged file is left as it is."""
        with self._locked():
            before = self.load()
            after = how(before)
            if after is not before:
                after = after.pruned(today)
                self._save(after)
            return after

    def _save(self, todo: TodoList) -> None:
        # Temp file + rename: timers and the dashboard read this without the lock.
        fd, name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(todo.to_dict(), f, indent=1, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            secure(tmp, shared=True)
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)
