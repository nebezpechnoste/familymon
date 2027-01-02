"""SQLite + filesystem persistence for capture results.

We deliberately do *not* store screenshot bytes inside the DB — only file paths.
That keeps the SQLite WAL/journal small and means `VACUUM` doesn't leave deleted
image blobs in freelist pages. See the privacy section in the README.
"""

import json
import logging
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from familymon.storage.models import Capture as CaptureRow
from familymon.storage.perms import secure

from .backend import CaptureResult, WindowSnapshot

logger = logging.getLogger(__name__)


# Window titles, classes and even the number of windows are up to the child's
# programs, SQLite enforces no column length, and rows are kept for good. An
# ordinary desktop takes a few kilobytes a tick.
_TITLE_MAX = 512
_CLASS_MAX = 256
_EXE_MAX = 512
_REASON_MAX = 64
_WINDOWS_MAX_BYTES = 64 * 1024


def _cut(text: str | None, limit: int) -> str | None:
    return text if text is None else text[:limit]


def _trimmed(w: WindowSnapshot) -> WindowSnapshot:
    return w.model_copy(
        update={
            "title": _cut(w.title, _TITLE_MAX),
            "wm_class": _cut(w.wm_class, _CLASS_MAX),
            "exe": _cut(w.exe, _EXE_MAX),
            "run_in": _cut(w.run_in, _EXE_MAX),
            "uuid": _cut(w.uuid, 64),
        }
    )


def _stored_windows(windows: Iterable[WindowSnapshot]) -> list[dict]:
    """The windows as they go into the row, at most _WINDOWS_MAX_BYTES of
    JSON. What is on screen goes first, from the top down, so a pile of
    minimised windows cannot crowd out the one that is being looked at."""
    dumped = [_trimmed(w).model_dump(exclude={"suspicious"}) for w in windows]
    by_weight = sorted(
        range(len(dumped)),
        key=lambda i: (
            dumped[i]["minimized"] or not dumped[i]["on_current_desktop"],
            -(dumped[i]["stack"] or 0),
        ),
    )
    keep, size = set(), 0
    for i in by_weight:
        size += len(json.dumps(dumped[i])) + 2
        if size > _WINDOWS_MAX_BYTES:
            logger.warning("window list too large: kept %d of %d", len(keep), len(dumped))
            break
        keep.add(i)
    return [w for i, w in enumerate(dumped) if i in keep]


class CapturePersistence:
    def __init__(
        self,
        session_factory: sessionmaker,
        screenshots_dir: Path,
        *,
        save_screenshots: bool = True,
    ) -> None:
        self._session = session_factory
        self._dir = screenshots_dir
        self._save_screenshots = save_screenshots

    def write(
        self,
        result: CaptureResult,
        *,
        same_as_prev: bool,
        phash: str | None,
        game_running: bool = False,
        game_by: str | None = None,
        personal_time: bool = False,
    ) -> int:
        active = _trimmed(result.active_window) if result.active_window else None
        row = CaptureRow(
            captured_at=result.captured_at,
            active_wm_class=active.wm_class if active else None,
            active_title=active.title if active else None,
            active_pid=active.pid if active else None,
            active_exe=active.exe if active else None,
            active_frame=(
                {
                    "x": active.x,
                    "y": active.y,
                    "width": active.width,
                    "height": active.height,
                    "stack": active.stack,
                    "unlisted": active.unlisted,
                    "run_in": active.run_in,
                    "no_game": active.no_game,
                }
                if active
                else None
            ),
            windows=_stored_windows(result.other_windows),
            screenshot_path=None,
            screenshot_phash=phash,
            screenshot_skipped_reason=_cut(result.screenshot_skipped_reason, _REASON_MAX),
            messaging_present=result.messaging_present,
            screenshot_redacted=result.screenshot_redacted,
            game_running=game_running,
            game_by=game_by,
            personal_time=personal_time,
            same_as_prev=same_as_prev,
        )

        with self._session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            cap_id = row.id

            should_save = (
                self._save_screenshots and result.screenshot_bytes is not None and not same_as_prev
            )
            if should_save:
                # mkdir's `mode` only applies to the leaf, and a root that
                # already exists may have lax bits (0775 was observed on a
                # deployed box): secure every level, every time. Owner-only:
                # nothing but root reads screenshots (storage/perms.py).
                self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                secure(self._dir)
                day_dir = self._dir / result.captured_at.date().isoformat()
                day_dir.mkdir(exist_ok=True, mode=0o700)
                secure(day_dir)
                shot_path = day_dir / f"{cap_id}.png"
                shot_path.write_bytes(result.screenshot_bytes)
                secure(shot_path)
                row.screenshot_path = str(shot_path)
                session.commit()

            return cap_id
