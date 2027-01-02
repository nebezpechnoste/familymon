"""Which program is behind a window, and is it one that the parent knows?

A window's class and title are whatever its program says. The file that the
process runs is not, and neither is that file's owner: what an administrator
installed belongs to root. So the recorder asks for both, as root, at every
capture. A program that is not installed, not a known game and not in the
parent's answers (policy/programs.py) is *unrecognised*; after five minutes on
screen in a day the parent is asked about it.
"""

import contextlib
import logging
import os
import pwd
import re
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from familymon.analyze.heuristics import WindowView, covered
from familymon.capture.backend import CaptureResult, WindowSnapshot
from familymon.capture.games import GameLibrary, _steam_roots
from familymon.policy.enforcement import steam_masks
from familymon.policy.programs import (
    FINE,
    GAME,
    WINDOW,
    Answer,
    Mask,
    Programs,
    SeenPrograms,
    clean,
    runner,
)
from familymon.policy.webblock import process_uid, scan_processes
from familymon.storage.models import BY_ANSWER, BY_MASK, BY_RECORDER

logger = logging.getLogger(__name__)

# More windows than this are not looked at, those on screen first.
MAX_WINDOWS = 100
_CMDLINE_MAX = 64 * 1024
_WINDOWS_PATH = re.compile(r"([A-Za-z]):[\\/]")
_WINDOWS_PROGRAMS = (".exe", ".msi", ".bat", ".cmd", ".lnk")
# Steam's own client lives in the child's home and keeps itself up to date.
_STEAM_CLIENT = (
    *("ubuntu12_32/steam", "ubuntu12_32/steamwebhelper", "ubuntu12_64/steamwebhelper"),
    *("steamrt64/steam", "steamrt64/steamwebhelper"),
)
# The child may mount a stick or a disk image, and what is on it names any owner.
_CHILDS_MOUNTS = ("/media/", "/run/media/")
_SYSTEM = ("/usr/", "/opt/", "/lib/", "/lib64/", "/snap/")


@dataclass(frozen=True)
class Program:
    """`identity`: see policy/programs.py."""

    identity: str
    installed: bool = False
    run_by: str | None = None
    exe: str = ""
    cmdline: str = ""
    # The program that runs the script, when it is not installed: it may be
    # anything that is only called python.
    carrier: str | None = None


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")


def _read(path: Path, limit: int) -> bytes:
    try:
        with path.open("rb") as f:
            return f.read(limit)
    except OSError:
        return b""


@dataclass(frozen=True)
class _Mount:
    device: str
    point: str
    kind: str
    source: str


def _mounts(process: Path) -> list[_Mount]:
    out = []
    for line in _decode(_read(process / "mountinfo", 4 * 1024 * 1024)).split("\n"):
        mount, _, rest = line.partition(" - ")
        left, right = mount.split(" "), rest.split(" ")
        if len(left) > 4 and len(right) > 1:
            plain = [
                re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), x) for x in (left[4], right[1])
            ]
            out.append(_Mount(left[2], plain[0], right[0], plain[1]))
    return out


def _mount_at(path: str, mounts: list[_Mount]) -> _Mount | None:
    on = [m for m in mounts if path.startswith(m.point.rstrip("/") + "/")]
    return max(reversed(on), key=lambda m: len(m.point), default=None)


def _own_mount(path: str, st: os.stat_result, process: Path) -> bool:
    """On a file system whose owners mean nothing: one that a program provides
    (FUSE), or a stick or image that the child mounted. A sandbox can show that
    under another name, so its device is looked up in the whole system's list,
    and not in the sandbox's: there /media itself may be a mount of the system's disk."""
    device = f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"
    here, system = _mounts(process), _mounts(process.parent / "1")
    at = _mount_at(path, here)
    if any(m.kind.startswith("fuse") and m.device == device for m in (*here, *system)):
        return True
    found = [m for m in system if m.device == device] + ([at] if at else [])
    return any(f"{m.point}/".startswith(_CHILDS_MOUNTS) for m in found)


def _roots_own(st: os.stat_result) -> bool:
    """Only root can have put this there, or can change it."""
    if st.st_uid != 0:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return not (st.st_mode & stat.S_IWOTH or (st.st_mode & stat.S_IWGRP and st.st_gid != 0))


def _installed_script(path: str, process: Path) -> bool:
    """A name on a command line says less than a running file: the child can
    swap what it points to. So every folder on the way has to be root's too."""
    if path.startswith(("/proc/", "/dev/")):
        return False  # "self" would be the recorder, not the child's program
    try:
        for part in (Path(path), *Path(path).parents[:-1]):
            if not _roots_own(Path(f"{process}/root{part}").lstat()):
                return False
        st = Path(f"{process}/root{path}").stat()
    except OSError, ValueError:
        return False
    plain = stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)
    return plain and _roots_own(st) and not _own_mount(path, st, process)


def _exists(path: str, process: Path) -> bool:
    """A regular file, as the process itself would find it (in its sandbox)."""
    try:
        return stat.S_ISREG(Path(f"{process}/root{path}").stat().st_mode)
    except OSError, ValueError:
        return False


# What a runner runs, and whether that is installed. None: it cannot be told.
# "Installed" needs certainty, as the child writes the command line; "not
# installed" does not, as the parent is only asked.
type Found = tuple[str, bool] | None
# With the runner that runs it, the last one when there are several.
type Script = tuple[str, bool, str] | None


def _script(args: list[str], process: Path, run_by: str, depth: int = 0) -> Script:
    try:
        cwd = _decode(os.fsencode((process / "cwd").readlink()))
    except OSError:
        cwd = "/"
    special = {"java": _java, "wine": _wine, "qemu": _qemu}
    if find := special.get(run_by):
        found = find(args[:1000], process, cwd)
        return (*found, run_by) if found else None
    return _first(args[:1000], process, cwd, run_by, depth)


def _named(name: str, cwd: str, process: Path) -> tuple[str, bool]:
    # A program can change its folder later, so a relative name proves nothing;
    # nor does one with "..", which may go through a link.
    path = os.path.normpath(f"{cwd}/{name}" if not name.startswith("/") else name)
    sure = name.startswith("/") and "/../" not in f"{name}/"
    return path, sure and _installed_script(path, process)


# Single letters: those followed by code instead of a file, those that take the
# next argument, and harmless ones. Any other makes the rest uncertain.
_FLAGS = {
    "python": ("cm", "WX", "bBdEiIOPqRsSuvx"),
    "pypy": ("cm", "WX", "bBdEiIOPqRsSuvx"),
    "perl": ("eE", "IMm", "wWtTs"),
    "ruby": ("e", "rI", "w"),
    "node": ("ep", "rC", ""),
    "lua": ("e", "l", ""),
    "luajit": ("e", "lj", ""),
    "php": ("r", "dc", ""),
    "gjs": ("c", "I", "m"),
}
_CODE_FLAGS = {"-", "--eval", "--print", "--command"}
_VALUE_FLAGS = {
    *("--require", "--import", "--loader"),
    *("--library-path", "--preload", "--argv0", "--audit"),
}


def _first(args: list[str], process: Path, cwd: str, run_by: str, depth: int) -> Script:
    """The first argument that is no option."""
    code, value, harmless = _FLAGS.get(run_by, ("", "", ""))
    skip, sure = False, True
    for at, arg in enumerate(args[1:], 1):
        if skip:
            skip = False
        elif not arg or arg in _CODE_FLAGS:
            return None
        elif not arg.startswith("-"):
            path, installed = _named(arg, cwd, process)
            then = runner(path) if installed else None
            if then and _read(Path(f"{process}/root{path}"), 4) == b"\x7fELF":
                # One runner runs another: ld-linux python3 game.py. (A script
                # of the system's may be called python3-something.)
                found = _script(args[at:], process, then, depth + 1) if depth < 4 else None
                if found is None:
                    return None
                path, installed, run_by = found
            return None if installed and not sure else (path, installed, run_by)
        elif arg.startswith("--"):
            skip = arg in _VALUE_FLAGS
            # Electron's always have their value after a "=".
            sure = sure and (skip or "=" in arg or arg == "--" or run_by == "electron")
        else:
            for i, letter in enumerate(arg[1:], 2):
                if letter in code:
                    return None
                if letter in value:
                    skip = i == len(arg)
                    break
                sure = sure and letter in harmless
    return None


_JAVA_PATHS = ("-cp", "-classpath", "--class-path", "-p", "--module-path")
_JAVA_VALUES = (
    *("--add-modules", "--add-reads", "--add-exports", "--add-opens", "--limit-modules"),
    *("--source", "--enable-native-access"),
)
_JAVA_AGENTS = ("-javaagent:", "-agentpath:", "-Xbootclasspath/a:", "-Xbootclasspath/p:")


def _java(args: list[str], process: Path, cwd: str) -> Found:
    """All that it loads has to be installed: the jar, or the whole class path."""
    files: list[str] = []
    jar, sure = None, True
    rest = iter(args[1:])
    for arg in rest:
        name, eq, given = arg.partition("=")
        if arg.startswith("@"):
            return None  # more arguments, in a file
        if arg == "-jar":
            jar = next(rest, "")
            break
        if arg in _JAVA_PATHS:
            files += [f or "." for f in next(rest, "").split(":")]
        elif eq and name in _JAVA_PATHS:
            files += [f or "." for f in given.split(":")]
        elif agent := next((a for a in _JAVA_AGENTS if arg.startswith(a)), None):
            files.append(arg.removeprefix(agent).partition("=")[0])
        elif arg in _JAVA_VALUES:
            next(rest, None)
        elif arg.startswith("--"):
            sure = sure and bool(eq)
        elif not arg.startswith("-"):
            if arg.endswith(".java"):
                jar = arg
            break
    found = [_named(f.removesuffix("/*"), cwd, process) for f in files]
    if jar:
        found.insert(0, _named(jar, cwd, process))
    for path, installed in found:
        # The child cannot have taken a file away from the system's folders.
        gone = path.startswith(_SYSTEM) and not Path(f"{process}/root{path}").exists()
        if not installed and not gone:
            return path, False
    good = next((path for path, installed in found if installed), None)
    return (good, True) if good and sure else None


def _wine(args: list[str], process: Path, cwd: str) -> Found:
    """Wine puts the Windows command line in place of its own."""
    words = args if args and _WINDOWS_PATH.match(args[0]) else args[1:]
    words = [w for w in words if w and not w.startswith("-")]
    for i, word in enumerate(words):
        if not word.lower().endswith(_WINDOWS_PROGRAMS):
            continue
        if drive := _WINDOWS_PATH.match(word):
            if drive.group(1).lower() != "z":
                return f"/{word}", False
            word = "/" + word[3:].replace("\\", "/")
        path, installed = _named(word, cwd, process)
        return None if installed and i else (path, installed)
    return None


def _qemu(args: list[str], process: Path, cwd: str) -> Found:
    """A machine is never installed: its disk, when that is found."""
    for arg in args[1:]:
        for part in arg.split(",")[:50]:
            path, installed = _named(part.rpartition("=")[2], cwd, process)
            if not installed and _exists(path, process):
                return path, False
    return None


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
        st = (process / "exe").stat()
        installed = _roots_own(st) and not _own_mount(link, st, process)
    except OSError:
        installed = False
    if not installed and (image := _appimage(link, process)):
        return Program(clean(image), False, None, exe, cmdline)
    if run_by := runner(link):
        script = _script(args, process, run_by)
        if script is not None and (installed or not script[1]):
            carrier = None if installed else clean(link)
            return Program(clean(script[0]), script[1], script[2], exe, cmdline, carrier)
        # Any program of the child's can be called python and name a file of
        # the system: then it is itself the one to ask about.
        identity = unknown.identity if installed else clean(link)
        return Program(identity, False, None, exe, cmdline)
    return Program(clean(link), installed, None, exe, cmdline)


def _appimage(exe: str, process: Path) -> str | None:
    """An AppImage runs from a mount under a new name each time; this is its
    file. Its variable is handed down to every program that it starts, and the
    child can set it, so the program must really run from that image's mount."""
    items = _read(process / "environ", 1024 * 1024).split(b"\0")
    given = next((_decode(i[9:]) for i in items if i.startswith(b"APPIMAGE=/")), None)
    at = _mount_at(exe, _mounts(process))
    if given is None or at is None or not at.kind.startswith("fuse"):
        return None
    image = os.path.normpath(given)
    name = Path(image).name
    its_own = Path(at.point).name.startswith(f".mount_{name[:6]}") and at.source == name
    return image if its_own and _exists(image, process) else None


@dataclass(frozen=True)
class Known:
    """What the parent has said, read anew for every capture: the answers, and
    the game masks of policy.yaml as timekpr has them."""

    answers: Programs = field(default_factory=Programs)
    game_masks: tuple[Mask, ...] = ()


@dataclass(frozen=True)
class Look:
    result: CaptureResult  # with the program's file at every window
    # A game by the library, the masks or an answer. `game_by` says who charges it, see
    # storage/models.py.
    game_running: bool
    game_by: str | None = None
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
        home: Path | None = None,
        counted: Callable[[], int | None] = lambda: None,
    ) -> None:
        """`counted`: how many games timekpr counts right now, None if it does
        not say."""
        self._uid = uid
        self._load = load_known
        self._seen_path = seen_path
        self._interval = interval
        self._proc = proc
        self._counted = counted
        self._home = home
        if home is None:
            with contextlib.suppress(KeyError):
                self._home = Path(pwd.getpwuid(uid).pw_dir)
        self._known = Known()
        self._steam: tuple[frozenset[str], tuple[Mask, ...]] = (frozenset(), ())
        self._last_error: str | None = None

    def _refresh(self, lib: GameLibrary | None) -> Known:
        try:
            self._known = self._load()
            self._last_error = None
        except Exception as e:  # a broken file must not stop the recording
            if str(e) != self._last_error:
                logger.warning("programs: keeping the answers from before: %s", e)
                self._last_error = str(e)
        dirs = lib.game_dirs if lib is not None else frozenset()
        if dirs != self._steam[0]:
            self._steam = (dirs, tuple(Mask(a.mask) for a in steam_masks(dirs)))
        return Known(self._known.answers, (*self._steam[1], *self._known.game_masks))

    def _steam_client(self, exe: str) -> bool:
        if self._home is None or not exe.endswith(_STEAM_CLIENT):
            return False
        with contextlib.suppress(OSError):
            return exe in {
                str(root.resolve() / part)
                for root in _steam_roots(self._home)
                for part in _STEAM_CLIENT
            }
        return False

    def _on_a_mask(self, p: Program, known: Known) -> bool:
        return bool(p.exe) and any(m.sees(p.exe, p.cmdline) for m in known.game_masks)

    def _started_by(self, pid: int | None) -> Iterator[tuple[str, str]]:
        """The child's programs above this one that timekpr can read, as a mask
        may fit only the sandbox that a game runs in."""
        for _ in range(8):
            try:
                status = (self._proc / str(pid) / "status").read_bytes()
                parents = [x[5:] for x in status.split(b"\n")[1:] if x.startswith(b"PPid:")]
                pid = int(parents[0])
                above = self._proc / str(pid)
                if pid <= 1 or process_uid((above / "status").read_bytes()) != self._uid:
                    return
                exe = _decode(os.fsencode((above / "exe").readlink()))
            except OSError, ValueError, IndexError:
                return
            if not self._timekpr_reads(pid):
                continue
            raw = _read(above / "cmdline", _CMDLINE_MAX)
            yield exe.removesuffix(" (deleted)"), _decode(raw.replace(b"\0", b" ")).strip()

    def _by_file(self, p: Program, known: Known, lib: GameLibrary | None) -> str:
        """GAME, FINE or "", from nothing that the child can just write."""
        if self._on_a_mask(p, known):
            return GAME
        if lib is not None and any(p.exe.startswith(d) for d in lib.game_dirs):
            return GAME
        return FINE if p.installed or self._steam_client(p.exe) else ""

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
        known = self._refresh(gamelib)
        active = result.active_window
        windows = [*([active] if active else []), *result.other_windows]
        order = sorted(range(len(windows)), key=lambda i: windows[i].hidden)[:MAX_WINDOWS]
        behind = covered([_view(w) for w in windows])
        other_game = unread = False
        answered: list[Answer] = []
        unknown: dict[str, tuple[WindowSnapshot, Program]] = {}
        recognised: set[str] = set()
        for i in order:
            w = windows[i]
            p = identify(w.wm_class, w.pid, self._uid, proc=self._proc)
            windows[i] = w.model_copy(update={"exe": p.identity, "run_in": p.carrier})
            identity, answer = known.answers.judge(p.identity, p.carrier)
            if identity != p.identity:
                p = Program(identity, exe=p.exe, cmdline=p.cmdline)
            verdict = self._by_file(p, known, gamelib)
            # timekpr charges what its masks find, unless it cannot read it.
            unread = unread or (self._on_a_mask(p, known) and not self._timekpr_reads(w.pid))
            in_game = verdict != GAME and any(
                m.sees(exe, cmdline)
                for exe, cmdline in self._started_by(w.pid)
                for m in known.game_masks
            )
            # A class, a file's name and an argument are whatever the child writes:
            # enough to record a game, but nobody charges it, so it is asked about.
            named = gamelib is not None and (
                _named_as_game(p, gamelib) or gamelib.is_game(w.wm_class, w.pid)
            )
            # An answer ends what a name says, but not what timekpr's masks find:
            # that goes on being charged, and the recording has to agree with it.
            other_game = other_game or verdict == GAME or in_game or (named and answer is None)
            if answer is not None:
                if answer.verdict == GAME:
                    answered.append(answer)
                elif verdict != GAME and not in_game:
                    windows[i] = windows[i].model_copy(update={"no_game": True})
                continue
            if verdict:
                recognised.add(p.identity)
            elif in_game:
                continue  # charged this time, but that says nothing about the file
            # Without a class and a program there is nothing to ask about.
            if not verdict and not w.hidden and i not in behind and (w.wm_class or p.exe):
                unknown.setdefault(p.identity, (w, p))
        for i in set(range(len(windows))) - set(order):
            w = windows[i]
            other_game = other_game or (gamelib is not None and gamelib.is_game(w.wm_class, w.pid))
            windows[i] = w.model_copy(update={"exe": None, "run_in": None, "no_game": False})

        game_by = None
        if (answered or unread) and not self._charged(known):
            game_by = BY_MASK if unread else BY_RECORDER
        elif answered and not other_game:
            game_by = BY_ANSWER
        asked = [] if away else self._count(unknown, recognised, known, at, personal_time)
        others = tuple(windows[1:] if active else windows)
        filled = {"active_window": windows[0] if active else None, "other_windows": others}
        game = other_game or bool(answered)
        return Look(result.model_copy(update=filled), game, game_by, asked)

    def _charged(self, known: Known) -> bool:
        """Whether timekpr counts game time right now. There are programs that it
        cannot see, some because the child saw to it: one that may be run but not
        read, a command line that is no text or too long. So it is asked; what it
        would find is worked out only when it does not say."""
        count = self._counted()
        if count is not None:
            return count > 0
        mine = [Mask(a.mask) for a in known.answers.activities()]
        procs = [p for p in scan_processes(self._uid, self._proc) if self._timekpr_reads(p.pid)]
        return any(m.sees(p.exe, p.cmdline) for m in (*mine, *known.game_masks) for p in procs)

    def _timekpr_reads(self, pid: int | None) -> bool:
        """It goes by the owner of these links, root for a program that may not
        be read, and gives up on a command line that is no text."""
        process = self._proc / str(pid)
        try:
            (process / "cmdline").read_bytes().decode()
            return (process / "exe").lstat().st_uid != 0
        except OSError, UnicodeDecodeError:
            return False

    def _count(
        self, unknown: dict, recognised: set[str], known: Known, at: datetime, personal_time: bool
    ) -> list[dict]:
        if not unknown and not self._seen_path.exists():
            return []
        seen = SeenPrograms.load(self._seen_path)
        changed = seen.tidy(known.answers, at.date(), recognised)
        asked = []
        for identity, (w, p) in unknown.items():
            new = seen.count(
                identity,
                w.wm_class or Path(p.exe).name,
                self._interval,
                at,
                personal_time=personal_time,
                run_by=p.run_by,
            )
            if new is not None:
                # Personal time keeps names out of the parent's view.
                file = {"name": seen.programs[new].name, "file": new}
                asked.append({"count": 1} if personal_time else file)
        if changed or unknown:
            seen.save(self._seen_path)
        return asked


def _named_as_game(p: Program, lib: GameLibrary) -> bool:
    return Path(p.identity).name.lower() in lib.curated_binaries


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
