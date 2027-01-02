"""A local line server and the dashboard's private socket. No other network."""

import asyncio
import json
import logging
import ssl
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace

import pytest
from websockets.asyncio.server import serve
from websockets.protocol import State

from familymon import relay
from familymon.dashboard import tls
from familymon.relay import client
from familymon.relay.report import MAX_BYTES, socket_path

KEY = "a" * 64
TOKEN = "only-for-the-test"
LINE = "a_-" + "0" * 40
PATH = "/api/laptop/line"


def request(line=LINE):
    return json.dumps({"type": "open", "line": line})


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(tls, "subject_names", lambda: ["IP:127.0.0.1"])
    cert = tls.ensure(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert.cert))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert.cert, cert.key)
    monkeypatch.setattr(tls, "LINE_SOCKET", tmp_path / "dashboard.sock")
    monkeypatch.setattr(tls, "line_key", lambda: KEY)
    monkeypatch.setattr(relay, "STATUS", tmp_path / "status.json")
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path))
    relay.config_path().touch()
    return context


@asynccontextmanager
async def laptop(context, *, process_request=None, protocol="family-line.1"):
    calls = asyncio.Queue()
    sockets = asyncio.Queue()
    writers = []

    async def accept(ws):
        calls.put_nowait(ws)
        await ws.wait_closed()

    def dashboard(reader, writer):
        writers.append(writer)
        sockets.put_nowait((reader, writer))

    unix = await asyncio.start_unix_server(dashboard, tls.LINE_SOCKET)
    async with (
        unix,
        serve(
            accept,
            "127.0.0.1",
            0,
            ssl=context,
            process_request=process_request,
            subprotocols=[protocol] if protocol else None,
        ) as server,
    ):
        url = f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        task = asyncio.create_task(client.run(url, TOKEN))
        try:
            async with asyncio.timeout(6):
                yield calls, sockets
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            for writer in writers:
                writer.close()
                await writer.wait_closed()


async def test_both_ways_and_either_end(local, monkeypatch):
    options = []
    real = client._Direct

    def connect(url, **kw):
        options.append(kw)
        return real(url, **kw)

    monkeypatch.setattr(client, "_Direct", connect)
    async with laptop(local) as (calls, sockets):
        call = await calls.get()
        assert call.request.path == PATH
        assert call.request.headers["Line-Key"] == KEY
        assert options[0]["ping_interval"] == 20 and options[0]["ping_timeout"] == 10
        assert options[0]["proxy"] is None
        for bad in [
            "{",
            "[]",
            '{"type":"other","line":"' + LINE + '"}',
            request(None),
            request(LINE[:-1]),
            request(LINE + "x"),
            request("/" * 43),
            request().encode(),
        ]:
            await call.send(bad)
        await call.send(request())
        line = await calls.get()
        assert line.request.path == f"{PATH}/{LINE}"
        assert "Line-Key" not in line.request.headers
        for ws in (call, line):
            assert ws.subprotocol == "family-line.1"
            assert ws.request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert relay.status()["state"] == "connected"
        assert sockets.qsize() == 1
        reader, writer = await sockets.get()
        await line.send(b"")
        for data in [b"\x16", b"x" * 65536, b"\x00\xff"]:
            await line.send(data)
            assert await reader.readexactly(len(data)) == data
        data = bytes(range(256)) * 1024
        writer.write(data)
        await writer.drain()
        received = bytearray()
        while len(received) < len(data):
            part = await line.recv()
            assert isinstance(part, bytes) and 0 < len(part) <= 65536
            received.extend(part)
        assert received == data
        writer.close()
        await line.wait_closed()
        await call.send(request("b" * 43))
        line = await calls.get()
        reader, _ = await sockets.get()
        await line.close()
        assert await reader.read() == b""


@pytest.mark.parametrize("data", [b"GET /", b"\x15", "text", b"\x16" + b"x" * 65536])
async def test_bad_line_closes_without_forwarding(local, data):
    async with laptop(local) as (calls, sockets):
        call = await calls.get()
        await call.send(request())
        line = await calls.get()
        reader, _ = await sockets.get()
        await line.send(b"")
        await line.send(data)
        await line.wait_closed()
        assert await reader.read() == b""


async def test_portal_line_ends_the_tls_here(local):
    asked = asyncio.Queue()

    async def dashboard(reader, writer):
        asked.put_nowait(await reader.readline())
        writer.write(b"answer")
        writer.close()

    door = await asyncio.start_unix_server(dashboard, tls.portal_socket(), ssl=local)
    async with door, laptop(local) as (calls, sockets):
        call = await calls.get()
        assert json.loads(await call.recv()) == {"type": "hello", "portal": True}
        await call.send(json.dumps({"type": "open", "line": "b" * 43, "to": "elsewhere"}))
        await call.send(json.dumps({"type": "open", "line": LINE, "to": "portal"}))
        line = await calls.get()
        assert line.request.path == f"{PATH}/{LINE}"
        await line.send(b"GET /api/state HTTP/1.1\r\n")
        assert await line.recv() == b"answer"
        await asyncio.sleep(0.05)
        assert line.state is State.OPEN  # the server has the last word
        assert await asked.get() == b"GET /api/state HTTP/1.1\r\n"
        await line.close()
        assert sockets.empty()


async def test_portal_line_without_an_answer_ends_at_once(local):
    async def dashboard(_reader, writer):
        writer.close()

    door = await asyncio.start_unix_server(dashboard, tls.portal_socket(), ssl=local)
    async with door, laptop(local) as (calls, _):
        call = await calls.get()
        await call.recv()
        await call.send(json.dumps({"type": "open", "line": LINE, "to": "portal"}))
        line = await calls.get()
        async with asyncio.timeout(2):
            await line.wait_closed()


async def test_portal_line_is_refused_until_it_is_switched_on(local):
    async with laptop(local) as (calls, sockets):
        call = await calls.get()
        await call.send(json.dumps({"type": "open", "line": LINE, "to": "portal"}))
        assert json.loads(await call.recv()) == {"type": "failed", "line": LINE}
        assert calls.empty() and sockets.empty()


async def test_six_including_opening_lines_no_duplicates_and_loss(local):
    async with laptop(local) as (calls, sockets):
        call = await calls.get()
        ids = [str(i) * 43 for i in range(7)]
        for i in [0, 0, 1, 2, 3, 4, 5, 6]:
            await call.send(request(ids[i]))
        for i in [0, 6]:
            assert json.loads(await call.recv()) == {"type": "failed", "line": ids[i]}
        lines = [await calls.get() for _ in range(6)]
        assert {line.request.path for line in lines} == {f"{PATH}/{i}" for i in ids[:6]}
        assert calls.empty() and sockets.qsize() == 6
        await call.close()
        for line in lines:
            await line.wait_closed()
            reader, _ = await sockets.get()
            assert await reader.read() == b""


async def test_no_dashboard_and_refused_line(local):
    def refuse(ws, req):
        if req.path != PATH:
            return ws.respond(403, "no")
        return None

    async with laptop(local, process_request=refuse) as (calls, sockets):
        call = await calls.get()
        for i in range(2):
            if i:
                tls.LINE_SOCKET.unlink()
            await call.send(request())
            assert json.loads(await call.recv()) == {"type": "failed", "line": LINE}
        reader, _ = await sockets.get()
        assert await reader.read() == b""
        assert sockets.empty() and calls.empty()


async def test_stalled_open(local, monkeypatch):
    assert client.OPEN_SECONDS == 8
    monkeypatch.setattr(client, "OPEN_SECONDS", 0.3)
    release = asyncio.Event()

    async def stall(ws, req):
        if req.path != PATH:
            await release.wait()

    async with laptop(local, process_request=stall) as (calls, sockets):
        try:
            call = await calls.get()
            await call.send(request())
            reader, _ = await sockets.get()
            assert json.loads(await call.recv()) == {"type": "failed", "line": LINE}
            assert await reader.read() == b""
        finally:
            release.set()


@pytest.mark.parametrize(
    ("code", "state"),
    [
        (403, "refused"),
        (4401, "refused"),
        (4409, "replaced"),
        (1000, "lost"),
        (500, "lost"),
        (302, "lost"),
        (None, "protocol"),
    ],
)
async def test_ends_and_refusals(local, monkeypatch, caplog, code, state):
    caplog.set_level(logging.INFO, logger="familymon.relay")
    tried = []

    def refuse(ws, req):
        tried.append(req.path)
        if code and code < 1000:
            response = ws.respond(code, TOKEN)
            if code == 302:
                response.headers["Location"] = "/wrong"
            return response
        return None

    waits = asyncio.Queue()

    async def sleep(seconds):
        waits.put_nowait(seconds)
        await asyncio.Future()

    monkeypatch.setattr(client, "_sleep", sleep)
    async with laptop(
        local, process_request=refuse, protocol="family-line.1" if code else None
    ) as (calls, _):
        if code and code >= 1000:
            call = await calls.get()
            await call.close(code, TOKEN)
        delay = await waits.get()
        assert tried == [PATH]
        assert relay.status()["state"] == state
        if state == "refused":
            assert delay == 3600 and "hour" in relay.status()["message"]
        else:
            assert 0.8 <= delay <= 1
    assert relay.MESSAGES[state] in caplog.text
    for secret in (TOKEN, KEY, "127.0.0.1", LINE):
        assert secret not in caplog.text + relay.STATUS.read_text()


async def test_wait_counts_sleep_and_wake_ends_call(local, monkeypatch):
    now = [0]

    async def wake(delay):
        assert delay <= 5
        now[0] += 3600

    monkeypatch.setattr(client, "_boot", lambda: now[0])
    monkeypatch.setattr(asyncio, "sleep", wake)
    await client._sleep(3600)
    assert now == [3600]
    tls.LINE_SOCKET.touch()
    await client._watch(tls.LINE_SOCKET.stat().st_ino)
    assert now == [7200]


@pytest.mark.parametrize("limit", ["IDLE", "LIFETIME", "TOTAL"])
async def test_line_limits(local, monkeypatch, limit):
    assert (client.IDLE, client.LIFETIME, client.TOTAL) == (60, 600, 32 * 1024 * 1024)
    monkeypatch.setattr(client, limit, 4 if limit == "TOTAL" else 0.25)
    async with laptop(local) as (calls, sockets):
        call = await calls.get()
        await call.send(request())
        line = await calls.get()
        reader, writer = await sockets.get()
        await line.send(b"\x16x")
        assert await reader.readexactly(2) == b"\x16x"
        if limit == "TOTAL":
            writer.write(b"ab")
            assert await line.recv() == b"ab"
        if limit == "IDLE":
            await line.send(b"")
        await line.wait_closed()
        assert await reader.read() == b""


async def test_backoff_jitter_minute_restart_and_new_key(local, monkeypatch):
    from types import SimpleNamespace

    tls.LINE_SOCKET.touch()
    keys = []
    waits = []
    now = [0]
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(client, "_boot", lambda: now[0])
    monkeypatch.setattr(tls, "line_key", lambda: f"{len(keys):064x}")

    @asynccontextmanager
    async def socket(url, token, key):
        keys.append(key)
        yield SimpleNamespace(close_code=1000)

    async def orders(*args):
        now[0] += 60 if len(keys) == 9 else 59

    async def sleep(seconds):
        if len(waits) == 9:
            raise asyncio.CancelledError

    def choose(low, high):
        assert 0 < low < high
        waits.append(high)
        return low

    monkeypatch.setattr(client.random, "uniform", choose)
    monkeypatch.setattr(client, "_socket", socket)
    monkeypatch.setattr(client, "_orders", orders)
    monkeypatch.setattr(client, "_sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await client.run("https://guard.example.org", TOKEN)
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 1]
    assert len(set(keys)) == 9


@pytest.mark.parametrize("slow", ["app", "dashboard"])
async def test_back_pressure_and_cancellation(slow):
    blocked = asyncio.Event()
    reads = []
    stopped = []

    class Stream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if slow == "dashboard":
                reads.append("app")
                return b"\x16"
            await asyncio.Future()
            return None

        async def read(self, size):
            if slow == "app":
                reads.append("dashboard")
                return b"bytes"
            await asyncio.Future()
            return None

        def write(self, data):
            assert data == b"\x16"

        async def drain(self):
            blocked.set()
            try:
                await asyncio.Future()
            finally:
                stopped.append(True)

        async def send(self, data):
            assert data == b"bytes"
            await self.drain()

    stream = Stream()
    async with asyncio.timeout(1):
        task = asyncio.create_task(client._copy(stream, stream, stream))
        await blocked.wait()
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(reads) == 1 and stopped == [True]


async def test_cancel_while_opening_closes_dashboard(local):
    release = asyncio.Event()

    async def stall(ws, req):
        if req.path != PATH:
            await release.wait()

    async with laptop(local, process_request=stall) as (calls, sockets):
        try:
            call = await calls.get()
            await call.send(request())
            reader, _ = await sockets.get()
            await call.close()
            assert await reader.read() == b""
        finally:
            release.set()


async def test_no_tls_no_call(local, monkeypatch):
    tls.LINE_SOCKET.touch()

    def no_tls():
        raise tls.TlsError

    monkeypatch.setattr(tls, "line_key", no_tls)
    monkeypatch.setattr(client, "_Direct", lambda *a, **kw: pytest.fail("tried the relay"))

    async def stop(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(client, "_sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        await client.run("https://guard.example.org", TOKEN)
    assert relay.status()["state"] == "dashboard"


def report_message(**changes):
    return json.dumps(
        {
            "type": "report",
            "v": 1,
            "at": "2027-01-02T16:20:00+01:00",
            "date": "2027-01-02",
            "version": "0.0.1",
            "now": {"kind": None, "by": None, "until": None},
            "minutes": {"games": 20},
            "games": {"left": 130, "limit": 150, "off_today": False},
            "open_until": "22:00",
            "recording": {"ok": True, "since": None},
            "tasks": [],
            "distractions": {"count": 0, "minutes": 0},
            "questions": 0,
            **changes,
        }
    )


async def test_report_timing(monkeypatch):
    time = [0]
    polled, sent = [], []

    async def read():
        polled.append(time[0])
        if time[0] == 330:
            return '{"type":"report","v":1}'
        if time[0] == 360:
            raise FileNotFoundError
        return report_message(
            at=f"2027-01-02T16:{20 + time[0] // 60:02d}:{time[0] % 60:02d}+01:00",
            minutes={"games": 20 + time[0] // 60},
            games={"left": 130 - time[0] // 60, "limit": 150, "off_today": False},
            open_until="22:00" if time[0] < 330 else "23:00",
        )

    async def send(message):
        sent.append((time[0], json.loads(message)["open_until"]))

    async def sleep(seconds):
        time[0] += seconds
        if time[0] > 420:
            raise asyncio.CancelledError

    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: time[0]))
    monkeypatch.setattr(client, "_read_report", read)
    monkeypatch.setattr(client.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await client._send_reports(SimpleNamespace(send=send))
    assert polled == list(range(0, 421, 30))
    assert sent == [(0, "22:00"), (300, "22:00"), (390, "23:00")]


@pytest.mark.parametrize(
    "answer",
    [
        None,
        b"",
        b"invalid json",
        b"\xff",
        b"slow",
        report_message(minutes={"unexpected": 3}).encode(),
        b"x" * (MAX_BYTES + 1),
    ],
)
async def test_bad_dashboard_report_leaves_old_server_and_buttons_working(
    local, monkeypatch, answer
):
    message = report_message()
    valid = message.encode().ljust(MAX_BYTES)
    release = asyncio.Event()
    polled = asyncio.Event()
    writes = 0

    async def dashboard(_reader, writer):
        nonlocal writes
        writes += 1
        try:
            if writes == 1 and answer == b"slow":
                await release.wait()
            elif raw := (answer if writes == 1 else valid):
                writer.write(raw)
                await writer.drain()
        finally:
            writer.close()

    real_read = client._read_report

    async def read():
        polled.set()
        return await real_read()

    monkeypatch.setattr(client, "_read_report", read)
    monkeypatch.setattr(client, "REPORT_TIMEOUT", 0.1)
    monkeypatch.setattr(client, "REPORT_POLL", 0.2)
    unix = await asyncio.start_unix_server(dashboard, socket_path())
    async with unix, laptop(local) as (calls, sockets):
        try:
            if answer is None:
                socket_path().unlink()
            call = await calls.get()
            await polled.wait()
            # An old server opens lines as usual and never replies to a report.
            await call.send(request())
            line = await calls.get()
            reader, writer = await sockets.get()
            await line.send(b"\x16")
            assert await reader.readexactly(1) == b"\x16"
            writer.write(b"reply")
            assert await line.recv() == b"reply"
            if answer is not None:
                assert await call.recv() == valid.decode()
                assert writes >= 2
                await call.send(request("b" * 43))
                assert (await calls.get()).request.path == f"{PATH}/{'b' * 43}"
            assert relay.status()["state"] == "connected"
        finally:
            release.set()
