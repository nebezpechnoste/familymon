import os
import signal
from contextlib import contextmanager
from pathlib import Path

import pytest

from familymon.capture import games
from familymon.capture.games import GameLibrary


def _make_steam(tmp_path: Path) -> Path:
    root = tmp_path / "steam"
    sapps = root / "steamapps"
    (sapps / "common" / "CoolGame").mkdir(parents=True)
    (sapps / "common" / "Proton 9.0").mkdir(parents=True)
    (sapps / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n  "0"\n  {\n    "path"\t\t"' + str(root) + '"\n  }\n}\n'
    )
    (sapps / "appmanifest_111.acf").write_text(
        '"AppState"\n{\n  "appid"\t"111"\n  "name"\t"Cool Game"\n  "installdir"\t"CoolGame"\n}\n'
    )
    # A tool (Proton) — must be excluded from the trusted game set.
    (sapps / "appmanifest_222.acf").write_text(
        '"AppState"\n{\n  "name"\t"Proton 9.0"\n  "installdir"\t"Proton 9.0"\n}\n'
    )
    return root


def test_scan_finds_installed_games_and_excludes_tools(tmp_path, monkeypatch):
    root = _make_steam(tmp_path)
    monkeypatch.setattr(games, "_steam_roots", lambda home=None: [root])
    dirs = games._scan_steam_game_dirs()
    cool = str((root / "steamapps" / "common" / "CoolGame").resolve())
    assert cool in dirs
    assert not any("Proton" in d for d in dirs)


def test_from_system_scans_the_given_users_home(tmp_path):
    """The enforcement driver runs as root but must scan the monitored user's
    library. A real Steam layout under an explicit `home` is found; a
    different home (root's, in production) finds nothing."""
    kid_home = tmp_path / "kid"
    steam = kid_home / ".local" / "share" / "Steam"
    sapps = steam / "steamapps"
    (sapps / "common" / "Among Us").mkdir(parents=True)
    (sapps / "appmanifest_945360.acf").write_text(
        '"AppState"\n{\n  "name"\t"Among Us"\n  "installdir"\t"Among Us"\n}\n'
    )
    other_home = tmp_path / "root"
    other_home.mkdir()

    found = GameLibrary.from_system(home=kid_home)
    assert any(d.endswith("/common/Among Us") for d in found.game_dirs)

    empty = GameLibrary.from_system(home=other_home)
    assert empty.game_dirs == frozenset()


def test_is_game_by_curated_class():
    lib = GameLibrary(frozenset(), frozenset({"minecraft"}), frozenset())
    assert lib.is_game("minecraft", None)
    assert lib.is_game("Minecraft_minecraft", None)  # snap-style segment match
    assert not lib.is_game("firefox_firefox", None)


def test_is_game_by_curated_binary(monkeypatch):
    lib = GameLibrary(frozenset(), frozenset(), frozenset({"retroarch"}))
    monkeypatch.setattr(games, "_process_path_tokens", lambda pid: ["/usr/bin/retroarch", "--x"])
    assert lib.is_game(None, 1234)


def test_is_game_by_native_exe_under_game_dir(monkeypatch):
    gd = "/home/u/.steam/steam/steamapps/common/CoolGame"
    lib = GameLibrary(frozenset({gd}), frozenset(), frozenset())
    monkeypatch.setattr(games, "_process_path_tokens", lambda pid: [gd + "/bin/coolgame"])
    assert lib.is_game(None, 999)


def test_is_game_proton_via_cmdline(monkeypatch):
    gd = "/games/SteamLibrary/steamapps/common/CoolGame"
    lib = GameLibrary(frozenset({gd}), frozenset(), frozenset())
    # wine/proton process exe, but cmdline points at the game .exe under common/.
    monkeypatch.setattr(
        games, "_process_path_tokens", lambda pid: ["/x/proton/wine", gd + "/game.exe"]
    )
    assert lib.is_game(None, 5)


def test_not_a_game(monkeypatch):
    lib = GameLibrary(frozenset({"/games/common/CoolGame"}), frozenset({"minecraft"}), frozenset())
    monkeypatch.setattr(games, "_process_path_tokens", lambda pid: ["/usr/bin/firefox"])
    assert not lib.is_game("firefox_firefox", 7)


def test_from_system_loads_packaged_curated_list():
    lib = GameLibrary.from_system()  # no Steam install needed; curated list always loads
    assert "minecraft" in lib.curated_classes


def test_remembered_games_survive_a_hidden_library(tmp_path):
    """Deleting a game's appmanifest (in the monitored user's home) must not
    take it off the budget: remembered dirs stay until the parent forgets them."""
    from familymon.capture.games import load_known_games, remember_games, save_known_games

    known = tmp_path / "known_games.json"
    assert remember_games(known, {"/g/a", "/g/b"}) == {"/g/a", "/g/b"}
    assert remember_games(known, {"/g/a"}) == {"/g/a", "/g/b"}
    save_known_games(known, load_known_games(known) - {"/g/b"})
    assert remember_games(known, set()) == {"/g/a"}


# ---- a hostile library ------------------------------------------------------


@contextmanager
def _within(seconds: int):
    """Fail instead of hanging for ever."""

    def late(*_):
        # Not a TimeoutError: that is an OSError, which the scan would swallow.
        pytest.fail(f"still not done after {seconds}s")

    old = signal.signal(signal.SIGALRM, late)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _steam_home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "kid"
    sapps = home / ".local" / "share" / "Steam" / "steamapps"
    (sapps / "common").mkdir(parents=True)
    return home, sapps


def _install(sapps: Path, appid: int, name: str) -> None:
    (sapps / "common" / name).mkdir()
    (sapps / f"appmanifest_{appid}.acf").write_text(f'"name" "{name}"\n"installdir" "{name}"\n')


@pytest.mark.parametrize("name", ["appmanifest_1.acf", "libraryfolders.vdf"])
@pytest.mark.parametrize("kind", ["fifo", "device", "directory", "loop"])
def test_a_planted_file_neither_blocks_the_scan_nor_hides_a_game(tmp_path, name, kind):
    home, sapps = _steam_home(tmp_path)
    _install(sapps, 2, "Real Game")
    trap = sapps / name
    match kind:
        case "fifo":
            os.mkfifo(trap)
        case "device":
            trap.symlink_to("/dev/zero")
        case "directory":
            trap.mkdir()
        case "loop":
            trap.symlink_to(trap)
    with _within(5):
        dirs = games._scan_steam_game_dirs(home)
    assert dirs == {str(sapps / "common" / "Real Game")}


def test_only_the_start_of_a_huge_manifest_is_read(tmp_path):
    home, sapps = _steam_home(tmp_path)
    _install(sapps, 1, "Real Game")
    with (sapps / "appmanifest_1.acf").open("r+b") as f:
        f.truncate(50 * 1024**3)  # sparse
    with _within(5):
        assert len(games._scan_steam_game_dirs(home)) == 1


def test_the_library_under_several_names_is_scanned_once(tmp_path, monkeypatch):
    home, sapps = _steam_home(tmp_path)
    _install(sapps, 1, "Real Game")
    (home / ".steam").mkdir()
    for name in ("steam", "root"):
        (home / ".steam" / name).symlink_to(sapps.parent)
    read = []
    real = games._read_steam_file
    monkeypatch.setattr(games, "_read_steam_file", lambda p: (read.append(p.name), real(p))[1])
    assert len(games._scan_steam_game_dirs(home)) == 1
    assert read.count("appmanifest_1.acf") == 1


def test_the_remembered_list_stops_growing_but_forgets_nothing(tmp_path):
    from familymon.capture.games import MAX_KNOWN_GAMES, load_known_games, remember_games

    known = tmp_path / "known_games.json"
    remember_games(known, {"/g/zz-real"})
    flood = {f"/g/fake{i:04}" for i in range(MAX_KNOWN_GAMES * 2)}
    assert remember_games(known, flood) == flood | {"/g/zz-real"}
    assert len(load_known_games(known)) == MAX_KNOWN_GAMES
    # A game that comes later still counts while it is installed.
    assert "/g/new" in remember_games(known, {"/g/new"})
    assert "/g/zz-real" in load_known_games(known)
