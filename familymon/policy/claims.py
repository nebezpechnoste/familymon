"""How the child says "done": a file for root in a directory of its own.

It is not one of the dashboard's requests (policy/routines.py), and must not be
read like one: those can start free time or approve a task. Here nothing names
an action. Whatever root finds is a claim, "done, please look", about one task of
today, or it is refused.
"""

import hashlib
import itertools
import json
import logging
import os
import secrets
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from familymon.storage.untrusted import discard, read_untrusted

logger = logging.getLogger(__name__)

MAX_BYTES = 512
MAX_AGE_SECONDS = 60
# Read per run. One file per task, so an honest page never gets near.
MAX_FILES = 1000


def claim_file(directory: Path, task: str) -> Path:
    """One per task, so that clicking again adds nothing. Never named after the
    id itself: one day that comes from somewhere else."""
    return directory / f"{hashlib.sha256(task.encode()).hexdigest()[:32]}.json"


def write_claim(directory: Path, task: str, day: date) -> Path:
    path = claim_file(directory, task)
    tmp = directory / f".{secrets.token_hex(8)}.tmp"
    try:
        tmp.write_text(json.dumps({"task": task, "day": day.isoformat()}))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _read(path: Path, now: float) -> tuple[str, date]:
    data, st = read_untrusted(path, MAX_BYTES + 1)
    if not -5 <= now - st.st_mtime <= MAX_AGE_SECONDS:
        raise ValueError("too old")
    if len(data) > MAX_BYTES:
        raise ValueError("too large")
    raw = json.loads(data)
    if not isinstance(raw, dict) or set(raw) != {"task", "day"}:
        raise ValueError("not a claim")
    task, day = raw["task"], raw["day"]
    if not isinstance(task, str) or not isinstance(day, str) or not 0 < len(task) <= 64:
        raise ValueError("not a claim")
    return task, date.fromisoformat(day)


def _waiting(directory: Path) -> Iterator[Path]:
    """One by one, never the whole directory in memory."""
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.endswith(".json"):
                yield directory / entry.name


def take_claims(directory: Path, now: float) -> list[tuple[str, date]]:
    """Consume up to MAX_FILES waiting files, whatever they hold, and return each
    claim once. All are taken before the first is carried out: the page takes
    back what still lies there after some seconds."""
    out: dict[tuple[str, date], None] = {}
    for path in itertools.islice(_waiting(directory), MAX_FILES):
        got = None
        try:
            got = _read(path, now)
        except (OSError, ValueError, RecursionError) as e:
            logger.warning("refused claim %s: %s", path.name[:40], e)
        # Gone already: the page took it back and told the child so.
        if discard(path) and got is not None:
            out[got] = None
    return list(out)


def clear_old(directory: Path, now: float) -> None:
    """Remove the files that are too old to count, however many there are. To be
    called after the claims are carried out. Newer ones stay: the path unit
    starts root again for them."""
    for path in _waiting(directory):
        try:
            old = now - path.lstat().st_mtime > MAX_AGE_SECONDS
        except OSError:
            continue
        if old:
            discard(path)
