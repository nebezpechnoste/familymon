"""Routines the parent switches on by hand, overriding the schedule for the day.

The schedule decides what applies when. A parent sometimes wants something
else right now: school time on a free afternoon, free time in the middle of a
lesson, bedtime early. A manual routine is a dated *period* in the root state
dir (`routines.json`): it holds from the moment it is started until its end
(`until`, else midnight), until the parent stops it, or until another one
replaces it. Then the schedule applies again by itself.

  school    the lesson block set (Chrome policy, browser sweep, forbid_apps)
            is up, whatever the timetable says. On a school-break day
            `web_block.morning.break_allow_domains` stay open, as they do in
            that day's scheduled block.
  free      no block is up, and lessons it covers do not count: no block, no
            live warning, no conflict on the dashboard. Game budget, bedtime
            and total limits are untouched.
  bedtime   today's allowed hours are cut for the period, so timekpr locks the
            session. It starts BEDTIME_NOTICE_MINUTES after the request, which
            is what lets the child finish a sentence and keeps the change
            inside the live-session guard. The lockout is `lock` meanwhile,
            whatever the policy says: a suspended laptop could not be told to
            stop.
  break     a rest from the screen: locked the same way, after the same
            notice, for BREAK_MINUTES unless an end is given, and never past
            the end of the day's allowed hours. The laptop is kept awake
            meanwhile, so the parent can end it at any moment. A break lies
            on top of what is on: school or free time started by hand goes on
            underneath and still holds when the break is over.

Beside the routines, YouTube can be blocked or allowed for the day
(`RoutineStore.youtube`).

Past periods are kept (KEEP_DAYS) because the dashboard and `conflicts` judge
old lessons too: one lifted by the parent must not turn into a conflict later.

The dashboard may *request* a routine but never applies one: it runs
unprivileged and drops a small file into `requests/`, which a root path unit
picks up and validates (`take_requests`).
"""

import json
import logging
import re
import secrets
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal

from familymon.policy.enforcement import HourWindow
from familymon.policy.schedule import Schedule, ScheduleBlock
from familymon.policy.study import PICK, PICKS_MAX
from familymon.storage.untrusted import discard, read_untrusted

logger = logging.getLogger(__name__)

SCHOOL = "school"
FREE = "free"
BEDTIME = "bedtime"
BREAK = "break"
ROUTINES: tuple[str, ...] = (SCHOOL, FREE, BEDTIME, BREAK)
LABELS = {SCHOOL: "School time", FREE: "Free time", BEDTIME: "Bedtime", BREAK: "Break"}
# The routines that lock the laptop, by way of timekpr's allowed hours.
LOCKING = (BEDTIME, BREAK)

BEDTIME_NOTICE_MINUTES = 2
BREAK_MINUTES = 30
KEEP_DAYS = 400

STORE_NAME = "routines.json"
REQUESTS_DIR_NAME = "requests"
# A request nobody picked up in time (path unit stopped, laptop asleep) is
# dropped: the parent pressed the button for that moment, not for later.
REQUEST_MAX_AGE_SECONDS = 60
REQUEST_MAX_BYTES = 1024
# Minutes of games the buttons can give in one day. They cannot be taken back,
# so a stolen password must not give a whole day; the parent can still give more
# on the command line.
EXTRA_GAMES_MAX = 120


@dataclass(frozen=True)
class GamesOff:
    """No games for the rest of one day, by the parent's word (ops.games_off)."""

    start: datetime  # the notice is over and games end
    # Seconds of game time really used today; None until the first look at
    # timekpr's counter (ops.games_tick), which then shows the limit instead.
    used: int | None = None
    # The counter when `used` was written down.
    counter: int | None = None
    # What the counter was asked to become, until somebody saw it there.
    goal: int | None = None
    # When it was last seen that no game time was left. Old: games may still run.
    held: datetime | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> GamesOff:
        start = datetime.fromisoformat(d["start"])
        held = datetime.fromisoformat(d["held"]) if d.get("held") else None
        numbers = [d.get(k) for k in ("used", "counter", "goal")]
        if (
            start.tzinfo is not None
            or (held is not None and held.tzinfo is not None)
            or not all(n is None or type(n) is int for n in numbers)
            or (numbers[0] is None) != (numbers[1] is None)
        ):
            raise ValueError(f"bad entry {d!r}")
        return cls(start, *numbers, held)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "start": self.start.isoformat(timespec="seconds"),
            "held": self.held.isoformat(timespec="seconds") if self.held else None,
        }


@dataclass(frozen=True)
class Period:
    routine: str
    start: datetime
    end: datetime  # exclusive; the next midnight when no end was given
    source: str = ""  # cli, mcp or dashboard
    note: str = ""
    # School and free time outside the normal hours: the laptop is open from
    # `start` until then all the same. None: the normal hours are enough.
    opens: datetime | None = None
    # The parent ended it, or switched bedtime on: this is only the notice.
    closing: bool = False

    def covers(self, when: datetime) -> bool:
        return self.start <= when < self.end

    def until(self, end: datetime) -> Period:
        """The same with an earlier end; `opens` never goes past it."""
        opens = min(self.opens, end) if self.opens is not None and end > self.start else None
        return replace(self, end=end, opens=opens)

    def open_windows(self) -> tuple[HourWindow, ...]:
        """The time from `start` until `opens`, as timekpr's hours of that day."""
        if self.opens is None:
            return ()
        first = self.start.hour * 60 + self.start.minute
        last = int((self.opens - midnight_after(self.start)).total_seconds()) // 60 + 24 * 60 - 1
        return tuple(
            HourWindow(h, max(first - h * 60, 0), min(last - h * 60, 59))
            for h in range(first // 60, last // 60 + 1)
        )

    @property
    def label(self) -> str:
        return LABELS[self.routine]

    @property
    def rest_of_day(self) -> bool:
        return self.end.time() == time(0, 0)

    def to_dict(self) -> dict[str, str]:
        d = asdict(self)
        d["start"] = self.start.isoformat(timespec="seconds")
        d["end"] = self.end.isoformat(timespec="seconds")
        if self.opens is None:
            del d["opens"]
        else:
            d["opens"] = self.opens.isoformat(timespec="seconds")
        if not self.closing:
            del d["closing"]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Period:
        routine = d["routine"]
        if routine not in ROUTINES:
            raise ValueError(f"unknown routine {routine!r}")
        start, end = datetime.fromisoformat(d["start"]), datetime.fromisoformat(d["end"])
        if start.tzinfo is not None or end.tzinfo is not None or end <= start:
            raise ValueError(f"bad period {d!r}")
        opens = datetime.fromisoformat(d["opens"]) if d.get("opens") else None
        if opens is not None and (opens.tzinfo is not None or not start < opens <= end):
            raise ValueError(f"bad period {d!r}")
        source, note = str(d.get("source") or ""), str(d.get("note") or "")
        return cls(routine, start, end, source, note, opens, d.get("closing") is True)


def midnight_after(when: datetime) -> datetime:
    return datetime.combine(when.date() + timedelta(days=1), time.min)


def new_period(
    routine: str,
    *,
    until: time | None,
    now: datetime,
    source: str = "",
    note: str = "",
    current: Period | None = None,
) -> Period:
    """The period a request made at `now` stands for. Raises ValueError with a
    message for the parent when it makes no sense. A locking routine asked
    for while the laptop is locked by one (`current`) gives no second notice,
    which would open the laptop again for two minutes."""
    if routine not in ROUTINES:
        raise ValueError(f"unknown routine {routine!r}: give one of {', '.join(ROUTINES)}")
    start = now.replace(microsecond=0)
    if routine in LOCKING and current is not None and current.routine == routine:
        start = current.start
    elif routine == BEDTIME and current is not None and current.routine == BREAK:
        start = max(start, current.start)
    elif routine in LOCKING:
        # timekpr works in whole minutes; round up so the notice is never shorter.
        start = now + timedelta(minutes=BEDTIME_NOTICE_MINUTES, seconds=59)
        start = start.replace(second=0, microsecond=0)
        if start.date() != now.date():
            raise ValueError(
                f"the day is over in a moment; {LABELS[routine].lower()} by hand "
                "lasts until midnight at most"
            )
    if until is None and routine == BREAK:
        end = max(start, now) + timedelta(minutes=BREAK_MINUTES, seconds=59)
        end = min(end.replace(second=0, microsecond=0), midnight_after(now))
    elif until is None:
        end = midnight_after(now)
    else:
        end = datetime.combine(now.date(), until)
        if end <= max(start, now):
            if end > now:
                raise ValueError(f"the laptop locks at {start:%H:%M}, so give a later end")
            raise ValueError(f"until {until:%H:%M} is already past (now {now:%H:%M})")
        if routine == BEDTIME and end.hour == start.hour and now < start:
            # timekpr holds one minute range per hour: 19:00-19:11 and
            # 19:40-19:59 cannot both be allowed. Once it has begun the
            # earlier piece is past and no longer matters. A break may be that
            # short: the minute tick swaps the pieces (ops.routine_tick).
            raise ValueError("bedtime must last into the next clock hour; for less, take a break")
    return Period(routine, start, end, source, note)


class RoutineStore:
    """`routines.json`: every period of the last KEEP_DAYS plus the outcome of
    the last dashboard request. Periods never overlap, except that a break may
    lie on top of one other. Written by root only; readable by the dashboard's
    group."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _raw(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.warning("%s unreadable, no manual routine applies: %s", self.path, e)
            return {}
        return raw if isinstance(raw, dict) else {}

    def periods(self) -> list[Period]:
        out = []
        raw = self._raw().get("periods")
        for d in raw if isinstance(raw, list) else []:
            try:
                out.append(Period.from_dict(d))
            except (KeyError, TypeError, ValueError) as e:
                logger.warning("skipping a bad period in %s: %s", self.path, e)
        return out

    def last_request(self) -> dict[str, Any] | None:
        """How the last press went that was to change something."""
        got = self._raw().get("last_request")
        return got if isinstance(got, dict) else None

    def last_look(self) -> dict[str, Any] | None:
        """The same for LOOKS. Kept apart: a press that is still being carried out
        has its answer in `last_request` only, and a look must not replace it."""
        got = self._raw().get("last_look")
        return got if isinstance(got, dict) else None

    def answer(self, rid: str) -> dict[str, Any] | None:
        """What root wrote down about the request `rid`, while it is the last one."""
        both = (self.last_request(), self.last_look())
        return next((got for got in both if got is not None and got.get("id") == rid), None)

    def break_pending(self) -> bool:
        """A break was started and timekpr is not known to be back in order
        after it: the minute tick still has work (ops.routine_tick)."""
        return self._raw().get("break_pending") is True

    def extra_games(self, day: date) -> int:
        """Minutes of games given with the buttons on `day` (ops.extra_games)."""
        got = self._raw().get("extra_games")
        if not isinstance(got, dict) or got.get("day") != day.isoformat():
            return 0
        minutes = got.get("minutes")
        return minutes if isinstance(minutes, int) else 0

    def games_off(self, now: datetime) -> GamesOff | None:
        """Games switched off by hand for the day of `now`; the next day ends it."""
        got = self._raw().get("games_off")
        if got is None:
            return None
        try:
            off = GamesOff.from_dict(got)
        except (KeyError, TypeError, ValueError) as e:
            logger.warning("skipping a bad games_off in %s: %s", self.path, e)
            return None
        return off if off.start.date() == now.date() else None

    def youtube_switch(self, now: datetime) -> tuple[datetime, str] | None:
        """YouTube switched by hand for the day of `now`: since when, and to
        "block" or "allow"."""
        got = self._raw().get("youtube")
        try:
            start, to = datetime.fromisoformat(got["start"]), got["to"]
        except KeyError, TypeError, ValueError:
            return None
        return (start, to) if start.date() == now.date() and to in ("block", "allow") else None

    def youtube(self, now: datetime) -> str | None:
        """ "block", "allow", or None when the rules decide."""
        got = self.youtube_switch(now)
        return got[1] if got else None

    def youtube_allowed(self) -> list[tuple[datetime, datetime]]:
        """When the parent had allowed YouTube, the past included: a video they
        allowed in a lesson must not turn into a conflict later."""
        out = []
        raw = self._raw().get("youtube_allowed")
        for d in raw if isinstance(raw, list) else []:
            try:
                out.append((datetime.fromisoformat(d["start"]), datetime.fromisoformat(d["end"])))
            except KeyError, TypeError, ValueError:
                logger.warning("skipping a bad youtube_allowed in %s", self.path)
        return out

    def save(
        self,
        periods: Sequence[Period],
        *,
        last_request: dict[str, Any] | None = None,
        last_look: dict[str, Any] | None = None,
        break_pending: bool | None = None,
        extra_games: tuple[date, int] | None = None,
        games_off: GamesOff | Literal[False] | None = None,
        youtube: tuple[datetime, str] | None = None,
    ) -> None:
        """Write the periods; what is not given stays as it is in the file.
        `games_off=False` ends it, and so does `youtube` with "usual"."""
        from familymon.storage.perms import secure

        payload: dict[str, Any] = {"periods": [p.to_dict() for p in periods]}
        kept = last_request if last_request is not None else self.last_request()
        if kept is not None:
            payload["last_request"] = kept
        looked = last_look if last_look is not None else self.last_look()
        if looked is not None:
            payload["last_look"] = looked
        if self.break_pending() if break_pending is None else break_pending:
            payload["break_pending"] = True
        if extra_games is not None:
            payload["extra_games"] = {"day": extra_games[0].isoformat(), "minutes": extra_games[1]}
        elif isinstance(given := self._raw().get("extra_games"), dict):
            payload["extra_games"] = given
        if games_off:
            payload["games_off"] = games_off.to_dict()
        elif games_off is None and isinstance(off := self._raw().get("games_off"), dict):
            payload["games_off"] = off
        allowed = self.youtube_allowed()
        if youtube is not None:
            at, to = youtube[0].replace(microsecond=0), youtube[1]
            if to != "usual":
                payload["youtube"] = {"start": at.isoformat(), "to": to}
            oldest = at - timedelta(days=KEEP_DAYS)
            allowed = [(s, min(e, at)) for s, e in allowed if s < at and e > oldest]
            if to == "allow":
                allowed.append((at, datetime.combine(at.date() + timedelta(days=1), time.min)))
        elif isinstance(kept_yt := self._raw().get("youtube"), dict):
            payload["youtube"] = kept_yt
        if allowed:
            payload["youtube_allowed"] = [
                {"start": s.isoformat(), "end": e.isoformat()} for s, e in allowed
            ]
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Temp file + rename: timers and the dashboard read this concurrently.
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        tmp.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
        secure(tmp, shared=True)
        tmp.replace(self.path)

    def current(self, now: datetime) -> Period | None:
        """The period in force, or the locking one about to begin (its notice
        is running and timekpr already has the cut). A break comes before what
        it lies on."""
        periods = self.periods()
        for p in reversed(periods):
            if p.routine == BREAK and p.end > now:
                return p
        return _under_break(periods, now)

    def in_force(self, now: datetime) -> Period | None:
        """The period that holds at this moment, without one whose notice still runs."""
        now_on = [p for p in reversed(self.periods()) if p.covers(now)]
        return next((p for p in now_on if p.routine == BREAK), now_on[0] if now_on else None)

    def under_break(self, now: datetime) -> Period | None:
        """The period in force apart from a break. It decides the lesson
        block, and holds again when the break is over."""
        return _under_break(self.periods(), now)

    def opening(self, now: datetime) -> Period | None:
        """The school or free time that keeps the laptop open now, whatever the
        normal hours say; also under a break, and in the notice of a bedtime."""
        for p in reversed(self.periods()):
            if p.opens is not None and p.start <= now < p.opens:
                return p
        return None

    def ended(self, now: datetime, *, only: str | None = None) -> list[Period]:
        """The periods as they stand once whatever is in force at `now` stops;
        with `only`, just the period of that routine."""
        oldest = now - timedelta(days=KEEP_DAYS)
        out = []
        for p in self.periods():
            if p.end <= oldest:
                continue
            if p.end > now and only in (None, p.routine):
                p = p.until(now.replace(microsecond=0))
            if p.end > p.start:  # a lock stopped during its notice never was
                out.append(p)
        return out


def _under_break(periods: Sequence[Period], now: datetime) -> Period | None:
    for p in reversed(periods):
        if p.routine != BREAK and p.end > now and (p.covers(now) or p.routine == BEDTIME):
            return p
    return None


@dataclass
class EffectiveSchedule(Schedule):
    """The timetable with the parent's free-time periods applied: a `school`
    block does not match while one holds. Read-only by nature; `save` it and
    you only get the timetable back."""

    lifted: tuple[Period, ...] = ()
    youtube_allowed: tuple[tuple[datetime, datetime], ...] = ()

    def allows_youtube(self, dt: datetime) -> bool:
        return any(start <= dt < end for start, end in self.youtube_allowed)

    def in_effect(self, block: ScheduleBlock, dt: datetime) -> bool:
        if block.category == SCHOOL and any(p.covers(dt) for p in self.lifted):
            return False
        return super().in_effect(block, dt)


def load_effective_schedule(schedule_path: Path, store: RoutineStore) -> EffectiveSchedule:
    s = Schedule.load(schedule_path)
    return EffectiveSchedule(
        blocks=s.blocks,
        timezone=s.timezone,
        breaks=s.breaks,
        lifted=tuple(p for p in store.periods() if p.routine == FREE),
        youtube_allowed=tuple(store.youtube_allowed()),
    )


# ---------------------------------------------------------------------------
# Requests from the dashboard
# ---------------------------------------------------------------------------


# Actions that say everything by themselves.
SWITCHES = (
    "games-off",
    "games-on",
    "youtube-block",
    "youtube-allow",
    "youtube-usual",
)
# About one task of the to-do list, on the day whose list the parent looked at.
TODO_ACTIONS = {"todo-approve": "approve", "todo-send-back": "send_back"}
# Tasks from the study app, each with exactly these fields: look what there is,
# try what adding would do, add, and take one off the list.
STUDY_ACTIONS = {
    "study-look": (),
    "study-try": ("day", "list", "picks", "opens"),
    "study-add": ("day", "list", "picks", "opens", "counts_from"),
    "study-remove": ("day", "task"),
}
TASK_ACTIONS = {
    "task-try": ("day", "title", "every", "start"),
    "task-add": ("day", "title", "every", "start", "task", "counts_from", "enforced"),
    "task-remove": ("day", "task"),
}
# Those that change nothing: see RoutineStore.last_look.
LOOKS = ("study-look", "study-try", "task-try")


@dataclass(frozen=True)
class Request:
    id: str
    # "start", "stop", "extra", or one of SWITCHES, TODO_ACTIONS, STUDY_ACTIONS or TASK_ACTIONS
    action: str
    routine: str | None = None
    until: str | None = None  # "HH:MM"
    games: int | None = None  # minutes, with "extra"
    task: str | None = None  # its id, with TODO_ACTIONS and "study-remove"
    day: date | None = None  # the same, and with the other STUDY_ACTIONS
    list: str | None = None  # which one the parent has seen (StudyList.name)
    picks: tuple[str, ...] = ()  # "week:ID" or "theme:ID"
    opens: bool | None = None
    counts_from: date | None = None
    title: str | None = None
    every: str | None = None
    start: date | None = None
    enforced: bool | None = None


def write_request(directory: Path, action: str, **what: Any) -> str:
    """Drop a request for root to pick up; returns its id. Runs in the
    dashboard, whose one writable directory this is."""
    rid = secrets.token_hex(8)
    body = json.dumps(
        {"action": action, **{k: v for k, v in what.items() if v is not None}}, ensure_ascii=False
    )
    tmp = directory / f".{rid}.tmp"
    tmp.write_text(body)
    tmp.replace(directory / f"{rid}.json")
    return rid


def _read_request(path: Path, now: float) -> Request:
    # The directory belongs to an unprivileged service: no symlinks, no
    # devices or FIFOs, nothing large, and only the known fields.
    data, st = read_untrusted(path, REQUEST_MAX_BYTES + 1)
    if not -5 <= now - st.st_mtime <= REQUEST_MAX_AGE_SECONDS:
        raise ValueError("too old, press the button again")
    if len(data) > REQUEST_MAX_BYTES:
        raise ValueError("too large")
    raw = json.loads(data)
    if isinstance(raw, dict) and raw.get("action") in tuple(STUDY_ACTIONS):
        return _read_study_request(path.stem, raw)
    if isinstance(raw, dict) and raw.get("action") in tuple(TASK_ACTIONS):
        return task_request(path.stem, raw)
    if not isinstance(raw, dict) or set(raw) - {
        "action",
        "routine",
        "until",
        "games",
        "task",
        "day",
    }:
        raise ValueError("not a routine request")
    action, routine, until = raw.get("action"), raw.get("routine"), raw.get("until")
    if action not in ("start", "stop", "extra", *SWITCHES, *TODO_ACTIONS):
        raise ValueError("unknown action")
    if action == "start" and routine not in ROUTINES:
        raise ValueError("unknown routine")
    if until is not None and not isinstance(until, str):
        raise ValueError("bad end time")
    if action == "extra":
        games = raw.get("games")
        if games is not None and type(games) is not int:
            raise ValueError("bad number of minutes")
        if (games is None) == (not until):
            raise ValueError("give either minutes of games or a closing time")
        return Request(path.stem, action, None, until or None, games)
    if action in SWITCHES:
        return Request(path.stem, action)
    if action in TODO_ACTIONS:
        task, day = raw.get("task"), raw.get("day")
        if not isinstance(task, str) or not isinstance(day, str) or not task:
            raise ValueError("say which task, and of which day")
        return Request(path.stem, action, task=task, day=date.fromisoformat(day))
    if action == "stop":
        # Only the break's own button says what it means to stop.
        routine, until = routine if routine == BREAK else None, None
    return Request(path.stem, action, routine, until or None)


def _read_study_request(rid: str, raw: dict[str, Any]) -> Request:
    """Only the form of it: whether the picks are there is for ops to check."""
    action = raw["action"]
    if set(raw) != {"action", *STUDY_ACTIONS[action]}:
        raise ValueError("not a study request")
    got = {k: v for k, v in raw.items() if k != "action"}
    for name in {"day", "list", "task", "counts_from"} & set(got):
        if not isinstance(got[name], str) or not got[name]:
            raise ValueError(f"{name} is no text")
    for name in {"day", "counts_from"} & set(got):
        got[name] = date.fromisoformat(got[name])
    if "picks" in got:
        picks = got["picks"]
        if not isinstance(picks, list) or not 1 <= len(picks) <= PICKS_MAX:
            raise ValueError(f"tick 1 to {PICKS_MAX} weeks or themes")
        if not all(isinstance(p, str) and PICK.fullmatch(p) for p in picks):
            raise ValueError("a pick is neither a week nor a theme")
        if len(set(picks)) != len(picks):
            raise ValueError("a pick is there twice")
        got["picks"] = tuple(picks)
        if type(got["opens"]) is not bool:
            raise ValueError("opens is true or false")
    return Request(rid, action, **got)


def task_request(rid: str, raw: dict[str, Any]) -> Request:
    """Validate the task form at the dashboard and again at the request file."""
    from familymon.policy.todo_rules import clean_title

    action = raw["action"]
    if set(raw) != {"action", *TASK_ACTIONS[action]}:
        raise ValueError("some task details are missing or unexpected")
    got = {k: v for k, v in raw.items() if k != "action"}
    for name in ("day", "start", "counts_from"):
        if name in got:
            value = got[name]
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError(f"{name} must be YYYY-MM-DD")
            got[name] = date.fromisoformat(value)
    if "task" in got:
        task = got["task"]
        if not isinstance(task, str) or not 1 <= len(task) <= 64 or not task.isprintable():
            raise ValueError("say which task")
        if action == "task-add" and not re.fullmatch(r"[a-f0-9]{16}", task):
            raise ValueError("look at the task before adding it")
    if "title" in got:
        if not isinstance(got["title"], str):
            raise ValueError("a task needs a title")
        got["title"] = clean_title(got["title"])
        if not isinstance(got["every"], str) or not re.fullmatch(r"[a-z,]{0,80}", got["every"]):
            raise ValueError("choose which days")
    if "enforced" in got and type(got["enforced"]) is not bool:
        raise ValueError("enforced is true or false")
    return Request(rid, action, **got)


def take_requests(directory: Path, now: float) -> list[tuple[str, Request | str]]:
    """Consume every pending request, oldest first: (id, request) or (id, why
    it was refused). Each file is removed whatever it holds, so a bad one
    cannot make the path unit fire for ever."""
    found = []
    for path in directory.glob("*.json"):
        try:
            found.append((path.lstat().st_mtime, path))
        except OSError:
            continue
    out: list[tuple[str, Request | str]] = []
    for sent, path in sorted(found):
        rid = path.stem[:32]
        got: Request | str
        try:
            got = _read_request(path, now)
            if got.action != "stop" and date.fromtimestamp(sent) != date.fromtimestamp(now):
                # Pressed just before midnight, it would change the next day.
                raise ValueError("the day is over; press again if you mean the new one")
        except (OSError, ValueError, RecursionError) as e:
            logger.warning("refused routine request %s: %s", rid, e)
            got = str(e) if type(e) is ValueError else "unreadable request"
        # Whoever removes the file decides: gone already means the dashboard
        # took the request back and told the parent so (dashboard/control.py).
        if discard(path):
            out.append((rid, got))
    return out
