"""Both listeners of the shipped uvicorn, including uvloop and the TLS layer."""

import asyncio
import base64
import json
import ssl
import stat

import uvicorn
import uvloop
from click.testing import CliRunner

from familymon.cli import main
from familymon.dashboard import app, tls
from familymon.dashboard.control import MAX_FAILURES
from familymon.relay.report import decode, socket_path
from tests.test_dashboard import sessions  # noqa: F401


def test_dashboard_line(tmp_path, monkeypatch, sessions):  # noqa: F811
    tmp_path.chmod(0o2750)
    path = tmp_path / "dashboard.sock"
    monkeypatch.setattr(tls, "LINE_SOCKET", path)
    monkeypatch.setattr(tls, "subject_names", lambda: ["DNS:guard.example.org"])
    cert = tls.ensure(tmp_path)
    context = ssl.create_default_context(cafile=str(cert.cert))
    path.touch()  # left over from a crash
    socket_path().touch()
    tls.portal_socket().touch()
    (tmp_path / "requests").mkdir()
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path))
    tls.portal_mark().touch()
    create = app.create_app
    monkeypatch.setattr(
        app, "create_app", lambda **kw: create(session_factory=sessions, user="u", pwd="p", **kw)
    )
    presses = []

    def submit(directory, store, action, **kw):
        presses.append(action)
        return "id", "ok", {}

    monkeypatch.setattr(app, "submit", submit)
    scopes = []
    why = app._why_not

    def observe(request, own):
        scopes.append((request.scope["server"], request.scope["client"]))
        return why(request, own)

    monkeypatch.setattr(app, "_why_not", observe)

    async def check(server):
        assert isinstance(asyncio.get_running_loop(), uvloop.Loop)
        assert not server.config.proxy_headers
        assert stat.S_IMODE(path.stat().st_mode) == 0o660
        report_path = socket_path()
        assert stat.S_IMODE(report_path.parent.stat().st_mode) == 0o2750
        assert report_path.stat().st_gid == report_path.parent.stat().st_gid
        assert stat.S_IMODE(report_path.stat().st_mode) == 0o660
        assert await asyncio.to_thread(tls.line_key) == cert.key_sha256
        port = server.servers[0].sockets[0].getsockname()[1]

        async def post(
            *,
            tcp=False,
            password="p",
            origin="https://guard.example.org",
            route="routine",
            body="routine=free",
        ):
            opts = {"ssl": context, "server_hostname": "guard.example.org"}
            if tcp:
                reader, writer = await asyncio.open_connection("127.0.0.1", port, **opts)
            else:
                reader, writer = await asyncio.open_unix_connection(path, **opts)
            credentials = base64.b64encode(f"u:{password}".encode()).decode()
            writer.write(
                (
                    f"POST /{route} HTTP/1.1\r\nHost: guard.example.org\r\nOrigin: {origin}\r\n"
                    f"Authorization: Basic {credentials}\r\nX-Forwarded-For: 192.0.2.7\r\n"
                    f"X-Relay: 1\r\nLine-Key: {cert.key_sha256}\r\nConnection: close\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n{body}"
                ).encode()
            )
            reply = await reader.read()
            writer.close()
            await writer.wait_closed()
            return int(reply.split()[1])

        async with asyncio.timeout(8):
            # The report comes on connect, even when the reader sends nothing.
            reader, writer = await asyncio.open_unix_connection(report_path)
            try:
                report = decode((await reader.read()).decode())
                assert report["minutes"] == {} and report["tasks"] == []
            finally:
                writer.close()
                await writer.wait_closed()
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", port, ssl=context, server_hostname="guard.example.org"
            )
            try:
                writer.write(
                    b"GET /api/state HTTP/1.1\r\nHost: guard.example.org\r\n"
                    b"Authorization: Basic dTpw\r\nConnection: close\r\n\r\n"
                )
                reply = await reader.read()
                state = json.loads(reply.split(b"\r\n\r\n", 1)[1])
                assert state["date"] == report["date"] and "type" not in state
            finally:
                writer.close()
                await writer.wait_closed()
            door = tls.portal_socket()
            assert stat.S_IMODE(door.stat().st_mode) == 0o660

            async def portal(what, body="", origin="https://portal", host="portal"):
                reader, writer = await asyncio.open_unix_connection(
                    door, ssl=tls.local_context(), server_hostname="localhost"
                )
                writer.write(
                    (
                        f"{what} HTTP/1.1\r\nHost: {host}\r\nOrigin: {origin}\r\n"
                        f"Accept: application/json\r\nConnection: close\r\n"
                        f"Content-Length: {len(body)}\r\n\r\n{body}"
                    ).encode()
                )
                head, _, answer = (await reader.read()).partition(b"\r\n\r\n")
                writer.close()
                await writer.wait_closed()
                return int(head.split()[1]), json.loads(answer)

            code, state = await portal("GET /api/state")
            assert code == 200 and state["control"]["why_not"] is None
            assert (await portal("GET /api/day?day=2027-01-02"))[0] == 200
            assert (await portal("GET /api/study"))[0] == 200
            assert await portal("POST /routine", "routine=free") == (
                200,
                {"id": "id", "outcome": "ok", "error": None},
            )
            assert (await portal("POST /routine", "routine=free", "https://elsewhere"))[0] == 403
            assert presses.pop() == "start" and not presses
            for closed in (
                "GET /",
                "GET /d/2027-01-02",
                "GET /tasks",
                "GET /study",
                "GET /api/captures",
                "GET /api/stats",
                "GET /routine",
                "POST /api/state",
                "GET /api/state/",
                "GET //api/state",
            ):
                assert (await portal(closed))[0] == 404, closed
            forged = await portal("GET /api/captures", host="portal/api/state?x=")
            assert forged[0] in (400, 404)
            tls.portal_mark().unlink()  # off at once, before the restart
            assert (await portal("GET /api/state"))[0] == 404
            assert await post() == 303
            assert scopes[-1] == ((str(path), None), None)
            assert await post(tcp=True) == 403
            assert await post(origin="http://guard.example.org") == 403
            assert await post(origin="https://guard.example.org:8443") == 403
            for _ in range(MAX_FAILURES):
                assert await post(tcp=True, password="bad") == 401
            assert await post(tcp=True) == 429
            for route, body in [
                ("extra", "games=10"),
                ("games", "games=off"),
                ("youtube", "youtube=block"),
                ("todo", "todo=approve&task=a&day=2027-01-02"),
                ("study", "study=look"),
            ]:
                assert await post(route=route, body=body) == 303
            assert presses == [
                "start",
                "extra",
                "games-off",
                "youtube-block",
                "todo-approve",
                "study-look",
            ]
            for _ in range(MAX_FAILURES):
                assert await post(password="bad") == 401
            assert await post() == 429

    monkeypatch.setattr(uvicorn.Server, "main_loop", check)
    env = {
        "FAMILYMON_CONFIG_DIR": str(tmp_path),
        "FAMILYMON_DASH_TLS": "on",
        "FAMILYMON_DASH_LINE": "on",
        "FAMILYMON_DASH_PORT": "0",
        "FAMILYMON_DASH_BIND": "127.0.0.1",
        "FAMILYMON_STATE_DIR": str(tmp_path),
    }
    result = CliRunner().invoke(main, ["dashboard"], env=env, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert not path.exists() and not tls.portal_socket().exists()

    async def without(server):
        assert path.exists() and not tls.portal_socket().exists()

    monkeypatch.setattr(uvicorn.Server, "main_loop", without)
    assert CliRunner().invoke(main, ["dashboard"], env=env, catch_exceptions=False).exit_code == 0
    assert not socket_path().exists()
