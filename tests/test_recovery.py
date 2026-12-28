"""A crash-damaged capture DB must self-heal at open, keeping the original."""

import sqlite3
from datetime import datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from familymon.storage import recovery
from familymon.storage.models import Base, Capture, Classification, Event
from familymon.storage.recovery import check_integrity, ensure_intact
from familymon.storage.session import make_engine


def _build_db(path, rows: int = 60) -> None:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)
    with s() as session:
        for i in range(rows):
            session.add(
                Capture(
                    captured_at=datetime(2026, 10, 1, 12, i % 60),
                    active_wm_class="firefox",
                    active_title="x" * 200,
                    windows=[],
                )
            )
        session.commit()
    engine.dispose()


def _smash(path, page_size: int = 4096) -> None:
    """Overwrite the TAIL of pages 2-6. SQLite stores cell content from the end
    of a page backwards, so this hits real row/index data; damage in a page's
    unused middle is invisible to quick_check (that's what made an earlier
    version of this test pass as 'healthy')."""
    data = bytearray(path.read_bytes())
    for page in range(2, 7):
        end = min(page * page_size, len(data))
        for off in range(max(end - 1024, 0), end):
            data[off] = 0xFF
    path.write_bytes(bytes(data))


def test_healthy_db_is_left_alone(tmp_path):
    db = tmp_path / "captures.db"
    _build_db(db)
    assert check_integrity(db) == "ok"
    assert ensure_intact(db) is None
    assert list(tmp_path.glob("captures.db.corrupt-*")) == []


def test_missing_db_is_not_an_error(tmp_path):
    assert ensure_intact(tmp_path / "nope.db") is None


def test_damaged_db_is_moved_aside_and_rebuilt(tmp_path):
    db = tmp_path / "captures.db"
    _build_db(db)
    _smash(db)
    assert check_integrity(db) != "ok"

    result = ensure_intact(db)
    assert result is not None
    assert result.method in ("rows", "fresh")
    # The damaged original is kept, never deleted.
    backups = list(tmp_path.glob("captures.db.corrupt-*"))
    assert len(backups) == 1 and backups[0] == result.damaged_backup
    # And the live path is now a healthy database.
    assert db.exists()
    assert check_integrity(db) == "ok"


def test_make_engine_recovers_and_records_event(tmp_path):
    db = tmp_path / "captures.db"
    _build_db(db)
    _smash(db)

    engine = make_engine(db)  # must not raise
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        events = list(s.scalars(select(Event).where(Event.kind == "db_recovered")))
        assert len(events) == 1
        data = dict(events[0].data)
        # schema is usable after recovery
        s.add(Capture(captured_at=datetime.now(), active_wm_class="x", windows=[]))
        s.commit()
    assert data["method"] in ("rows", "fresh")
    assert "captures.db.corrupt-" in data["damaged_backup"]
    assert check_integrity(db) == "ok"


def test_make_engine_on_healthy_db_records_nothing(tmp_path):
    db = tmp_path / "captures.db"
    _build_db(db)
    engine = make_engine(db)
    with sessionmaker(bind=engine)() as s:
        assert s.scalars(select(Event).where(Event.kind == "db_recovered")).first() is None


def _smash_page(path, page: int, page_size: int = 4096) -> None:
    data = bytearray(path.read_bytes())
    data[(page - 1) * page_size : page * page_size] = b"\xff" * page_size
    path.write_bytes(bytes(data))


def _leaf_pages(path, table: str) -> list[int]:
    with sqlite3.connect(path) as c:
        root = c.execute("SELECT rootpage FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
    data = path.read_bytes()
    at = (root - 1) * 4096
    assert data[at] == 5  # an interior page: the table spans several leaves
    cells = int.from_bytes(data[at + 3 : at + 5])
    pointers = [int.from_bytes(data[at + 12 + 2 * i : at + 14 + 2 * i]) for i in range(cells)]
    return [int.from_bytes(data[at + p : at + p + 4]) for p in pointers]


def test_rows_on_both_sides_of_a_bad_page_are_kept(tmp_path):
    db = tmp_path / "captures.db"
    _build_db(db, rows=300)
    leaves = _leaf_pages(db, "capture")
    _smash_page(db, leaves[len(leaves) // 2])

    result = ensure_intact(db)
    assert result.method == "rows"
    with sqlite3.connect(db) as c:
        ids = [r[0] for r in c.execute("SELECT id FROM capture ORDER BY id")]
    assert ids[0] == 1 and ids[-1] == 300
    assert 200 < len(ids) < 300
    assert result.salvaged_tables["capture"] == len(ids)


def test_sql_stored_in_the_damaged_file_is_never_run(tmp_path):
    """Schema text is data. Replaying it, as `.recover | sqlite3` did, would
    let whoever wrote it create files as root."""
    db, planted = tmp_path / "captures.db", tmp_path / "planted"
    _build_db(db)
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE z(a)")
        c.execute("CREATE TABLE y(a)")
        c.execute("CREATE TRIGGER t AFTER INSERT ON event BEGIN DELETE FROM capture; END")
        c.execute("PRAGMA writable_schema=ON")
        evil = f"CREATE TABLE z(a); ATTACH '{planted}' AS q; CREATE TABLE q.t(a)"
        c.execute("UPDATE sqlite_master SET sql=? WHERE name='z'", (evil,))
        c.execute("UPDATE sqlite_master SET sql='CREATE TABLE y(' WHERE name='y'")
    assert check_integrity(db) != "ok"
    result = ensure_intact(db)
    assert result.salvaged_tables["capture"] == 60 and not planted.exists()
    with sqlite3.connect(db) as c:
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type != 'index'")}
    assert names == {"capture", "classification", "event"}


def test_an_unreadable_row_costs_only_itself(tmp_path):
    db, out = tmp_path / "captures.db", tmp_path / "out.db"
    _build_db(db, rows=5)
    with sqlite3.connect(db) as c:
        c.execute("UPDATE capture SET active_title=CAST(x'78ff79' AS TEXT) WHERE id=2")
        c.execute("UPDATE capture SET windows='{not json' WHERE id=3")
        c.execute("UPDATE capture SET captured_at='yesterday' WHERE id=4")
        c.execute(
            "INSERT INTO classification (id, capture_id, category, confidence, source,"
            " schema_version, present_categories, created_at)"
            " VALUES (1, 3, 'games', 1, 'heuristic', 1, '[]', '2026-10-01 12:00:00.000000')"
        )
    result = recovery._build_fresh(db, out, tmp_path / "b", "test")
    assert result.salvaged_tables == {"capture": 3, "classification": 0, "event": 0}
    with sessionmaker(bind=create_engine(f"sqlite:///{out}"))() as s:
        rows = {c.id: c.active_title for c in s.scalars(select(Capture))}
        assert set(rows) == {1, 2, 5} and rows[2] == "x\ufffdy"
        # The label of a lost capture is gone too: the id is given out again.
        assert s.scalars(select(Classification)).all() == []


def test_a_file_that_is_no_database_starts_afresh(tmp_path):
    db = tmp_path / "captures.db"
    db.write_bytes(b"not a database at all" * 500)
    result = ensure_intact(db)
    assert result.method == "fresh"
    assert result.damaged_backup.read_bytes().startswith(b"not a database")
    with sessionmaker(bind=make_engine(db))() as s:
        assert [e.kind for e in s.scalars(select(Event))] == ["db_recovered"]


def test_an_error_that_is_not_damage_leaves_the_file_alone(tmp_path):
    """A journal left by a power cut: a read-only connection cannot roll it
    back and says so. The next writer does, and nothing is lost."""
    db = tmp_path / "captures.db"
    _build_db(db, rows=300)
    writer = sqlite3.connect(db, isolation_level=None)
    writer.execute("PRAGMA cache_size=1")
    writer.execute("BEGIN")
    writer.execute("UPDATE capture SET active_title='half done'")
    journal = db.with_name("captures.db-journal")
    copy = tmp_path / "after"
    copy.mkdir()
    (copy / "captures.db").write_bytes(db.read_bytes())
    (copy / "captures.db-journal").write_bytes(journal.read_bytes())
    writer.execute("ROLLBACK")
    writer.close()
    header = (copy / "captures.db-journal").read_bytes()[:8]
    if header != bytes.fromhex("d9d505f920a163d7"):
        pytest.skip("the journal was not synced, so it is not hot")
    db = copy / "captures.db"
    with sessionmaker(bind=make_engine(db))() as s:
        titles = set(s.scalars(select(Capture.active_title)))
    assert titles == {"x" * 200}
    assert list(copy.glob("*.corrupt-*")) == []


def test_a_cut_off_recovery_starts_again(tmp_path, monkeypatch):
    db = tmp_path / "captures.db"
    _build_db(db, rows=300)
    _smash_page(db, _leaf_pages(db, "capture")[1])

    def cut_off(*_):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(recovery, "_swap_in", cut_off)
        with pytest.raises(KeyboardInterrupt):
            ensure_intact(db)
    assert check_integrity(db) != "ok"
    result = ensure_intact(db)
    assert result.method == "rows" and check_integrity(db) == "ok"
    assert not list(tmp_path.glob("*.recovering*"))
