"""Which windows are Plasma's own: the desktop, panels, popups, the lock screen.

They add only noise to the record, so they are left out. KWin marks them as
"skip taskbar" and "skip pager", but those two flags prove nothing: a window
rule in System Settings sets both on any window. So the program behind the
window decides, and a window that has the flags without being Plasma's is kept
and marked (`WindowSnapshot.unlisted`).
"""

import os
from pathlib import Path

# Programs of the desktop that show windows with both flags.
_SHELL_PROGRAMS = (
    "bin/plasmashell",
    "bin/krunner",
    "bin/ksplashqml",
    "bin/spectacle",
    "lib/*/libexec/ksmserver-logout-greeter",
)

# An unlisted window smaller than this is recorded, but not worth a line on the
# dashboard: Steam and others show their own little notifications this way.
NOTABLE_WIDTH = 400
NOTABLE_HEIGHT = 300


def runs_shell_program(pid: int, *, usr: Path = Path("/usr"), proc: Path = Path("/proc")) -> bool:
    """Is this process one of the desktop's own programs? Compares the file
    itself, not its path: in a mount namespace of their own the user can put
    any program at /usr/bin/plasmashell."""
    try:
        exe = (proc / str(pid) / "exe").stat()
    except OSError:
        return False
    for pattern in _SHELL_PROGRAMS:
        for program in usr.glob(pattern):
            try:
                if os.path.samestat(exe, program.stat()):
                    return True
            except OSError:
                continue
    return False


def is_shell_window(window: dict, compositor_pid: int | None) -> bool:
    """Is this entry of KWin's window list, which has both flags, Plasma's?"""
    kind = str(window.get("kind") or "")
    if kind.startswith("KWin::InternalWindow"):
        return True  # drawn by KWin itself
    if kind.startswith("KWin::X11Window"):
        return False  # Plasma's are Wayland windows; an X11 client names its own pid
    pid = window.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    # The lock screen comes through KWin's own process, whose exe is unreadable
    # for the user. Not by program: a nested kwin_wayland is a window like any other.
    return pid == compositor_pid or runs_shell_program(pid)
