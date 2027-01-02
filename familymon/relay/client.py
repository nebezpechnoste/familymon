"""One standing call. Each open line carries the app's own TLS to the dashboard."""

import asyncio
import json
import logging
import os
import random
import re
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from familymon.dashboard import tls
from familymon.relay import Reporter, server
from familymon.relay import report as day_report

PROTOCOL = "family-line.1"
MESSAGE = 64 * 1024
MAX_LINES = 6
OPEN_SECONDS = 8
IDLE = 60
LAST_BYTES = 10  # of an answer, on their way to a slow reader
LIFETIME = 600
TOTAL = 32 * 1024 * 1024
REPORT_POLL = 30
REPORT_REFRESH = 300
REPORT_TIMEOUT = 2
# Even a failed handshake or a close reason can contain secrets.
_quiet = logging.Logger("line")
_quiet.disabled = True


class _Direct(connect):
    def process_redirect(self, exc):
        return exc  # never forward the token or Line-Key


class WrongProtocol(Exception):
    pass


@asynccontextmanager
async def _socket(url: str, token: str, key: str | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Line-Key"] = key
    ws = await _Direct(
        url,
        additional_headers=headers,
        subprotocols=[PROTOCOL],
        proxy=None,
        compression=None,
        max_size=MESSAGE,
        max_queue=2,
        logger=_quiet,
        open_timeout=OPEN_SECONDS,
        close_timeout=1,
        ping_interval=20 if key is not None else None,
        ping_timeout=10,
    )
    try:
        if ws.subprotocol != PROTOCOL:
            raise WrongProtocol
        yield ws
    finally:
        # close_timeout bounds waiting for the reply, but a peer that stopped
        # reading can block the write of the close frame itself.
        try:
            async with asyncio.timeout(2):
                await ws.close()
        finally:
            ws.transport.abort()


async def _first(*jobs) -> None:
    """Either direction ending, even normally, ends both."""
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _copy(
    ws: ClientConnection,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    portal: bool = False,
):
    clock = asyncio.get_running_loop().time
    end = clock() + LIFETIME
    left = TOTAL

    def count(data: bytes) -> bool:
        nonlocal left
        left -= len(data)
        idle.reschedule(min(end, clock() + IDLE))
        return left >= 0

    async def to_dashboard():
        first = True
        async for data in ws:
            if not isinstance(data, bytes):
                return
            if not data:
                continue
            if (first and not portal and data[0] != 0x16) or not count(data):
                return
            first = False
            writer.write(data)
            await writer.drain()
            if not left:
                return

    async def to_app():
        passed = False
        while data := await reader.read(MESSAGE):
            if not count(data):
                return
            await ws.send(data)
            passed = True
            if not left:
                return
        if portal and passed:
            # The dashboard closes after its one answer. The end of it may still be on its
            # way to a slow reader, so the server closes the line when it has all.
            with suppress(TimeoutError):
                async with asyncio.timeout(LAST_BYTES):
                    await ws.wait_closed()

    async with asyncio.timeout_at(min(end, clock() + IDLE)) as idle:
        await _first(to_dashboard(), to_app())


async def _failed(call: ClientConnection, line: str) -> None:
    try:
        async with asyncio.timeout(5):
            await call.send(json.dumps({"type": "failed", "line": line}))
    except TimeoutError, ConnectionClosed:
        call.transport.abort()


async def _dashboard(portal: bool):
    if not portal:
        return await asyncio.open_unix_connection(tls.LINE_SOCKET)
    # The dashboard speaks TLS on each of its sockets. Here it ends in this service.
    return await asyncio.open_unix_connection(
        tls.portal_socket(), ssl=tls.local_context(), server_hostname="localhost"
    )


async def _line(call: ClientConnection, url: str, token: str, line: str, portal: bool) -> None:
    opened = False
    try:
        async with asyncio.timeout(OPEN_SECONDS) as opening:
            reader, writer = await _dashboard(portal)
            try:
                async with _socket(f"{url}/{line}", token) as ws:
                    opening.reschedule(None)
                    opened = True
                    await _copy(ws, reader, writer, portal)
            finally:
                # Flush any last bytes that drain() left below its watermark.
                writer.close()
                try:
                    async with asyncio.timeout(1):
                        await writer.wait_closed()
                finally:
                    writer.transport.abort()
    except OSError, WebSocketException, WrongProtocol:
        if not opened:
            await _failed(call, line)


async def _orders(call: ClientConnection, url: str, token: str) -> None:
    lines = {}
    async with asyncio.TaskGroup() as group:
        try:
            if tls.portal_socket().exists():
                await call.send(json.dumps({"type": "hello", "portal": True}))
            async for message in call:
                line, portal = _requested(message)
                if line is None:
                    continue
                if line in lines or len(lines) >= MAX_LINES:
                    await _failed(call, line)
                    continue
                task = group.create_task(_line(call, url, token, line, portal))
                lines[line] = task
                task.add_done_callback(lambda _, name=line: lines.pop(name))
        except ConnectionClosed:
            pass  # the caller checks the close code
        finally:
            for task in lines.values():
                task.cancel()


def _requested(message: str | bytes) -> tuple[str | None, bool]:
    """The line to open, and whether it is for the relay's own page."""
    if isinstance(message, str):
        try:
            order = json.loads(message)
        except ValueError, RecursionError:
            return None, False
        if isinstance(order, dict) and order.get("type") == "open":
            line, to = order.get("line"), order.get("to")
            if (
                isinstance(line, str)
                and re.fullmatch(r"[a-zA-Z0-9_-]{43}", line)
                and to in (None, "portal")
            ):
                return line, to == "portal"
    return None, False


async def _read_report() -> str:
    reader, writer = await asyncio.open_unix_connection(day_report.socket_path())
    try:
        try:
            await reader.readexactly(day_report.MAX_BYTES + 1)
        except asyncio.IncompleteReadError as eof:
            return eof.partial.decode("utf-8")
        raise ValueError("Day report too large")
    finally:
        writer.close()


async def _send_reports(call: ClientConnection) -> None:
    last = None
    sent = 0.0
    while True:
        polled = time.monotonic()
        try:
            async with asyncio.timeout(REPORT_TIMEOUT):
                message = await _read_report()
                state = day_report.decode(message)
                del state["at"], state["minutes"], state["games"]["left"]
                if last != state or polled - sent >= REPORT_REFRESH:
                    await call.send(message)
                    last, sent = state, polled
        except OSError, WebSocketException, ValueError, RecursionError:
            # A missing, slow or bad report must leave the standing call alone.
            pass
        await asyncio.sleep(max(0, polled + REPORT_POLL - time.monotonic()))


def _boot() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


async def _sleep(seconds: float) -> None:
    # asyncio's clock stands still over suspend. Count that time too.
    until = _boot() + seconds
    while (left := until - _boot()) > 0:
        await asyncio.sleep(min(left, 5))


async def _watch(inode: int) -> None:
    # A wake or a dashboard restart calls for a fresh connection and key.
    suspended = _boot() - time.monotonic()
    while True:
        await asyncio.sleep(5)
        if _boot() - time.monotonic() > suspended + 1 or tls.LINE_SOCKET.stat().st_ino != inode:
            return


async def run(url: str, token: str) -> None:
    url = f"wss://{server(url)}/api/laptop/line"
    report = Reporter()
    delay = 1
    while True:
        reason = "lost"
        started = None
        try:
            inode = tls.LINE_SOCKET.stat().st_ino
            key = await asyncio.to_thread(tls.line_key)
        except OSError, tls.TlsError:
            reason = "dashboard"
        else:
            try:
                async with _socket(url, token, key) as call:
                    started = time.monotonic()
                    report.change("connected")
                    await _first(_orders(call, url, token), _watch(inode), _send_reports(call))
                    if call.close_code == 4401:
                        reason = "refused"
                    elif call.close_code == 4409:
                        reason = "replaced"
            except InvalidStatus as e:
                if e.response.status_code == 403:
                    reason = "refused"
            except WrongProtocol:
                reason = "protocol"
            except OSError, WebSocketException:
                pass
        report.change(reason)
        if started is not None and time.monotonic() - started >= 60:
            delay = 1
        if reason == "refused":
            await _sleep(3600)
        else:
            await _sleep(random.uniform(delay * 0.8, delay))
            delay = min(60, delay * 2)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        config = json.loads(Path(os.environ["CREDENTIALS_DIRECTORY"], "relay.json").read_bytes())
        asyncio.run(run(config["url"], config["token"]))
    except Exception:
        # No tracebacks containing a URL, a header, or text supplied by a peer.
        raise SystemExit("The relay service could not run.") from None


if __name__ == "__main__":
    main()
