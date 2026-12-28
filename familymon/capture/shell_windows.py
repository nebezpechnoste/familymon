"""Which windows are Plasma's own: the desktop, panels, popups, the lock screen.

They add only noise to the record, so they are left out. KWin marks them as
"skip taskbar" and "skip pager", but those two flags prove nothing: a window
rule in System Settings sets both on any window. So the program behind the
window decides, and a window that has the flags without being Plasma's is kept
and marked (`WindowSnapshot.unlisted`).
"""

import os
from enum import Enum
from pathlib import Path

# Programs of the desktop that show windows with both flags.
_SHELL_PROGRAMS = (
    "bin/plasmashell",
    "bin/krunner",
    "bin/spectacle",
    "lib/*/libexec/ksmserver-logout-greeter",
)
# The splash screen at login. Recorded, because it shows any QML theme named on
# its command line, but not worth a line on the dashboard.
_SPLASH = ("bin/ksplashqml",)

# An unlisted window smaller than this is recorded, but not worth a line on the
# dashboard: Steam and others show their own little notifications this way.
NOTABLE_WIDTH = 400
NOTABLE_HEIGHT = 300


class Unlisted(Enum):
    """What to do with a window that has both flags."""

    SHELL = "leave it out"
    QUIET = "record it"
    REPORT = "record it and tell the parent"


def _runs(programs: tuple[str, ...], exe: Path, usr: Path) -> bool:
    """Is this executable one of these programs? Compares the file itself, not
    its path: in a mount namespace of their own the user can put any program at
    /usr/bin/plasmashell."""
    try:
        running = exe.stat()
    except OSError:
        return False
    for pattern in programs:
        for program in usr.glob(pattern):
            try:
                if os.path.samestat(running, program.stat()):
                    return True
            except OSError:
                continue
    return False


def _was_replaced(programs: tuple[str, ...], exe: Path, usr: Path) -> bool:
    """Does this look like one of these programs from before a package update?
    The update replaces the file under the running desktop, until the next
    login, so only the old path is left to go by. That can be faked: never
    leave a window out because of it."""
    try:
        old, path = exe.stat(), str(exe.readlink())
    except OSError:
        return False
    return (
        old.st_nlink == 0
        and old.st_uid == 0
        and any(path == f"{p} (deleted)" for pattern in programs for p in usr.glob(pattern))
    )


def judge(
    window: dict,
    *,
    compositor_pid: int | None = None,
    screen_locked: bool = False,
    usr: Path = Path("/usr"),
    proc: Path = Path("/proc"),
) -> Unlisted:
    """An entry of KWin's window list that has both flags: whose is it?"""
    kind = str(window.get("kind") or "")
    if kind.startswith("KWin::InternalWindow"):
        return Unlisted.SHELL  # drawn by KWin itself
    if kind.startswith("KWin::X11Window"):
        return Unlisted.REPORT  # Plasma's are Wayland windows; an X11 client names its own pid
    pid = window.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return Unlisted.REPORT
    if pid == compositor_pid:
        # Programs that KWin starts carry its pid: the lock screen, but also the
        # on-screen keyboard or input method, which the user picks.
        if kind.startswith("KWin::LayerShellV1Window"):
            return Unlisted.SHELL if screen_locked else Unlisted.QUIET
        panel = kind.startswith("KWin::InputPanelV1Window")
        return Unlisted.QUIET if panel else Unlisted.REPORT
    exe = proc / str(pid) / "exe"
    if _runs(_SHELL_PROGRAMS, exe, usr):
        return Unlisted.SHELL
    if _runs(_SPLASH, exe, usr) or _was_replaced(_SHELL_PROGRAMS, exe, usr):
        return Unlisted.QUIET
    return Unlisted.REPORT
