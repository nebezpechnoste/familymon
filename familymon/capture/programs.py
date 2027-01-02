"""Which program is behind a window, and is it one that the parent knows?

A window's class and title are whatever its program says. The file that the
process runs is not, and neither is that file's owner: what an administrator
installed belongs to root. So the recorder asks for both, as root, at every
capture. A program that is not installed, not a known game and not in the
parent's answers (policy/programs.py) is *unrecognised*; after five minutes on
screen in a day the parent is asked about it.
"""

import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from familymon.analyze.heuristics import WindowView, covered
from familymon.capture.backend import CaptureResult, WindowSnapshot
from familymon.capture.games import GameLibrary
from familymon.policy.programs import (
    FINE,
    GAME,
    NAME_MAX,
    WINDOW,
    Programs,
    SeenPrograms,
    clean,
    matches_any,
    runner,
)
from familymon.policy.webblock import process_uid

logger = logging.getLogger(__name__)

# More windows than this are not looked at, those on screen first.
MAX_WINDOWS = 100
_CMDLINE_MAX = 64 * 1024
_WINDOWS_PATH = re.compile(r"([A-Za-z]):[\\/]")
_PROGRAM_SUFFIXES = (*(".jar", ".exe", ".msi", ".x86_64", ".x86", ".iso", ".img", ".qcow2"),)
# Steam's own client lives in the child's home and keeps itself up to date.
_STEAM_CLIENT = re.compile(
    r".*/(\.steam|\.local/share/Steam|steam)/(.*/)?(ubuntu12_|steamrt|linux)\w*/(.*/)?"
    r"(steam|steamwebhelper)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Program:
    """`identity`: see policy/programs.py. `text`: path and command line, as
    the policy's masks are matched."""

    identity: str
    installed: bool = False
    run_by: str | None = None
    exe: str = ""
    cmdline: str = ""


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")


def _read(path: Path, limit: int) -> bytes:
    try:
        with path.open("rb") as f:
            return f.read(limit)
    except OSError:
        return b""


def _on_fuse(st: os.stat_result, process: Path) -> bool:
    """A file system that a program provides can name any owner."""
    device = f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"
    for line in _decode(_read(process / "mountinfo", 4 * 1024 * 1024)).split("\n"):
        mount, _, kind = line.partition(" - ")
        if kind.startswith("fuse") and mount.split(" ")[2:3] == [device]:
            return True
    return False


def _roots_own(st: os.stat_result) -> bool:
    """Only root can have put this there, or can change it."""
    if st.st_uid != 0:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return not (st.st_mode & stat.S_IWOTH or (st.st_mode & stat.S_IWGRP and st.st_gid != 0))


def _installed(st: os.stat_result, process: Path) -> bool:
    return _roots_own(st) and not _on_fuse(st, process)


def _installed_script(path: str, process: Path) -> bool:
    """A name on a command line says less than a running file: the child can
    swap what it points to. So every folder on the way has to be root's too."""
    try:
        for part in (Path(path), *Path(path).parents[:-1]):
            if not _roots_own(Path(f"{process}/root{part}").lstat()):
                return False
        return _installed(Path(f"{process}/root{path}").stat(), process)
    except OSError, ValueError:
        return False


def _exists(path: str, process: Path) -> bool:
    """A regular file, as the process itself would find it (in its sandbox)."""
    try:
        return stat.S_ISREG(Path(f"{process}/root{path}").stat().st_mode)
    except OSError, ValueError:
        return False


# For runners whose first argument is the program: flags followed by code
# instead of a file, and flags that take the next argument.
_FLAGS = {
    "python": ("cm", "WX"),
    "pypy": ("cm", "WX"),
    "perl": ("eE", "IMm"),
    "ruby": ("e", "rI"),
    "node": ("ep", "rC"),
    "lua": ("e", "l"),
    "luajit": ("e", "lj"),
    "php": ("r", "dc"),
    "gjs": ("c", "I"),
}
_CODE_FLAGS = {"-", "--eval", "--print", "--command"}
_VALUE_FLAGS = {
    *("--require", "--import", "--loader"),
    *("--library-path", "--preload", "--argv0", "--audit"),
}
_MANY_FILES = ("java", "wine", "qemu", "box64", "box86")


def _script(args: list[str], process: Path, run_by: str) -> tuple[str, bool] | None:
    """What a runner runs: the file, and whether it is installed."""
    try:
        cwd = _decode(os.fsencode((process / "cwd").readlink()))
    except OSError:
        cwd = "/"
    return (_one_of if run_by in _MANY_FILES else _first)(args[:200], process, run_by, cwd)


def _named(name: str, cwd: str, process: Path) -> tuple[str, bool]:
    # A program can change its folder later, so a relative name proves nothing.
    path = os.path.normpath(f"{cwd}/{name}" if not name.startswith("/") else name)
    return path, name.startswith("/") and _installed_script(path, process)


def _first(args: list[str], process: Path, run_by: str, cwd: str) -> tuple[str, bool] | None:
    code, value = _FLAGS.get(run_by, ("", ""))
    skip = False
    for arg in args[1:]:
        if skip:
            skip = False
        elif not arg or arg in _CODE_FLAGS:
            return None
        elif not arg.startswith("-"):
            return _named(arg, cwd, process)
        elif arg.startswith("--"):
            skip = arg in _VALUE_FLAGS
        else:
            for i, letter in enumerate(arg[1:], 2):
                if letter in code:
                    return None
                if letter in value:
                    skip = i == len(arg)
                    break
    return None


def _one_of(args: list[str], process: Path, _run_by: str, cwd: str) -> tuple[str, bool] | None:
    """Several files may be named: one of the child's counts first."""
    installed: tuple[str, bool] | None = None
    # Wine replaces the whole command line, so its first word counts too.
    for arg in args if args and _WINDOWS_PATH.match(args[0]) else args[1:]:
        if not arg or arg.startswith("-"):
            continue
        for part in [arg] if _WINDOWS_PATH.match(arg) else [arg, *arg.split(":")[:50]]:
            if drive := _WINDOWS_PATH.match(part):
                if drive.group(1).lower() != "z":
                    if part.lower().endswith(".exe"):
                        return f"/{part}", False
                    continue
                part = "/" + part[3:].replace("\\", "/")
            path, mine = _named(part, cwd, process)
            if not _exists(path, process):
                continue
            if not mine and (installed is None or path.lower().endswith(_PROGRAM_SUFFIXES)):
                return path, False
            installed = installed or (path, mine)
    return installed


def identify(
    wm_class: str | None, pid: int | None, uid: int, *, proc: Path = Path("/proc")
) -> Program:
    """Never fails: a program that cannot be read is named by its window."""
    unknown = Program(clean(f"{WINDOW}{wm_class or '?'}"))
    if not pid or pid <= 0:
        return unknown
    process = proc / str(pid)
    try:
        # An X11 program names its own pid, and any it likes.
        if process_uid((process / "status").read_bytes()) != uid:
            return unknown
        link = _decode(os.fsencode((process / "exe").readlink())).removesuffix(" (deleted)")
    except OSError:
        return unknown
    raw = _read(process / "cmdline", _CMDLINE_MAX)
    args = [_decode(a) for a in raw.removesuffix(b"\0").split(b"\0")]
    exe, cmdline = clean(link, 4096), " ".join(args).strip()

    try:
        # Through /proc, so this is the very file that runs, also in a sandbox.
        # Root may not look into the child's FUSE mounts: then it is not installed.
        installed = _installed((process / "exe").stat(), process)
    except OSError:
        installed = False
    if run_by := runner(link):
        script = _script(args, process, run_by)
        if script is not None and (installed or not script[1]):
            return Program(clean(script[0]), script[1], run_by, exe, cmdline)
        # Any program of the child's can be called python and name a file of
        # the system: then it is itself the one to ask about.
        identity = unknown.identity if installed else clean(link)
        return Program(identity, False, None, exe, cmdline)
    if not installed and (image := _appimage(process)):
        return Program(clean(image), False, None, exe, cmdline)
    return Program(clean(link), installed, None, exe, cmdline)


def _appimage(process: Path) -> str | None:
    """An AppImage runs from a mount under a new name each time; this is its file."""
    items = _read(process / "environ", 1024 * 1024).split(b"\0")
    image = next((_decode(i[9:]) for i in items if i.startswith(b"APPIMAGE=/")), None)
    return image if image and _exists(image, process) else None


@dataclass(frozen=True)
class Known:
    """What the parent has said, read anew for every capture: the answers, the
    masks of games and the masks of other programs in policy.yaml."""

    answers: Programs = field(default_factory=Programs)
    game_masks: tuple[re.Pattern, ...] = ()
    other_masks: tuple[re.Pattern, ...] = ()


@dataclass(frozen=True)
class Look:
    result: CaptureResult  # with the program's file at every window
    game_running: bool
    # Events for the questions that opened now.
    asked: list[dict] = field(default_factory=list)


class ProgramWatch:
    def __init__(
        self,
        uid: int,
        load_known: Callable[[], Known],
        seen_path: Path,
        *,
        interval: float = 60.0,
        proc: Path = Path("/proc"),
    ) -> None:
        self._uid = uid
        self._load = load_known
        self._seen_path = seen_path
        self._interval = interval
        self._proc = proc
        self._known = Known()
        self._last_error: str | None = None

    def _refresh(self) -> Known:
        try:
            self._known = self._load()
            self._last_error = None
        except Exception as e:  # a broken file must not stop the recording
            if str(e) != self._last_error:
                logger.warning("programs: keeping the answers from before: %s", e)
                self._last_error = str(e)
        return self._known

    def _verdict(self, p: Program, w: WindowSnapshot, known: Known, lib: GameLibrary | None) -> str:
        """GAME, FINE or "" for an unrecognised program."""
        answer = known.answers.find(p.identity)
        if answer is not None:
            return answer.verdict
        texts = (p.exe, p.cmdline, f"{p.exe} {p.cmdline}")
        if (lib is not None and lib.is_game(w.wm_class, w.pid)) or (
            p.exe and matches_any(known.game_masks, *texts)
        ):
            return GAME
        if p.installed or _STEAM_CLIENT.fullmatch(p.exe):
            return FINE
        return FINE if p.exe and matches_any(known.other_masks, *texts) else ""

    def look(
        self,
        result: CaptureResult,
        at: datetime,
        *,
        gamelib: GameLibrary | None = None,
        personal_time: bool = False,
        away: bool = False,
    ) -> Look:
        """`away`: the screen is locked or the session in the background, so
        nothing counts as being on screen."""
        known = self._refresh()
        active = result.active_window
        windows = [*([active] if active else []), *result.other_windows]
        order = sorted(range(len(windows)), key=lambda i: windows[i].hidden)[:MAX_WINDOWS]
        behind = covered([_view(w) for w in windows])
        game, unknown = False, {}
        for i in order:
            w = windows[i]
            p = identify(w.wm_class, w.pid, self._uid, proc=self._proc)
            windows[i] = w.model_copy(update={"exe": p.identity})
            verdict = self._verdict(p, w, known, gamelib)
            game = game or verdict == GAME
            if not verdict and not w.hidden and i not in behind and w.wm_class:
                unknown.setdefault(p.identity, (w, p))
        for i in set(range(len(windows))) - set(order):
            windows[i] = windows[i].model_copy(update={"exe": None})

        asked = [] if away else self._count(unknown, known, at, personal_time)
        others = tuple(windows[1:] if active else windows)
        filled = {"active_window": windows[0] if active else None, "other_windows": others}
        return Look(result.model_copy(update=filled), game, asked)

    def _count(self, unknown: dict, known: Known, at: datetime, personal_time: bool) -> list[dict]:
        if not unknown and not self._seen_path.exists():
            return []
        seen = SeenPrograms.load(self._seen_path)
        changed = seen.tidy(known.answers, at.date())
        asked = []
        for identity, (w, p) in unknown.items():
            name = clean(w.wm_class or "", NAME_MAX)
            new = seen.count(
                identity,
                name,
                self._interval,
                at,
                personal_time=personal_time,
                run_by=p.run_by,
            )
            if new is not None:
                # Personal time keeps names out of the parent's view.
                asked.append({"name": new.name, "file": identity} if new.named else {"count": 1})
        if changed or unknown:
            seen.save(self._seen_path)
        return asked


def _view(w: WindowSnapshot) -> WindowView:
    return WindowView(
        wm_class=w.wm_class,
        title=w.title,
        active=w.active,
        minimized=w.minimized,
        on_current_desktop=w.on_current_desktop,
        x=w.x,
        y=w.y,
        width=w.width,
        height=w.height,
        stack=w.stack,
        unlisted=w.unlisted,
    )
