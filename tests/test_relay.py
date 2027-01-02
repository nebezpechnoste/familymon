"""Pair, report and stop in a temporary installation."""

import json
import logging
import os
import socket
import stat
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from click.testing import CliRunner

from familymon import relay
from familymon.cli import main
from familymon.dashboard import tls

URL = "https://guard.example.org"
KEY = "a" * 64
TOKEN = "secret-token"
ROOT = Path(__file__).parents[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(relay, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(tls, "LINE_SOCKET", tmp_path / "dashboard.sock")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    return tmp_path


def cli(*args, input=None):
    result = CliRunner().invoke(main, ["relay", *args], input=input, catch_exceptions=False)
    assert TOKEN not in result.output
    return result


@pytest.mark.parametrize("args", [("connect", URL), ("disconnect", "--yes"), ("status",)])
def test_root_only(home, monkeypatch, args):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    result = cli(*args)
    assert result.exit_code == 1 and "root" in result.output


@pytest.mark.parametrize(
    "bad",
    [
        "http://guard.example.org",
        "ws://guard.example.org",
        "wss://guard.example.org",
        "https://",
        URL + ":0",
        URL + "/api",
        URL + "?x",
        URL + "#x",
        "https://u@guard.example.org",
        URL + ":bad",
    ],
)
def test_https_origin_only(home, bad):
    assert cli("connect", bad, input="code\n").exit_code == 1
    with pytest.raises(relay.RelayError):
        relay.server(bad)
    assert not relay.config_path().exists()


def test_pair_again_and_disconnect(home, monkeypatch):
    path = home / "relay.json"
    assert not path.exists()
    assert json.loads(cli("status", "--json").output)["state"] == "off"
    assert "TLS" in cli("connect", URL, input="code\n").output
    monkeypatch.setattr(tls, "line_key", lambda: KEY)
    actions = []
    codes = []

    class Pair:
        status = 200

        def __init__(self, host, timeout):
            assert host == "guard.example.org" and timeout > 0

        def request(self, method, endpoint, body, headers):
            assert (method, endpoint) == ("POST", "/api/laptop/pair")
            assert headers == {"Content-Type": "application/json", "X-PG": "1"}
            data = json.loads(body)
            assert data == {"key": KEY, "code": data["code"]}
            codes.append(data["code"])

        def getresponse(self):
            return self

        def read(self, n):
            return json.dumps(
                {"id": "same", "name": codes[-1], "token": TOKEN + codes[-1]}
            ).encode()

        def close(self):
            pass

    def run(argv, **kw):
        assert kw["check"] and path.exists()
        actions.append(argv)

    monkeypatch.setattr(relay, "HTTPSConnection", Pair)
    monkeypatch.setattr(subprocess, "run", run)
    old = None
    for code in ["first", "second"]:
        paired = cli("connect", URL + "/", input=code + "\n")
        assert paired.exit_code == 0 and relay.REPORT_NOTICE in paired.output
        assert path.stat().st_ino != old
        old = path.stat().st_ino
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert json.loads(path.read_text()) == {"url": URL, "token": TOKEN + code, "name": code}
        assert actions[-2:] == [
            ["systemctl", verb, "familymon-relay.service"] for verb in ["enable", "restart"]
        ]
    assert codes == ["first", "second"]
    Pair.status = 302
    assert cli("connect", URL, input="wrong\n").exit_code == 1
    Pair.status = 200
    monkeypatch.setattr(Pair, "read", lambda *a: TOKEN.encode())
    assert cli("connect", URL, input="wrong\n").exit_code == 1
    assert json.loads(path.read_text())["token"] == TOKEN + "second" and len(actions) == 4
    assert cli("disconnect", input="n\n").exit_code != 0
    assert path.exists()

    def fail(*a, **kw):
        raise subprocess.CalledProcessError(1, TOKEN)

    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", fail)
        assert cli("disconnect", "--yes").exit_code == 1
        assert path.exists()
    assert cli("disconnect", "--yes").exit_code == 0
    assert actions[-1] == ["systemctl", "disable", "--now", "familymon-relay.service"]
    assert not path.exists()


def test_health_and_status(home, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="familymon.relay")
    assert relay.warning() is None
    relay.config_path().touch()
    assert relay.warning() is None
    old = int(time.time()) - 301
    os.utime(relay.config_path(), (old, old))
    assert "offline" in relay.warning()
    report = relay.Reporter()
    report.change("connected")
    assert relay.warning() is None
    assert "Connected since " in cli("status").output
    assert relay.REPORT_NOTICE in cli("status").output
    down = relay._boot()
    monkeypatch.setattr(relay, "_boot", lambda: down)
    report.change("lost")
    report.change("lost")
    monkeypatch.setattr(relay, "_boot", lambda: down + 301)
    report.change("refused")
    report.change("refused")
    assert json.loads(cli("status", "--json").output)["state"] == "refused"
    assert "hour" in cli("status").output
    assert relay.REPORT_NOTICE in cli("status").output
    assert json.loads(relay.STATUS.read_text())["since"] == down
    # The clock of the computer may be set: the outage is as long as before.
    for moved in (-3600, 3600):
        with monkeypatch.context() as m:
            there = time.time() + moved
            m.setattr(time, "time", lambda there=there: there)
            assert "offline" in relay.warning() and "hour" in cli("status").output
    for state in ("connected", "lost", "refused"):
        assert caplog.text.count(relay.MESSAGES[state]) == 1
    result = CliRunner().invoke(main, ["health", "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    h = json.loads(result.output)
    assert h["ok"] and not h["failures"] and any("Relay offline" in w for w in h["warnings"])


def test_a_connected_laptop_stays_so_when_the_clock_is_set_back(home, monkeypatch):
    relay.config_path().touch()
    relay.Reporter().change("connected")
    there = time.time() - 3600
    monkeypatch.setattr(time, "time", lambda: there)
    assert relay.status()["state"] == "connected" and relay.warning() is None
    relay.STATUS.unlink()  # no report, and a file from the future: nobody knows for how long
    assert "offline" in relay.warning()


def test_no_room_on_the_disk_keeps_the_old_connection(home, monkeypatch):
    relay.config_path().write_text("old")
    asked = []
    monkeypatch.setattr(tls, "line_key", lambda: KEY)
    monkeypatch.setattr(relay, "_pair", lambda *args: asked.append(args))

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "posix_fallocate", full)
    assert cli("connect", URL, input="code\n").exit_code == 1
    assert not asked and relay.config_path().read_text() == "old"
    assert [p.name for p in home.iterdir()] == ["relay.json"]


def test_status_is_hostile(home):
    relay.config_path().touch()
    good = json.dumps({"state": "connected", "since": 1})
    path = relay.STATUS
    target = home / "target"
    target.write_text(good)
    path.symlink_to(target)
    assert relay.status()["state"] == "unknown"
    path.unlink()
    os.mkfifo(path)
    assert relay.status()["state"] == "unknown"
    path.unlink()
    for data in [
        good + " " * 600,
        "[]",
        "null",
        "{",
        '{"state":[],"since":1}',
        '{"state":"connected","since":true}',
        '{"state":"connected","since":1e999}',
        '{"state":"off","since":1}',
        json.dumps({"state": TOKEN, "since": 1}),
    ]:
        path.write_text(data)
        assert json.loads(cli("status", "--json").output)["state"] == "unknown"


def test_relay_package():
    deb = ROOT / "deploy/deb"
    units = deb / "systemd-system"
    service = (units / "familymon-relay.service").read_text().splitlines()
    for rule in [
        "ConditionPathExists=/etc/familymon/relay.json",
        "User=familymon-relay",
        "Group=familymon-relay",
        "LoadCredential=relay.json:/etc/familymon/relay.json",
        "RuntimeDirectory=familymon-relay",
        "RuntimeDirectoryMode=0700",
        "ProtectSystem=strict",
        "NoNewPrivileges=yes",
        "ProtectHome=yes",
        "InaccessiblePaths=-/etc/familymon -/var/lib/familymon",
        "CapabilityBoundingSet=",
        "SystemCallFilter=@system-service",
        "MemoryMax=128M",
        "TasksMax=16",
        "PrivateDevices=yes",
        "PrivateTmp=yes",
        "ProtectKernelTunables=yes",
        "ProtectControlGroups=yes",
        "ProtectKernelModules=yes",
        "RestrictSUIDSGID=yes",
    ]:
        assert rule in service
    assert (
        "d /run/familymon-line 2750 familymon familymon-relay -"
        in (deb / "familymon-line.conf").read_text()
    )
    assert (
        "ReadWritePaths=-/var/lib/familymon/requests -/run/familymon-line"
        in (units / "familymon-dashboard.service").read_text()
    )
    build = (ROOT / "scripts/build-deb.sh").read_text()
    for text in [
        "--quiet familymon-relay",
        "systemd-tmpfiles --create familymon-line.conf",
        'UNITS_LONG="$UNITS_LONG familymon-relay.service"',
        "systemctl restart $UNITS_LONG",
        "familymon-dashboard.service familymon-relay.service",
        "rm -f /etc/familymon/relay.json",
        "deluser --system --quiet familymon-relay",
        "import familymon.relay.client",
    ]:
        assert text in build


def test_changes_hold_the_lock_until_restart(home, monkeypatch):
    import fcntl

    other = os.open(home, os.O_DIRECTORY)
    actions = []

    def step(*args):
        with pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        actions.append(args)
        return {}

    monkeypatch.setattr(tls, "line_key", lambda: KEY)
    monkeypatch.setattr(relay, "_pair", step)
    monkeypatch.setattr(relay, "_systemctl", step)
    try:
        relay.connect(URL, "code")
        relay.disconnect()
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(other)
    assert actions == [
        ("guard.example.org", "code", KEY),
        ("enable",),
        ("restart",),
        ("disable", "--now"),
    ]


def test_service_reads_only_the_systemd_credential(home, monkeypatch):
    from familymon.relay import client

    directory = home / "credentials"
    directory.mkdir()
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(directory))
    relay.config_path().write_text("not a credential")
    credential = directory / "relay.json"
    credential.write_text(json.dumps({"url": URL, "token": TOKEN, "name": "Laptop"}))
    calls = []

    async def run(url, token):
        calls.append((url, token))

    monkeypatch.setattr(client, "run", run)
    client.main()
    assert calls == [(URL, TOKEN)]
    credential.unlink()
    with pytest.raises(SystemExit):
        client.main()


class Did(list):
    stop = None


@pytest.fixture
def dashboard(home, monkeypatch):
    """What systemctl was told. A restarted dashboard follows the mark."""
    monkeypatch.setattr(tls, "LINE_SOCKET", home / "dashboard.sock")
    monkeypatch.setattr(tls, "line_key", lambda: "a" * 64)
    did, listening = Did(), []

    def stop():
        while listening:
            listening.pop().close()  # its file stays, as that of a dashboard that was stopped

    did.stop = stop

    def systemctl(*args, unit=relay.UNIT):
        did.append((args[0], unit))
        if unit == relay.DASHBOARD:
            if did.count("broken"):
                raise relay.RelayError("Could not restart")
            stop()
            tls.portal_socket().unlink(missing_ok=True)
            if tls.portal_mark().exists():
                listening.append(server := socket.socket(socket.AF_UNIX))
                server.bind(str(tls.portal_socket()))
                server.listen()

    monkeypatch.setattr(relay, "_systemctl", systemctl)
    yield did
    stop()


AGAIN = ("restart", relay.DASHBOARD)
PAIRED = {"url": URL, "token": TOKEN, "name": "Laptop"}


def test_portal_is_a_switch_of_root(dashboard):
    with pytest.raises(relay.RelayError, match="Connect first"):
        relay.portal(True)
    relay.portal(False)
    assert relay.status()["portal"] is False and not dashboard
    relay.config_path().write_text("{}")
    for on in (True, False, True):
        relay.portal(on)
        relay.portal(on)  # said twice, done once
        assert relay.status()["portal"] is on and dashboard == [AGAIN]
        dashboard.clear()
    assert tls.portal_mark().stat().st_mode & 0o777 == 0o644  # the dashboard is not root
    relay.disconnect()
    assert not tls.portal_mark().exists() and dashboard[-1] == AGAIN


def test_portal_switch_after_a_restart_that_failed(dashboard):
    relay.config_path().write_text("{}")
    dashboard.append("broken")
    for _ in range(2):
        with pytest.raises(relay.RelayError, match="Could not restart"):
            relay.portal(True)
        assert relay.status()["portal"] is False
    dashboard.clear()
    relay.portal(True)
    dashboard.append("broken")
    for _ in range(2):  # off counts at once, and the next try still restarts
        with pytest.raises(relay.RelayError, match="Could not restart"):
            relay.portal(False)
        assert relay.status()["portal"] is False
    dashboard.clear()
    relay.portal(False)
    assert dashboard == [AGAIN] and not tls.portal_socket().exists()


def test_portal_on_wakes_a_dashboard_that_is_gone(dashboard):
    relay.config_path().write_text("{}")
    relay.portal(True)
    dashboard.stop()
    assert tls.portal_socket().exists()
    dashboard.clear()
    relay.portal(True)
    assert dashboard == [AGAIN]


def test_portal_off_reaches_a_dashboard_that_is_still_starting(dashboard):
    relay.config_path().write_text("{}")
    relay.portal(True)
    dashboard.stop()  # the file is there, and nobody listens yet
    dashboard.clear()
    relay.portal(False)
    assert dashboard == [AGAIN]


@pytest.mark.parametrize("trouble", [None, "dashboard", "relay"])
def test_pairing_again_ends_the_portal_and_always_uses_the_new_token(
    dashboard, monkeypatch, trouble
):
    relay.config_path().write_text("{}")
    relay.portal(True)
    dashboard[:] = ["broken"] if trouble == "dashboard" else []
    monkeypatch.setattr(relay, "_pair", lambda *_: PAIRED)
    if trouble == "relay":
        systemctl = relay._systemctl

        def broken(*args, unit=relay.UNIT):
            systemctl(*args, unit=unit)
            if unit == relay.UNIT:
                raise relay.RelayError("Could not enable")

        monkeypatch.setattr(relay, "_systemctl", broken)
    with pytest.raises(relay.RelayError) if trouble else nullcontext():
        relay.connect(URL, "123456")
    assert relay.status()["portal"] is False
    assert dashboard[-1] == AGAIN
    assert json.loads(relay.config_path().read_text()) == PAIRED
    if trouble != "relay":
        assert dashboard[-3:-1] == [("enable", relay.UNIT), ("restart", relay.UNIT)]


def test_a_refused_code_leaves_the_old_pairing_as_it_was(dashboard, monkeypatch):
    relay.config_path().write_text("{}")
    relay.portal(True)
    dashboard.clear()

    def refused(*_):
        raise relay.RelayError("Pairing refused")

    monkeypatch.setattr(relay, "_pair", refused)
    with pytest.raises(relay.RelayError, match="refused"):
        relay.connect(URL, "123456")
    assert relay.status()["portal"] is True and not dashboard
    assert relay.config_path().read_text() == "{}"


def test_disconnect_closes_the_portal_also_when_the_relay_does_not_stop(dashboard, monkeypatch):
    relay.config_path().write_text("{}")
    relay.portal(True)
    systemctl = relay._systemctl

    def broken(*args, unit=relay.UNIT):
        if unit == relay.UNIT:
            raise relay.RelayError("Could not disable")
        systemctl(*args, unit=unit)

    monkeypatch.setattr(relay, "_systemctl", broken)
    with pytest.raises(relay.RelayError, match="Could not disable"):
        relay.disconnect()
    assert relay.status()["portal"] is False and dashboard[-1] == AGAIN
