"""Build the small report and offer it on a write-only private listener."""

import asyncio
import json
import logging
import math
import socket
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, time, timedelta
from pathlib import Path

from familymon import __version__
from familymon.analyze.categories import Category
from familymon.policy.todo_rules import APPROVED, CLAIMED, OPEN
from familymon.relay.report import CLOCK, KINDS, MAX_BYTES, MAX_TASKS, MAX_TITLE, VERSION

log = logging.getLogger(__name__)


def _timestamp(value: str | None) -> str | None:
    if value is not None:
        try:
            return datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")
        except ValueError, TypeError, OSError, OverflowError:
            pass
    return None


def _clock(value) -> str | None:
    return value if isinstance(value, str) and CLOCK.fullmatch(value) else None


def _minutes(seconds) -> int | None:
    if type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0:
        return int(seconds // 60)
    return None


def _current(now: datetime, controls: dict) -> dict:
    routine = controls["routine"]
    if routine and not routine["pending"] and routine["active"] in KINDS:
        return {"kind": routine["active"], "by": "hand", "until": _timestamp(routine["end"])}
    if controls["block"]["up"]:
        if controls["todo"]["holds"]:
            return {"kind": "school", "by": "tasks", "until": None}
        closing = _clock(controls["block"]["until"])
        until = None
        if closing in ("00:00", "24:00"):
            until = datetime.combine(now.date() + timedelta(days=1), time.min)
        elif closing is not None:
            until = datetime.combine(now.date(), time.fromisoformat(closing))
        return {
            "kind": "school",
            "by": "schedule",
            "until": (
                until.astimezone().isoformat(timespec="seconds")
                if until is not None and until > now
                else None
            ),
        }
    return {"kind": None, "by": None, "until": None}


def build(now: datetime, controls: dict, day: dict, questions: int) -> bytes:
    limits = controls["limits"] or {}
    todo = controls["todo"]
    tasks = None
    if not todo["error"]:
        states = {OPEN: "open", CLAIMED: "waiting", APPROVED: "done"}
        tasks = [
            {
                "title": task["title"][:MAX_TITLE],
                "state": states[task["state"]],
                "counts": task["counts"],
            }
            for task in todo["tasks"][:MAX_TASKS]
        ]
    heartbeat = day["heartbeat"]
    status = heartbeat["status"]
    if status in ("ok", "idle"):
        ok, since = True, None
    elif status in ("stale", "dead", "never"):
        ok, since = False, _timestamp(heartbeat["last_capture_at"])
    else:
        # A stale watcher verdict cannot tell whether capture still works.
        ok, since = None, None
    totals = day["seconds_per_category"]
    conflicts = day["conflicts"]
    report = {
        "type": "report",
        "v": 1,
        "at": now.astimezone().isoformat(timespec="seconds"),
        "date": now.date().isoformat(),
        "version": __version__ if VERSION.fullmatch(__version__) else None,
        "now": _current(now, controls),
        "minutes": {
            kind.value: minutes
            for kind in Category
            if (minutes := _minutes(totals.get(kind.value))) is not None
        },
        "games": {
            "left": _minutes(limits.get("games_left_seconds")),
            "limit": _minutes(limits.get("games_limit_seconds")),
            "off_today": controls["games"]["off"],
        },
        # The hours alone: they go on when the day's total time is used up.
        "open_until": None if limits.get("stays_closed") else _clock(limits.get("open_until")),
        "recording": {"ok": ok, "since": since},
        "tasks": tasks,
        "distractions": {
            "count": len(conflicts),
            "minutes": int(sum(c["duration_seconds"] for c in conflicts) // 60),
        },
        "questions": questions,
    }
    while True:
        raw = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8", errors="replace"
        )
        if len(raw) <= MAX_BYTES:
            return raw
        if not tasks:
            raise ValueError("Day report too large")
        tasks.pop()


@asynccontextmanager
async def listen(path: Path, build_report: Callable[[], bytes]):
    busy = False

    async def deliver(_reader, writer):
        nonlocal busy
        if busy:
            writer.close()
            return
        busy = True
        writer.transport.pause_reading()
        try:
            writer.write(await asyncio.to_thread(build_report))
        except Exception:
            log.warning("Could not build the relay day report.")
        finally:
            busy = False
            writer.close()

    bound = False
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            path.unlink(missing_ok=True)
            sock.bind(str(path))
            bound = True
            path.chmod(0o660)
            server = await asyncio.start_unix_server(deliver, sock=sock)
        except OSError:
            log.warning("Could not open the relay day report socket.")
            server = None
        try:
            if server is None:
                yield
            else:
                async with server:
                    yield
        finally:
            if bound:
                path.unlink(missing_ok=True)
