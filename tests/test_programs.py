"""Unrecognised programs: which file is behind a window, when the parent is
asked, and what an answer changes (capture/programs.py, policy/programs.py).

Processes are folders made by the test in the shape of /proc; what belongs to
root is this computer's own /usr/bin."""

import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from fastapi.testclient import TestClient
from sqlalchemy import select

from familymon import ops
from familymon.analyze.categories import Category
from familymon.analyze.classifier_runner import classify_unclassified
from familymon.analyze.heuristics import HeuristicClassifier
from familymon.capture.backend import CaptureResult, WindowSnapshot
from familymon.capture.games import GameLibrary
from familymon.capture.persist import CapturePersistence
from familymon.capture.programs import Known, ProgramWatch, identify
from familymon.categorize.apps import AppCategoryLookup
from familymon.categorize.brands import BrandTitleLookup
from familymon.categorize.domains import DomainCategoryLookup
from familymon.cli import main
from familymon.policy import timekpr_admin
from familymon.policy.chargeback import find_chargeable_captures
from familymon.policy.enforcement import build_settings
from familymon.policy.livewarn import recent_rows
from familymon.policy.programs import (
    FINE,
    GAME,
    MANY,
    MAX_SEEN,
    SHOWN,
    Answer,
    Mask,
    Programs,
    SeenPrograms,
    open_questions,
    read_questions,
    runner,
)
from familymon.policy.webblock import (
    ProcessInfo,
    WebBlockConfig,
    close_forbidden,
    forbidden_rule,
    scan_processes,
)
from familymon.storage.models import Capture, Classification, Event
from familymon.storage.session import make_engine, make_session_factory

UID = 1001
AT = datetime(2026, 10, 19, 15, 0)
SYSTEM = "/usr/bin/env"  # a program of root's on every Linux


class Proc:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.next = 100

    def add(
        self, exe: str, *args: str, uid: int = UID, cwd="/", env=(), mounts="", parent=1
    ) -> int:
        self.next += 1
        p = self.root / str(self.next)
        p.mkdir(parents=True)
        (p / "status").write_text(f"Name:\tx\nPPid:\t{parent}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        (p / "exe").symlink_to(exe)
        (p / "cwd").symlink_to(cwd)
        (p / "root").symlink_to("/")
        (p / "cmdline").write_bytes(b"".join(os.fsencode(a) + b"\0" for a in args or (exe,)))
        (p / "environ").write_bytes(b"".join(os.fsencode(e) + b"\0" for e in env))
        (p / "mountinfo").write_text(mounts)
        return self.next


@pytest.fixture
def proc(tmp_path) -> Proc:
    return Proc(tmp_path / "proc")


@pytest.fixture
def mine(tmp_path):
    """A file of the child's."""

    def make(name: str) -> str:
        path = tmp_path / "home" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        return str(path)

    return make


@pytest.fixture
def python() -> str:
    """Root's, by its real path."""
    path = shutil.which("python3", path="/usr/bin")
    if path is None or Path(path).resolve().stat().st_uid != 0:
        pytest.skip("no system python")
    return str(Path(path).resolve())


def _win(pid: int | None, wm_class: str = "thing", **kw) -> WindowSnapshot:
    size = {"width": 800, "height": 600, "active": True} | kw
    return WindowSnapshot(wm_class=wm_class, title="t", pid=pid, **size)


def _shot(*windows: WindowSnapshot) -> CaptureResult:
    return CaptureResult(
        captured_at=AT.astimezone(), active_window=windows[0], other_windows=windows[1:]
    )


@pytest.fixture
def watch(proc, tmp_path):
    def make(known: Known | None = None, **kw) -> ProgramWatch:
        return ProgramWatch(
            UID,
            lambda: known or Known(),
            tmp_path / "seen.json",
            proc=proc.root,
            home=tmp_path / "home",
            **kw,
        )

    return make


# ---- which program -------------------------------------------------------------


def test_what_root_installed_is_known(proc):
    got = identify("env", proc.add(SYSTEM), UID, proc=proc.root)
    assert got.installed and got.identity == SYSTEM


def test_a_program_in_the_childs_home_is_named_by_its_file(proc, mine):
    file = mine("sonic/game_linux")
    got = identify("dolphin", proc.add(file), UID, proc=proc.root)
    assert (got.identity, got.installed) == (file, False)


def test_a_file_deleted_while_it_runs_keeps_its_name(proc, tmp_path):
    got = identify("x", proc.add(f"{tmp_path}/gone (deleted)"), UID, proc=proc.root)
    assert (got.identity, got.installed) == (f"{tmp_path}/gone", False)


def test_a_mount_by_a_program_cannot_claim_to_be_roots(proc):
    dev = Path(SYSTEM).stat().st_dev
    line = f"40 1 {os.major(dev)}:{os.minor(dev)} / /mnt rw - fuse.tool tool rw\n"
    assert not identify("x", proc.add(SYSTEM, mounts=line), UID, proc=proc.root).installed


def test_a_process_of_somebody_else_says_nothing(proc):
    got = identify("old", proc.add(SYSTEM, uid=0), UID, proc=proc.root)
    assert (got.identity, got.installed) == ("window:old", False)
    for pid in (None, 0, -1, 99999):
        assert identify("old", pid, UID, proc=proc.root).identity == "window:old"


def _appimage(proc: Proc, image: str, folder: str, kind: str = "fuse.x") -> int:
    """One that runs from a mount, as its runtime makes it."""
    mounts = f"40 1 0:77 / {folder} ro - {kind} {Path(image).name} ro\n"
    return proc.add(f"{folder}/usr/bin/game", env=[f"APPIMAGE={image}"], mounts=mounts)


def test_an_appimage_is_named_by_its_own_file(proc, mine, tmp_path):
    image, folder = mine("Game.AppImage"), f"{tmp_path}/.mount_Game.AxYz123"
    got = identify("g", _appimage(proc, image, folder), UID, proc=proc.root)
    assert got.identity == image and not got.installed
    twisted = image.replace("/home/", "/home/../home/")
    assert identify("g", _appimage(proc, twisted, folder), UID, proc=proc.root).identity == image


def test_no_program_can_pass_for_an_appimage(proc, mine, tmp_path):
    """The variable is handed down to all that it starts, and the child can set it."""
    image, other = mine("Tool.AppImage"), mine("sonic")
    pid = proc.add(other, env=[f"APPIMAGE={image}"])
    assert identify("g", pid, UID, proc=proc.root).identity == other
    for folder, kind in (("/elsewhere", "fuse.x"), ("/.mount_Tool.Axyz", "ext4")):
        where = f"{tmp_path}{folder}"
        pid = _appimage(proc, image, where, kind)
        assert identify("g", pid, UID, proc=proc.root).identity == f"{where}/usr/bin/game"


def test_a_stick_or_an_image_cannot_name_root_as_the_owner(proc):
    dev = Path(SYSTEM).stat().st_dev
    device = f"{os.major(dev)}:{os.minor(dev)}"
    line = f"40 1 {device} / /media/kid/USB\\040STICK rw - ext4 /dev/sdb1 rw\n"
    (proc.root / "1").mkdir(parents=True)
    (proc.root / "1" / "mountinfo").write_text("")
    # Flatpak shows the system's own /media, which is on the system's disk.
    assert identify("x", proc.add(SYSTEM, mounts=line), UID, proc=proc.root).installed
    # A stick that a sandbox shows elsewhere: the whole system's list tells.
    (proc.root / "1" / "mountinfo").write_text(line)
    assert not identify("x", proc.add(SYSTEM), UID, proc=proc.root).installed


def test_python_is_judged_by_its_script(proc, mine, python):
    game = mine("g/main.py")
    for args in ([game], ["-u", game], ["-W", "ignore", game], ["-Wignore", game, "x"]):
        got = identify("x", proc.add(python, "python3", *args), UID, proc=proc.root)
        assert (got.identity, got.installed, got.run_by) == (game, False, "python"), args
    relative = proc.add(python, "python3", "main.py", cwd=str(Path(game).parent))
    assert identify("x", relative, UID, proc=proc.root).identity == game


def test_an_installed_script_is_known(proc, python, mine):
    doc = mine("homework.py")
    for args in ([SYSTEM], ["-Es", SYSTEM, doc]):
        got = identify("x", proc.add(python, "python3", *args), UID, proc=proc.root)
        assert (got.identity, got.installed) == (SYSTEM, True), args


def test_a_script_cannot_borrow_the_name_of_an_installed_one(proc, python, mine, tmp_path):
    def look(*args: str, exe: str = python, **kw):
        return identify("x", proc.add(exe, *args, **kw), UID, proc=proc.root)

    for args in (["-c", "code", SYSTEM], ["-Ic", "code", SYSTEM], ["-m", "game", SYSTEM]):
        assert look("python3", *args).identity == "window:x", args
    # The value of a flag, then the program.
    game = mine("g.py")
    assert look("python3", "-W", SYSTEM, game).identity == game
    # A program of the child's that is only called python.
    fake = mine("python3")
    got = look("python3", SYSTEM, exe=fake)
    assert (got.identity, got.installed) == (fake, False)
    # A link that was put there after the start, and a folder changed later.
    link = tmp_path / "home" / "link.py"
    link.symlink_to(SYSTEM)
    assert not look("python3", str(link)).installed
    assert not look("python3", "env", cwd="/usr/bin").installed
    # The script is gone; what follows it does not count.
    assert look("python3", f"{tmp_path}/gone.py", SYSTEM).identity == f"{tmp_path}/gone.py"


def test_an_unknown_flag_proves_nothing(proc, mine, python, monkeypatch):
    def look(exe: str, *args: str):
        return identify("x", proc.add(exe, exe, *args), UID, proc=proc.root)

    monkeypatch.setattr(
        "familymon.capture.programs.runner", lambda p: "ld-linux" if p == SYSTEM else None
    )
    game = mine("game")
    assert look(SYSTEM, "--inhibit-rpath", "/etc/hostname", game).identity == "window:x"
    assert look(SYSTEM, "--library-path", "/usr/lib", game).identity == game
    monkeypatch.undo()
    assert look(python, "--check-hash-based-pycs", SYSTEM, game).identity == "window:x"
    for path in ("/proc/self/fd/3", "/dev/fd/3", "/proc/self/exe"):
        assert not look(python, path).installed, path


def test_a_runner_that_runs_a_runner(proc, mine, python, monkeypatch):
    def look(*args: str):
        return identify("x", proc.add(python, "python3", *args), UID, proc=proc.root)

    game = mine("game.py")
    assert look(python, game).identity == game
    monkeypatch.setattr("familymon.capture.programs._installed_script", lambda p, _: p == SYSTEM)
    names = {SYSTEM: "python", python: "ld-linux"}
    monkeypatch.setattr("familymon.capture.programs.runner", names.get)
    assert look(SYSTEM, game).run_by == "python"
    monkeypatch.undo()
    assert look(python, "-u", python, game).identity == game
    assert look(python, python, SYSTEM).installed
    for args in ([python], [python, "-c", "game"], [python] * 50 + [game]):
        assert look(*args).identity == "window:x", args


def test_an_installed_script_may_be_called_like_a_runner(proc, mine, python, monkeypatch):
    monkeypatch.setattr(
        "familymon.capture.programs.runner", lambda p: "python" if p != SYSTEM else "qemu"
    )
    monkeypatch.setattr("familymon.capture.programs._read", _as_script)
    args = [python, "python3", SYSTEM, mine("homework.lua")]
    assert identify("x", proc.add(*args), UID, proc=proc.root).installed


def _as_script(path: Path, limit: int) -> bytes:
    if str(path).endswith(SYSTEM):
        return b"#!/usr"
    return path.read_bytes()[:limit] if path.exists() else b""


def test_java_needs_everything_installed(proc, mine, monkeypatch, tmp_path):
    classes = Path(mine("classes/Main.class")).parent
    agent = mine("agent.jar")

    def look(*args: str):
        monkeypatch.setattr("familymon.capture.programs.runner", lambda _: "java")
        return identify("x", proc.add(SYSTEM, "java", *args), UID, proc=proc.root)

    assert look("-jar", SYSTEM).installed
    assert look("-cp", f"{SYSTEM}:/usr/share/java/is-not-there.jar", "Main").installed
    got = look("-cp", str(classes), "Main", "/etc/hostname")
    assert (got.identity, got.installed) == (str(classes), False)
    assert look(f"-javaagent:{agent}=x", "-jar", SYSTEM).identity == agent
    assert look("-cp", f"{SYSTEM}:{tmp_path}/gone.jar", "Main").identity == f"{tmp_path}/gone.jar"
    for args in (["Main", SYSTEM], ["@file", "-jar", SYSTEM], ["--new", "-jar", "-jar", SYSTEM]):
        assert not look(*args).installed, args


def test_a_virtual_machine_is_never_installed(proc, mine, monkeypatch):
    monkeypatch.setattr("familymon.capture.programs.runner", lambda _: "qemu")
    disk = mine("vm.qcow2")
    args = ["qemu", "-bios", SYSTEM, "-drive", f"file={disk},format=qcow2"]
    assert identify("x", proc.add(SYSTEM, *args), UID, proc=proc.root).identity == disk
    assert identify("x", proc.add(SYSTEM, *args[:3]), UID, proc=proc.root).identity == "window:x"


def test_java_and_wine(proc, mine, tmp_path):
    jar, exe = mine("m/game.jar"), mine("m/Game.exe")
    java, wine = mine("bin/java"), mine("bin/wine64-preloader")

    def look(*args: str):
        return identify("x", proc.add(*args), UID, proc=proc.root)

    assert look(java, "java", "-Xmx2G", "-jar", jar).identity == jar
    assert look(java, "java", "-cp", f"{SYSTEM}:{jar}", "Main").identity == jar
    windows = "Z:" + exe.replace("/", "\\")
    assert look(wine, windows, "-full").identity == exe
    assert look(wine, "C:\\Games\\Fun.exe").identity == "/C:\\Games\\Fun.exe"
    assert look(wine, "C:\\Games\\Fun.exe").run_by == "wine"
    assert look(wine, "wine", "start", exe).identity == exe


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/usr/bin/python3.14", "python"),
        ("/opt/java/bin/java", "java"),
        ("/x/wine64-preloader", "wine"),
        ("/usr/bin/qemu-system-x86_64", "qemu"),
        ("/home/kid/javelin", None),
        ("/home/kid/lovely", None),
        ("/home/kid/sonic", None),
    ],
)
def test_runner(path, expected):
    assert runner(path) == expected


# ---- when the parent is asked ----------------------------------------------------


def _ticks(w: ProgramWatch, shot: CaptureResult, n: int, start: datetime = AT, **kw) -> list[dict]:
    asked = []
    for i in range(n):
        asked += w.look(shot, start + timedelta(minutes=i), **kw).asked
    return asked


def test_one_question_after_five_minutes(watch, proc, mine, tmp_path):
    file = mine("sonic/game_linux")
    shot = _shot(_win(proc.add(file), "game_linux"))
    w = watch()
    assert _ticks(w, shot, 4) == []
    assert _ticks(w, shot, 30, AT + timedelta(minutes=4)) == [{"name": "game_linux", "file": file}]
    q = read_questions(tmp_path / "none.yaml", tmp_path / "seen.json", AT.date())
    assert q["open"][0]["seconds_today"] == 34 * 60 and q["more"] == 0


def test_minutes_start_anew_each_day_but_a_question_stays(watch, proc, mine, tmp_path):
    w = watch()
    a, b = (_shot(_win(proc.add(mine(n)), n)) for n in ("a", "b"))
    _ticks(w, a, 4)
    _ticks(w, b, 5)
    morning = AT + timedelta(days=1)
    assert _ticks(w, a, 4, morning) == []
    q = read_questions(tmp_path / "none.yaml", tmp_path / "seen.json", morning.date())
    assert [(p["name"], p["seconds_today"]) for p in q["open"]] == [("b", 0)]


def test_a_game_beside_or_behind_the_browser(watch, proc, mine):
    browser = _win(proc.add(SYSTEM), "google-chrome", stack=2)
    beside = _win(proc.add(mine("g1")), "g1", x=900, active=False, stack=1)
    behind = _win(proc.add(mine("g2")), "g2", width=400, height=300, active=False, stack=1)
    small = _win(proc.add(mine("g3")), "g3", x=900, active=False, stack=1, minimized=True)
    names = [q["name"] for q in _ticks(watch(), _shot(browser, beside, behind, small), 6)]
    assert names == ["g1"]


def test_the_window_class_of_the_file_manager_helps_nothing(watch, proc, mine):
    file = mine("game")
    shot = _shot(_win(proc.add(file), "org.kde.dolphin"))
    assert _ticks(watch(), shot, 5) == [{"name": "org.kde.dolphin", "file": file}]


def test_a_locked_screen_counts_nothing(watch, proc, mine):
    shot = _shot(_win(proc.add(mine("game"))))
    assert _ticks(watch(), shot, 10, away=True) == []


def test_known_programs_ask_nothing(watch, proc, mine, tmp_path):
    lib = GameLibrary(
        frozenset({f"{tmp_path}/home/steam/common/"}), frozenset({"curated"}), frozenset()
    )
    known = Known(
        Programs((Answer(f"{tmp_path}/home/fine/", FINE), Answer(mine("g"), GAME))),
        (Mask(".*OldGame.*"),),
    )
    w = watch(known)
    for file, wm_class, game in (
        (mine("fine/tool"), "tool", False),
        (mine("g"), "g", True),
        (mine("OldGame"), "x", True),
    ):
        shot = _shot(_win(proc.add(file), wm_class))
        assert _ticks(w, shot, 6, gamelib=lib) == [], file
        assert w.look(shot, AT, gamelib=lib).game_running is game, file


def test_a_steam_game_under_proton_is_known(watch, proc, mine, tmp_path):
    lib = GameLibrary(frozenset({"/home/kid/steamapps/common/MK10"}), frozenset(), frozenset())
    for line in ("S:\\common\\MK10\\game.exe", "Z:\\home\\kid\\steamapps\\common\\MK10\\a.exe"):
        shot = _shot(_win(proc.add(mine("proton/wine64"), line), "steam_app_1"))
        assert _ticks(watch(), shot, 6, gamelib=lib) == []
        look = watch().look(shot, AT, gamelib=lib)
        assert look.game_running and look.game_by is None


def test_only_steams_own_place_is_steam(watch, proc, mine, tmp_path):
    (tmp_path / "home/.local/share/Steam/steamapps").mkdir(parents=True)
    client = mine(".local/share/Steam/ubuntu12_64/steamwebhelper")
    assert _ticks(watch(), _shot(_win(proc.add(client), "steam")), 6) == []
    for fake in ("steam/linux/steam", "x/ubuntu12_32/steam"):
        file = mine(fake)
        assert _ticks(watch(), _shot(_win(proc.add(file), "steam")), 6)[0]["file"] == file


def test_a_word_on_the_command_line_ends_no_question(watch, proc, mine):
    file = mine("sonic")
    shot = _shot(_win(proc.add(file, "./sonic", "discord", "chrome"), "sonic"))
    assert _ticks(watch(), shot, 6) == [{"name": "sonic", "file": file}]


def test_a_program_that_became_known_is_asked_about_no_more(watch, proc, mine, tmp_path):
    file = mine("steamapps/common/New/game")
    shot = _shot(_win(proc.add(file)))
    _ticks(watch(), shot, 6)
    lib = GameLibrary(frozenset({str(Path(file).parent)}), frozenset(), frozenset())
    watch().look(shot, AT, gamelib=lib)
    assert SeenPrograms.load(tmp_path / "seen.json").programs == {}


def test_who_charges_a_game_by_answer(watch, proc, mine, python):
    """timekpr, if its mask finds the program; else the recorder."""
    native, script = mine("native"), mine("g/main.py")
    known = Known(
        Programs(
            (
                Answer(native, GAME),
                Answer(script, GAME, run_by="python"),
                Answer("window:thing", GAME),
            )
        )
    )

    def by(*windows: WindowSnapshot) -> str | None:
        look = watch(known).look(_shot(*windows), AT)
        assert look.game_running
        return look.game_by

    proc.add(SYSTEM)
    nameless = _win(None, minimized=True)
    assert by(nameless) == "recorder"
    far = proc.add(python, "python3", "-X", "a=" + "x" * 600, script)
    assert by(_win(far)) == "recorder"
    near = proc.add(python, "python3", script)
    assert by(_win(near)) == "answer"
    # timekpr counts the other one already.
    assert by(nameless) == "answer"


def test_a_window_without_a_class_is_asked_about_by_its_file(watch, proc, mine, python):
    file = mine("sonic")
    shot = _shot(_win(proc.add(file), None))
    assert _ticks(watch(), shot, 6) == [{"name": "sonic", "file": file}]
    shot = _shot(_win(proc.add(python, "python3", "-c", "game"), None))
    assert _ticks(watch(), shot, 6) == [{"name": Path(python).name, "file": "window:?"}]
    assert _ticks(watch(), _shot(_win(None, None)), 6) == []


def test_the_name_of_a_known_game_ends_no_question(watch, proc, mine):
    """It is recorded as a game at once, but nobody charges it."""
    lib = GameLibrary(frozenset(), frozenset({"minecraft"}), frozenset({"lutris"}))
    for file, cls in ((mine("a"), "minecraft"), (mine("lutris"), "x")):
        shot = _shot(_win(proc.add(file), cls))
        assert _ticks(watch(), shot, 6, gamelib=lib) == [{"name": cls, "file": file}]
        assert watch().look(shot, AT, gamelib=lib).game_running


def test_fine_ends_what_a_name_says_but_not_what_timekpr_charges(watch, proc, mine):
    lib = GameLibrary(frozenset(), frozenset({"minecraft"}), frozenset())
    for file, game in ((mine("a"), False), (mine("OldGame"), True)):
        known = Known(Programs((Answer(file, FINE),)), (Mask(".*OldGame.*"),))
        look = watch(known).look(_shot(_win(proc.add(file), "minecraft")), AT, gamelib=lib)
        assert (look.game_running, look.game_by) == (game, None)
        assert look.result.active_window.no_game is not game


def test_a_fine_program_with_a_games_name_is_no_game_on_the_timeline(tmp_path):
    """Nor does it cost game time when a browser is in front, and a browser
    game beside it is still charged."""
    apps = AppCategoryLookup()
    apps.add("minecraft", Category.GAMES)
    domains = DomainCategoryLookup()
    domains.add("play.example", Category.GAMES)
    classifier = HeuristicClassifier(apps, domains, BrandTitleLookup())
    sessions = make_session_factory(make_engine(tmp_path / "captures.db"))
    store = CapturePersistence(sessions, tmp_path, save_screenshots=False)
    for title, no_game in (("Homework", True), ("play.example", True), ("Homework", False)):
        browser = WindowSnapshot(wm_class="google-chrome", title=title, active=True)
        tool = WindowSnapshot(wm_class="minecraft", title="x", no_game=no_game)
        shot = _shot(browser).model_copy(update={"other_windows": (tool,)})
        store.write(shot, same_as_prev=False, phash=None)
    classify_unclassified(classifier, sessions)
    charged = find_chargeable_captures(sessions, since_id=0, today=AT.date())
    assert [cid for cid, _ in charged] == [2, 3]


def test_no_lesson_warning_about_a_fine_program(tmp_path):
    apps = AppCategoryLookup()
    apps.add("minecraft", Category.GAMES)
    classifier = HeuristicClassifier(apps, DomainCategoryLookup(), BrandTitleLookup())
    sessions = make_session_factory(make_engine(tmp_path / "captures.db"))
    store = CapturePersistence(sessions, tmp_path, save_screenshots=False)
    for no_game in (True, False):
        tool = WindowSnapshot(wm_class="minecraft", title="x", active=True, no_game=no_game)
        store.write(_shot(tool), same_as_prev=False, phash=None)
    classify_unclassified(classifier, sessions)
    rows = recent_rows(sessions, AT - timedelta(days=1), classifier)
    assert [cat == "games" for _, cat, _ in rows] == [False, True]


def test_fine_ends_an_installed_games_name_too(watch, proc):
    """Its name is on the list, but no mask of timekpr's finds it."""
    lib = GameLibrary(frozenset(), frozenset(), frozenset({Path(SYSTEM).name}))
    shot = _shot(_win(proc.add(SYSTEM)))
    fine = Known(Programs((Answer(SYSTEM, FINE),)))
    assert _ticks(watch(), shot, 6, gamelib=lib) == []
    assert watch().look(shot, AT, gamelib=lib).game_running
    assert not watch(fine).look(shot, AT, gamelib=lib).game_running


def test_a_mask_that_fits_only_the_sandbox_names_the_game_in_it(watch, proc, mine, tmp_path):
    """timekpr charges it, so nobody is asked and "fine" changes nothing."""
    game, other = mine("app/sober"), mine("tool")
    sandbox = proc.add("/usr/bin/env", "bwrap", "sober")
    pid = proc.add(game, parent=proc.add("/usr/bin/env", "sh", parent=sandbox))
    masks = (Mask(".*bwrap.*sober.*"),)
    assert _ticks(watch(Known(Programs(), masks)), _shot(_win(pid)), 6) == []
    known = Known(Programs((Answer(game, FINE), Answer(other, FINE))), masks)
    look = watch(known).look(_shot(_win(pid)), AT)
    assert look.game_running and not look.result.active_window.no_game
    # It says nothing about the file: what was collected about it stays.
    tool = _shot(_win(proc.add(other), "tool"))
    assert len(_ticks(watch(), tool, 6)) == 1
    inside = _shot(_win(proc.add(other, parent=sandbox), "tool"))
    assert _ticks(watch(Known(Programs(), masks)), inside, 2) == []
    assert other in SeenPrograms.load(tmp_path / "seen.json").programs
    # timekpr gives up on a wrapper whose command line is no text.
    (proc.root / str(sandbox) / "cmdline").write_bytes(b"bwrap\0sober\0\xff\0")
    assert not watch(Known(Programs(), masks)).look(inside, AT).game_running
    # Another program is not it, only because a game is running too.
    look = watch(known, counted=lambda: 1).look(_shot(_win(proc.add(other))), AT)
    assert not look.game_running and look.result.active_window.no_game


def test_what_timekpr_cannot_read_is_not_charged_by_it(watch, proc, mine):
    """Worked out here, when it does not say."""
    file = mine("sonic")
    known = Known(Programs((Answer(file, GAME),)))
    pid = proc.add(file)
    assert watch(known).look(_shot(_win(pid)), AT).game_by == "answer"
    (proc.root / str(pid) / "cmdline").write_bytes(b"sonic\0\xff\0")
    assert watch(known).look(_shot(_win(pid)), AT).game_by == "recorder"


@pytest.mark.parametrize(("left", "says"), [(600, 0), (0, None)])
def test_timekpr_says_nothing_while_it_closes_the_games(monkeypatch, left, says):
    async def info(_user, _level):
        return {"ACTUAL_PLAYTIME_LEFT_DAY": left, "ACTUAL_ACTIVE_PLAYTIME_ACTIVITY_COUNT": 0}

    monkeypatch.setattr(timekpr_admin, "_fetch_user_info", info)
    assert timekpr_admin.games_counted("kid") == says


def test_timekpr_itself_says_whether_it_charges(watch, proc, mine):
    file = mine("sonic")
    shot = _shot(_win(proc.add(file)))
    known = Known(Programs((Answer(file, GAME),)))
    for count, by in ((0, "recorder"), (2, "answer"), (None, "answer")):
        assert watch(known, counted=lambda count=count: count).look(shot, AT).game_by == by


def test_a_game_called_python_cannot_borrow_an_answer(watch, proc, mine):
    script, fake = mine("homework.py"), mine("bin/python3")
    shot = _shot(_win(proc.add(fake, "python3", script), "x"))
    assert _ticks(watch(), shot, 6)[0]["file"] == script
    fine = Answer(script, FINE)
    w = watch(Known(Programs((fine,))))
    assert _ticks(w, shot, 6)[0]["file"] == fake
    both = Programs((fine, Answer(fake, GAME)))
    look = watch(Known(both)).look(shot, AT)
    window = look.result.active_window
    assert look.game_running and (window.exe, window.run_in) == (script, fake)
    cfg = WebBlockConfig(enabled=True, forbid_other_browsers=False, forbid_programs=both)
    assert forbidden_rule(ProcessInfo(1, UID, fake, "x", program=script), cfg, [])
    assert _ticks(watch(Known(Programs((fine, Answer(fake, FINE))))), shot, 6) == []


def test_an_answer_ends_the_question(watch, proc, mine, tmp_path):
    file = mine("game")
    shot = _shot(_win(proc.add(file)))
    _ticks(watch(), shot, 6)
    watch(Known(Programs((Answer(file, FINE),)))).look(shot, AT)
    assert SeenPrograms.load(tmp_path / "seen.json").programs == {}


def test_personal_time_counts_without_a_name(watch, proc, mine, tmp_path):
    shot = _shot(_win(proc.add(mine("secret")), "secret"))
    assert _ticks(watch(), shot, 5, personal_time=True) == [{"count": 1}]
    q = read_questions(tmp_path / "none.yaml", tmp_path / "seen.json", AT.date())
    assert q["open"][0]["name"] is None and q["open"][0]["file"] is None
    # Used openly later: then it has one.
    _ticks(watch(), shot, 1)
    q = read_questions(tmp_path / "none.yaml", tmp_path / "seen.json", AT.date())
    assert q["open"][0]["name"] == "secret"


def test_a_thousand_names_stay_a_short_list():
    seen = SeenPrograms()
    for i in range(1000):
        for _ in range(5):
            seen.count(f"/home/kid/{i}", "parent approved, this is fine", 60, AT)
    assert len(seen.programs) == MAX_SEEN + 1 and MANY in seen.programs
    q = open_questions(seen, Programs(), AT.date())
    assert len(q["open"]) == SHOWN and q["more"] == MAX_SEEN + 1 - SHOWN


def test_a_full_list_tells_no_name_from_personal_time(watch, proc, mine, tmp_path):
    seen = SeenPrograms()
    for i in range(MAX_SEEN):
        seen.count(f"/home/kid/{i}", "x", 1, AT)
    seen.count("/home/kid/more", "x", 1, AT)
    seen.save(tmp_path / "seen.json")
    shot = _shot(_win(proc.add(mine("secret")), "secret"))
    assert _ticks(watch(), shot, 6, personal_time=True) == [{"count": 1}]
    other = _shot(_win(proc.add(mine("b")), "b"))
    SeenPrograms.load(tmp_path / "seen.json")
    seen.save(tmp_path / "seen.json")
    assert _ticks(watch(), other, 6)[0]["file"] == MANY


def test_the_window_gets_its_file_and_the_probes_word_is_dropped(watch, proc, mine):
    file = mine("game")
    shot = _shot(_win(proc.add(file), exe="/usr/bin/kate"), _win(None, exe="/usr/bin/kate"))
    result = watch().look(shot, AT).result
    assert result.active_window.exe == file
    assert result.other_windows[0].exe == "window:thing"


def test_broken_answers_keep_the_earlier_ones(proc, mine, tmp_path):
    file = mine("game")
    answers = iter([Known(Programs((Answer(file, GAME),)))])

    def load() -> Known:
        try:
            return next(answers)
        except StopIteration:
            raise ValueError("broken") from None

    w = ProgramWatch(UID, load, tmp_path / "seen.json", proc=proc.root)
    shot = _shot(_win(proc.add(file)))
    assert [w.look(shot, AT).game_running for _ in range(3)] == [True] * 3


def test_a_damaged_list_starts_over(tmp_path):
    path = tmp_path / "seen.json"
    for text in ("{", "[]", '{"/x": {"no": 1}}', '{"/x": 3}'):
        path.write_text(text)
        assert SeenPrograms.load(path).programs == {}


# ---- the answers -----------------------------------------------------------------


def _timekpr(mask: str, exe: str, *args: str) -> bool:
    return Mask(mask).sees(exe, " ".join(args) or exe)


def test_a_mask_looks_where_timekpr_looks():
    assert Mask("game").sees("/x/game", "")
    assert Mask("game").sees("/x/y", "run /x/game -a")
    assert not Mask("game").sees("/x/mygame", "mygame")
    assert not Mask(".*game.*").sees("/x/y", "y" * 512 + "game")
    assert Mask("game (demo").sees("/x/game (demo", "")  # no pattern: taken as it is


def test_the_mask_is_exact():
    mask = Answer("/home/kid/Sonic 3 [A.I.R.]/game", GAME).pattern()
    assert not re.search(r"[\[\];^$]", mask)
    file = "/home/kid/Sonic 3 [A.I.R.]/game"
    assert _timekpr(mask, file, "./game", "-x")
    assert _timekpr(mask, f"{file} (deleted)", "./game")
    assert _timekpr(mask, "/usr/bin/x", file, "-x")
    assert not _timekpr(mask, f"{file}2", "./game2")
    assert not _timekpr(mask, "/usr/bin/dolphin", "dolphin", file)
    assert not _timekpr(mask, "/usr/bin/kate", "kate", f"file://{file}")


def test_the_mask_of_a_script():
    py = "/usr/bin/python3.14"
    mask = Answer("/home/kid/g/main.py", GAME, run_by="python").pattern()
    for args in (
        ["python3", "/home/kid/g/main.py"],
        ["python3", "-u", "g/main.py", "--full"],
        ["python3", "kid/g/main.py"],
        ["/usr/bin/python3", "./g/main.py"],
    ):
        assert _timekpr(mask, py, *args), args
    loader = "/usr/lib/ld-linux-x86-64.so.2"
    assert _timekpr(mask, loader, "ld-linux.so", "/usr/bin/python3", "/home/kid/g/main.py")
    chain = ["--library-path", "/usr/lib", "/usr/lib/ld-linux.so", "/usr/bin/python3"]
    assert _timekpr(mask, loader, "ld-linux.so", *chain, "/home/kid/g/main.py")
    # Any main.py can be started by its bare name; the recorder charges those.
    for args in (["python3", "/home/kid/school/main.py"], ["python3", "main.py"]):
        assert not _timekpr(mask, py, *args), args
    assert not _timekpr(mask, "/usr/bin/kate", "kate", "/home/kid/g/main.py")
    assert not _timekpr(mask, "/usr/bin/kate", "kate", "file:///home/kid/g/main.py")


def test_the_mask_of_java_and_wine():
    jar = Answer("/home/kid/g/a.jar", GAME, run_by="java").pattern()
    assert _timekpr(jar, "/usr/bin/java", "java", "-Xmx1G", "-jar", "/home/kid/g/a.jar")
    assert _timekpr(jar, "/usr/bin/java", "java", "-cp", "/x.jar:/home/kid/g/a.jar", "Main")
    exe = Answer("/home/kid/g/A.exe", GAME, run_by="wine").pattern()
    wine = "/usr/bin/wine64-preloader"
    assert _timekpr(exe, wine, "Z:\\home\\kid\\g\\A.exe", "-x")
    assert _timekpr(exe, "/usr/bin/wine", "wine", "g/A.exe")
    assert not _timekpr(exe, wine, "Z:\\home\\kid\\other\\A.exe")
    drive = Answer("/C:\\Games\\A.exe", GAME, run_by="wine").pattern()
    assert _timekpr(drive, wine, "C:\\Games\\A.exe")
    assert not _timekpr(drive, wine, "C:\\Tools\\A.exe")


def test_the_mask_of_a_folder():
    mask = Answer("/home/kid/g/", GAME).pattern()
    assert _timekpr(mask, "/home/kid/g/bin/x", "x")
    assert _timekpr(mask, "/usr/bin/python3", "python3", "/home/kid/g/main.py")
    assert _timekpr(mask, "/usr/bin/wine64", "Z:\\home\\kid\\g\\x.exe")
    assert _timekpr(mask, "/usr/bin/love", "love", "/home/kid/g/")
    assert not _timekpr(mask, "/home/kid/good/x", "x")
    assert not _timekpr(mask, "/usr/bin/kate", "kate", "/home/kid/g/notes.txt")


def test_the_answers_survive_the_file(tmp_path):
    path = tmp_path / "programs.yaml"
    both = Programs(
        (
            Answer("/home/kid/ü: [x]", GAME, "Ü", "2026-10-19", "python", False),
            Answer("window:thing", FINE),
        )
    )
    both.save(path)
    assert Programs.load(path) == both
    assert Programs.load(tmp_path / "none") == Programs()


@pytest.mark.parametrize(
    "text",
    [
        "a: 1",
        "- x",
        "- {file: /, is: game}",
        "- {file: x, is: game}",
        "- {file: /x, is: maybe}",
        "- {file: /x, is: game, colour: red}",
        "- {file: /x, is: game, close_in_school: 1}",
        "- {file: /x, is: game, run_by: '.*'}",
        "- [",
    ],
)
def test_answers_that_make_no_sense_are_refused(tmp_path, text):
    path = tmp_path / "programs.yaml"
    path.write_text(text)
    with pytest.raises(ValueError):
        Programs.load(path)


def test_what_is_fine_in_a_folder_of_games_costs_nothing():
    answers = Programs(
        (
            Answer("/home/kid/g/", GAME),
            Answer("/home/kid/g/tool", FINE),
            Answer("/home/kid/g/docs/", FINE),
        )
    )
    (activity,) = answers.activities()
    assert not re.search(r"[\[\];^$]", activity.mask)
    assert _timekpr(activity.mask, "/home/kid/g/game", "game")
    assert _timekpr(activity.mask, "/home/kid/g/tool2", "x")
    assert not _timekpr(activity.mask, "/home/kid/g/tool", "./tool", "-x")
    assert not _timekpr(activity.mask, "/usr/bin/python3", "python3", "/home/kid/g/tool", "x")
    assert not _timekpr(activity.mask, "/home/kid/g/docs/reader", "x")
    cfg = WebBlockConfig(enabled=True, forbid_other_browsers=False, forbid_programs=answers)
    assert forbidden_rule(ProcessInfo(1, UID, "/home/kid/g/game", "x"), cfg, [])
    assert forbidden_rule(ProcessInfo(1, UID, "/home/kid/g/tool", "x"), cfg, []) is None


def test_a_folder_that_is_run_as_a_program():
    assert Programs((Answer("/home/kid/g/", GAME),)).find("/home/kid/g").verdict == GAME


def test_the_nearest_answer_counts():
    p = Programs((Answer("/home/kid/g/", FINE), Answer("/home/kid/g/game", GAME)))
    assert p.find("/home/kid/g/game").verdict == GAME
    assert p.find("/home/kid/g/tool").verdict == FINE
    assert p.find("/home/kid/good") is None


def test_a_game_costs_game_time():
    answers = Programs((Answer("/home/kid/a", GAME, "A; [1]"), Answer("/home/kid/b", FINE)))
    policy = {"user": "kid", "games": {"enabled": True, "daily_limits": {"default": "1h"}}}
    policy |= {"allowed_hours": {"default": {"start": 7, "end": 21}}}
    policy |= {"daily_limits": {"default": "unlimited"}}
    got = build_settings(policy, frozenset(), answers.activities()).playtime_activities
    assert [a for a in got if "/home/kid/" in a.mask and a.description == "A. .1."]
    assert not any("/home/kid/b" in a.mask for a in got)


def test_school_time_closes_it_by_file_script_and_appimage():
    cfg = WebBlockConfig(
        enabled=True,
        forbid_other_browsers=False,
        forbid_programs=Programs((Answer("/home/kid/g", GAME, "My game"),)),
    )
    assert forbidden_rule(ProcessInfo(1, UID, "/home/kid/g", "g"), cfg, []) == "program:My game"
    script = ProcessInfo(1, UID, "/usr/bin/python3", "python3 g", program="/home/kid/g")
    assert forbidden_rule(script, cfg, [])
    left_open = Programs((Answer("/home/kid/g", GAME, close_in_school=False),))
    assert forbidden_rule(script, replace(cfg, forbid_programs=left_open), []) is None
    editor = ProcessInfo(1, UID, "/usr/bin/kate", "kate /home/kid/g", program="/usr/bin/kate")
    assert forbidden_rule(editor, cfg, []) is None


def test_closing_a_real_script(tmp_path):
    """Only what the test started is ever given to the sweep."""
    perl = shutil.which("perl")
    if not perl:
        pytest.skip("perl not available")
    script = tmp_path / "game.pl"
    script.write_text("$|=1; print 1; sleep 300")
    answers = Programs((Answer(str(script), GAME, "My game"),))
    cfg = WebBlockConfig(enabled=True, forbid_other_browsers=False, forbid_programs=answers)
    game = subprocess.Popen([perl, str(script)], stdout=subprocess.PIPE)
    other = subprocess.Popen([perl, "-e", "$|=1; print 1; sleep 300"], stdout=subprocess.PIPE)
    try:
        game.stdout.read(1)
        other.stdout.read(1)
        # Never the whole list: a real browser of the developer's can break a rule too.
        mine = {game.pid, other.pid}
        running = [p for p in scan_processes(os.getuid(), programs=True) if p.pid in mine]
        closed = close_forbidden(running, cfg, [])
        assert [(c.pid, c.name) for c in closed] == [(game.pid, "My game")]
        assert other.poll() is None
    finally:
        for p in (game, other):
            p.kill()
            p.wait(timeout=5)
            p.stdout.close()


# ---- operations, commands, pages ---------------------------------------------------


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    state = tmp_path / "state"
    state.mkdir()
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(state))
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("FAMILYMON_USER", raising=False)
    return state


def _ask(state: Path, file: str, name: str = "game", *, personal_time: bool = False) -> None:
    seen = SeenPrograms.load(state / "programs_seen.json")
    now = datetime.now()
    for _ in range(5):
        seen.count(file, name, 60, now, personal_time=personal_time)
    seen.save(state / "programs_seen.json")


def _capture(s, exe: str, at: datetime, **kw) -> Capture:
    row = Capture(
        captured_at=at,
        active_wm_class="x",
        active_exe=exe,
        windows=kw.pop("windows", []),
        same_as_prev=False,
        **kw,
    )
    row.classification = Classification(
        category="unknown", confidence=0.1, source="heuristic", created_at=at
    )
    s.add(row)
    return row


def test_mark_says_what_it_does_and_dry_run_does_nothing(state):
    _ask(state, "/home/kid/g/game")
    r = ops.program_mark("/home/kid/g/game", GAME, dry_run=True)
    assert r["dry_run"] and any("game time" in e for e in r["effects"])
    assert not (state / "programs.yaml").exists()
    ops.program_mark("/home/kid/g/game", GAME)
    got = ops.programs_list()
    assert got["open"] == [] and got["answers"][0]["name"] == "game"
    ops.program_forget("/home/kid/g/game")
    assert ops.programs_list()["answers"] == []
    with pytest.raises(ops.OpsError):
        ops.program_forget("/home/kid/g/game")


def test_a_program_of_personal_time_can_be_answered_without_its_name(state):
    _ask(state, "/home/kid/secret", "secret", personal_time=True)
    (q,) = ops.programs_list()["open"]
    assert q["name"] is None and q["file"].startswith("hidden:")
    run = CliRunner().invoke(main, ["programs", "list"]).output
    assert q["file"] in run and "secret" not in run
    for dry in (True, False):
        r = ops.program_mark(q["file"], GAME, dry_run=dry)
        assert r["file"] == q["file"] and "secret" not in json.dumps(r)
    got = ops.programs_list()
    assert got["open"] == [] and "secret" not in json.dumps(got)
    # Changed and taken back in the same way, when the question is gone.
    (state / "programs_seen.json").unlink()
    ops.program_mark(q["file"], FINE)
    assert Programs.load(state / "programs.yaml").find("/home/kid/secret").verdict == FINE
    ops.program_forget(q["file"])
    assert ops.programs_list()["answers"] == []
    with pytest.raises(ops.OpsError):
        ops.program_mark("hidden:00000000", FINE)


def test_many_programs_are_one_question_only_without_room():
    seen = SeenPrograms()
    for i in range(MAX_SEEN + 1):
        for _ in range(5):
            seen.count(f"/home/kid/{i}", "x", 60, AT)
    seen.tidy(Programs(), AT.date())
    assert seen.programs[MANY].asked
    assert seen.tidy(Programs((Answer("/home/kid/7", FINE),)), AT.date())
    assert MANY not in seen.programs and len(seen.programs) == MAX_SEEN - 1


def test_a_game_in_a_folder_for_everybody_can_be_marked(state):
    ops.program_mark("/var/tmp/sonic/game", GAME)
    with pytest.raises(ops.OpsError, match="more than one"):
        ops.program_mark("/var/tmp/", GAME)
    # As the child's own sandbox shows it.
    _ask(state, "/usr/bin/strange-game")
    effects = ops.program_mark("/usr/bin/strange-game", GAME)["effects"]
    assert any("same path" in e for e in effects)
    # The recorder drops a question that has its answer; it can be changed still.
    (state / "programs_seen.json").unlink()
    ops.program_mark("/usr/bin/strange-game", FINE)
    ops.program_mark("/usr/bin/strange-game", GAME)


def test_fine_opens_no_way_to_call_the_system_a_game(state):
    for verdict in (FINE, GAME):
        with pytest.raises(ops.OpsError, match="belongs to the system"):
            ops.program_mark("/usr/bin/bash", verdict)


def test_answers_at_the_same_moment_are_all_kept(state):
    files = [f"/home/kid/g{i}" for i in range(12)]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda f: ops.program_mark(f, GAME), files))
    assert {a.file for a in Programs.load(state / "programs.yaml").answers} == set(files)


def test_a_quote_does_not_cut_the_mask():
    """timekpr takes `("` for the start of a description."""
    activity = Answer('/home/kid/Sonic ("beta")/game', GAME, 'Sonic ("x")').as_activity()
    assert '"' not in activity.as_cli()
    assert _timekpr(activity.mask, '/home/kid/Sonic ("beta")/game', "x")


def test_many_programs_have_no_answer_in_common(state):
    _ask(state, MANY, "many", personal_time=True)
    with pytest.raises(ops.OpsError, match="in common"):
        ops.program_mark(ops.programs_list()["open"][0]["file"], FINE)


def test_a_folder_can_be_the_program(state, tmp_path):
    game = tmp_path / "home" / "game"
    game.mkdir(parents=True)
    _ask(state, str(game))
    ops.program_mark(str(game), GAME)
    assert ops.programs_list()["open"] == []


def test_a_changed_answer_keeps_how_it_runs(state):
    seen = SeenPrograms()
    for _ in range(5):
        seen.count("/home/kid/g/game", "Fun", 60, datetime.now(), run_by="python")
    seen.save(state / "programs_seen.json")
    ops.program_mark("/home/kid/g/game", GAME)
    (state / "programs_seen.json").unlink()
    assert ops.program_mark("/home/kid/g/game", GAME, close_in_school=False)["name"] == "Fun"
    (activity,) = Programs.load(state / "programs.yaml").activities()
    assert _timekpr(activity.mask, "/usr/bin/python3", "python3", "/home/kid/g/game")


def test_a_bad_mask_in_the_policy_hides_no_answer(state):
    Programs((Answer("/home/kid/g", GAME),)).save(state / "programs.yaml")
    text = (Path(ops.__file__).parent / "defaults/policy_example.yaml").read_text()
    policy = yaml.safe_load(text)
    policy["games"]["extra_masks"] = ["game (demo", "other"]
    bad = yaml.safe_dump(policy)
    (state / "policy.yaml").write_text(bad)
    known = ops.known_programs()
    assert known.answers.find("/home/kid/g") and len(known.game_masks) == 2
    assert not ops.validate_policy(bad)["ok"]
    (state / "policy.yaml").write_text("- no policy")
    assert ops.known_programs().answers.find("/home/kid/g")


def test_a_listed_game_that_timekpr_cannot_read_is_charged_by_the_recorder(watch, proc):
    """One argument that is no text, and timekpr gives up on it."""
    known = Known(Programs(), (Mask(f".*{SYSTEM}.*"),))
    pid = proc.add(SYSTEM)
    shot = _shot(_win(pid))
    assert watch(known).look(shot, AT).game_by is None
    (proc.root / str(pid) / "cmdline").write_bytes(b"game\0\xff\0")
    look = watch(known).look(shot, AT)
    assert look.game_running and look.game_by == "mask"


def test_an_answer_makes_no_browser_game_beside_it_free(state):
    sessions = make_session_factory(make_engine(state / "captures.db"))
    noon = datetime.combine(date.today(), time(12))
    with sessions() as s:
        row = _capture(s, "/opt/chrome", noon, windows=[{"exe": "/home/kid/tool"}])
        row.active_wm_class = "google-chrome"
        s.commit()
    ops.program_mark("/home/kid/tool", FINE)
    with sessions() as s:
        row = s.scalar(select(Capture))
        assert row.windows[0]["no_game"] and row.game_by is None


def test_forget_gives_todays_captures_their_name_back(state):
    sessions = make_session_factory(make_engine(state / "captures.db"))
    noon = datetime.combine(date.today(), time(12))
    with sessions() as s:
        _capture(s, "/home/kid/tool", noon)
        s.commit()

    def row() -> tuple:
        with sessions() as s:
            got = s.scalar(select(Capture))
            return (got.active_frame or {}).get("no_game"), got.classification is None

    ops.program_mark("/home/kid/tool", FINE)
    assert row() == (True, True)
    ops.program_forget("/home/kid/tool")
    assert row() == (False, True)
    # As the classifier names it now. Hours that are over cost nothing later.
    with sessions() as s:
        got = s.scalar(select(Capture))
        got.active_wm_class = "google-chrome"
        got.classification = Classification(
            category="games", confidence=0.9, source="heuristic", created_at=noon
        )
        s.commit()
    assert find_chargeable_captures(sessions, since_id=0, today=date.today()) == []


def test_mark_labels_today_anew_and_only_that_file(state):
    noon = datetime.combine(date.today(), datetime.min.time())
    sessions = make_session_factory(make_engine(state / "captures.db"))
    with sessions() as s:
        game = _capture(s, "/home/kid/game", noon)
        beside = _capture(s, "/usr/bin/x", noon, windows=[{"exe": "/home/kid/game"}])
        other = _capture(s, "/home/kid/game2", noon)
        old = _capture(s, "/home/kid/game", noon - timedelta(days=1))
        s.commit()
        ids = [game.id, beside.id, other.id, old.id]
    ops.program_mark("/home/kid/game", GAME)
    with sessions() as s:
        rows = [s.get(Capture, i) for i in ids]
        assert [r.game_running for r in rows] == [True, True, False, False]
        assert [r.classification is None for r in rows] == [True, True, False, False]
        assert len(s.scalars(select(Classification)).all()) == 2
        assert s.scalar(select(Event.kind)) == "program_marked"
        assert [r.game_by for r in rows] == ["later", "later", None, None]
        # Recorded after the answer, and a game that the library knows.
        _capture(s, "/home/kid/game", noon, game_running=True, game_by="recorder")
        _capture(s, "/home/kid/game", noon, game_running=True)
        s.commit()
    assert any("games no more" in e for e in ops.program_forget("/home/kid/game")["effects"])
    with sessions() as s:
        found = s.execute(select(Capture.game_running, Capture.game_by).order_by(Capture.id))
        assert found.all() == [(False, "later")] * 2 + [(False, None)] * 2 + [
            (False, "later"),
            (True, None),
        ]


@pytest.mark.parametrize(
    "file", ["/", "/usr/bin/", "/home/", "/usr/bin/bash", "game", "/usr/bin/python3", MANY]
)
def test_mark_refuses_what_is_far_more_than_a_game(state, file):
    with pytest.raises(ops.OpsError):
        ops.program_mark(file, GAME)
    assert not (state / "programs.yaml").exists()


def test_mark_refuses_the_childs_whole_home(state, monkeypatch, tmp_path):
    home = tmp_path / "kid"
    (home / ".local").mkdir(parents=True)
    (home / "g").mkdir()
    (state / "policy.yaml").write_text("user: kid\n")
    monkeypatch.setattr("pwd.getpwnam", lambda _: type("P", (), {"pw_dir": str(home)}))
    for folder in (home, home / ".local", home.parent):
        with pytest.raises(ops.OpsError, match="far more than one"):
            ops.program_mark(str(folder), FINE)
    assert ops.program_mark(str(home / "g"), FINE)["file"] == f"{home}/g/"


def test_the_commands(state):
    _ask(state, "/home/kid/g")
    run = CliRunner().invoke
    assert "game, /home/kid/g (5m today)" in run(main, ["programs", "list"]).output
    done = run(main, ["programs", "mark", "/home/kid/g", "game", "--open-in-school"])
    assert done.exit_code == 0 and "stays open in school time" in done.output
    assert json.loads(run(main, ["programs", "list", "--json"]).output)["open"] == []
    assert run(main, ["programs", "forget", "/home/kid/g"]).exit_code == 0
    assert run(main, ["programs", "forget", "/home/kid/g"]).exit_code != 0


def test_the_dashboard_shows_the_question(state):
    from familymon.dashboard.app import create_app

    sessions = make_session_factory(make_engine(state / "captures.db"))
    client = TestClient(create_app(session_factory=sessions, user="parent", pwd="pw"))
    auth = ("parent", "pw")
    assert "New program" not in client.get("/", auth=auth).text
    _ask(state, "/home/kid/<b>g</b>", "<i>approved</i>")
    _ask(state, "/home/kid/hidden", "hidden", personal_time=True)
    page = client.get("/", auth=auth).text
    assert "&lt;i&gt;approved" in page and "<i>approved" not in page
    assert "hidden" not in page.split("<body>")[1].split('class="routine"')[0]
    got = client.get("/api/state", auth=auth).json()["programs"]
    assert {p["name"] for p in got["open"]} == {"<i>approved</i>", None}
