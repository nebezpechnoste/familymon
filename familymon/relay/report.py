"""The version 1 day report passed from the dashboard to the relay client."""

import json
import re
from datetime import datetime
from pathlib import Path

from familymon.analyze.categories import Category
from familymon.dashboard import tls

MAX_BYTES = 16 * 1024
MAX_TASKS = 50
MAX_TITLE = 120
KINDS = ("school", "free", "bedtime", "break")
CATEGORIES = frozenset(Category)
VERSION = re.compile(r"[0-9][0-9A-Za-z.+~!-]{0,79}")
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}")


def socket_path() -> Path:
    return tls.LINE_SOCKET.with_name("report.sock")


def _fields(value, *names: str) -> bool:
    return isinstance(value, dict) and value.keys() == set(names)


def _count(value) -> bool:
    return type(value) is int and value >= 0


def _stamp(value) -> datetime:
    if not isinstance(value, str) or not STAMP.fullmatch(value):
        raise ValueError
    return datetime.fromisoformat(value)


def _object(pairs: list[tuple]) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate day report field")
    return value


def _tasks(value) -> bool:
    return value is None or (
        isinstance(value, list)
        and len(value) <= MAX_TASKS
        and all(
            _fields(task, "title", "state", "counts")
            and isinstance(task["title"], str)
            and len(task["title"]) <= MAX_TITLE
            and task["state"] in ("open", "waiting", "done")
            and type(task["counts"]) is bool
            for task in value
        )
    )


def decode(message: str) -> dict:
    """Refuse a broken or out-of-contract answer from the local socket."""
    report = json.loads(message, object_pairs_hook=_object)
    if not _fields(
        report,
        "type",
        "v",
        "at",
        "date",
        "version",
        "now",
        "minutes",
        "games",
        "open_until",
        "recording",
        "tasks",
        "distractions",
        "questions",
    ):
        raise ValueError
    now, games, recording = report["now"], report["games"], report["recording"]
    minutes, tasks, distractions = report["minutes"], report["tasks"], report["distractions"]
    version, closing = report["version"], report["open_until"]
    if not (
        report["type"] == "report"
        and type(report["v"]) is int
        and report["v"] == 1
        and report["date"] == _stamp(report["at"]).date().isoformat()
        and (version is None or (isinstance(version, str) and VERSION.fullmatch(version)))
        and _fields(now, "kind", "by", "until")
        and now["kind"] in (*KINDS, None)
        and now["by"] in ("hand", "schedule", "tasks", None)
        and (now["until"] is None or _stamp(now["until"]))
        and isinstance(minutes, dict)
        and all(k in CATEGORIES and _count(v) for k, v in minutes.items())
        and _fields(games, "left", "limit", "off_today")
        and all(games[k] is None or _count(games[k]) for k in ("left", "limit"))
        and (games["off_today"] is None or type(games["off_today"]) is bool)
        and (closing is None or (isinstance(closing, str) and CLOCK.fullmatch(closing)))
        and _fields(recording, "ok", "since")
        and (recording["ok"] is None or type(recording["ok"]) is bool)
        and (recording["since"] is None or _stamp(recording["since"]))
        and _tasks(tasks)
        and _fields(distractions, "count", "minutes")
        and all(_count(distractions[k]) for k in ("count", "minutes"))
        and _count(report["questions"])
    ):
        raise ValueError
    return report
