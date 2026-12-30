"""The child's to-do list, and whether it still keeps games or YouTube closed.

Parents keep a list of tasks: repeating ones ("unload the dishwasher", on some
weekdays) and one-off ones ("buy bananas"). While a task of the day is not
approved, what `todo.closes` in policy.yaml names stays closed. The gate is
worked out anew from the list at every look, never stored: a missed tick, a late
sync or a restart corrects itself.

The child can only *claim* a task: "done, please look". A claim opens nothing,
only a parent's approval does. Every mark belongs to a day, so a claim that
arrives late cannot open another one.

  repeating   due on its weekdays, with a mark of its own for each day. One
              that was not done is not carried over.
  one-off     due from its day on, every day until a parent approves it.

Nothing here reads the clock or knows timekpr and Chrome: the callers do.
"""

import json
import secrets
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from familymon.policy.enforcement import PolicyError
from familymon.storage.perms import secure

GAMES = "games"
YOUTUBE = "youtube"
CLOSABLE = (GAMES, YOUTUBE)

CLAIMED: Final = "claimed"
APPROVED: Final = "approved"
OPEN: Final = "open"
State = Literal["open", "claimed", "approved"]

STORE_NAME = "todo.json"
KEEP_DAYS = 400
TITLE_MAX = 120
TASKS_MAX = 100
# Marks that turn text around can make a title read as something else.
_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class TodoError(ValueError):
    """A change that makes no sense, or a list that cannot be read; the message
    is for the parent."""


def parse_todo(policy: dict[str, Any]) -> frozenset[str]:
    """The `todo` section of policy.yaml: what an unfinished list closes.
    Absent or `off` (YAML's false) means nothing."""
    node = policy.get("todo")
    if node is None or node is False:
        return frozenset()
    if not isinstance(node, dict) or set(node) != {"closes"}:
        raise PolicyError("todo must be a mapping such as {closes: [games, youtube]}, or off")
    closes = node["closes"]
    if not isinstance(closes, list) or not all(c in CLOSABLE for c in closes):
        raise PolicyError(f"todo.closes must be a list of: {', '.join(CLOSABLE)}")
    return frozenset(closes)


def clean_title(text: str) -> str:
    """One line of plain text. Titles end up in notifications and on pages, and
    one day come from the school."""
    line = " ".join(text.split())
    kept = "".join(c for c in line if c not in _BIDI and unicodedata.category(c) not in "Cc Cs")
    kept = kept.strip()
    if not kept:
        raise TodoError("a task needs a title")
    if len(kept) > TITLE_MAX:
        raise TodoError(f"the title is too long: {TITLE_MAX} characters at most")
    return kept


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    start: date  # the first day it counts
    weekdays: tuple[int, ...] = ()  # 0 is Monday; empty: a one-off task
    ended: date | None = None  # taken off the list: the first day it no longer counts

    @property
    def repeats(self) -> bool:
        return bool(self.weekdays)

    def on_list(self, day: date) -> bool:
        """Leaves aside that an approved one-off is over: that is in the marks."""
        if day < self.start or (self.ended is not None and day >= self.ended):
            return False
        return not self.repeats or day.weekday() in self.weekdays

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id, "title": self.title, "start": self.start.isoformat()}
        if self.weekdays:
            d["weekdays"] = list(self.weekdays)
        if self.ended is not None:
            d["ended"] = self.ended.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Task:
        tid, days = d["id"], d.get("weekdays", [])
        if not isinstance(tid, str) or not tid:
            raise ValueError(f"bad task id {tid!r}")
        ended = date.fromisoformat(d["ended"]) if "ended" in d else None
        title = clean_title(d["title"])
        return cls(tid, title, date.fromisoformat(d["start"]), _weekdays(days), ended)


def _weekdays(days: Iterable[int]) -> tuple[int, ...]:
    got = list(days)
    if not all(type(d) is int and 0 <= d <= 6 for d in got):
        raise TodoError("weekdays are numbers from 0 (Monday) to 6 (Sunday)")
    return tuple(sorted(set(got)))


@dataclass(frozen=True)
class Mark:
    """What was said about a task for one day. A one-off task has one at most."""

    task: str
    day: date
    state: State
    at: datetime  # naive local time, like everything else in the state dir

    def to_dict(self) -> dict[str, str]:
        at = self.at.isoformat(timespec="seconds")
        return {"task": self.task, "day": self.day.isoformat(), "state": self.state, "at": at}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Mark:
        state, at = d["state"], datetime.fromisoformat(d["at"])
        if state not in (CLAIMED, APPROVED) or not isinstance(d["task"], str) or at.tzinfo:
            raise ValueError(f"bad mark {d!r}")
        return cls(d["task"], date.fromisoformat(d["day"]), state, at)


@dataclass(frozen=True)
class Due:
    """A task as it stands on one day."""

    task: Task
    state: State


@dataclass(frozen=True)
class Gate:
    closes: frozenset[str]
    waiting: tuple[Due, ...]  # not approved yet, claimed ones included


@dataclass(frozen=True)
class TodoList:
    """Never changed in place: each change returns the new list."""

    tasks: tuple[Task, ...] = ()
    marks: tuple[Mark, ...] = ()
    # The parent opened this day in spite of the list.
    opened: date | None = None

    def task(self, task_id: str) -> Task:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise TodoError(f"there is no task {task_id!r}")

    def _mark(self, task: Task, day: date) -> Mark | None:
        for m in self.marks:
            # A claim for a one-off holds until a parent looks at it.
            if m.task == task.id and (m.day == day if task.repeats else m.day <= day):
                return m
        return None

    def due(self, day: date) -> tuple[Due, ...]:
        """The list of `day`, in the parents' order."""
        out = []
        for t in self.tasks:
            if not t.on_list(day):
                continue
            m = self._mark(t, day)
            if m is not None and m.state == APPROVED and m.day < day:
                continue  # a one-off, over since an earlier day
            out.append(Due(t, m.state if m is not None else OPEN))
        return tuple(out)

    def gate(self, closes: frozenset[str], day: date) -> Gate:
        """What stays closed on `day`. An empty list closes nothing."""
        waiting = tuple(d for d in self.due(day) if d.state != APPROVED)
        shut = bool(waiting) and self.opened != day
        return Gate(closes if shut else frozenset(), waiting)

    # -- by a parent ---------------------------------------------------------

    def add(self, title: str, start: date, weekdays: Iterable[int] = ()) -> TodoList:
        done = {m.task for m in self.marks if m.state == APPROVED}
        active = [t for t in self.tasks if t.ended is None and (t.repeats or t.id not in done)]
        if len(active) >= TASKS_MAX:
            raise TodoError(f"the list is full: {TASKS_MAX} tasks at most")
        task = Task(secrets.token_hex(6), clean_title(title), start, _weekdays(weekdays))
        return replace(self, tasks=(*self.tasks, task))

    def remove(self, task_id: str, day: date) -> TodoList:
        """Off the list from `day` on; earlier days keep it."""
        gone = self.task(task_id)
        if gone.ended is not None and gone.ended <= day:
            raise TodoError(f"{gone.title!r} is off the list already")
        ended = replace(gone, ended=day)
        return replace(self, tasks=tuple(ended if t is gone else t for t in self.tasks))

    def approve(self, task_id: str, day: date, now: datetime) -> TodoList:
        """Done, says a parent; the child need not have claimed it."""
        return self._put(task_id, day, APPROVED, now)

    def send_back(self, task_id: str, day: date) -> TodoList:
        """Not done after all: takes back a claim, or an approval."""
        task = self.task(task_id)
        found = self._mark(task, day)
        if found is None:
            raise TodoError(f"nobody said that {task.title!r} is done")
        return replace(self, marks=tuple(m for m in self.marks if m is not found))

    def open_anyway(self, day: date) -> TodoList:
        return replace(self, opened=day)

    def close_again(self) -> TodoList:
        return replace(self, opened=None)

    # -- by the child --------------------------------------------------------

    def claim(self, task_id: str, day: date, now: datetime) -> TodoList:
        """ "Done, please look." Said twice, or after the approval, it changes
        nothing: a phone may send it again."""
        task = self.task(task_id)
        said = any(m.task == task_id and (m.day == day or not task.repeats) for m in self.marks)
        return self if said else self._put(task_id, day, CLAIMED, now)

    # ------------------------------------------------------------------------

    def _put(self, task_id: str, day: date, state: State, now: datetime) -> TodoList:
        task = self.task(task_id)
        if day > now.date():
            raise TodoError("that day has not come yet")
        if all(d.task.id != task_id for d in self.due(day)):
            raise TodoError(f"{task.title!r} is not on the list of {day:%d.%m.%Y}")
        kept = (m for m in self.marks if m.task != task_id or (task.repeats and m.day != day))
        mark = Mark(task_id, day, state, now.replace(microsecond=0))
        return replace(self, marks=(*kept, mark))

    def pruned(self, today: date) -> TodoList:
        """Without what is older than KEEP_DAYS. A one-off task goes together
        with its approval: without the mark it would be due again."""
        oldest = today - timedelta(days=KEEP_DAYS)
        over = {t.id for t in self.tasks if t.ended is not None and t.ended < oldest}
        once = {t.id for t in self.tasks if not t.repeats}
        over |= {
            m.task for m in self.marks if m.task in once and m.state == APPROVED and m.day < oldest
        }
        tasks = tuple(t for t in self.tasks if t.id not in over)
        marks = tuple(
            m for m in self.marks if m.task not in over and (m.task in once or m.day >= oldest)
        )
        return replace(self, tasks=tasks, marks=marks)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "tasks": [t.to_dict() for t in self.tasks],
            "marks": [m.to_dict() for m in self.marks],
        }
        if self.opened is not None:
            d["opened"] = self.opened.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TodoList:
        tasks = tuple(Task.from_dict(t) for t in d["tasks"])
        if len({t.id for t in tasks}) != len(tasks):
            raise ValueError("two tasks have the same id")
        opened = date.fromisoformat(d["opened"]) if "opened" in d else None
        return cls(tasks, tuple(Mark.from_dict(m) for m in d["marks"]), opened)


class TodoStore:
    """`todo.json`, written by root only and readable by the dashboard's group."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> TodoList:
        """No file is an empty list. A damaged one is an error and not an empty
        list, which would open everything without a word."""
        try:
            return TodoList.from_dict(json.loads(self.path.read_text()))
        except FileNotFoundError:
            return TodoList()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise TodoError(f"{self.path} cannot be read: {e!r}") from None

    def save(self, todo: TodoList, today: date) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Temp file + rename: timers and the dashboard read this concurrently.
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        tmp.write_text(json.dumps(todo.pruned(today).to_dict(), indent=1, ensure_ascii=False))
        secure(tmp, shared=True)
        tmp.replace(self.path)
