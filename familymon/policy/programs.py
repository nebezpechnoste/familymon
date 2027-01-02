"""What the parent said about single programs, and the questions still open.

Steam games are found by themselves; any other program is known only by name.
The recorder (capture/programs.py) works out which file each window belongs to
and asks about one that nobody installed and nobody has named. The answer,
"game" or "fine", is kept here in programs.yaml and read by everything that it
concerns: the recording, the game budget and the school-time sweep.

A program is named by its *identity*, a string: the path of its own file (the
script, for one that an interpreter runs), or `window:CLASS` when no file can
be read. Identities come from the child's session: they are compared, cut and
shown, never interpreted.
"""

import hashlib
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Self

import yaml

from familymon.policy.enforcement import PlayTimeActivity, sanitize_mask_fragment
from familymon.storage.perms import secure

logger = logging.getLogger(__name__)

GAME, FINE = "game", "fine"
WINDOW = "window:"
IDENTITY_MAX = 512
NAME_MAX = 100

# On screen this long in one day, and the parent is asked.
ASK_AFTER_SECONDS = 300
# More are not told apart: together they become one question (see SeenPrograms).
MAX_SEEN = 200
MANY = "window:(many different programs)"
# What the dashboard and the app list; the rest is a number.
SHOWN = 5

# Programs that only run another one. The file says nothing about the program,
# so the script, jar or .exe named on the command line does.
RUNNERS = (
    "python",
    "pypy",
    "java",
    "wine",
    "node",
    "electron",
    "mono",
    "dotnet",
    "perl",
    "ruby",
    "lua",
    "luajit",
    "love",
    "php",
    "gjs",
    "qml",
    "qmlscene",
    "wish",
    "ld-linux",
    "ld-musl",
    "box64",
    "box86",
    "qemu",
)
_RUNNER_RE = re.compile(rf"({'|'.join(RUNNERS)})(?![a-z])", re.IGNORECASE)
_RUN_BY_SUFFIX = {".py": "python", ".pyw": "python", ".pyz": "python", ".jar": "java"}
_RUN_BY_SUFFIX |= {".exe": "wine", ".js": "node", ".lua": "lua", ".love": "love"}


def runner(path: str) -> str | None:
    """ "python" for /usr/bin/python3.14, None for a program of its own."""
    m = _RUNNER_RE.match(path.rpartition("/")[2])
    return m.group(1).lower() if m else None


def runner_of(path: str) -> str | None:
    """Which runner a file like game.jar needs, from its name."""
    return _RUN_BY_SUFFIX.get(Path(path).suffix.lower())


def clean(text: str, limit: int = IDENTITY_MAX) -> str:
    return "".join(c if c.isprintable() else "\ufffd" for c in text)[:limit]


# timekpr also looks for a mask after any slash, so without this an editor that
# was given file:///home/kid/game would pass for the game.
_ALONE = "(?<!/)"
_SEP = r"(/|\\)"


def _started(*runners: str) -> str:
    names = "|".join(re.escape(r) for r in runners)
    return rf"(\S*/)?({names})\S* "


def _fragment(text: str) -> str:
    # A byte that is no text reached us as U+FFFD and timekpr as something else.
    return ".".join(sanitize_mask_fragment(part) for part in text.split("\ufffd"))


@dataclass(frozen=True)
class Answer:
    """`file` is an identity, or a folder when it ends with a slash."""

    file: str
    verdict: str
    name: str = ""
    since: str = ""
    run_by: str | None = None
    close_in_school: bool = True

    def covers(self, identity: str) -> bool:
        return identity.startswith(self.file) if self.file.endswith("/") else identity == self.file

    @property
    def label(self) -> str:
        return self.name or self.file.rstrip("/").rpartition("/")[2]

    def pattern(self) -> str | None:
        """A regular expression for timekpr, which holds it against the
        program's path and against its command line, each from the first to the
        last character. So a file manager that is showing the folder does not
        match. None for a window without a file."""
        if self.file.startswith(WINDOW):
            return None
        if self.file.endswith("/"):
            return f"{_ALONE}({_started(*RUNNERS)}(.* )?)?{_fragment(self.file)}.*"
        if self.run_by is None:
            # "( .*)?": arguments, and the " (deleted)" of a file that is gone.
            more = ".*" if len(self.file) >= IDENTITY_MAX else "( .*)?"
            return f"{_ALONE}{_fragment(self.file)}{more}"
        # The script may be given without some of its folders, in Windows' way
        # by Wine (Z:\home\kid\game.exe), and in a list by Java.
        *folders, name = [_fragment(p) for p in re.split(r"[/\\]", self.file.lstrip("/"))]
        short = ""
        for folder in folders:
            short = rf"({short}{folder}{_SEP})?"
        full = _SEP.join([*folders, name])
        drive = "" if re.match(r"/.:", self.file) else rf".:{_SEP}"
        started = rf"{_started(self.run_by)}(.*( |:))?(\./|/)?{short}{name}"
        return rf"{_ALONE}({started}|{drive}{full})(( |:).*)?"

    def as_activity(self) -> PlayTimeActivity | None:
        mask = self.pattern()
        if mask is None:
            return None
        label = "".join("." if c in "[];" else c for c in clean(self.label, 48))
        return PlayTimeActivity(mask=mask, description=label)


@dataclass(frozen=True)
class Programs:
    """programs.yaml."""

    answers: tuple[Answer, ...] = ()

    @classmethod
    def load(cls, path: Path) -> Self:
        """No file: no answers. Raises ValueError for one that cannot be used."""
        try:
            raw = yaml.safe_load(path.read_text())
        except FileNotFoundError:
            return cls()
        except yaml.YAMLError as e:
            raise ValueError(f"{path.name} is not valid YAML: {e}") from None
        if raw is None:
            return cls()
        if not isinstance(raw, list):
            raise ValueError(f"{path.name} must be a list")
        return cls(tuple(_parse(item, path.name) for item in raw))

    def save(self, path: Path) -> None:
        items = []
        for a in self.answers:
            item: dict[str, Any] = {"file": a.file, "is": a.verdict, "name": a.name}
            item["since"] = a.since
            if a.run_by:
                item["run_by"] = a.run_by
            if not a.close_in_school:
                item["close_in_school"] = False
            items.append(item)
        head = "# Written by `familymonctl programs mark` and `programs forget`.\n"
        _replace(path, head + yaml.safe_dump(items, allow_unicode=True, sort_keys=False))

    def find(self, identity: str) -> Answer | None:
        """A file's own answer beats its folder's, the nearest folder a higher one."""
        hits = [a for a in self.answers if a.covers(identity)]
        return max(hits, key=lambda a: len(a.file), default=None)

    def with_answer(self, answer: Answer) -> Programs:
        return Programs((*(a for a in self.answers if a.file != answer.file), answer))

    def without(self, file: str) -> Programs:
        return Programs(tuple(a for a in self.answers if a.file != file))

    def games(self) -> tuple[Answer, ...]:
        return tuple(a for a in self.answers if a.verdict == GAME)

    def activities(self) -> list[PlayTimeActivity]:
        return [act for a in self.games() if (act := a.as_activity()) is not None]


def _parse(item: object, where: str) -> Answer:
    if not isinstance(item, dict):
        raise ValueError(f"{where}: every entry is a mapping with `file` and `is`: {item!r}")
    unknown = set(item) - {"file", "is", "name", "since", "run_by", "close_in_school"}
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {sorted(map(str, unknown))}")
    file, verdict = item.get("file"), item.get("is")
    if not isinstance(file, str) or not file.startswith(("/", WINDOW)) or file == "/":
        raise ValueError(f"{where}: `file` is a full path or {WINDOW}CLASS: {file!r}")
    if verdict not in (GAME, FINE):
        raise ValueError(f"{where}: `is` is {GAME} or {FINE}: {verdict!r}")
    run_by, close = item.get("run_by"), item.get("close_in_school", True)
    if run_by is not None and run_by not in RUNNERS:
        raise ValueError(f"{where}: `run_by` is one of {', '.join(RUNNERS)}: {run_by!r}")
    if not isinstance(close, bool):
        raise ValueError(f"{where}: `close_in_school` is true or false: {close!r}")
    name, since = item.get("name") or "", item.get("since") or ""
    return Answer(file, verdict, str(name), str(since), run_by, close)


def _replace(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text)
    secure(tmp, shared=True)  # the dashboard shows the questions
    tmp.replace(path)


@dataclass
class Seen:
    """An unrecognised program. `asked`: when its question was opened."""

    name: str
    day: str
    seconds: float = 0.0
    asked: str | None = None
    # Seen outside personal time, so that its name may be shown.
    named: bool = False
    run_by: str | None = None


@dataclass
class SeenPrograms:
    """programs_seen.json: today's minutes, and every question that is open.

    Written by the recorder alone. Whoever shows it leaves out what has an
    answer by now, so the two files need no common lock."""

    programs: dict[str, Seen] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Self:
        try:
            raw = json.loads(path.read_text())
            return cls({str(k): Seen(**v) for k, v in raw.items()})
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, TypeError, AttributeError) as e:
            logger.warning("%s cannot be read, starting over: %s", path, e)
            return cls()

    def save(self, path: Path) -> None:
        _replace(path, json.dumps({k: asdict(v) for k, v in self.programs.items()}, indent=1))

    def tidy(self, answers: Programs, today: date) -> bool:
        """Drop what has an answer, and the minutes of an earlier day."""
        keep = {
            k: v
            for k, v in self.programs.items()
            if answers.find(k) is None and (v.asked or v.day == today.isoformat())
        }
        changed = len(keep) != len(self.programs)
        self.programs = keep
        return changed

    def count(
        self,
        identity: str,
        name: str,
        seconds: float,
        at: datetime,
        *,
        personal_time: bool = False,
        run_by: str | None = None,
    ) -> Seen | None:
        """Add time on screen. Returns the entry when its question opens now.

        When the list is full, new ones share one entry: hundreds of made-up
        programs cannot push a game out of sight."""
        if identity not in self.programs and len(self.programs) >= MAX_SEEN:
            identity, name, run_by = MANY, "many different programs", None
        today = at.date().isoformat()
        seen = self.programs.setdefault(identity, Seen(clean(name, NAME_MAX), today))
        if seen.day != today:
            seen.day, seen.seconds = today, 0.0
        seen.seconds += seconds
        seen.run_by = run_by
        if not personal_time:
            seen.named = True
            seen.name = clean(name, NAME_MAX)
        if seen.asked is None and seen.seconds >= ASK_AFTER_SECONDS:
            seen.asked = at.replace(tzinfo=None).isoformat(timespec="seconds")
            return seen
        return None


def hidden_id(identity: str) -> str:
    """How a program is called that was seen in personal time only, so that the
    parent can answer without being told its name."""
    return f"hidden:{hashlib.sha256(identity.encode('utf-8', 'replace')).hexdigest()[:8]}"


def open_questions(
    seen: SeenPrograms, answers: Programs, today: date, *, shown: int = SHOWN, ids: bool = False
) -> dict[str, Any]:
    """What to show: the newest few, and how many more there are. A program
    seen in personal time only has neither name nor file."""
    asked = [(k, v) for k, v in seen.programs.items() if v.asked and answers.find(k) is None]
    asked.sort(key=lambda kv: kv[1].asked or "", reverse=True)
    return {
        "open": [
            {
                "name": v.name if v.named else None,
                "file": k if v.named else hidden_id(k) if ids else None,
                "seconds_today": round(v.seconds) if v.day == today.isoformat() else 0,
                "asked_at": v.asked,
            }
            for k, v in asked[:shown]
        ],
        "more": max(0, len(asked) - shown),
    }


def read_questions(answers_path: Path, seen_path: Path, today: date) -> dict[str, Any]:
    """`open_questions` from the two files. Answers that cannot be read hide nothing."""
    try:
        answers = Programs.load(answers_path)
    except (OSError, ValueError) as e:
        logger.warning("programs: %s", e)
        answers = Programs()
    return open_questions(SeenPrograms.load(seen_path), answers, today)


def matches_any(patterns: Iterable[re.Pattern], *texts: str) -> bool:
    return any(p.fullmatch(t) for p in patterns for t in texts)
