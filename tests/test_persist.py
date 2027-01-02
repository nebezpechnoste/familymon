"""Screenshot storage hardening: the on-disk tree must be private (0700).

A deployed box showed the screenshots root created 0775 — `mkdir(mode=0o700)`
only applies to the leaf day dir, the root inherited the umask. The parent
state dir is 0700 so nothing leaked, but defense in depth says every level of
the screenshot tree is private, including a root that already exists with lax
bits from an older build.
"""

import json
import stat
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from familymon.capture.backend import CaptureResult, WindowSnapshot
from familymon.capture.persist import CapturePersistence
from familymon.storage.models import Base, Capture


@pytest.fixture
def sessions() -> sessionmaker:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _result() -> CaptureResult:
    return CaptureResult(
        captured_at=datetime(2026, 10, 1, 18, 52),
        active_window=WindowSnapshot(wm_class="google-chrome", title="x", active=True),
        other_windows=(),
        screenshot_bytes=b"\x89PNG fake",
    )


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_screenshot_tree_is_private_when_created_fresh(sessions, tmp_path):
    root = tmp_path / "screenshots"
    p = CapturePersistence(sessions, root)
    cap_id = p.write(_result(), same_as_prev=False, phash="abc")

    day = root / "2026-10-01"
    assert (day / f"{cap_id}.png").read_bytes() == b"\x89PNG fake"
    assert _mode(root) == 0o700
    assert _mode(day) == 0o700


def test_screenshot_root_with_lax_bits_is_tightened(sessions, tmp_path):
    """Pre-existing 0775 root (as seen on the deployed box) must end up 0700."""
    root = tmp_path / "screenshots"
    root.mkdir(mode=0o775)
    root.chmod(0o775)  # explicit, independent of the test runner's umask
    assert _mode(root) == 0o775

    CapturePersistence(sessions, root).write(_result(), same_as_prev=False, phash="abc")
    assert _mode(root) == 0o700
    assert _mode(root / "2026-10-01") == 0o700


def test_deduped_tick_writes_no_file_and_no_dirs(sessions, tmp_path):
    root = tmp_path / "screenshots"
    CapturePersistence(sessions, root).write(_result(), same_as_prev=True, phash="abc")
    assert not root.exists()


def test_active_window_frame_and_stacking_are_stored(sessions, tmp_path):
    from familymon.storage.models import Capture

    result = CaptureResult(
        captured_at=datetime(2026, 10, 1, 18, 52),
        active_window=WindowSnapshot(
            wm_class="google-chrome", active=True, x=0, y=0, width=2560, height=1440, stack=6
        ),
        other_windows=(WindowSnapshot(wm_class="ide", width=2560, height=1440, stack=2),),
        screenshot_bytes=None,
    )
    cap_id = CapturePersistence(sessions, tmp_path / "shots").write(
        result, same_as_prev=False, phash=None
    )
    with sessions() as s:
        row = s.get(Capture, cap_id)
        assert row.active_frame == {
            "x": 0.0,
            "y": 0.0,
            "width": 2560.0,
            "height": 1440.0,
            "stack": 6,
            "unlisted": False,
            "run_in": None,
            "no_game": False,
        }
        assert row.windows[0]["stack"] == 2


def _stored(sessions, **windows) -> Capture:
    cap_id = CapturePersistence(sessions, Path("/nonexistent"), save_screenshots=False).write(
        _result().model_copy(update=windows), same_as_prev=False, phash=None
    )
    with sessions() as s:
        return s.get(Capture, cap_id)


def test_endless_titles_are_cut(sessions):
    long = WindowSnapshot(wm_class="c" * 10**6, title="a." * 10**6, exe="/" + "e" * 10**6)
    row = _stored(sessions, active_window=long, other_windows=(long,))
    assert len(row.active_title) == 512 and len(row.active_wm_class) == 256
    assert len(row.active_exe) == 512
    assert len(json.dumps(row.windows)) < 3000


def test_a_pile_of_windows_does_not_crowd_out_the_visible_one(sessions):
    junk = [WindowSnapshot(title="\u5b57" * 600, minimized=True, stack=i + 10) for i in range(2000)]
    game = WindowSnapshot(wm_class="game", title="Game", stack=1)
    row = _stored(sessions, other_windows=(*junk, game))
    assert len(json.dumps(row.windows)) <= 64 * 1024
    assert row.windows[-1]["wm_class"] == "game"  # and the order is kept


def test_an_ordinary_desktop_is_stored_whole(sessions):
    windows = tuple(
        WindowSnapshot(wm_class="app", title=f"Window {i} " + "t" * 60, exe="/usr/bin/app", stack=i)
        for i in range(60)
    )
    row = _stored(sessions, other_windows=windows)
    assert row.windows == [w.model_dump(exclude={"suspicious"}) for w in windows]
