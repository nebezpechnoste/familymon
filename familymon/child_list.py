"""The child's own page: today's to-do list, and a button to say "done".

No password: whoever sits at the laptop may look and say so. That is only safe
because of what is missing here. The page runs as an account of its own, sees a
copy of today's list that root wrote (ops.publish_child_list) and can leave one
kind of file: a claim that a task is done (policy/claims.py). A parent approves,
elsewhere. Do not import the dashboard, the database or the policy here.

A study task has no button until its questions are answered: the study app says
when they are (policy/study.py). Until then there is a link to them.
"""

import asyncio
import json
import os
import socket
from datetime import date, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.requests import ClientDisconnect

from familymon.config import CHILD_LIST_PORT, child_list_dir
from familymon.policy.claims import write_claim

MAX_BODY = 1024
HOSTS = frozenset(f"{name}:{CHILD_LIST_PORT}" for name in ("127.0.0.1", "localhost"))
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
}
# The title stays the same whatever is on the list: familymon goes by window
# titles, and "YouTube homework" in one would count as YouTube.
PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="60;url=/">
<title>My to-do list</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ margin: 0; background: light-dark(#f3f4f6, #111827); color: light-dark(#1f2937, #f3f4f6);
  font: 18px/1.5 system-ui, sans-serif; }}
main {{ max-width: 620px; margin: 0 auto; padding: 32px 16px; }}
h1 {{ font-size: 28px; margin: 0 0 4px; }}
p {{ margin: 8px 0; }}
ul {{ list-style: none; margin: 20px 0; padding: 0; }}
li {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 8px 16px; background: light-dark(#fff, #1f2937); border-radius: 12px; padding: 14px 18px;
  margin: 10px 0; }}
.what {{ flex: 1 1 14em; min-width: 0; overflow-wrap: anywhere; }}
.note, .muted {{ color: light-dark(#4b5563, #d1d5db); font-size: 15px; }}
.note {{ display: block; }}
.approved {{ color: light-dark(#166534, #86efac); font-weight: 600; }}
.sent {{ background: light-dark(#dbeafe, #1e3a8a); border-radius: 12px; padding: 12px 18px; }}
.sorry {{ background: light-dark(#fee2e2, #7f1d1d); border-radius: 12px; padding: 12px 18px; }}
form {{ margin: 0; }}
button {{ font: inherit; font-weight: 600; color: #fff; background: #1d4ed8; border: 0;
  border-radius: 8px; padding: 8px 20px; min-height: 44px; cursor: pointer; }}
a {{ color: light-dark(#1d4ed8, #93c5fd); }}
button:focus-visible {{ outline: 3px solid light-dark(#1f2937, #fff); outline-offset: 2px; }}
</style>
</head>
<body><main>
<h1>My to-do list</h1>
{body}
</main></body>
</html>
"""


def read_today(directory: Path, today: date) -> dict[str, Any] | None:
    """Root's copy of the list, or None while there is none for today."""
    try:
        got = json.loads((directory / "today.json").read_text())
    except OSError, ValueError:
        return None
    return got if isinstance(got, dict) and got.get("day") == today.isoformat() else None


def _claimable(t: dict[str, Any]) -> bool:
    study = t.get("study")
    return t["state"] == "open" and (study is None or study["finished"])


def _study(study: dict[str, Any], day: str) -> str:
    """How far a study task is, how old that is, and what happens at the end."""
    if study["total"] is None:
        say = "No numbers from the study app yet"
    else:
        at = datetime.fromisoformat(study["at"])
        when = f"{at:%H:%M}" if at.date().isoformat() == day else f"{at:%d.%m. %H:%M}"
        say = f"{study['closed']} of {study['total']} questions, as of {when}"
    notes = [say]
    if study["opens"] and not study["finished"]:
        notes.append(
            f"Approved by itself when all are answered, at least {study['min_right']}% right"
        )
    if study["too_few"]:
        notes.append(
            f"Fewer than {study['min_right']}% were right the first time. "
            "Ask a parent what to do next."
        )
    return "".join(f'<span class="note">{escape(n)}</span>' for n in notes)


def _task(t: dict[str, Any], day: str) -> str:
    note = link = ""
    study = t.get("study")
    if study is not None and study["link"]:
        name = escape(f"Open the questions: {t['title']}")
        link = f'<a href="{escape(study["link"])}" aria-label="{name}">Open the questions</a>'
    if t["state"] == "approved":
        right = '<span class="approved">Approved</span>'
    elif t["state"] == "claimed":
        right = '<span class="muted">Waiting for a parent</span>'
        if study is not None and study["too_few"]:
            right = link + right
    else:
        if not t["counts"]:
            note = '<span class="note">Does not count today</span>'
        right = link
    if study is not None and t["state"] != "approved":
        note = _study(study, day) + note
    if _claimable(t):
        right += (
            '<form method="post" action="/done">'
            f'<input type="hidden" name="task" value="{escape(t["id"])}">'
            f'<input type="hidden" name="day" value="{escape(day)}">'
            f'<button aria-label="Done: {escape(t["title"])}">Done</button></form>'
        )
    return f'<li><span class="what">{escape(t["title"])}{note}</span>{right}</li>'


def render(got: dict[str, Any] | None, say: str = "", kind: str = "sorry") -> str:
    parts = [f'<p class="{kind}" role="alert">{escape(say)}</p>'] if say else []
    if got is None:
        parts.append("<p>Today's list is not ready yet. This page looks again in a minute.</p>")
    elif got["error"]:
        parts.append("<p>The list cannot be read. Please tell a parent.</p>")
    elif not got["tasks"]:
        parts.append("<p>Nothing on your list today.</p>")
    else:
        goals = [t["study"] for t in got["tasks"] if t.get("study")]
        alone = any(s["opens"] and not s["too_few"] for s in goals)
        who = "a parent or the study app has" if alone else "a parent has"
        if got["holds"]:
            parts.append(f"<p>Free time starts when {who} approved everything.</p>")
        parts.append(f"<ul>{''.join(_task(t, got['day']) for t in got['tasks'])}</ul>")
        only = "" if alone else " Only a parent can approve."
        parts.append(f'<p class="muted">"Done" asks a parent to have a look.{only}</p>')
    return PAGE.format(body="\n".join(parts))


def _page(
    got: dict[str, Any] | None, say: str = "", status: int = 200, kind: str = "sorry"
) -> HTMLResponse:
    return HTMLResponse(render(got, say, kind), status_code=status)


async def _fields(request: Request) -> dict[str, str] | None:
    """The form, or None when it is more than ours can be, or broken off."""
    body = b""
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return None
        form = parse_qs(body.decode("ascii", "replace"), max_num_fields=8)
    except ValueError, ClientDisconnect:
        return None
    return {name: values[0] for name, values in form.items()}


def _open(got: dict[str, Any] | None, task: str) -> bool:
    return got is not None and any(t["id"] == task and _claimable(t) for t in got["tasks"])


def create_app(
    directory: Path | None = None, *, wait_seconds: float = 8.0, poll_seconds: float = 0.1
) -> FastAPI:
    where = directory or child_list_dir()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    asking: dict[str, asyncio.Task[str]] = {}

    async def ask(task: str, today: date) -> str:
        """Leave the claim and wait for root: "listed", "taken" or "lost"."""
        try:
            left = write_claim(where / "claims", task, today)
        except OSError:
            return "lost"
        # Without the wait the button would still be there, as if it had not worked.
        for _ in range(max(1, round(wait_seconds / poll_seconds))):
            await asyncio.sleep(poll_seconds)
            if not _open(read_today(where, today), task):
                return "listed"
        try:
            # Taken back, so that it does not count after the child was told it failed.
            left.unlink()
        except FileNotFoundError:
            return "taken"
        return "lost"

    @app.middleware("http")
    async def only_from_here(request: Request, call_next) -> Response:
        # A page of somebody else's can point its own name at this address
        # (DNS rebinding) or send a form here. The first shows in Host, the
        # second in Origin, which browsers send with every POST.
        host = (request.headers.get("host") or "").lower()
        ours = host in HOSTS
        if ours and request.method not in ("GET", "HEAD"):
            ours = (request.headers.get("origin") or "").lower() == f"http://{host}"
        response = await call_next(request) if ours else Response("not from here", 403)
        response.headers.update(HEADERS)
        return response

    @app.get("/")
    async def show() -> HTMLResponse:
        return _page(read_today(where, date.today()))

    @app.post("/done")
    async def done(request: Request) -> Response:
        form = await _fields(request)
        if form is None:
            return Response("too large", 413)
        today = date.today()
        got = read_today(where, today)
        if form.get("day") != today.isoformat():
            return _page(got, "That was the list of another day. This is today's.", 409)
        task = form.get("task", "")
        if not _open(got, task):
            return RedirectResponse("/", 303)  # said already, approved, or taken off the list
        # A second click, or a second tab, waits for the answer to the first: both
        # would write and take back the same file.
        if task not in asking:
            asking[task] = asyncio.create_task(ask(task, today))
            asking[task].add_done_callback(lambda _: asking.pop(task, None))
        answer = await asyncio.shield(asking[task])
        if answer == "listed":
            return RedirectResponse("/", 303)
        got = read_today(where, today)
        if answer == "taken":
            # Root has the file, but has not said that it is on the list.
            return _page(
                got,
                "Sent, but not on the list yet. If the button is still here in a minute, "
                "press it again or tell a parent.",
                202,
                "sent",
            )
        return _page(got, "That did not get through. Try again, or tell a parent.", 503)

    return app


def serve() -> None:
    """On the socket that systemd holds for us (sd_listen_fds(3))."""
    import uvicorn

    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise RuntimeError("needs familymon-list.socket: systemctl start familymon-list.socket")
    config = uvicorn.Config(
        create_app(),
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        server_header=False,
        limit_concurrency=40,
        timeout_keep_alive=5,
    )
    uvicorn.Server(config).run(sockets=[socket.socket(fileno=3)])
