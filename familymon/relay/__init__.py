"""Pairing and status for a relay of the parent's choice."""

import fcntl
import json
import logging
import os
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from familymon.dashboard import tls
from familymon.storage.untrusted import read_untrusted

UNIT = "familymon-relay.service"
DASHBOARD = "familymon-dashboard.service"
STATUS = Path("/run/familymon-relay/status.json")
REPORT_NOTICE = "The relay server can read this laptop's day report when it connects."
PORTAL_NOTICE = (
    "The relay's own page for parents can show this laptop's day, with window titles, "
    "and press the dashboard's buttons."
)
MESSAGES = {
    "off": "The relay is off.",
    "unknown": "No report from the relay service.",
    "connected": "Connected to the relay.",
    "lost": "The relay connection ended. Trying again.",
    "replaced": "Another call replaced this one. Trying again.",
    "refused": "The relay refused the token. Trying once an hour.",
    "dashboard": "The dashboard is not answering with TLS.",
    "protocol": "The relay did not agree to the line protocol.",
}


class RelayError(Exception):
    pass


def config_path() -> Path:
    return tls.config_dir() / "relay.json"


def server(url: str) -> str:
    """One HTTPS origin for pairing and both kinds of WebSocket."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname
            and parts.port != 0
            and parts.username is None
            and parts.path in ("", "/")
            and not any(c in url for c in "?#\\")
            and all(c.isprintable() and not c.isspace() for c in url)
        ):
            return parts.netloc
    except ValueError:
        pass
    raise RelayError("Use an HTTPS address without a path, login or query.")


def _pair(host: str, code: str, key: str) -> dict:
    conn = HTTPSConnection(host, timeout=10)
    try:
        conn.request(
            "POST",
            "/api/laptop/pair",
            json.dumps({"code": code, "key": key}),
            {"Content-Type": "application/json", "X-PG": "1"},
        )
        reply = conn.getresponse()
        if not 200 <= reply.status < 300:
            raise RelayError("Pairing refused. Check the code and the relay.")
        raw = reply.read(16385)
        if len(raw) > 16384:
            raise ValueError
        data = json.loads(raw)
        token, name = data["token"], data["name"]
        if not (
            isinstance(token, str)
            and token.isascii()
            and token.isprintable()
            and token
            and " " not in token
            and isinstance(name, str)
            and name
        ):
            raise ValueError
        return {"url": f"https://{host}", "token": token, "name": name}
    except OSError, HTTPException, ValueError, TypeError, KeyError, RecursionError:
        raise RelayError(
            "Could not pair with the relay. Get a new code to try again. "
            "An earlier connection may have ended."
        ) from None
    finally:
        conn.close()


@contextmanager
def _replacing(path: Path):
    """Takes its place on the disk at once, and the old file's place when it is written."""
    # Private from the first byte, even in a directory others can list.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as f:
        os.posix_fallocate(f.fileno(), 0, 16384)

        def write(data: dict) -> None:
            f.write(json.dumps(data).encode())
            f.truncate()
            f.close()
            Path(f.name).replace(path)

        yield write


def _write(path: Path, data: dict) -> None:
    with _replacing(path) as write:
        write(data)


@contextmanager
def _changing():
    # Keep pairing (which invalidates the old token), replacement and restart
    # together, even with two operator commands at once.
    fd = os.open(tls.config_dir(), os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _systemctl(*args: str, unit: str = UNIT) -> None:
    try:
        subprocess.run(["systemctl", *args, unit], check=True, capture_output=True)
    except OSError, subprocess.SubprocessError:
        raise RelayError(f"Could not {args[0]} {unit}. Check the service.") from None


def connect(url: str, code: str) -> None:
    host = server(url)
    with _changing():
        try:
            key = tls.line_key()
        except OSError, tls.TlsError:
            raise RelayError(MESSAGES["dashboard"]) from None
        # The relay ends the old token when it gives a new one: be sure of the disk before.
        with _replacing(config_path()) as write:
            paired = _pair(host, code, key)  # refused: the old pairing and its portal stay
            tls.portal_mark().unlink(missing_ok=True)  # said for the old one
            write(paired)
        try:
            _systemctl("enable")
            _systemctl("restart")  # also starts it, with a fresh LoadCredential
        finally:
            _portal(False)  # last: trouble with the dashboard must not keep the old token in use


def disconnect() -> None:
    with _changing():
        tls.portal_mark().unlink(missing_ok=True)  # also when the service does not stop
        try:
            _systemctl("disable", "--now")
            config_path().unlink(missing_ok=True)
        finally:
            _portal(False)


def _portal_open() -> bool:
    """Whether somebody listens: a dashboard that is gone can leave the socket's file."""
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(2)
        try:
            probe.connect(str(tls.portal_socket()))
        except OSError:
            return False
        return True


def _portal(on: bool) -> None:
    """Root's mark, which counts at once, and the socket that follows it."""
    mark = tls.portal_mark()
    if on:
        mark.touch()
        mark.chmod(0o644)  # whatever the umask: the dashboard is not root
    else:
        mark.unlink(missing_ok=True)
    # By the socket, not the mark: after a restart that failed, the next try has to do it.
    # One that is still starting may not listen yet, so off goes by the file.
    if _portal_open() if on else not tls.portal_socket().exists():
        return
    try:
        # The relay notices the new dashboard and calls again.
        _systemctl("restart", unit=DASHBOARD)
    except RelayError:
        if on:
            mark.unlink(missing_ok=True)  # or the next start would open it after all
        raise


def portal(on: bool) -> None:
    """Whether the relay's own page for parents reaches the dashboard. The dashboard
    itself asks for root's mark: the relay service cannot give it to itself."""
    with _changing():
        if on and not config_path().exists():
            raise RelayError("The relay is off. Connect first.")
        _portal(on)


def _boot() -> int:
    """Seconds since the computer started, asleep or not. Setting the clock does not move it."""
    return int(time.clock_gettime(time.CLOCK_BOOTTIME))


class Reporter:
    """Keep the start of an outage even when its cause changes."""

    state = ""
    since = 0  # by _boot()

    def change(self, state: str) -> None:
        if state == self.state:
            return
        if not self.state or "connected" in (self.state, state):
            self.since = _boot()
        self.state = state
        _write(STATUS, {"state": state, "since": self.since})
        logging.getLogger(__name__).info(MESSAGES[state])


def status() -> dict:
    """Root reads this. Only known states and a plausible time may come back."""
    try:
        since = int(config_path().stat().st_mtime)
    except FileNotFoundError:
        return {"state": "off", "since": None, "message": MESSAGES["off"], "portal": False}
    state = "unknown"
    try:
        raw, st = read_untrusted(STATUS, 512)
        data = json.loads(raw)
        when, reason = data["since"], data["state"]
        if (
            st.st_size == len(raw)
            and type(when) is int
            and 0 <= when <= (now := _boot())
            and reason in MESSAGES
            and reason not in ("off", "unknown")
        ):
            state, since = reason, int(time.time()) - (now - when)
    except OSError, ValueError, TypeError, KeyError, RecursionError:
        pass
    return {
        "state": state,
        "since": datetime.fromtimestamp(since).astimezone().isoformat(),
        "message": MESSAGES[state],
        "portal": tls.portal_mark().exists(),
    }


def warning() -> str | None:
    report = status()
    if report["state"] not in ("off", "connected"):
        since = datetime.fromisoformat(report["since"])
        # A file from the future: the clock was set back, and nobody knows for how long
        if not 0 <= time.time() - since.timestamp() < 300:
            return f"Relay offline for at least five minutes. {report['message']}"
    return None
