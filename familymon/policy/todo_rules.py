"""The rules of the child's to-do list, and nothing else: which tasks a day has,
how they stand, whether they hold the day, and when a study task is done.

Parents keep a list of tasks: repeating ones ("unload the dishwasher", on some
weekdays) and one-off ones ("buy bananas"). Whether the list holds a day is
worked out anew at every look, never stored: a missed tick, a late sync or a
restart corrects itself.

The child can only *claim* a task: "done, please look". A claim opens nothing,
only an approval does, and that is a parent's, always, unless the task has a study
goal (below). Everything said belongs to a day, so what arrives late cannot open
another one.

  repeating   due on its weekdays, each day by itself. One that was not done is
              not carried over.
  one-off     due from its day on, every day until it is approved.

What was said is kept as a log and never changed: who, when and about which day.
Each entry has an id made by the sender, so that a phone or a server may send it
twice.

A one-off task can carry a study goal: questions to finish in the study app. When
they are, its word approves the task, unless a parent wants to look first.

This file imports nothing of familymon, opens no files and asks neither the clock
nor the time zone of the computer: all of that is the caller's. So a server that
keeps the list can take the file as it is. tests/data/todo_examples.json has
examples that every program with these rules must pass.
"""

import json
import secrets
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final, Literal

CLAIM: Final = "claim"
APPROVE: Final = "approve"
SEND_BACK: Final = "send_back"
Said = Literal["claim", "approve", "send_back"]

OPEN: Final = "open"
CLAIMED: Final = "claimed"
APPROVED: Final = "approved"
State = Literal["open", "claimed", "approved"]

STUDY_APP: Final = "study app"  # who says it, in the log

VERSION = 1
KEEP_DAYS = 400
TITLE_MAX = 120
TASKS_MAX = 100
MIN_RIGHT = 60
THEMES_MAX = 50
_GOAL = "study-goal-"  # begins the id of the entry that keeps a goal, see _goal_entry
_ZWJ = "\u200d"  # joins emoji
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")  # letters and signs that show nothing


class TodoError(ValueError):
    """A change that makes no sense, or a list that cannot be read; the message
    is for the parent."""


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
class Goal:
    """Themes of the study app, fixed when the task is added."""

    themes: tuple[str, ...]
    min_right: int = MIN_RIGHT  # percent of all their questions
    # With enough right the study app's word approves the task, without a parent.
    opens: bool = True

    def __post_init__(self) -> None:
        if not self.themes or len(self.themes) > THEMES_MAX:
            raise TodoError(f"a study task needs 1 to {THEMES_MAX} themes")
        if not all(isinstance(t, str) and t for t in self.themes):
            raise TodoError("themes are texts")
        if len(set(self.themes)) != len(self.themes):
            raise TodoError("a theme is there twice")
        if type(self.min_right) is not int or not 0 <= self.min_right <= 100:
            raise TodoError("the least share of right answers is a percentage from 0 to 100")
        if type(self.opens) is not bool:
            raise TodoError("opens is true or false")

    def to_dict(self) -> dict[str, Any]:
        return {"themes": list(self.themes), "min_right": self.min_right, "opens": self.opens}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Goal:
        _only(d, "themes min_right opens")
        if not isinstance(d["themes"], list):
            raise ValueError("themes must be a list")
        return cls(tuple(d["themes"]), d["min_right"], d["opens"])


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
    study: Goal | None = None  # not in to_dict: see _goal_entry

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


def _goal_entry(task: Task, goal: Goal) -> Entry:
    """How a goal is kept in the file: as the first entry about its task.

    A field of its own in the task would make the whole list unreadable for an
    older familymon, and a list that cannot be read holds every day. This it
    reads as "sent back" on a task that nobody has approved, which changes
    nothing: it shows an ordinary task, which a parent approves, and it writes
    the entry back as it was."""
    at = datetime.combine(task.start, datetime.min.time(), UTC)
    text = json.dumps(goal.to_dict(), ensure_ascii=False)
    return Entry(_GOAL + task.id, SEND_BACK, task.id, task.start, at, text)


@dataclass(frozen=True)
class Due:
    """A task as it stands on one day."""

    task: Task
    state: State
    holds: bool
    # A parent has sent it back before: from then on only a parent approves it.
    sent_back: bool = False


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

    def unfinished(self) -> tuple[Task, ...]:
        """All that is still on the list, for whatever day: a one-off until it is
        approved, a repeating task until it is taken off."""
        over = {
            task for (task, day), (s, _) in self._standing().items() if not day and s == APPROVED
        }
        return tuple(t for t in self.tasks if t.ended is None and t.id not in over)

    def over_on(self, day: date) -> int:
        """How many went off the list on `day`: taken off, or a one-off approved."""
        approved = {
            task for (task, d), got in self._standing().items() if not d and got == (APPROVED, day)
        }
        return sum(t.ended == day or t.id in approved for t in self.tasks)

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
        sent_back = {e.task for e in self.log if e.said == SEND_BACK}
        out = []
        for t in self.tasks:
            if not t.on_list(day):
                continue
            state, since = standing.get((t.id, day if t.repeats else None), (OPEN, day))
            if state == APPROVED and since < day:
                continue  # a one-off, over since an earlier day
            if since > day:
                state = OPEN  # it was not yet, on that day
            holds = state != APPROVED and t.holds_from <= day
            out.append(Due(t, state, holds, t.id in sent_back))
        return tuple(out)

    def holds(self, day: date) -> bool:
        """Does `day` stay in school time? An empty list holds nothing."""
        return any(d.holds for d in self.due(day))

    # -- by a parent ---------------------------------------------------------

    def counts_from(self, start: date, today: date, *, school_time: bool) -> date:
        """The first day that a new task holds. A day that has opened is not closed
        again: then it is tomorrow. `school_time`: is it that now, by the lessons?"""
        opened = start == today and not school_time and not self.holds(today)
        return today + timedelta(days=1) if opened else start

    def add(
        self,
        title: str,
        start: date,
        weekdays: Iterable[int] = (),
        *,
        holds_from: date | None = None,
        task_id: str | None = None,
        study: Goal | None = None,
    ) -> TodoList:
        """`task_id` comes from a sender that may send the same task again."""
        if study is not None and tuple(weekdays):
            raise TodoError("a study task cannot repeat: its questions are finished once")
        if task_id is not None and any(t.id == task_id for t in self.tasks):
            return self
        if len(self.unfinished()) >= TASKS_MAX:
            raise TodoError(f"the list is full: {TASKS_MAX} tasks at most")
        task = Task(
            task_id or secrets.token_hex(8),
            clean_title(title),
            start,
            max(start, holds_from or start),
            _weekdays(weekdays),
            study=study,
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
        what is for the caller to check: a child only claims.

        `now` is in the family's time zone, which decides whether `day` has come."""
        if now.tzinfo is None:
            raise ValueError("now needs its time zone")
        if entry_id is not None and entry_id.startswith(_GOAL):
            raise TodoError("that id is kept for goals")  # the file could not be read again
        if entry_id is not None and any(e.id == entry_id for e in self.log):
            return self  # sent twice
        task = self.task(task_id)
        # As the file keeps it: whole seconds and the offset alone.
        now = datetime.fromisoformat(now.isoformat(timespec="seconds"))
        if day > now.date():
            raise TodoError("that day has not come yet")
        state, _ = self._standing().get((task_id, day if task.repeats else None), (OPEN, day))
        same = state == {CLAIM: CLAIMED, APPROVE: APPROVED, SEND_BACK: OPEN}[said]
        if said == SEND_BACK and task.study is not None:
            # Also before it is finished: from then on only a parent approves it.
            same = any(e.task == task_id and e.said == SEND_BACK for e in self.log) and same
        if entry_id is None and (same or (said == CLAIM and state == APPROVED)):
            # It stands like that already. With an id it is written down all the
            # same: sent again after a "not done", it would count as new.
            return self
        if not task.on_list(day):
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
            "log": [
                *(_goal_entry(t, t.study).to_dict() for t in self.tasks if t.study is not None),
                *(e.to_dict() for e in self.log),
            ],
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
        goals = {e.task: Goal.from_dict(json.loads(e.by)) for e in log if e.id.startswith(_GOAL)}
        return cls(
            tuple(replace(t, study=goals.get(t.id)) for t in tasks),
            tuple(e for e in log if not e.id.startswith(_GOAL)),
        )


# ---- a study task ------------------------------------------------------------------


@dataclass(frozen=True)
class Counts:
    """Questions of one round. Each part is contained in the one before."""

    closed: int  # right, or wrong twice, or the solution was asked for
    right: int
    first: int  # right at the first try


@dataclass(frozen=True)
class Theme:
    id: str
    title: str
    subject: str
    week: int
    total: int
    now: Counts
    best: Counts  # of all rounds together, each question by its first tries

    @property
    def finished(self) -> bool:
        """By all rounds together: doing it again does not undo it."""
        return self.total > 0 and self.best.closed >= self.total

    def to_dict(self) -> dict[str, Any]:
        """As the study app sends it."""
        d = {"id": self.id, "title": self.title, "subject": self.subject, "week": self.week}
        return {**d, "total": self.total, **vars(self.now), "best": dict(vars(self.best))}


@dataclass(frozen=True)
class Progress:
    total: int
    best: Counts
    finished: bool
    enough: bool
    next: str | None  # the first theme that is not finished

    @property
    def left(self) -> int:
        return self.total - self.best.closed


def progress(goal: Goal, themes: Mapping[str, Theme]) -> Progress | None:
    """How far a goal is, or None while a theme of it is unknown. The least share
    counts over all its questions together."""
    try:
        got = [themes[i] for i in goal.themes]
    except KeyError:
        return None
    total = sum(t.total for t in got)
    best = Counts(
        sum(t.best.closed for t in got),
        sum(t.best.right for t in got),
        sum(t.best.first for t in got),
    )
    return Progress(
        total,
        best,
        all(t.finished for t in got),
        best.right * 100 >= goal.min_right * total,
        next((t.id for t in got if not t.finished), None),
    )


def judge(todo: TodoList, task: Task, themes: Mapping[str, Theme], now: datetime) -> TodoList:
    """What the study app says about one task of today, by a fresh answer: an
    approval, a claim, or nothing, and then it is the same list. `now` as in
    `TodoList.say`.

    A task that a parent has ever sent back is theirs from then on. The ids are
    fixed, so that each thing is said once whatever happens in between."""
    today = now.date()
    due = next((d for d in todo.due(today) if d.task.id == task.id), None)
    if due is None or due.state == APPROVED or due.sent_back or task.study is None:
        return todo
    p = progress(task.study, themes)
    if p is None or not p.finished:
        return todo
    said: Said = APPROVE if task.study.opens and p.enough else CLAIM
    if said == CLAIM and due.state == CLAIMED:
        return todo
    return todo.say(said, task.id, today, now=now, by=STUDY_APP, entry_id=f"study-{said}-{task.id}")
