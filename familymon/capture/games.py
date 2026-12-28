"""Trusted game detection from installed game libraries.

Replaces GameMode (a user-forgeable opt-in) with a signal the monitored user
can't trivially fake: what games are actually *installed*. We scan the Steam
library for installed titles and match running window processes against their
install directories, plus a parent-curated list for non-Steam games.

Trust model: only directories that have a real `appmanifest_*.acf` count, so the
teen can't `mkdir steamapps/common/fakegame` and run anything from it — they'd
have to actually install a game (or forge a manifest, a far higher bar than
`gamemoderun firefox`).

The library lies in the monitored user's home, and root scans it. So every
file goes through `read_untrusted`, and the numbers of libraries, manifests
and remembered games are limited. Flooding the list hides nothing: once it is
full, everything under a Steam library counts (policy/enforcement.py,
`steam_masks`).

Detection ties a *window* to a game via its process: a window's `/proc/<pid>/exe`
or `cmdline` referencing an installed-game dir flags it — this catches native
games (exe under common/<dir>/) and Proton games (the wine process's cmdline
points at the game .exe under common/<dir>/).
"""

import contextlib
import itertools
import json
import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import yaml

from familymon.storage.untrusted import read_untrusted

logger = logging.getLogger(__name__)


_STEAM_ROOT_CANDIDATES = (
    "~/.steam/steam",
    "~/.steam/root",
    "~/.local/share/Steam",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
)

_PATH_RE = re.compile(r'"path"\s*"([^"]+)"')
_INSTALLDIR_RE = re.compile(r'"installdir"\s*"([^"]+)"', re.IGNORECASE)
_NAME_RE = re.compile(r'"name"\s*"([^"]+)"', re.IGNORECASE)

# Steam "games" that are really tools/runtimes — exclude so we don't flag the
# Proton runtime itself as a game (it co-runs with real games anyway).
_TOOL_HINTS = (
    "proton",
    "steam linux runtime",
    "steamworks shared",
    "steam controller",
)


# Far above any real library, small enough to be read in a moment.
_MAX_LIBRARIES = 32
_MAX_DIR_ENTRIES = 20_000
_MAX_MANIFESTS = 1_000
_MAX_FILE_BYTES = 256 * 1024
# A full list, see the module docstring.
MAX_KNOWN_GAMES = 300


def _steam_roots(home: Path | None = None) -> list[Path]:
    """Steam install roots under `home` (default: the current user's).

    The enforcement driver runs as root but must scan the *monitored* user's
    library — root has no Steam, so without `home` it would find nothing and
    the generated PlayTime masks would silently cover zero games.
    """
    base = home if home is not None else Path.home()
    roots = []
    for cand in _STEAM_ROOT_CANDIDATES:
        p = base / cand.removeprefix("~/")
        if (p / "steamapps").is_dir():
            roots.append(p)
    return roots


def _library_dirs(steam_root: Path) -> list[Path]:
    """Library steamapps dirs from libraryfolders.vdf (plus the root's own)."""
    libs = [steam_root / "steamapps"]
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    text = _read_steam_file(vdf)
    for path in itertools.islice(_PATH_RE.findall(text), _MAX_LIBRARIES):
        sapps = Path(path) / "steamapps"
        with contextlib.suppress(OSError, ValueError):  # a NUL, a name too long
            if sapps.is_dir() and sapps not in libs:
                libs.append(sapps)
    return libs


def _read_steam_file(path: Path) -> str:
    """The start of a manifest, or "" for anything that is not a plain file."""
    try:
        data, _ = read_untrusted(path, _MAX_FILE_BYTES)
    except (OSError, ValueError) as e:
        if not isinstance(e, FileNotFoundError):
            logger.warning("game library: skipping %s: %s", path, e)
        return ""
    return data.decode("utf-8", "replace")


def _manifests(sapps: Path) -> Iterator[Path]:
    try:
        with os.scandir(sapps) as entries:
            for entry in itertools.islice(entries, _MAX_DIR_ENTRIES):
                if entry.name.startswith("appmanifest_") and entry.name.endswith(".acf"):
                    yield Path(entry.path)
    except OSError as e:
        logger.warning("game library: cannot list %s: %s", sapps, e)


def _is_tool(name: str, installdir: str) -> bool:
    blob = f"{name} {installdir}".lower()
    return any(h in blob for h in _TOOL_HINTS)


def _scan_steam_game_dirs(home: Path | None = None) -> set[str]:
    # ~/.steam/steam, ~/.steam/root and ~/.local/share/Steam are mostly the
    # same place under three names.
    libraries = dict.fromkeys(
        sapps.resolve() for root in _steam_roots(home) for sapps in _library_dirs(root)
    )
    manifests = itertools.chain.from_iterable(_manifests(sapps) for sapps in libraries)
    dirs: set[str] = set()
    for acf in itertools.islice(manifests, _MAX_MANIFESTS):
        text = _read_steam_file(acf)
        m = _INSTALLDIR_RE.search(text)
        if not m:
            continue
        installdir = m.group(1)
        name_m = _NAME_RE.search(text)
        name = name_m.group(1) if name_m else ""
        if _is_tool(name, installdir):
            continue
        game_dir = acf.parent / "common" / installdir
        with contextlib.suppress(OSError, ValueError):
            if game_dir.is_dir():
                dirs.add(str(game_dir.resolve()))
    return dirs


def _process_path_tokens(pid: int) -> list[str]:
    """Executable path + cmdline argv for a pid, for substring/prefix matching."""
    tokens: list[str] = []
    with contextlib.suppress(OSError):
        tokens.append(str(Path(f"/proc/{pid}/exe").readlink()))
    with contextlib.suppress(OSError):
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        tokens.extend(a for a in raw.decode("utf-8", "replace").split("\0") if a)
    return tokens


def load_known_games(path: Path) -> set[str]:
    try:
        raw = json.loads(path.read_text())
    except OSError, ValueError:
        return set()
    return {str(d) for d in raw if isinstance(d, str)} if isinstance(raw, list) else set()


def save_known_games(path: Path, dirs: set[str]) -> None:
    from familymon.storage.perms import secure

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(sorted(dirs), indent=1))
    secure(tmp)
    tmp.replace(path)


def remember_games(path: Path, scanned: set[str]) -> set[str]:
    """Union of every game dir ever seen installed and the current scan.

    The Steam library lives in the monitored user's home, so they could hide
    a game from the scan (delete its appmanifest, move the library) and with
    it the game's PlayTime mask. Remembered dirs keep the mask until the
    parent removes it (`familymonctl enforce games --forget`). The list stops
    growing at MAX_KNOWN_GAMES; what is installed now is returned anyway."""
    known = load_known_games(path)
    new = sorted(scanned - known)
    room = max(0, MAX_KNOWN_GAMES - len(known))
    if new[:room]:
        save_known_games(path, known | set(new[:room]))
        for d in new[:room]:
            logger.info("game library: remembering %s", d)
    if len(known) + len(new) >= MAX_KNOWN_GAMES:
        logger.warning(
            "game library: %d games, the list is full; every Steam game counts now",
            len(known) + len(new),
        )
    return known | scanned


@dataclass(frozen=True)
class GameLibrary:
    game_dirs: frozenset[str]
    curated_classes: frozenset[str]
    curated_binaries: frozenset[str]

    @classmethod
    def from_system(
        cls,
        curated_path: Path | None = None,
        home: Path | None = None,
        known_path: Path | None = None,
    ) -> Self:
        """Scan the Steam library under `home` (default: current user's) plus
        the curated list. Pass the monitored user's home when running as root,
        and `known_path` to keep every game ever seen (remember_games)."""
        from familymon.config import config_file

        curated_path = curated_path or config_file("game_apps.yaml")
        try:
            raw = yaml.safe_load(curated_path.read_text()) or {}
        except OSError:
            raw = {}
        classes = frozenset((c or "").strip().lower() for c in raw.get("window_classes") or [])
        binaries = frozenset((b or "").strip().lower() for b in raw.get("binaries") or [])
        dirs = _scan_steam_game_dirs(home)
        if known_path is not None:
            dirs = remember_games(known_path, dirs)
        logger.info(
            "game library: %d installed Steam game dir(s), %d curated class(es)",
            len(dirs),
            len(classes),
        )
        return cls(frozenset(dirs), classes, binaries)

    def is_game(self, wm_class: str | None, pid: int | None) -> bool:
        if wm_class:
            normalized = wm_class.strip().lower()
            candidates = {normalized, *normalized.split("_")}
            if candidates & self.curated_classes:
                return True
        if pid:
            tokens = _process_path_tokens(pid)
            for tok in tokens:
                base = Path(tok).name.lower()
                if base in self.curated_binaries:
                    return True
                for game_dir in self.game_dirs:
                    if tok.startswith(game_dir):
                        return True
        return False
