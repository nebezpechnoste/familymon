"""Tasks that the study app checks: "finish week 3".

The study app is a program of its own on the home network, with questions by theme
and by school week. A task of the to-do list can name themes of it (`Goal` in
policy/todo.py). Every few minutes root asks how far the child is, and when every
question is answered and enough are right, the task is approved, or only claimed if
the parent wants to look first. With too few right it is always claimed
(familymon-study.service).

What comes back is data from another program: only the server with the pinned
certificate is asked, and an answer that is not exactly as agreed is no answer.
Without one nothing opens and nothing closes. The numbers prove little about who
answered: the study app has no logins, and two wrong answers close a question too.
That is why a goal has a least share of right answers. The study app counts a
question as right by its first two tries, whatever round they were in: after that it
shows the solution, and a new round has the same questions.
"""

import http.client
import json
import re
import ssl
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from familymon.policy.enforcement import PolicyError
from familymon.policy.todo import (
    APPROVE,
    APPROVED,
    CLAIM,
    CLAIMED,
    TITLE_MAX,
    Goal,
    Task,
    TodoError,
    TodoList,
    clean_title,
    file_lock,
    save_json,
)

STUDY_APP: Final = "study app"  # who says it, in the log
API_VERSION = 1
MAX_BYTES = 256 * 1024
MAX_THEMES = 1000
MAX_QUESTIONS = 10_000
MAX_WEEK = 99
# Long for a home network, on purpose: over a poor Wi-Fi a good answer has taken 10.
STEP_SECONDS = 10.0  # connecting, or waiting for the next bytes
WHOLE_SECONDS = 20.0  # twice in familymon-study-list.service, which may take 60

FaultKind = Literal["unreachable", "certificate", "answer", "theme"]

_URL = re.compile(r"https://([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)(?::([0-9]{1,5}))?/?", re.ASCII)
# Both become part of an address, so nothing that means something there.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", re.ASCII)
# What the dashboard may ask for: a theme, or the week that a theme is in.
PICK = re.compile(rf"(theme|week):({_NAME.pattern})", re.ASCII)
PICKS_MAX = 10
_PEM = re.compile(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.DOTALL)


class StudyError(Exception):
    """No usable answer. The message is a sentence of ours for the parent, never
    text from the other side."""

    def __init__(self, kind: FaultKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


# ---- the policy ------------------------------------------------------------------


@dataclass(frozen=True)
class StudyConfig:
    host: str
    port: int
    student: str
    certificate: Path

    @property
    def url(self) -> str:
        return f"https://{self.host}" + (f":{self.port}" if self.port != 443 else "")

    @property
    def source(self) -> str:
        """The child's page there, which also says whose numbers these are."""
        return f"{self.url}/{self.student}"

    def theme_url(self, theme: str) -> str:
        return f"{self.source}/t/{theme}"


def parse_study(policy: dict[str, Any]) -> StudyConfig | None:
    """The `study` section of policy.yaml; None without one."""
    node = policy.get("study")
    if node is None:
        return None
    if not isinstance(node, dict) or set(node) != {"url", "student", "certificate"}:
        raise PolicyError("study needs exactly url, student and certificate")
    url, student, certificate = node["url"], node["student"], node["certificate"]
    found = _URL.fullmatch(url) if isinstance(url, str) else None
    port = int(found[2] or 443) if found else 0
    if found is None or ".." in found[1] or not 0 < port < 65536:
        raise PolicyError(
            f"study.url must be https://name or https://name:port, in small letters: {url!r}"
        )
    if not isinstance(student, str) or not _NAME.fullmatch(student):
        raise PolicyError(f"study.student must be the name in the study app's address: {student!r}")
    if not isinstance(certificate, str) or not certificate.startswith("/"):
        raise PolicyError(f"study.certificate must be the whole path of a file: {certificate!r}")
    return StudyConfig(found[1], port, student, Path(certificate))


# ---- the answer ------------------------------------------------------------------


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
class Answer:
    themes: tuple[Theme, ...]
    # How many more the study app has that cannot be used; None: not known.
    missing: int | None = 0


def _whole(value: object, most: int) -> int:
    # type(), not isinstance(): true is an int as well.
    if type(value) is not int or not 0 <= value <= most:
        raise ValueError("a number is missing or out of range")
    return value


def _line(value: Any) -> str:
    try:
        if not isinstance(value, str):  # a list of numbers would fail in its own way
            raise TypeError
        return clean_title(value)
    except TypeError, TodoError:
        raise ValueError("a text is missing, empty or too long") from None


def _counts(d: dict[str, Any], total: int) -> Counts:
    closed = _whole(d["closed"], total)
    right = _whole(d["right"], closed)
    return Counts(closed, right, _whole(d["first"], right))


def _as_agreed(d: Any) -> dict[str, Any]:
    """A theme with the right fields, whatever is in them."""
    keys = {"id", "title", "subject", "week", "total", "closed", "right", "first", "best"}
    if not isinstance(d, dict) or set(d) != keys:
        raise ValueError("a theme has other fields than agreed")
    if not isinstance(d["best"], dict) or set(d["best"]) != {"closed", "right", "first"}:
        raise ValueError("a theme's best numbers have other fields than agreed")
    return d


def parse_theme(d: object) -> Theme:
    d = _as_agreed(d)
    if not isinstance(d["id"], str) or not _NAME.fullmatch(d["id"]):
        raise ValueError("a theme has an unusable id")
    total = _whole(d["total"], MAX_QUESTIONS)
    return Theme(
        d["id"],
        _line(d["title"]),
        _line(d["subject"]),
        _whole(d["week"], MAX_WEEK),
        total,
        _counts(d, total),
        _counts(d["best"], total),
    )


def parse_progress(data: bytes | str) -> Answer:
    """The answer, or StudyError when it is not as agreed. A single theme with a
    value that cannot be used is only counted: it must not stop the tasks that do
    not need it. A task that does is not judged without it."""
    themes, missing = [], 0
    try:
        d = json.loads(data)
        if not isinstance(d, dict) or set(d) != {"version", "now", "themes"}:
            raise ValueError("it has other fields than agreed")
        if type(d["version"]) is not int or d["version"] != API_VERSION:
            raise ValueError(f"it is not version {API_VERSION}")
        if type(d["now"]) is not int:
            raise ValueError("its time is no number")
        if not isinstance(d["themes"], list) or len(d["themes"]) > MAX_THEMES:
            raise ValueError("its themes are no list, or too many")
        for t in map(_as_agreed, d["themes"]):
            try:
                themes.append(parse_theme(t))
            except ValueError:
                missing += 1
        if len({t.id for t in themes}) != len(themes):
            raise ValueError("a theme is there twice")
    except json.JSONDecodeError, UnicodeDecodeError, RecursionError:
        raise StudyError("answer", "the study app's answer is no JSON") from None
    except ValueError as e:
        raise StudyError("answer", f"the study app's answer cannot be used: {e}") from None
    return Answer(tuple(themes), missing)


# ---- asking ----------------------------------------------------------------------


def _pinned(path: Path) -> tuple[str, bytes]:
    """The one certificate in the file, as text and as bytes."""
    try:
        with path.open("rb") as f:
            text = f.read(64 * 1024).decode("ascii")
        (pem,) = _PEM.findall(text)
        return pem, ssl.PEM_cert_to_DER_cert(pem)
    except OSError as e:
        raise StudyError(
            "certificate", f"the certificate {path} cannot be read: {e.strerror}"
        ) from None
    except ValueError:
        raise StudyError("certificate", f"{path} must hold exactly one certificate (PEM)") from None


def _context(pem: str) -> ssl.SSLContext:
    # Unlike create_default_context, this trusts nobody yet. Host names are checked.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # The pinned one may have been issued by another that we do not have.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cadata=pem)
    return context


def _get(cfg: StudyConfig, path: str, whole_seconds: float) -> tuple[int, bytes]:
    """Status and body. Follows no redirect and uses no proxy."""
    pem, der = _pinned(cfg.certificate)
    deadline = time.monotonic() + whole_seconds

    def step() -> float:
        if (left := deadline - time.monotonic()) <= 0:
            raise TimeoutError
        return min(STEP_SECONDS, left)

    connection = None
    try:
        connection = http.client.HTTPSConnection(
            cfg.host, cfg.port, timeout=step(), context=_context(pem)
        )
        connection.connect()
        sock = connection.sock  # http.client forgets it before the body is read
        # A pinned certificate that may sign others would let those in as well.
        if sock.getpeercert(binary_form=True) != der:
            raise StudyError("certificate", "the study app shows another certificate")
        sock.settimeout(step())
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        data = b""
        while not response.isclosed():  # it closes itself, and the socket, at the end
            sock.settimeout(step())
            data += response.read1(64 * 1024)
            if len(data) > MAX_BYTES:
                raise StudyError("answer", "the study app's answer is too large")
        return response.status, data
    except ssl.SSLCertVerificationError as e:
        why = e.verify_message or "it is another one"
        raise StudyError("certificate", f"the study app's certificate is refused: {why}") from None
    except ssl.SSLError as e:
        # A pinned file that OpenSSL cannot use ends here too.
        raise StudyError("certificate", f"no safe connection: {e.reason or 'TLS error'}") from None
    except (OSError, http.client.HTTPException) as e:
        if isinstance(e, TimeoutError) and time.monotonic() >= deadline:
            raise StudyError("unreachable", "the study app answers too slowly") from None
        raise StudyError(
            "unreachable", f"the study app cannot be reached ({type(e).__name__})"
        ) from None
    finally:
        if connection is not None:
            connection.close()


def fetch(cfg: StudyConfig, *, whole_seconds: float = WHOLE_SECONDS) -> Answer:
    """Ask for the child's numbers."""
    status, data = _get(cfg, f"/api/{cfg.student}/progress", whole_seconds)
    if status == 404:
        raise StudyError("answer", f"the study app knows no student {cfg.student!r}")
    if status != 200:
        raise StudyError("answer", f"the study app answers with status {status}")
    return parse_progress(data)


def fetch_for_new_task(cfg: StudyConfig) -> Answer:
    """The same, and also how many themes the study app itself leaves out because
    it cannot read them: the themes of a task stay as they are when it is added.
    Its answer does not say that, its health page does."""
    got = fetch(cfg)
    try:
        # 503 with the same content when something else is wrong there.
        problems = json.loads(_get(cfg, "/healthz", WHOLE_SECONDS)[1])["problems"]
        left_out = sum(p.startswith(f"{cfg.student}/themes/") for p in problems)
    except StudyError, ValueError, KeyError, TypeError, AttributeError, RecursionError:
        return replace(got, missing=None)
    return replace(got, missing=(got.missing or 0) + left_out)


# ---- the last good numbers -------------------------------------------------------


@dataclass(frozen=True)
class Seen:
    theme: Theme
    at: datetime


@dataclass(frozen=True)
class Fault:
    kind: str
    text: str
    since: datetime


@dataclass(frozen=True)
class Numbers:
    """study.json. For showing only: a task is judged by a fresh answer."""

    source: str = ""
    seen: Mapping[str, Seen] = field(default_factory=dict)
    fault: Fault | None = None

    def updated(self, themes: Iterable[Theme], at: datetime, keep: Iterable[str]) -> Numbers:
        """With the fresh numbers of the themes in `keep`. One that is not among
        them keeps its last ones."""
        fresh = {**self.seen, **{t.id: Seen(t, at) for t in themes}}
        wanted = set(keep)
        return replace(self, seen={i: s for i, s in fresh.items() if i in wanted})

    def to_dict(self) -> dict[str, Any]:
        fault = None
        if self.fault is not None:
            fault = {**vars(self.fault), "since": self.fault.since.isoformat(timespec="seconds")}
        return {
            "version": 1,
            "source": self.source,
            "seen": [
                {"at": s.at.isoformat(timespec="seconds"), "theme": s.theme.to_dict()}
                for s in self.seen.values()
            ],
            "fault": fault,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Numbers:
        if d["version"] != 1:
            raise ValueError("another version")
        seen = [Seen(parse_theme(s["theme"]), datetime.fromisoformat(s["at"])) for s in d["seen"]]
        fault = d["fault"]
        if fault is not None:
            since = datetime.fromisoformat(fault["since"])
            fault = Fault(str(fault["kind"]), str(fault["text"]), since)
        return cls(str(d["source"]), {s.theme.id: s for s in seen}, fault)


def load_numbers(path: Path) -> Numbers:
    """Never raises: without numbers a task only shows none."""
    try:
        return Numbers.from_dict(json.loads(path.read_text()))
    except OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError:
        return Numbers()


def change_numbers(path: Path, how) -> tuple[Numbers, Numbers]:
    """Before and after, with nobody in between."""
    with file_lock(path):
        before = load_numbers(path)
        after = how(before)
        if after != before:
            save_json(path, after.to_dict())
    return before, after


# ---- what a parent picks from -----------------------------------------------------

ANSWER_SECONDS = 60  # after that the study app did not answer
LIST_SECONDS = 10 * 60  # tasks are added by numbers that are no older
NO_ANSWER: Final = "The study app did not answer. Nothing was changed."


@dataclass(frozen=True)
class StudyList:
    """study_list.json: what the study app had when a parent last looked, for the
    dashboard. It is there while the policy names a study app. Times have their
    offset; `at` is also the name of this list in a request."""

    source: str = ""
    asked_at: datetime | None = None  # a look that nobody has answered yet
    at: datetime | None = None
    missing: int | None = 0  # as in Answer
    themes: tuple[Theme, ...] = ()
    fault: Fault | None = None  # of the last look; the themes before it stay

    @property
    def name(self) -> str | None:
        return self.at.isoformat(timespec="seconds") if self.at else None

    def younger_than(self, seconds: int, now: datetime) -> bool:
        return self.at is not None and _within(self.at, seconds, now)

    def asking(self, now: datetime) -> bool:
        return self.asked_at is not None and _within(self.asked_at, ANSWER_SECONDS, now)

    def state(self, now: datetime) -> tuple[str, str | None]:
        """never, asking, ready, old or fault, and then a text for the parent."""
        if self.asking(now):
            return "asking", None
        if self.asked_at is not None:
            return "fault", NO_ANSWER
        if self.fault is not None:
            text = self.fault.text
            return "fault", f"{text[:1].upper()}{text[1:]}. Nothing was changed."
        if self.at is None:
            return "never", None
        return ("ready" if self.younger_than(LIST_SECONDS, now) else "old"), None

    def to_dict(self) -> dict[str, Any]:
        fault = self.fault
        return {
            "version": 1,
            "source": self.source,
            "asked_at": self.asked_at.isoformat(timespec="seconds") if self.asked_at else None,
            "at": self.name,
            "missing": self.missing,
            "themes": [t.to_dict() for t in self.themes],
            "fault": fault and {**vars(fault), "since": fault.since.isoformat(timespec="seconds")},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> StudyList:
        if d["version"] != 1:
            raise ValueError("another version")
        fault = d["fault"]
        if fault is not None:
            fault = Fault(str(fault["kind"]), str(fault["text"]), _moment(fault["since"]))
        return cls(
            str(d["source"]),
            _moment(d["asked_at"]) if d["asked_at"] else None,
            _moment(d["at"]) if d["at"] else None,
            None if d["missing"] is None else _whole(d["missing"], MAX_BYTES),
            tuple(map(parse_theme, d["themes"])),
            fault,
        )


def _moment(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise ValueError(f"a time without its offset: {text!r}")
    return at


def _within(at: datetime, seconds: int, now: datetime) -> bool:
    return timedelta(0) <= now - at < timedelta(seconds=seconds)


def load_list(path: Path) -> StudyList:
    """Never raises: without a list the parent looks again."""
    try:
        return StudyList.from_dict(json.loads(path.read_text()))
    except OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError:
        return StudyList()


def change_list(path: Path, source: str, how) -> StudyList:
    """As `how` makes it from the list of this `source`, with nobody in between."""
    with file_lock(path):
        before = load_list(path)
        # Another child's, or a file that cannot be read, is no list.
        after = how(before if before.source == source else StudyList(source))
        if after != before or not path.exists():
            save_json(path, after.to_dict())
    return after


# ---- a task ----------------------------------------------------------------------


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


def summary(goal: Goal, numbers: Numbers, *, sent_back: bool = False) -> dict[str, Any]:
    """A goal with the last numbers, for the command line, the dashboard and the
    child's page. `total` and the rest are None while there are none. `opens` as
    it is now: no more after a parent has sent the task back."""
    seen = numbers.seen
    p = progress(goal, {i: s.theme for i, s in seen.items()})
    at = min(seen[i].at for i in goal.themes).isoformat(timespec="seconds") if p else None
    return {
        "themes": list(goal.themes),
        "min_right": goal.min_right,
        "opens": goal.opens and not sent_back,
        "total": p.total if p else None,
        "closed": p.best.closed if p else None,
        "right": p.best.right if p else None,
        "first": p.best.first if p else None,
        "finished": p is not None and p.finished,
        "enough": p is not None and p.enough,
        "next": p.next if p else goal.themes[0],
        "at": at,
        "fault": numbers.fault.text if numbers.fault else None,
    }


def when_seen(at: str, today: date) -> str:
    """ "14:05", with the day when that is not today."""
    moment = datetime.fromisoformat(at)
    return f"{moment:%H:%M}" if moment.date() == today else f"{moment:%d.%m.%Y %H:%M}"


def describe(got: dict[str, Any], today: date) -> str:
    """A `summary` as a line for the parent."""
    if got["total"] is None:
        parts = ["no numbers from the study app yet"]
    else:
        parts = [
            f"{got['closed']} of {got['total']} questions",
            f"{got['right']} right ({got['first']} at the first try)",
        ]
        if got["finished"] and not got["enough"]:
            parts.append(f"fewer right than the {got['min_right']}% you asked for")
        else:
            parts.append(f"{got['min_right']}% needed")
        parts.append(f"as of {when_seen(got['at'], today)}")
    if got["fault"]:
        parts.append(got["fault"])
    if not got["finished"]:
        parts.append("then approved by itself" if got["opens"] else "then waits for you")
    return ", ".join(parts)


def judge(todo: TodoList, task: Task, themes: Mapping[str, Theme], now: datetime) -> TodoList:
    """What the study app says about one task of today, by a fresh answer: an
    approval, a claim, or nothing, and then it is the same list.

    A task that a parent has ever sent back is theirs from then on. The ids are
    fixed, so that each thing is said once whatever happens in between."""
    today = now.date()
    due = next((d for d in todo.due(today) if d.task.id == task.id), None)
    if due is None or due.state == APPROVED or due.sent_back or task.study is None:
        return todo
    p = progress(task.study, themes)
    if p is None or not p.finished:
        return todo
    said = APPROVE if task.study.opens and p.enough else CLAIM
    if said == CLAIM and due.state == CLAIMED:
        return todo
    return todo.say(said, task.id, today, now=now, by=STUDY_APP, entry_id=f"study-{said}-{task.id}")


def by_week(themes: Iterable[Theme]) -> dict[tuple[int, str], list[Theme]]:
    """What there is to choose from: the themes with questions, by week and subject."""
    out: dict[tuple[int, str], list[Theme]] = {}
    for t in themes:
        if t.total:
            out.setdefault((t.week, t.subject), []).append(t)
    return dict(sorted(out.items()))


def on_list(todo: TodoList) -> dict[str, list[Task]]:
    """The themes that the list has already, each with its unfinished tasks."""
    out: dict[str, list[Task]] = {}
    for task in todo.unfinished():
        for theme in task.study.themes if task.study is not None else ():
            out.setdefault(theme, []).append(task)
    return out


def why_not(part: Sequence[Theme], taken: Mapping[str, list[Task]]) -> str | None:
    """Why a parent cannot pick this week or theme on the dashboard, or None.
    `taken` is what `on_list` gives."""
    there = [t for t in part if t.id in taken]
    left = [t for t in part if t.id not in taken and not t.finished]
    if left and not there:
        return None
    if left:
        if len(there) == 1:
            return "One theme is on the list already. Tick the others, or remove it first."
        return (
            f"{len(there)} themes are on the list already. Tick the others, or remove them first."
        )
    if not there:
        right, total = sum(t.best.right for t in part), sum(t.total for t in part)
        return f"finished, {right} of {total} right"
    for task in taken[there[0].id]:
        if task.study is not None and len(task.study.themes) > len(part):
            return f'on the list with "{task.title}"'
    return "already on the list"


def picker(listed: StudyList, todo: TodoList, numbers: Numbers, now: datetime) -> dict[str, Any]:
    """The choice as the dashboard shows it and gives it to the app. Root checks
    every pick again (ops.todo_add_studies)."""
    taken = on_list(todo)

    def row(kind: str, part: Sequence[Theme]) -> dict[str, Any]:
        why = why_not(part, taken)
        return {
            "closed": sum(t.best.closed for t in part),
            "total": sum(t.total for t in part),
            "right": sum(t.best.right for t in part),
            "pick": f"{kind}:{part[0].id}" if why is None else None,
            "why_not": why,
        }

    # Whichever numbers of a theme are newer.
    known = {t.id: t for t in listed.themes}
    if numbers.source == listed.source:
        for i, s in numbers.seen.items():
            if i not in known or listed.at is None or s.at.astimezone() > listed.at:
                known[i] = s.theme
    tasks = [(t, progress(t.study, known)) for t in todo.unfinished() if t.study is not None]
    state, fault = listed.state(now)
    return {
        "state": state,
        "at": listed.name,
        "fault": fault,
        "missing": listed.missing,
        "weeks": [
            {
                "week": week,
                "subject": subject,
                "title": f"Week {week}",
                **row("week", part),
                "themes": [{"id": t.id, "title": t.title, **row("theme", [t])} for t in part],
            }
            for (week, subject), part in by_week(listed.themes).items()
        ],
        "on_list": [
            {
                "id": task.id,
                "title": task.title,
                "closed": p.best.closed if p else None,
                "total": p.total if p else None,
                "right": p.best.right if p else None,
            }
            for task, p in tasks
        ],
    }


def picked(themes: Iterable[Theme], picks: Iterable[str]) -> list[tuple[str, tuple[Theme, ...]]]:
    """A title and the themes for each pick. ValueError when one is not there."""
    weeks = by_week(themes)
    out = []
    for text in picks:
        kind, wanted = text.split(":", 1)
        for (week, subject), part in weeks.items():
            theme = next((t for t in part if t.id == wanted), None)
            if theme is None:
                continue
            if kind == "theme":
                out.append((theme_title(theme), (theme,)))
            else:
                several = sum(w == week for w, _ in weeks) > 1
                title = f"Finish Week {week}" + (f", {subject}" if several else "")
                out.append((_cut(title), tuple(part)))
            break
        else:
            raise ValueError(f"the study app has no questions for {wanted!r}")
    return out


def pick(got: Answer, ids: Iterable[str]) -> tuple[Theme, ...]:
    """The themes with these ids, each once. ValueError, with the ids there are,
    when one is not there or has no questions."""
    wanted = tuple(dict.fromkeys(ids))
    there = {t.id: t for t in got.themes if t.total}
    unknown = [i for i in wanted if i not in there]
    if not unknown:
        return tuple(there[i] for i in wanted)
    lines = [f"the study app has no questions for {', '.join(map(repr, unknown))}"]
    for (week, subject), themes in by_week(there.values()).items():
        lines.append(f"  week {week}, {subject}: {', '.join(t.id for t in themes)}")
    if got.missing != 0:
        lines.append("a theme there may be damaged: its /healthz names the files")
    raise ValueError("\n".join(lines))


def theme_title(theme: Theme) -> str:
    """The title of a task for one theme, cut when the theme's is very long."""
    return _cut(f"Finish: {theme.title}")


def _cut(title: str) -> str:
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 1].rstrip() + "…"


def choose(themes: Iterable[Theme], week: int, subject: str | None = None) -> tuple[Theme, ...]:
    """The themes of a week. ValueError when there are none, or when it is not
    clear which subject is meant."""
    found = [t for t in themes if t.week == week and t.total]
    if subject is not None:
        wanted = subject.strip().casefold()
        found = [t for t in found if t.subject.casefold() == wanted]
    if not found:
        of = f" of {subject}" if subject is not None else ""
        raise ValueError(f"the study app has no questions for week {week}{of}")
    subjects = sorted({t.subject for t in found})
    if len(subjects) > 1:
        raise ValueError(f"week {week} has several subjects, name one: {', '.join(subjects)}")
    return tuple(found)
