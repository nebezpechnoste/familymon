"""Self-healing for a damaged SQLite capture database.

The deployed laptop has a faulty power supply; unclean shutdowns are a fact of
life there. A damaged `captures.db` must not take monitoring down: every
component opens the DB through `make_engine`, which calls `ensure_intact`
first — so capture, classify and the dashboard all recover at startup, which
is exactly when crash damage is discovered.

Rules:
  * Never delete. The damaged file (and its -journal/-wal/-shm siblings) is
    renamed aside with a timestamp for forensics / manual salvage.
  * Copy rows, never SQL. The fresh DB is made from our own models, and the
    rows of our own tables are read out of the damaged file one by one,
    stepping over what cannot be read. Schema text stored in the damaged file
    is never run: root would run whatever somebody managed to put there.
  * Only *integrity* failures count as damage. "database is locked", or a
    journal left by a power cut that the next writer rolls back, is not.
  * The fresh DB is finished before it takes the damaged one's place, with an
    Event(kind="db_recovered") in it, so an interrupted recovery starts again
    and a finished one always shows in `familymonctl health`.
"""

import contextlib
import fcntl
import itertools
import logging
import os
import sqlite3
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, Table, create_engine, delete, func, insert, inspect, select
from sqlalchemy.exc import DBAPIError

from .models import Base, Capture, Classification, Event
from .perms import secure

logger = logging.getLogger(__name__)

_SIDECARS = ("-journal", "-wal", "-shm")

# What SQLite itself calls damage (the low byte of an extended error code).
_DAMAGE_CODES = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)

# How many ids in a row may be unreadable before a table counts as finished.
# One bad page near the root of the tree hides thousands of rows.
_MAX_MISSES = 50_000
_BATCH = 500


def _open_readonly(path: Path, *, salvage: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    if salvage:
        # One table definition that does not parse would otherwise make every
        # other table unreadable. (The file itself stays read-only.)
        conn.execute("PRAGMA writable_schema=ON")
    # Nothing in the file's own schema may call a function with side effects.
    conn.execute("PRAGMA trusted_schema=OFF")
    conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    return conn


def check_integrity(db_path: Path) -> str:
    """SQLite quick_check as one line: "ok", or the error summary."""
    try:
        with contextlib.closing(_open_readonly(db_path)) as conn:
            rows = [r[0] for r in conn.execute("PRAGMA quick_check(5)").fetchall()]
    except sqlite3.DatabaseError as e:
        code = getattr(e, "sqlite_errorcode", None)
        if code is not None and code & 0xFF in _DAMAGE_CODES:
            return f"{type(e).__name__}: {e}"[:300]
        logger.warning("integrity check of %s did not run (%s); not taken as damage", db_path, e)
        return "ok"
    if rows == ["ok"]:
        return "ok"
    return "; ".join(str(r) for r in rows) or "unknown"


@dataclass(frozen=True)
class RecoveryResult:
    damaged_backup: Path
    method: str  # "rows" | "fresh" (nothing readable)
    detail: str  # the integrity finding that triggered it
    salvaged_tables: dict[str, int]


def _backup_path(db_path: Path) -> Path:
    stem = f"{db_path.name}.corrupt-{datetime.now():%Y%m%d-%H%M%S}"
    path, n = db_path.with_name(stem), 1
    while path.exists():
        path, n = db_path.with_name(f"{stem}-{n}"), n + 1
    return path


def _swap_in(fresh: Path, db_path: Path, backup: Path) -> None:
    """Keep the damaged file as `backup` and put `fresh` in its place. There
    is a file at `db_path` all the time: were it missing for a moment, a power
    cut (or another unit) then would start an empty history without a word."""
    os.link(db_path, backup)
    for suffix in _SIDECARS:
        side = db_path.with_name(db_path.name + suffix)
        if side.exists():
            side.rename(backup.with_name(backup.name + suffix))
    fresh.replace(db_path)


def _readable_rows(src: Connection, table: Table) -> Iterator[dict]:
    """Every row of `table` that can still be read, by ascending id. A row is
    decoded by our own column types, so one with garbage in it is left out
    here and cannot trip a reader later."""
    try:
        info = inspect(src)
        if table.name not in info.get_table_names():
            return
        there = {c["name"] for c in info.get_columns(table.name)}
    except (DBAPIError, ValueError) as e:
        logger.warning("recovery: cannot read the layout of %s: %s", table.name, e)
        return
    columns = [c for c in table.columns if c.name in there]
    if table.c.id.name not in there:
        return
    last, misses = 0, 0
    while misses < _MAX_MISSES:
        try:
            result = src.execute(select(*columns).where(table.c.id > last).order_by(table.c.id))
            while (row := result.fetchone()) is not None:
                if type(row.id) is not int or row.id <= last:
                    raise ValueError("ids out of order")
                last, misses = row.id, 0
                yield dict(row._mapping)
            return
        except DBAPIError, ValueError, TypeError, OverflowError:
            last, misses = last + 1, misses + 1
    logger.warning("recovery: gave up on %s after id %d", table.name, last)


def _copy_rows(damaged: Path, dst: Connection) -> None:
    source = create_engine("sqlite://", creator=lambda: _open_readonly(damaged, salvage=True))
    try:
        with source.connect() as src:
            for table in Base.metadata.sorted_tables:
                statement = insert(table).prefix_with("OR IGNORE")
                for batch in itertools.batched(_readable_rows(src, table), _BATCH, strict=False):
                    dst.execute(statement, list(batch))
    except Exception:  # whatever it holds: go on with the rows copied so far
        logger.exception("recovery: stopped reading the damaged DB")
    finally:
        source.dispose()
    # A lost capture's id is given out again; its old label must not wait there.
    dst.execute(delete(Classification).where(Classification.capture_id.not_in(select(Capture.id))))


def _build_fresh(damaged: Path, fresh: Path, backup: Path, finding: str) -> RecoveryResult:
    engine = create_engine(f"sqlite:///{fresh}")
    try:
        Base.metadata.create_all(engine)
        secure(fresh, shared=True)
        with engine.begin() as dst:
            _copy_rows(damaged, dst)
            counts = {
                t.name: dst.execute(select(func.count()).select_from(t)).scalar_one()
                for t in Base.metadata.sorted_tables
            }
            method = "rows" if any(counts.values()) else "fresh"
            dst.execute(
                insert(Event).values(
                    at=datetime.now(),
                    kind="db_recovered",
                    data={
                        "method": method,
                        "finding": finding,
                        "damaged_backup": str(backup),
                        "salvaged_tables": counts,
                    },
                )
            )
    finally:
        engine.dispose()
    return RecoveryResult(backup, method, finding, counts)


@contextlib.contextmanager
def _one_at_a_time(db_path: Path) -> Generator[None]:
    """Several root units open the DB at once after a boot."""
    lock = db_path.with_name(f".{db_path.name}.recover-lock")
    with lock.open("w") as f:
        lock.chmod(0o600)
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def ensure_intact(db_path: Path) -> RecoveryResult | None:
    """Check the DB file; if damaged, put a fresh one with the readable rows
    in its place and keep the damaged one aside. Returns what was done, or
    None if nothing was."""
    if not db_path.exists() or check_integrity(db_path) == "ok":
        return None
    with _one_at_a_time(db_path):
        finding = check_integrity(db_path)
        if finding == "ok":
            return None  # another process was faster
        logger.error("capture DB failed integrity check (%s) — recovering", finding)
        fresh = db_path.with_name(f"{db_path.name}.recovering")
        for suffix in ("", *_SIDECARS):  # of an attempt that was cut off
            fresh.with_name(fresh.name + suffix).unlink(missing_ok=True)
        result = _build_fresh(db_path, fresh, _backup_path(db_path), finding)
        _swap_in(fresh, db_path, result.damaged_backup)
    logger.error(
        "capture DB recovered via %s; damaged file kept at %s; salvaged %s",
        result.method,
        result.damaged_backup,
        result.salvaged_tables,
    )
    return result
