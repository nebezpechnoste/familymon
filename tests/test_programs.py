"""Unrecognised programs: which file is behind a window, when the parent is
asked, and what an answer changes (capture/programs.py, policy/programs.py).

Processes are folders made by the test in the shape of /proc; what belongs to
root is this computer's own /usr/bin."""

import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from sqlalchemy import select

from familymon import ops
from familymon.capture.backend import CaptureResult, WindowSnapshot
from familymon.capture.games import GameLibrary
from familymon.capture.programs import Known, ProgramWatch, identify
from familymon.cli import main
from familymon.policy.enforcement import build_settings
from familymon.policy.programs import (
    FINE,
    GAME,
    MANY,
    MAX_SEEN,
    SHOWN,
    Answer,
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

    def add(self, exe: str, *args: str, uid: int = UID, cwd="/", env=(), mounts="") -> int:
        self.next += 1
        p = self.root / str(self.next)
        p.mkdir(parents=True)
        (p / "status").write_text(f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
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
            UID, lambda: known or Known(), tmp_path / "seen.json", proc=proc.root, **kw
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
    other = "40 1 0:9999 / /mnt rw - fuse.portal portal rw\n"
    assert identify("x", proc.add(SYSTEM, mounts=other), UID, proc=proc.root).installed


def test_a_process_of_somebody_else_says_nothing(proc):
    got = identify("old", proc.add(SYSTEM, uid=0), UID, proc=proc.root)
    assert (got.identity, got.installed) == ("window:old", False)
    for pid in (None, 0, -1, 99999):
        assert identify("old", pid, UID, proc=proc.root).identity == "window:old"


def test_an_appimage_is_named_by_its_own_file(proc, mine, tmp_path):
    image = mine("Game.AppImage")
    inside = mine("mount_xyz/game")
    got = identify("g", proc.add(inside, env=[f"APPIMAGE={image}"]), UID, proc=proc.root)
    assert got.identity == image and not got.installed
    gone = proc.add(inside, env=[f"APPIMAGE={tmp_path}/none"])
    assert identify("g", gone, UID, proc=proc.root).identity == inside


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
    masks = (re.compile(r".*oldgame.*", re.IGNORECASE),)
    known = Known(
        Programs((Answer(f"{tmp_path}/home/fine/", FINE), Answer(mine("g"), GAME))),
        masks,
        (re.compile(".*discord.*"),),
    )
    w = watch(known)
    for file, wm_class, game in (
        (mine("fine/tool"), "tool", False),
        (mine("g"), "g", True),
        (mine("OldGame"), "x", True),
        (mine("discord"), "x", False),
        (mine("any"), "curated", True),
        (mine(".local/share/Steam/ubuntu12_64/steamwebhelper"), "steam", False),
    ):
        shot = _shot(_win(proc.add(file), wm_class))
        assert _ticks(w, shot, 6, gamelib=lib) == [], file
        assert w.look(shot, AT, gamelib=lib).game_running is game, file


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
    """As timekpr-next 0.5 looks for a mask: three ways, in the path and in the
    command line, which it cuts at 512 characters."""
    texts = (exe, " ".join([*args, ""])[:512] if args else exe)
    forms = (rf"^{mask}$", rf"[/\\]{mask}$", rf"[/\\]{mask} ")
    return any(re.compile(f).search(t) for f in forms for t in texts)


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
        ["python3", "-u", "main.py", "--full"],
        ["python3", "g/main.py"],
        ["/usr/bin/python3", "./main.py"],
    ):
        assert _timekpr(mask, py, *args), args
    for args in (["python3", "/home/kid/school/main.py"], ["python3", "domain.py"]):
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
    assert _timekpr(exe, "/usr/bin/wine", "wine", "A.exe")
    assert not _timekpr(exe, wine, "Z:\\home\\kid\\other\\A.exe")
    drive = Answer("/C:\\Games\\A.exe", GAME, run_by="wine").pattern()
    assert _timekpr(drive, wine, "C:\\Games\\A.exe")
    assert not _timekpr(drive, wine, "C:\\Tools\\A.exe")


def test_the_mask_of_a_folder():
    mask = Answer("/home/kid/g/", GAME).pattern()
    assert _timekpr(mask, "/home/kid/g/bin/x", "x")
    assert _timekpr(mask, "/usr/bin/python3", "python3", "/home/kid/g/main.py")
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
        forbid_programs=(Answer("/home/kid/g", GAME, "My game"),),
    )
    assert forbidden_rule(ProcessInfo(1, UID, "/home/kid/g", "g"), cfg, []) == "program:My game"
    script = ProcessInfo(1, UID, "/usr/bin/python3", "python3 g", program="/home/kid/g")
    assert forbidden_rule(script, cfg, [])
    editor = ProcessInfo(1, UID, "/usr/bin/kate", "kate /home/kid/g", program="/usr/bin/kate")
    assert forbidden_rule(editor, cfg, []) is None


def test_closing_a_real_script(tmp_path):
    """Only what the test started: the answer names a file in tmp_path."""
    perl = shutil.which("perl")
    if not perl:
        pytest.skip("perl not available")
    script = tmp_path / "game.pl"
    script.write_text("$|=1; print 1; sleep 300")
    answer = Answer(str(script), GAME, "My game")
    cfg = WebBlockConfig(enabled=True, forbid_other_browsers=False, forbid_programs=(answer,))
    game = subprocess.Popen([perl, str(script)], stdout=subprocess.PIPE)
    other = subprocess.Popen([perl, "-e", "$|=1; print 1; sleep 300"], stdout=subprocess.PIPE)
    try:
        game.stdout.read(1)
        other.stdout.read(1)
        closed = close_forbidden(scan_processes(os.getuid(), programs=True), cfg, [])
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
    ops.program_mark(q["file"], FINE)
    assert ops.programs_list()["open"] == []
    with pytest.raises(ops.OpsError):
        ops.program_mark("hidden:00000000", FINE)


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
