"""familymon in a real KDE session, from end to end. Only for the test laptop of scripts/vm/vm.sh.

It runs there as root with familymon's own Python, while the child `kid` is logged in, and changes
the clock, the rules and the session as it likes. docs/develop/test-vm.md says what it covers and
what it does not.
"""

import json
import os
import pwd
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

HOST = "kid-laptop"
STATE = Path("/var/lib/familymon")
CHROME_POLICY = Path("/etc/opt/chrome/policies/managed/familymon.json")
MONDAY = os.environ.get("MONDAY", "")  # The next one, from vm.sh.
PASSWORD = "only-for-the-test-laptop"
CHAT, PLAIN = (255, 0, 255), (0, 200, 0)  # What the two pretend windows show.

POLICY = """
user: kid
lockout: lock
allowed_hours: {default: {start: 7, end: 21}}
daily_limits: {default: unlimited}
games: {enabled: true, daily_limits: {default: 1h}}
web_block:
  enabled: true
  categories: [messaging, social, games]
  forbid_other_browsers: true
todo: {enabled: true}
"""
SCHEDULE = """
timezone: Europe/Berlin
blocks:
  - {day: Monday, start: "09:00", end: "11:00", subject: Maths, category: school, notify: true}
"""

failed: list[str] = []


def sh(*argv: str, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=90)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(argv)}: {done.returncode}: {done.stderr or done.stdout}")
    return done.stdout


def ctl(*argv: str, **more: bool) -> str:
    return sh("familymonctl", *argv, **more)


def as_kid(*argv: str) -> list[str]:
    uid = pwd.getpwnam("kid").pw_uid
    run = f"/run/user/{uid}"
    env = [
        f"XDG_RUNTIME_DIR={run}",
        f"DBUS_SESSION_BUS_ADDRESS=unix:path={run}/bus",
        "WAYLAND_DISPLAY=wayland-0",
    ]
    return ["runuser", "-u", "kid", "--", "env", "-C", "/home/kid", "HOME=/home/kid", *env, *argv]


def in_session(*argv: str) -> None:
    """A program in the child's session, as if started from the menu."""
    sh(
        *as_kid(
            "systemd-run",
            "--user",
            "--collect",
            "--quiet",
            "--setenv=WAYLAND_DISPLAY=wayland-0",
            *argv,
        )
    )


def pretend(unit: str, path: str) -> None:
    """A program of the child's that does nothing, under any name. (A copy of `sleep` would not run:
    in Ubuntu it is one of many names of a single program.)"""
    sh("runuser", "-u", "kid", "--", "install", "-D", "/usr/bin/bash", path)
    in_session(f"--unit={unit}", path, "-c", "sleep 3000; true")


def clock(text: str) -> None:
    # timekpr takes its pause from this clock: set back while it looks at the
    # users, it sleeps for hours, and neither charges nor closes anything.
    back = int(sh("date", "-d", text, "+%s")) < time.time()
    if back:
        sh("systemctl", "stop", "timekpr")
    sh("date", "-s", text)
    if back:
        sh("systemctl", "start", "timekpr")
        if not eventually(lambda: "kid" in sh("timekpra", "--userlist", check=False)):
            raise RuntimeError("timekpr does not answer after its restart")


def eventually(what: Callable[[], object], seconds: float = 20) -> object:
    until = time.monotonic() + seconds
    while not (got := what()) and time.monotonic() < until:
        time.sleep(0.5)
    return got


def expect(name: str, good: object, detail: object = "") -> None:
    print(f"{'ok  ' if good else 'FAIL'} {name}{'' if good else f'  [{detail}]'}", flush=True)
    if not good:
        failed.append(name)


def rows(sql: str, *args: object) -> list[sqlite3.Row]:
    db = sqlite3.connect(f"file:{STATE / 'captures.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        return db.execute(sql, args).fetchall()
    finally:
        db.close()


def newest() -> int:
    return rows("select coalesce(max(id), 0) as n from capture")[0]["n"]


def shows(row: sqlite3.Row, text: str) -> bool:
    """The active window has columns of its own, the others are a list."""
    windows = [w["title"] or "" for w in json.loads(row["windows"])]
    return any(text in title for title in (row["active_title"] or "", *windows))


def capture_after(
    last: int, wanted: Callable[[sqlite3.Row], bool] = lambda _: True
) -> sqlite3.Row | None:
    def look() -> sqlite3.Row | None:
        got = rows("select * from capture where id > ? order by id desc", last)
        return next((row for row in got if wanted(row)), None)

    return eventually(look, 30)  # type: ignore[return-value]


def locked() -> bool:
    answer = sh(
        *as_kid(
            "busctl",
            "--user",
            "call",
            "org.kde.KWin",
            "/ScreenSaver",
            "org.freedesktop.ScreenSaver",
            "GetActive",
        ),
        check=False,
    )
    return answer.strip() == "b true"


def unlock() -> None:
    sh("loginctl", "unlock-sessions")
    eventually(lambda: not locked(), 10)


def running(user: str, name: str) -> bool:
    return bool(sh("pgrep", "-u", user, "-f", name, check=False).strip())


def phone() -> None:
    """A second device: the dashboard takes no button press from the laptop itself."""
    if "phone" in sh("ip", "netns", "list"):
        return
    sh("ip", "netns", "add", "phone")
    sh("ip", "link", "add", "to-phone", "type", "veth", "peer", "name", "eth0", "netns", "phone")
    sh("ip", "address", "add", "192.0.2.1/24", "dev", "to-phone")
    sh("ip", "link", "set", "to-phone", "up")
    sh("ip", "-n", "phone", "address", "add", "192.0.2.2/24", "dev", "eth0")
    sh("ip", "-n", "phone", "link", "set", "eth0", "up")


def ask(path: str, *form: str, password: str = PASSWORD) -> tuple[int, dict]:
    """The dashboard as the app asks it, from the phone. Its certificate is its own: not checked."""
    curl = ["curl", "-sk", "--max-time", "30", "-u", f"parent:{password}", "-w", "\n%{http_code}"]
    head = ["-H", "Accept: application/json", "-H", "Origin: https://192.0.2.1"]
    fields = [part for field in form for part in ("--data-urlencode", field)]
    got = sh("ip", "netns", "exec", "phone", *curl, *head, *fields, f"https://192.0.2.1{path}")
    body, _, code = got.rpartition("\n")
    return int(code), json.loads(body) if body.startswith("{") else {}


def blocked_sites() -> list[str]:
    return (
        json.loads(CHROME_POLICY.read_text()).get("URLBlocklist", [])
        if CHROME_POLICY.exists()
        else []
    )


def set_up() -> None:
    """Rules, timetable and dashboard as in the install guide, and a recording every few seconds."""
    sh("timedatectl", "set-ntp", "false")
    clock(f"{MONDAY} 08:30:00")
    Path("/tmp/policy.yaml").write_text(POLICY)
    ctl("policy", "validate", "/tmp/policy.yaml")
    ctl("policy", "set", "/tmp/policy.yaml")
    ctl("routine", "stop")
    for task in json.loads(ctl("todo", "show", "--json"))["tasks"]:  # Of an earlier run.
        ctl("todo", "remove", task["id"], check=False)
    schedule = STATE / "schedule.yaml"
    schedule.write_text(SCHEDULE)
    sh("chown", "root:familymon", str(schedule))
    schedule.chmod(0o640)
    drop_in = Path("/etc/systemd/system/familymon-capture.service.d/test.conf")
    drop_in.parent.mkdir(exist_ok=True)
    drop_in.write_text("[Service]\nEnvironment=FAMILYMON_INTERVAL=4\n")
    env = Path("/etc/familymon/dashboard.env")
    env.touch(0o600)
    env.write_text(
        f"FAMILYMON_DASH_USER=parent\nFAMILYMON_DASH_PASS={PASSWORD}\n"
        "FAMILYMON_DASH_PORT=443\nFAMILYMON_DASH_BIND=0.0.0.0\nFAMILYMON_DASH_TLS=on\n"
    )
    sh("systemctl", "daemon-reload")
    sh("systemctl", "restart", "familymon-capture.service", "familymon-dashboard.service")
    ctl("enforce", "apply")


WINDOW = """
import sys, gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk
name, title, colour = sys.argv[1:]
GLib.set_prgname(name)
window = Gtk.Window(title=title)
window.set_default_size(500, 400)
window.override_background_color(Gtk.StateFlags.NORMAL, Gdk.RGBA(*map(float, colour.split(","))))
window.connect("destroy", Gtk.main_quit)
window.show_all()
Gtk.main()
"""


def window(unit: str, name: str, title: str, colour: tuple[int, int, int]) -> None:
    """A window of one colour that calls itself `name`, as the program of that name does."""
    code = ",".join(str(part / 255) for part in colour)
    in_session(f"--unit={unit}", "/usr/bin/python3", "-c", WINDOW, name, title, code)


def share(row: sqlite3.Row, colour: tuple[int, int, int]) -> float:
    """How much of the stored picture has this colour. Every pixel counts, for thin strips."""
    from PIL import Image

    with Image.open(row["screenshot_path"]) as picture:
        size = picture.width * picture.height
        colours = picture.convert("RGB").getcolors(size) or []
    near = (
        n for n, got in colours if all(abs(a - b) < 60 for a, b in zip(got, colour, strict=True))
    )
    return sum(near) / size


def check_units() -> None:
    bad = sh("systemctl", "list-units", "--failed", "--plain", "--no-legend", "familymon*").strip()
    expect("no familymon service has failed", not bad, bad)
    timers = sh("systemctl", "list-timers", "--no-legend", "familymon-*").splitlines()
    shipped = sh("systemctl", "list-unit-files", "--no-legend", "familymon-*.timer").splitlines()
    expect(
        "every timer is waiting for its next time",
        len(timers) == len(shipped) >= 7,
        (timers, shipped),
    )
    expect(
        "the time limits are those of the rules",
        json.loads(ctl("enforce", "plan", "--json"))["up_to_date"],
    )


def check_recording() -> None:
    window("plain", "org.example.paint", "Green picture", PLAIN)
    row = capture_after(newest(), lambda r: shows(r, "Green picture") and r["screenshot_path"])
    expect("a window is recorded with its title", row, "no capture with it")
    if row:
        expect("the picture shows it", share(row, PLAIN) > 0.02, share(row, PLAIN))
        expect(
            "a picture without a chat is not marked as blacked out", not row["screenshot_redacted"]
        )
    window("chat", "org.telegram.desktop", "Kid and a friend", CHAT)
    row = capture_after(newest(), lambda r: shows(r, "Kid and a friend"))
    expect("a chat is recognised", row and row["messaging_present"], row and dict(row))
    if row and row["screenshot_path"]:
        expect("nothing of the chat is in the picture", share(row, CHAT) == 0, share(row, CHAT))
        expect("the picture is marked as blacked out", row["screenshot_redacted"])
    elif row:
        expect("no picture was kept beside the chat", row["screenshot_skipped_reason"], dict(row))
    sh(*as_kid("systemctl", "--user", "stop", "plain", "chat"))
    ctl("classify")
    expect(
        "the recordings are sorted into categories", rows("select 1 from classification limit 1")
    )
    health = subprocess.run(["familymonctl", "health"], capture_output=True, text=True, timeout=30)
    expect(
        "health finds no private picture and no damage",
        health.returncode == 0,
        health.stdout + health.stderr,
    )


def check_chrome() -> None:
    """The real Chrome, with a chat open when the lesson begins."""
    clock(f"{MONDAY} 08:50:00")
    ctl("enforce", "web-block")
    flags = ("--no-first-run", "--password-store=basic", "--ozone-platform=wayland")
    in_session("--unit=chrome", "google-chrome-stable", *flags, "https://discord.com/")
    row = capture_after(newest(), lambda r: shows(r, "Discord"))
    expect("a chat is open in Chrome before the lesson", row)
    expect("and is recognised by its title", row and row["messaging_present"], row and dict(row))
    clock(f"{MONDAY} 09:10:00")
    ctl("enforce", "web-block")
    last = newest()
    row = capture_after(last, lambda r: shows(r, "discord.com — blocked during the lesson"))
    expect("the lesson replaces the open chat with the block page", row)
    sh(*as_kid("systemctl", "--user", "stop", "chrome"), check=False)


def check_lesson() -> None:
    clock(f"{MONDAY} 09:10:00")
    ctl("enforce", "web-block")
    expect(
        "a lesson blocks chats and games in Chrome",
        any("discord.com" in s for s in blocked_sites()),
        blocked_sites(),
    )
    # Any program with a browser's name will do.
    pretend("other-browser", "/home/kid/firefox/firefox")
    expect("another browser is open", eventually(lambda: running("kid", "firefox/firefox"), 5))
    ctl("enforce", "web-block")
    expect(
        "another browser is closed in a lesson",
        eventually(lambda: not running("kid", "firefox/firefox"), 15),
    )
    clock(f"{MONDAY} 11:30:00")
    ctl("enforce", "web-block")
    expect("after the lesson nothing is blocked", not blocked_sites(), blocked_sites())


def check_notice() -> None:
    def named(message: dict) -> bool:
        return message.get("member") == "Notify" and message.get("type") == "method_call"

    watch = subprocess.Popen(
        as_kid("busctl", "--user", "monitor", "--json=short", "org.freedesktop.Notifications"),
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip
    time.sleep(1.5)
    ctl("schedule", "notify-tick", "--test")
    time.sleep(1.5)
    sh("pkill", "-f", "busctl --user monitor", check=False)
    seen = watch.communicate(timeout=10)[0]
    calls = [m["payload"]["data"] for m in map(json.loads, seen.splitlines()) if named(m)]
    expect("a notice reaches the child's desktop", calls, seen[-300:])
    names = [(call[0], call[6].get("desktop-entry", {}).get("data")) for call in calls]
    expect("under familymon's own name", ("familymon", "familymon") in names, names)


def check_dashboard() -> None:
    phone()
    expect("the dashboard wants the password", ask("/api/state", password="wrong")[0] == 401)
    capture_after(newest())
    sh("systemctl", "start", "familymon-heartbeat.service")  # The clock has jumped since the last.
    code, state = ask("/api/state")
    expect(
        "the dashboard answers, with buttons",
        code == 200 and state["control"]["enabled"],
        (code, state),
    )
    expect(
        "it says that recording works",
        state.get("heartbeat", {}).get("status") == "ok",
        state.get("heartbeat"),
    )
    code, answer = ask("/routine", "routine=school")
    expect("the button School time is taken", answer.get("outcome") == "ok", (code, answer))
    expect("and blocks at once", eventually(blocked_sites, 15))
    ask("/routine", "routine=schedule")
    expect("back to the timetable opens again", eventually(lambda: not blocked_sites(), 15))


def check_list() -> None:
    phone()
    clock(f"{MONDAY} 10:30:00")  # After the lesson a new task would count from tomorrow.
    ctl("todo", "add", "Empty the dishwasher")
    clock(f"{MONDAY} 11:30:00")
    ctl("enforce", "web-block")
    expect("an open task keeps the day in school time", blocked_sites())
    with urllib.request.urlopen("http://127.0.0.1:8770/", timeout=20) as got:
        expect(
            "the child sees the task on the own page", "Empty the dishwasher" in got.read().decode()
        )
    tasks = ask("/api/state")[1]["todo"]["tasks"]
    task = next(t for t in tasks if t["title"] == "Empty the dishwasher" and t["state"] == "open")
    answer = ask("/todo", "todo=approve", f"task={task['id']}", f"day={MONDAY}")[1]
    expect("the parent approves it on the dashboard", answer.get("outcome") == "ok", answer)
    expect("the last approval opens the day", eventually(lambda: not blocked_sites(), 15))
    clock(f"{MONDAY} 10:30:00")
    ctl("todo", "add", "Water the plants")  # Holds the day, so that one more may count today.
    draft = ("title=Empty the bins", "every=", f"start={MONDAY}", f"day={MONDAY}")
    got = ask("/tasks", "do=try", *draft)[1].get("task_preview") or {}
    expect("the preview says that it counts today", got.get("first_count") == MONDAY, got)
    add = (f"task={got.get('id')}", f"counts_from={got.get('holds_from')}", "enforced=1")
    for _ in range(2):  # As when the first answer was lost.
        answer = ask("/tasks", "do=add", *draft, *add)[1]
        expect("the parent adds a task in own words", answer.get("outcome") == "ok", answer)
    tasks = [t for t in ask("/api/state")[1]["todo"]["tasks"] if t["state"] == "open"]
    titles = sorted(t["title"] for t in tasks)
    expect("it is there once", titles == ["Empty the bins", "Water the plants"], titles)
    clock(f"{MONDAY} 11:30:00")
    ctl("enforce", "web-block")
    expect("it keeps the day in school time", blocked_sites())
    for task in tasks:
        answer = ask("/tasks", "do=remove", f"task={task['id']}", f"day={MONDAY}")[1]
        expect("the parent takes a task off", answer.get("outcome") == "ok", answer)
    expect("taking off the last one opens the day", eventually(lambda: not blocked_sites(), 15))


STUDY_APP = """
import http.server, json, pathlib, ssl
class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = pathlib.Path("/tmp/study/progress.json").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/tmp/study/app.crt", "/tmp/study/app.key")
server = http.server.HTTPServer(("192.0.2.2", 8443), Answer)
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
"""


def check_study() -> None:
    """A task that the study app opens by itself, asked by the real service in its sandbox."""
    phone()
    folder = Path("/tmp/study")
    folder.mkdir(exist_ok=True)

    def progress(closed: int, right: int) -> None:
        ratio = {"id": "ratio", "title": "Ratio", "week": 3, "subject": "maths", "total": 14}
        done = {"closed": closed, "right": right, "first": right}
        theme = ratio | done | {"best": done}
        answer = {"version": 1, "now": int(time.time() * 1000), "themes": [theme]}
        (folder / "progress.json").write_text(json.dumps(answer))

    names = ("-subj", "/CN=192.0.2.2", "-addext", "subjectAltName=IP:192.0.2.2")
    kind = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "3650")
    files = ("-keyout", str(folder / "app.key"), "-out", str(folder / "app.crt"))
    clock(f"{MONDAY} 09:30:00")
    sh(
        "openssl",
        "req",
        "-x509",
        *kind,
        *names,
        "-addext",
        "basicConstraints=critical,CA:FALSE",
        *files,
    )
    sh("install", "-m", "644", str(folder / "app.crt"), "/etc/familymon/study-app.crt")
    certificate = "certificate: /etc/familymon/study-app.crt"
    Path("/tmp/study.yaml").write_text(
        f"{POLICY}study: {{url: 'https://192.0.2.2:8443', student: kid, {certificate}}}\n"
    )
    ctl("policy", "set", "/tmp/study.yaml")
    progress(5, 4)
    server = subprocess.Popen(["ip", "netns", "exec", "phone", "python3", "-c", STUDY_APP])
    try:
        time.sleep(1)
        ctl("todo", "add", "--study-week", "3")
        clock(f"{MONDAY} 11:30:00")
        sh("systemctl", "start", "familymon-study.service")
        ctl("enforce", "web-block")
        expect("a week that is not finished keeps the day in school time", blocked_sites())
        progress(14, 12)
        sh("systemctl", "start", "familymon-study.service")
        expect("finishing it opens the day by itself", eventually(lambda: not blocked_sites(), 15))
    finally:
        server.kill()
        server.wait()


def check_games() -> None:
    clock(f"{MONDAY} 13:00:00")
    apps = "/home/kid/.local/share/Steam/steamapps"
    game = f"{apps}/common/Test Game/game"
    sh("runuser", "-u", "kid", "--", "mkdir", "-p", str(Path(game).parent))
    Path(f"{apps}/appmanifest_1.acf").write_text(
        '"AppState"\n{\n"appid" "1"\n"name" "Test Game"\n"installdir" "Test Game"\n}\n'
    )
    ctl("enforce", "apply")
    expect("an installed game is found", "Test Game" in ctl("enforce", "games"))
    limits = json.loads(ctl("enforce", "show", "kid", "--json"))["playtime"]
    expect("game time is limited", limits["enabled"], limits)
    pretend("game", game)
    expect("the game runs while there is game time", eventually(lambda: running("kid", game), 5))
    time.sleep(4)
    expect("and is left alone", running("kid", game))
    ctl("enforce", "games-off")
    clock(f"{MONDAY} 13:05:00")
    ctl("enforce", "web-block")
    expect("no games today closes the game", eventually(lambda: not running("kid", game), 60))
    ctl("enforce", "games-on")


def check_programs() -> None:
    """A game from an archive: nobody installed it, and no list names it."""
    clock(f"{MONDAY} 14:00:00")
    for name in json.loads(ctl("programs", "list", "--json"))["answers"]:  # Of an earlier run.
        ctl("programs", "forget", name["file"])
    seen = STATE / "programs_seen.json"
    sh("systemctl", "stop", "familymon-capture.service")
    seen.unlink(missing_ok=True)
    folder = Path("/home/kid/Archive [1.0]")
    sh("runuser", "-u", "kid", "--", "mkdir", "-p", str(folder))
    game, script = folder / "sonic game", folder / "main.py"
    # Not Ubuntu's python under another name: this one is the child's own file.
    python = str(Path("/usr/bin/python3").resolve())
    sh("runuser", "-u", "kid", "--", "cp", python, str(game))
    sh("runuser", "-u", "kid", "--", "tee", str(script), stdin=WINDOW)
    in_session("--unit=sonic", str(game), "-c", WINDOW, "sonic", "parent approved", "0,0,1")
    in_session("--unit=script", "/usr/bin/python3", str(script), "org.kde.dolphin", "x", "1,1,0")
    window("known", "a-known-program", "installed", PLAIN)
    sh("systemctl", "start", "familymon-capture.service")

    def files() -> dict:
        return json.loads(seen.read_text()) if seen.exists() else {}

    both = {str(game), str(script)}
    expect("unknown programs are noticed", eventually(lambda: both <= set(files()), 40), files())
    installed = [f for f in files() if f not in both and not f.startswith("window:")]
    expect("what Ubuntu brings is not", not installed, installed)
    asked = json.loads(ctl("programs", "list", "--json"))["open"]
    expect("nobody is asked at once", not asked, asked)
    # Five minutes would be long: almost there.
    sh("systemctl", "stop", "familymon-capture.service")
    almost = {k: v | {"seconds": 297} for k, v in files().items()}
    seen.write_text(json.dumps(almost))
    sh("systemctl", "start", "familymon-capture.service")

    def open_files() -> set:
        return {q["file"] for q in json.loads(ctl("programs", "list", "--json"))["open"]}

    expect("after five minutes the parent is asked", eventually(lambda: both <= open_files(), 40))
    events = json.loads(ctl("events", "--kind", "unrecognised_program", "--json"))["events"]
    expect("with an event", both <= {e["data"].get("file") for e in events}, events)
    unit = "familymon-dashboard.service"
    expect(
        "the dashboard may read it",
        "sonic" in sh("runuser", "-u", "familymon", "--", "cat", str(seen)),
        unit,
    )
    expect("the child may not", not sh(*as_kid("cat", str(seen)), check=False))

    for file in sorted(both):
        ctl("programs", "mark", file, "game")
    expect("an answer ends the question", not both & open_files(), open_files())
    ctl("enforce", "apply")
    last = newest()
    row = capture_after(last, lambda r: bool(r["game_running"]))
    expect("it is recorded as a game", row)

    def counted() -> int:
        raw = sh("timekpra", "--getuserinfort", "kid")
        line = next((x for x in raw.splitlines() if "ACTIVE_PLAYTIME_ACTIVITY_COUNT" in x), ":0")
        return int(line.rpartition(":")[2])

    expect("both cost game time", eventually(lambda: counted() == 2, 30), counted())
    row = capture_after(newest(), lambda r: bool(r["game_running"]))
    expect("timekpr charges them", row and row["game_by"] == "answer", row)
    # A program that may be run but not read: timekpr does not see whose it is.
    sh(*as_kid("systemctl", "--user", "stop", "sonic", "script"), check=False)
    sh("chmod", "111", str(game))
    in_session("--unit=sly", str(game), "-c", WINDOW, "sonic", "parent approved", "0,0,1")
    expect("one trick hides it from timekpr", eventually(lambda: counted() == 0, 30), counted())
    row = capture_after(newest(), lambda r: r["game_by"] == "recorder")
    expect("but not from the recorder, which charges it", row)
    in_session("--unit=script2", "/usr/bin/python3", str(script), "org.kde.dolphin", "x", "1,1,0")
    sh(*as_kid("systemctl", "--user", "stop", "known"), check=False)
    clock(f"{MONDAY} 09:30:00")
    ctl("enforce", "web-block")
    gone = eventually(
        lambda: not running("kid", "sonic game") and not running("kid", "main.py"), 20
    )
    expect("both are closed in a lesson", gone)
    clock(f"{MONDAY} 14:10:00")
    ctl("enforce", "web-block")
    for file in sorted(both):
        ctl("programs", "forget", file)


def check_tricks() -> None:
    """Things the child can do but not hide."""

    before = rows("select coalesce(max(id), 0) as n from event")[0]["n"]
    last = newest()

    def told(kind: str) -> object:
        new = "select 1 from event where kind = ? and id > ? limit 1"
        return eventually(lambda: rows(new, kind, before), 25)

    login = ("org.freedesktop.login1", "/org/freedesktop/login1/session/auto")
    call = ("busctl", "call", *login, "org.freedesktop.login1.Session", "SetLockedHint", "b")
    in_session("--unit=hint", *call, "true")
    expect("a pretended screen lock is reported", told("fake_lock"))
    in_session("--unit=unhint", *call, "false")
    rule = Path("/home/kid/.config/kwinrulesrc")
    rule.write_text(
        "[1]\nDescription=hide\nskiptaskbar=true\nskiptaskbarrule=2\nskippager=true\n"
        "skippagerrule=2\ntitle=hidden\ntitlematch=2\n\n[General]\ncount=1\nrules=1\n"
    )
    sh("chown", "kid:kid", str(rule))
    sh(*as_kid("busctl", "--user", "call", "org.kde.KWin", "/KWin", "org.kde.KWin", "reconfigure"))
    window("hidden", "org.example.paint", "hidden window", PLAIN)
    expect("a window hidden from the taskbar is reported", told("hidden_window"))
    expect("and recorded", capture_after(last, lambda r: shows(r, "hidden window")))
    sh(*as_kid("systemctl", "--user", "stop", "hidden"))


def check_jobs() -> None:
    """Every job of a timer once: the first of its own accord may come minutes later."""
    capture_after(newest())
    for line in sh("systemctl", "list-unit-files", "--no-legend", "familymon-*.timer").splitlines():
        unit = line.split()[0].replace(".timer", ".service")
        done = subprocess.run(
            ["systemctl", "start", unit], capture_output=True, text=True, timeout=90
        )
        expect(f"{unit} does its work", done.returncode == 0, done.stderr)


def check_updated() -> None:
    """After an update of a laptop at work, with nothing set up again."""
    expect("the old recordings are there", newest() > 1)
    expect("the recording goes on", capture_after(newest()))
    expect("the old list is there", "Empty the dishwasher" in ctl("todo", "show", "--json"))
    check_units()


def check_child() -> None:
    """What the child tries first."""
    tries = {
        "read the recordings": ["ls", str(STATE)],
        "read the password of the dashboard": ["cat", "/etc/familymon/dashboard.env"],
        "change the rules": ["touch", str(STATE / "policy.yaml")],
        "stop the recording": [
            "systemctl",
            "--no-ask-password",
            "stop",
            "familymon-capture.service",
        ],
        "lift the block in Chrome": ["touch", str(CHROME_POLICY.parent / "mine.json")],
        "use familymon's commands as root": ["sudo", "-n", "familymonctl", "status"],
    }
    for what, argv in tries.items():
        done = subprocess.run(as_kid(*argv), capture_output=True, text=True, timeout=20)
        expect(f"the child cannot {what}", done.returncode != 0, done.stdout)
    expect(
        "the recording still runs",
        sh("systemctl", "is-active", "familymon-capture", check=False).strip() == "active",
    )


def check_closing() -> None:
    expect("the session is open during the day", not locked())
    clock(f"{MONDAY} 21:59:50")
    expect("the screen locks at closing time", eventually(locked, 45))
    capture_after(newest())  # This one may have begun before the lock.
    row = capture_after(newest())
    expect(
        "no picture is taken of a locked screen",
        row and not row["screenshot_path"],
        row and dict(row),
    )
    phone()
    answer = ask("/routine", "routine=free")[1]
    expect("Free time is taken after closing time", answer.get("outcome") == "ok", answer)
    unlock()
    time.sleep(8)
    expect("and the laptop stays open", not locked())
    clock(f"{MONDAY} 12:00:00")
    ctl("routine", "stop")
    unlock()


def check_restarted() -> None:
    """After a restart, with nothing set up again."""
    clock(f"{MONDAY} 14:00:00")
    unlock()
    expect("the recording goes on by itself", capture_after(newest()))
    code, state = ask("/api/state") if not phone() else (0, {})
    expect("the dashboard is back", code == 200 and state["control"]["enabled"], (code, state))
    check_units()


def check_removed() -> None:
    """In the order of the install guide: lift the rules, then remove the package."""
    Path("/tmp/open.yaml").write_text(
        "user: kid\nlockout: lock\nallowed_hours: {default: {start: 0, end: 23}}\n"
        "daily_limits: {default: unlimited}\ngames: {enabled: false}\nweb_block: {enabled: false}\n"
    )
    ctl("policy", "set", "/tmp/open.yaml")
    ctl("enforce", "apply")
    ctl("enforce", "web-block")
    expect("without rules Chrome is free", not CHROME_POLICY.exists())
    sh("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", "-q", "familymon")
    left = sh("pgrep", "-af", "familymon", check=False)
    left = "\n".join(line for line in left.splitlines() if "check.py" not in line)
    expect("nothing of familymon runs after its removal", not left, left)
    expect("rules and recordings are kept", (STATE / "policy.yaml").exists())


CHECKS = [
    check_units,
    check_recording,
    check_chrome,
    check_lesson,
    check_notice,
    check_dashboard,
    check_list,
    check_study,
    check_games,
    check_programs,
    check_jobs,
    check_child,
    check_tricks,
    check_closing,
]
AFTERWARDS = [
    check_updated,
    check_restarted,
    check_removed,
]  # Only by name: vm.sh asks for them last.


def main() -> int:
    if (
        not MONDAY
        or os.geteuid() != 0
        or socket.gethostname() != HOST
        or not Path("/home/kid").exists()
    ):
        print(
            "This changes clock, rules and session. It runs only on the test laptop, as root.",
            file=sys.stderr,
        )
        return 2
    if not eventually(
        lambda: Path(f"/run/user/{pwd.getpwnam('kid').pw_uid}/wayland-0").exists(), 60
    ):
        print("The child is not logged in.", file=sys.stderr)
        return 2
    names = {check.__name__.removeprefix("check_"): check for check in CHECKS + AFTERWARDS}
    wanted = sys.argv[1:] or [name for name in names if names[name] in CHECKS]
    if unknown := [name for name in wanted if name not in names]:
        print(f"No such part: {unknown}. There are {list(names)}", file=sys.stderr)
        return 2
    if any(names[name] in CHECKS for name in wanted):
        unlock()
        set_up()
    for check in (names[name] for name in wanted):
        print(f"--- {check.__name__.removeprefix('check_')}", flush=True)
        try:
            check()
        except Exception as e:
            expect(f"{check.__name__} runs to its end", False, repr(e))
    broken = sh(
        "systemctl", "list-units", "--failed", "--plain", "--no-legend", "familymon*"
    ).strip()
    expect("no familymon service has failed meanwhile", not broken, broken)
    print(f"{len(failed)} failed" if failed else "all good")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
