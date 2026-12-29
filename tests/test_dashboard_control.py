"""The dashboard's routine buttons: who may press them and what a press does."""

import base64
import errno
import re
import socket
import threading
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from familymon import ops
from familymon.dashboard import app as app_module
from familymon.dashboard import control
from familymon.dashboard.control import (
    MAX_FAILURES,
    Throttle,
    from_this_machine,
    is_own_address,
    same_origin,
)
from familymon.policy.routines import RoutineStore
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_ops import EXAMPLE, _no_steam
from tests.test_routines import Timekpr, _live

AUTH = ("u", "p")
ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def state(tmp_path, monkeypatch):
    (tmp_path / "requests").mkdir()
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(app_module, "CHROME_POLICY_DIR", tmp_path / "chrome")
    _no_steam(monkeypatch)
    ops.policy_write(EXAMPLE)
    return tmp_path


def _client(sessions, *, own=False, wait=5.0):  # noqa: F811
    app = app_module.create_app(
        session_factory=sessions,
        user="u",
        pwd="p",
        own_address=lambda host: own,
        wait_seconds=wait,
    )
    return TestClient(app, follow_redirects=False)


class _Root:
    """Stands in for familymon-routine.path: applies requests as they come."""

    def __init__(self, state):
        self.dir, self.done = state / "requests", threading.Event()
        self.kpr = Timekpr(_live(ops.desired_settings(datetime.now())))
        self.thread = threading.Thread(target=self._run)

    def _run(self):
        while not self.done.wait(0.02):
            if any(self.dir.glob("*.json")):
                ops.routine_requests(transport=self.kpr)

    def __enter__(self):
        self.thread.start()

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join()


def test_a_press_reaches_root_and_shows(state, sessions):  # noqa: F811
    c = _client(sessions)
    page = c.get("/", auth=AUTH).text
    assert "On schedule." in page and 'value="bedtime"' in page
    with _Root(state):
        r = c.post("/routine", data={"routine": "free", "until": ""}, auth=AUTH, headers=ORIGIN)
        assert r.status_code == 303 and r.headers["location"] == "/?notice=ok"
        page = c.get("/?notice=ok", auth=AUTH).text
        assert "Switched." in page and 'http-equiv="refresh"' in page
        assert "Free time from" in page and "for the rest of the day" in page
        # Root's refusal is shown, and changes nothing.
        r = c.post(
            "/routine", data={"routine": "school", "until": "9 am"}, auth=AUTH, headers=ORIGIN
        )
        assert r.status_code == 303 and "Not switched:" in c.get("/", auth=AUTH).text
        c.post("/routine", data={"routine": "schedule"}, auth=AUTH, headers=ORIGIN)
    # At night the laptop closes again, and that takes a notice of up to three minutes.
    soon = datetime.now() + timedelta(minutes=3)
    left = RoutineStore(state / "routines.json").current(datetime.now())
    assert left is None or left.opens == left.end <= soon


def test_nothing_happens_when_root_does_not_answer(state, sessions):  # noqa: F811
    c = _client(sessions, wait=0.05)
    r = c.post("/routine", data={"routine": "free"}, auth=AUTH, headers=ORIGIN)
    assert r.headers["location"] == "/?notice=timeout"
    assert list((state / "requests").iterdir()) == []  # taken back
    assert "http-equiv" not in c.get("/", auth=AUTH).text
    assert "Nothing was switched" in c.get("/?notice=timeout", auth=AUTH).text


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"headers": ORIGIN}, 401),
        ({"headers": ORIGIN, "auth": ("u", "wrong")}, 401),
        ({"auth": AUTH}, 403),
        ({"auth": AUTH, "headers": {"Origin": "http://evil.example"}}, 403),
        ({"auth": AUTH, "headers": {"Origin": "null"}}, 403),
    ],
)
def test_who_may_press(state, sessions, kwargs, status):  # noqa: F811
    r = _client(sessions).post("/routine", data={"routine": "free"}, **kwargs)
    assert r.status_code == status
    assert list((state / "requests").iterdir()) == []


def test_slow_is_not_reported_as_nothing(state, sessions):  # noqa: F811
    # Root takes the file and is still busy when the page stops waiting.
    c = _client(sessions, wait=0.4)
    taken = threading.Thread(target=_take_all, args=(state / "requests",))
    taken.start()
    r = c.post("/routine", data={"routine": "free"}, auth=AUTH, headers=ORIGIN)
    taken.join()
    assert r.headers["location"] == "/?notice=pending"
    page = c.get("/?notice=pending", auth=AUTH).text
    assert "still working" in page and "Nothing was switched" not in page


def _take_all(directory):
    from familymon.policy.routines import take_requests

    for _ in range(200):
        if take_requests(directory, time.time()):
            return
        time.sleep(0.01)


def test_only_on_a_port_the_child_cannot_take(state, sessions):  # noqa: F811
    app = _client(sessions).app
    c = TestClient(app, base_url="http://testserver:8765", follow_redirects=False)
    origin = {"Origin": "http://testserver:8765"}
    r = c.post("/routine", data={"routine": "free"}, auth=AUTH, headers=origin)
    assert r.status_code == 403 and "port below 1024" in r.text
    page = c.get("/", auth=AUTH).text
    assert "<button" not in page and "FAMILYMON_DASH_PORT=443" in page


def test_not_from_the_laptop_itself(state, sessions):  # noqa: F811
    c = _client(sessions, own=True)
    r = c.post("/routine", data={"routine": "free"}, auth=AUTH, headers=ORIGIN)
    assert r.status_code == 403 and "another device" in r.text
    page = c.get("/", auth=AUTH)  # reading is unchanged, but offers no buttons
    assert page.status_code == 200 and "<button" not in page.text and "another device" in page.text


def test_missing_request_folder_is_explained(state, sessions):  # noqa: F811
    (state / "requests").rmdir()
    page = _client(sessions).get("/", auth=AUTH).text
    assert "<button" not in page and "folder for requests is missing" in page


def test_dropping_the_address_after_sending_does_not_help(state, sessions):  # noqa: F811
    answers = iter([True, False, False])
    app = app_module.create_app(
        session_factory=sessions, user="u", pwd="p", own_address=lambda host: next(answers)
    )
    r = TestClient(app).post("/routine", data={"routine": "free"}, auth=AUTH, headers=ORIGIN)
    assert r.status_code == 403
    assert from_this_machine("192.0.2.7", "192.0.2.7", lambda host: False)


def test_only_address_not_available_means_another_device(monkeypatch):
    def failing(code):
        class Socket(socket.socket):
            def bind(self, address):
                raise OSError(code, "x")

        return Socket

    monkeypatch.setattr(control.socket, "socket", failing(errno.EMFILE))
    assert is_own_address("192.0.2.7") and is_own_address("2001:db8::7")
    monkeypatch.setattr(control.socket, "socket", failing(errno.EADDRNOTAVAIL))
    assert not is_own_address("192.0.2.7") and not is_own_address("fe80::7")
    assert is_own_address("127.0.0.1")


def test_link_local_addresses_are_tried_on_every_interface(monkeypatch):
    seen = []
    monkeypatch.setattr(control.socket, "if_nameindex", lambda: [(1, "lo"), (4, "wlan0")])
    monkeypatch.setattr(control, "_holds", lambda family, a: seen.append(a) or a[-1] == 4)
    assert is_own_address("fe80::7%wlan0")
    assert seen == [("fe80::7", 0, 0, 1), ("fe80::7", 0, 0, 4)]


def test_bad_forms(state, sessions):  # noqa: F811
    c = _client(sessions)
    for data in ({}, {"routine": "party"}):
        assert c.post("/routine", data=data, auth=AUTH, headers=ORIGIN).status_code == 400
    big = {"routine": "free", "until": "x" * 5000}
    assert c.post("/routine", data=big, auth=AUTH, headers=ORIGIN).status_code == 413
    (state / "requests").rmdir()
    assert (
        c.post("/routine", data={"routine": "free"}, auth=AUTH, headers=ORIGIN).status_code == 503
    )
    assert "<button" not in c.get("/", auth=AUTH).text
    assert "<button" not in c.get("/d/2026-10-12", auth=AUTH).text


def test_the_tab_has_the_logo(state, sessions):  # noqa: F811
    page = _client(sessions).get("/", auth=AUTH).text
    [href] = re.findall(r'<link rel="icon"[^>]* href="data:image/svg\+xml;base64,([^"]+)"', page)
    assert base64.b64decode(href).startswith(b"<svg ")


def test_a_break_from_the_page(state, sessions, monkeypatch):  # noqa: F811
    """The button starts it, the page names it and what goes on after it, and
    the last button ends the break alone."""
    from tests.test_ops import FakeTimekpr, _open_live

    noon = datetime(2026, 10, 12, 12, 0, 5)
    store = RoutineStore(state / "routines.json")
    fake = FakeTimekpr(_open_live(sessions=1))
    c = _client(sessions)
    page = c.get("/", auth=AUTH).text
    assert 'value="break"' in page and "a break 30 minutes" in page
    assert "Lock the laptop for a break" in page and "Back to schedule" in page
    ops.routine_start("free", transport=fake, now=noon)
    ops.routine_start("break", until="13:00", transport=fake, now=noon)

    class Noon(datetime):
        @classmethod
        def now(cls, tz=None):
            return noon

    monkeypatch.setattr(app_module, "datetime", Noon)
    page = c.get("/", auth=AUTH).text
    assert "<strong>Break" in page and "Then on with Free time" in page
    assert (
        'value="end-break"' in page
        and "Back to schedule" not in page
        and "Lock the laptop for a break" not in page
    )
    assert store.current(noon).routine == "break"


def test_a_break_request_is_accepted(state):
    from familymon.policy.routines import Request, take_requests, write_request

    write_request(state / "requests", "start", routine="break", until="17:30")
    [(_, request)] = take_requests(state / "requests", time.time())
    assert isinstance(request, Request) and request.routine == "break"


def test_pages_cannot_be_framed(state, sessions):  # noqa: F811
    h = _client(sessions).get("/", auth=AUTH).headers
    assert (
        h["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in h["content-security-policy"]
    )


def test_guessing_is_cut_off(state, sessions):  # noqa: F811
    c = _client(sessions)
    for _ in range(MAX_FAILURES):
        assert c.get("/", auth=("u", "guess")).status_code == 401
    assert c.get("/", auth=AUTH).status_code == 429


def test_throttle_is_per_address_and_expires():
    now = [0.0]
    t = Throttle(clock=lambda: now[0])
    for i in range(MAX_FAILURES):
        t.failed(f"127.0.0.{i + 1}")  # one machine, whatever loopback address
    assert t.blocked("127.9.9.9") and not t.blocked("192.0.2.7")
    now[0] = 15 * 60 + 1
    assert not t.blocked("127.0.0.1")
    t.failed("192.0.2.7")
    t.succeeded("192.0.2.7")
    assert "192.0.2.7" not in t._failures


def test_own_addresses_and_origins():
    for host in ("127.0.0.1", "127.3.2.1", "::1", "::ffff:127.0.0.1", "0.0.0.0", "", "testclient"):
        assert is_own_address(host), host
    assert not is_own_address("192.0.2.7")
    assert same_origin("http://kid-laptop:8765", "kid-laptop:8765", "http")
    assert not same_origin("http://kid-laptop", "kid-laptop", "https")
    for origin in (None, "null", "http://kid-laptop", "file://kid-laptop:8765", "http://x"):
        assert not same_origin(origin, "kid-laptop:8765", "http")
    assert not same_origin("http://kid-laptop:8765", None, "http")


def test_uvicorn_is_not_told_to_trust_forwarded_addresses(monkeypatch):
    import uvicorn
    from click.testing import CliRunner

    from familymon.cli import main

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv("FAMILYMON_DASH_USER", "u")
    monkeypatch.setenv("FAMILYMON_DASH_PASS", "p")
    monkeypatch.setattr("familymon.dashboard.app.create_app", lambda **kw: object())
    assert CliRunner().invoke(main, ["dashboard"]).exit_code == 0
    assert seen["proxy_headers"] is False
