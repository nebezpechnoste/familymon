from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict


class WindowSnapshot(BaseModel):
    """A single window observed at capture time.

    Distinct from `familymon.analyze.schema.WindowInfo`: that one is the labeling
    contract (frozen, minimal, schema-versioned). This one is the raw capture
    surface, with backend-specific bits (KWin's internal-id UUID, etc.) that
    don't belong in the analysis contract.
    """

    model_config = ConfigDict(frozen=True)

    wm_class: str | None = None
    title: str | None = None
    pid: int | None = None
    # The program's own file, as root finds it (capture/programs.py). The probe
    # runs as the child and leaves it empty.
    exe: str | None = None
    # What runs that file, when it is a program of the child's own.
    run_in: str | None = None
    # The parent said so, whatever the window's name is.
    no_game: bool = False
    active: bool = False
    minimized: bool = False
    # On the virtual desktop and activity being shown right now (true for a
    # window on all desktops). A window elsewhere is not on screen: it is
    # neither redacted nor counted as visible, exactly like a minimized one.
    on_current_desktop: bool = True
    uuid: str | None = None
    # frameGeometry in logical (unscaled) coordinates; 0 when unknown.
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    # Position in KWin's stacking order, 0 = bottom; None when unknown (older
    # captures, an older KWin). The classifier uses it to skip windows another
    # window covers completely; redaction ignores it (over-redacting is safe).
    stack: int | None = None
    # Kept off the taskbar and the pager although it is not one of Plasma's own
    # windows (capture/shell_windows.py). A window rule does that to any window,
    # and a few programs do it themselves.
    unlisted: bool = False
    # Such a window that the parent should hear about. Not stored in the row.
    suspicious: bool = False

    @property
    def hidden(self) -> bool:
        """Not on screen: minimized, or on another desktop or activity."""
        return self.minimized or not self.on_current_desktop


class CaptureResult(BaseModel):
    """One tick of the capture loop, before any persistence or dedup."""

    # Bytes travel as base64 in JSON: the root capture supervisor receives
    # this model from the in-session helper over a pipe (capture/supervisor.py).
    model_config = ConfigDict(
        frozen=True,
        arbitrary_types_allowed=True,
        ser_json_bytes="base64",
        val_json_bytes="base64",
    )

    captured_at: datetime
    active_window: WindowSnapshot | None
    other_windows: tuple[WindowSnapshot, ...] = ()
    screenshot_bytes: bytes | None = None
    screenshot_skipped_reason: str | None = None
    # True when a messaging window was visible this tick (whether redacted or
    # full-skipped). Lets the health check verify the privacy invariant.
    messaging_present: bool = False
    # True when screenshot_bytes is a redacted image (messaging regions blacked).
    screenshot_redacted: bool = False
    # Window-list pushes the sink refused this tick (wrong sender or nonce):
    # something in the session tried to feed familymon a forged window list.
    sink_rejected: int = 0
    # False when KWin's window list never arrived (timeout, script failure):
    # the tick saw nothing, and no screenshot was taken.
    window_list_ok: bool = True
    # KWin's own answer to "is the screen locked?", asked only when logind says
    # so. None: not asked, or no answer.
    screen_locked: bool | None = None


@runtime_checkable
class CaptureBackend(Protocol):
    """Display-server-specific capture surface.

    Implementations: `KWinWaylandBackend` (Plasma 6 Wayland, primary),
    `X11Backend` (legacy and dev-machine fallback).
    """

    name: str

    async def snapshot(
        self, *, suppress_screenshot_reason: str | None = None, locked_hint: bool = False
    ) -> CaptureResult:
        """One full tick: active window, all windows, foreground screenshot.

        Returning a CaptureResult with `screenshot_bytes=None` is valid
        — e.g. when the active window matches the messaging skip list.

        `suppress_screenshot_reason`: when set, the backend skips the
        screenshot and records this reason (e.g. "session_inactive"). Window
        enumeration still happens. The caller (the loop, via logind) decides
        when capturing a screenshot is pointless.

        `locked_hint`: logind says the session is locked. The user can set that
        hint, so the backend checks it, and only a confirmed lock skips the
        screenshot, as "session_locked" (which wins over the reason above).
        """
        ...

    async def close(self) -> None:
        """Tear down D-Bus connections / file handles."""
        ...
