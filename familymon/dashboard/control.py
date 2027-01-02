"""The dashboard's buttons (routines and extra time): who may press them, and
how a press reaches root. The app on the parent's phone presses the same ones.

The dashboard runs on the child's own laptop, so everything here assumes the
child can reach the port, too. What stands between them and "free time":
the password; a limit on guessing it (`Throttle`); a refusal to switch
anything for a request that comes from the laptop itself (`from_this_machine`),
so a password read over a shoulder is not enough there; and a port only root
can hand out (`is_privileged`), so nobody else on the laptop can put up a
look-alike page and collect the password. A page the parent opens elsewhere
cannot press a button either (`same_origin`): browsers attach Basic
credentials to cross-site posts.

The process stays unprivileged. A press leaves a request file for
familymon-routine.path; root validates it, applies it and records the outcome
in routines.json, which this module waits for.
"""

import errno
import ipaddress
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from familymon.policy.routines import RoutineStore, write_request

MAX_FAILURES = 10
WINDOW_SECONDS = 15 * 60
# Bounds the table; the oldest entry goes first.
MAX_CLIENTS = 1000


class Throttle:
    """Refuses a client address after MAX_FAILURES wrong passwords within
    WINDOW_SECONDS, right password or not (else guesses sent in parallel
    would still find it). Per address, so a child guessing on the laptop does
    not lock the parent's phone out; it does lock out an SSH tunnel, which
    arrives from the laptop's own address too and could not switch anything."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(host: str | None) -> str:
        if host is None:  # Only the relay socket. An unknown TCP peer is "".
            return "relay"
        # 127.0.0.0/8 is sixteen million addresses for one machine.
        return "own" if is_own_address(host) else host

    def _recent(self, key: str) -> list[float]:
        since = self._clock() - WINDOW_SECONDS
        return [t for t in self._failures.get(key, []) if t > since]

    def blocked(self, host: str | None) -> bool:
        with self._lock:
            return len(self._recent(self._key(host))) >= MAX_FAILURES

    def failed(self, host: str | None) -> None:
        key = self._key(host)
        with self._lock:
            recent = [*self._recent(key), self._clock()][-MAX_FAILURES:]
            self._failures.pop(key, None)
            self._failures[key] = recent
            while len(self._failures) > MAX_CLIENTS:
                self._failures.pop(next(iter(self._failures)))

    def succeeded(self, host: str | None) -> None:
        with self._lock:
            self._failures.pop(self._key(host), None)


def _holds(family: int, address: tuple) -> bool:
    """Whether an interface has this address: the kernel lets us bind exactly
    those. Only "address not available" proves it has not; any other failure,
    such as no descriptors left, counts as ours."""
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.bind(address)
    except OSError as e:
        return e.errno != errno.EADDRNOTAVAIL
    return True


def is_own_address(host: str) -> bool:
    """Whether a client address belongs to this machine: loopback, or any
    address an interface holds. Something that is not an address counts as
    ours, the refusing side."""
    try:
        ip = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_unspecified:
        return True
    if ip.version == 4:
        return _holds(socket.AF_INET, (str(ip), 0))
    if not ip.is_link_local:
        return _holds(socket.AF_INET6, (str(ip), 0))
    # A link-local address binds only together with its interface, which the
    # server does not learn. Ours if any interface has it.
    try:
        interfaces = [index for index, _ in socket.if_nameindex()]
    except OSError:
        return True
    return any(_holds(socket.AF_INET6, (str(ip), 0, 0, i)) for i in interfaces)


def from_this_machine(
    client: str, server: str, own_address: Callable[[str], bool] = is_own_address
) -> bool:
    """Whether a connection was made on the laptop itself. The two ends come
    from the accepted socket: when they are equal, dropping the network
    address after sending the request does not help."""
    return client == server or own_address(client)


def is_privileged(port: int | None) -> bool:
    """A port an ordinary account cannot listen on. On any other the child
    could take the dashboard's place whenever it restarts."""
    return port is not None and 0 < port < 1024


def same_origin(origin: str | None, host: str | None, scheme: str) -> bool:
    """Whether a POST comes from a page this dashboard served. Browsers send
    Origin with every POST; without one the request is refused. The scheme
    counts: whoever answers for the laptop on port 80 is not the dashboard."""
    if not origin or not host:
        return False
    parts = urlsplit(origin)
    return parts.scheme == scheme and parts.netloc.lower() == host.lower()


def submit(
    directory: Path,
    store: RoutineStore,
    action: str,
    *,
    wait_seconds: float = 12.0,
    poll_seconds: float = 0.2,
    **what: Any,
) -> tuple[str, str, dict[str, Any]]:
    """Leave a request, with the fields `what`, and wait for root's answer: its id,
    and "ok", "refused", "timeout" (nobody took it, nothing will happen) or
    "pending" (root took it and is not done). Last what root wrote down about it:
    `error` when it was refused, `preview` for a "study-try"."""
    rid = write_request(directory, action, **what)

    def answer() -> tuple[str, str, dict[str, Any]] | None:
        last = store.answer(rid)
        if last is None:
            return None
        return rid, "ok" if last.get("ok") else "refused", last

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if (got := answer()) is not None:
            return got
        time.sleep(poll_seconds)
    # Take it back, or it could act after the parent was told it did not.
    # Whoever removes the file decides (policy/routines.py, take_requests).
    try:
        (directory / f"{rid}.json").unlink()
    except FileNotFoundError:
        return answer() or (rid, "pending", {})
    return rid, "timeout", {}
