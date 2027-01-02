"""FastAPI dashboard — per-day activity timeline.

Renders a day's timeline of classified captures, a capture-liveness heartbeat
banner, and any lesson-time conflicts.

Auth is HTTP Basic; credentials come from FAMILYMON_DASH_USER /
FAMILYMON_DASH_PASS env vars. The app refuses to start without them.

Binding defaults to 127.0.0.1; set FAMILYMON_DASH_BIND=0.0.0.0 (or a specific
LAN address) to expose on the LAN. We never bind anywhere by accident — the
CLI surfaces the chosen bind in its startup log so misconfiguration is
visible. With TLS the installed dashboard also listens on a private UNIX
socket for the relay.

Routes:
  GET /                — today's timeline (HTML)
  GET /d/{YYYY-MM-DD}  — a specific day's timeline (HTML)
  GET /api/captures    — captures + classifications for the day (JSON)
  GET /api/stats       — seconds-per-category aggregation (JSON)
  GET /api/state       — what holds now and today's totals (JSON, for the app)
  GET /api/day         — a day's timeline (JSON, for the app)
  POST /routine        — switch a routine on or off (dashboard/control.py)
  POST /extra          — extra game time or a later closing time, for today
  POST /games          — no games today, or allow them again
  POST /youtube        — YouTube blocked, allowed or as usual, for today
  POST /todo           — approve a task of today's to-do list, or send it back
  GET, POST /tasks     — preview and add a task in your own words, or take one off
  GET /study           — pick tasks for that list from the study app (HTML)
  GET /api/study       — the same choice (JSON, for the app)
  POST /study          — look what there is, try, add, or take a task off
The routes the app uses are a contract: docs/reference/dashboard-api.md.
"""

import logging
import os
import secrets
from base64 import b64encode
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import sessionmaker

from familymon.config import (
    capture_interval_seconds,
    config_file,
    db_path,
    limits_path,
    programs_path,
    programs_seen_path,
    routine_requests_dir,
    routines_path,
    study_list_path,
    study_path,
    todo_path,
)
from familymon.dashboard import report as day_report
from familymon.dashboard import tls
from familymon.dashboard.control import (
    Throttle,
    from_this_machine,
    is_own_address,
    is_privileged,
    same_origin,
    submit,
)
from familymon.policy import today as today_limits
from familymon.policy.enforcement import _DAY_NAMES as DAY_NAMES
from familymon.policy.programs import read_questions
from familymon.policy.routines import (
    BREAK,
    BREAK_MINUTES,
    EXTRA_GAMES_MAX,
    ROUTINES,
    TASK_ACTIONS,
    GamesOff,
    Period,
    RoutineStore,
    task_request,
)
from familymon.policy.study import (
    PICK,
    PICKS_MAX,
    StudyList,
    describe,
    load_list,
    load_numbers,
    picker,
    summary,
    when_seen,
)
from familymon.policy.todo import TodoStore
from familymon.policy.todo_rules import TITLE_MAX, TodoError, TodoList
from familymon.policy.webblock import (
    CHROME_POLICY_DIR,
    POLICY_FILE_NAME,
    YOUTUBE_DOMAINS,
    blocks_youtube,
    load_domain_table,
    read_document,
)
from familymon.storage.session import make_readonly_engine, make_session_factory
from familymon.timeline import (
    annotate_conflicts,
    build_blocks,
    compute_stats_from_blocks,
    day_bounds,
    day_summary,
    load_captures,
    manual_routines,
    personal_time_spans,
    school_break_label,
)

log = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"
LOGO = Path(__file__).parent / "logo.svg"


def _from_relay(request: Request) -> bool:
    # uvicorn takes server from getsockname(). A missing client alone proves
    # nothing. TCP always has a port, whatever Host or forwarded headers say.
    return (
        request.scope.get("server") == (str(tls.LINE_SOCKET), None)
        and request.scope.get("scheme") == "https"
    )


# What a relay's own page for parents may ask for, without the password. No
# pictures, no single captures and none of the pages.
PORTAL_MAY = frozenset(
    [("GET", f"/api/{name}") for name in ("state", "day", "study")]
    + [
        ("POST", f"/{name}")
        for name in ("routine", "extra", "games", "youtube", "todo", "tasks", "study")
    ]
)


def _from_portal(request: Request) -> bool:
    """Only the relay service can reach this socket, and it is there only after
    root's `familymonctl relay portal on`."""
    return request.scope.get("server") == (str(tls.portal_socket()), None)


def _make_auth_dependency(user: str, pwd: str, throttle: Throttle) -> Callable[..., str]:
    security = HTTPBasic(realm="familymon", auto_error=False)

    # Use the default-value form (`= Depends(security)`) rather than
    # Annotated[..., Depends(security)] — under Python 3.14's deferred
    # annotation evaluation (PEP 649), the closure-captured `security` /
    # `auth` symbols aren't resolved at type-hint extraction time, and
    # FastAPI then mistakes the parameter for a query string instead of a
    # dependency. The default-value form is captured at function-definition
    # time and works regardless.
    def check(request: Request, creds: HTTPBasicCredentials | None = Depends(security)) -> str:
        if _from_portal(request):
            return "portal"  # `guard` has let only PORTAL_MAY through
        if creds is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
                headers={"WWW-Authenticate": 'Basic realm="familymon"'},
            )
        client = None if _from_relay(request) else (request.client.host if request.client else "")
        if throttle.blocked(client):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many wrong passwords from this address; try again in 15 minutes.",
            )
        ok_user = secrets.compare_digest(creds.username.encode(), user.encode())
        ok_pass = secrets.compare_digest(creds.password.encode(), pwd.encode())
        if not (ok_user and ok_pass):
            throttle.failed(client)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
                headers={"WWW-Authenticate": 'Basic realm="familymon"'},
            )
        throttle.succeeded(client)
        return creds.username

    return check


def _fmt_duration(seconds: float) -> str:
    s = round(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    h, rem = divmod(s, 3600)
    return f"{h}h{rem // 60:02d}m"


def _fmt_clock(iso_ts: str) -> str:
    """Render the HH:MM:SS portion of an ISO-8601 timestamp."""
    return iso_ts[11:19]


def _parse_day(day: str | None) -> date:
    if not day:
        return date.today()
    try:
        return date.fromisoformat(day)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="invalid date") from e


def create_app(
    *,
    session_factory: sessionmaker | None = None,
    user: str | None = None,
    pwd: str | None = None,
    own_address: Callable[[str], bool] = is_own_address,
    wait_seconds: float = 12.0,
    phone_code: str | None = None,
    report_socket: Path | None = None,
) -> FastAPI:
    user = user or os.environ.get("FAMILYMON_DASH_USER")
    pwd = pwd or os.environ.get("FAMILYMON_DASH_PASS")
    if not user or not pwd:
        raise RuntimeError(
            "Dashboard requires FAMILYMON_DASH_USER and FAMILYMON_DASH_PASS "
            "env vars (or explicit user/pwd args)."
        )

    if session_factory is None:
        # Read-only: the dashboard faces the network and never needs to
        # write; in production it runs as the unprivileged `familymon` user
        # with group read access only (storage/perms.py).
        session_factory = make_session_factory(make_readonly_engine(db_path()))

    def today(now: datetime) -> dict[str, Any]:
        return day_summary(session_factory, now.date(), capture_interval_seconds())

    def build_report() -> bytes:
        now = datetime.now()
        asked = read_questions(programs_path(), programs_seen_path(), now.date())
        return day_report.build(
            now,
            _controls(now, None, include_pending=False),
            today(now),
            len(asked["open"]) + asked["more"],  # Never which programs.
        )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with day_report.listen(report_socket, build_report):
            yield

    # No openapi.json either: it would answer without the password.
    app = FastAPI(
        title="familymon",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan if report_socket is not None else None,
    )
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    # Inside the page, so that it needs no route and no second login.
    templates.env.globals["logo"] = "data:image/svg+xml;base64," + b64encode(
        LOGO.read_bytes()
    ).decode("ascii")
    templates.env.globals["phone_code"] = phone_code
    auth = _make_auth_dependency(user, pwd, Throttle())

    @app.middleware("http")
    async def guard(request: Request, call_next) -> Response:
        if _from_portal(request) and not (
            tls.portal_mark().exists() and (request.method, request.scope["path"]) in PORTAL_MAY
        ):
            return JSONResponse({"detail": "not for the portal"}, status_code=404)
        # Decided before anything queues for a worker thread: later the laptop
        # may have dropped the address the request came from. A pipelined
        # request still gets here late; what closes that is cutting the unit
        # off from `lo` (docs/dashboard/setup.md).
        request.state.why_not = _why_not(request, own_address)
        # A page that frames the dashboard could lure a click onto a button.
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; form-action 'self'"
        return response

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, _authed: str = Depends(auth)) -> HTMLResponse:
        return _render_timeline(request, templates, session_factory, date.today())

    @app.get("/d/{day}", response_class=HTMLResponse)
    def by_day(
        request: Request,
        day: str,
        _authed: str = Depends(auth),
    ) -> HTMLResponse:
        try:
            target = date.fromisoformat(day)
        except ValueError as e:
            raise HTTPException(status_code=400, detail="invalid date") from e
        return _render_timeline(request, templates, session_factory, target)

    def ask_root(request: Request, action: str, **what: Any) -> tuple[str, str, dict[str, Any]]:
        """Check who asks, hand the request to root and wait: see `submit`."""
        if not same_origin(
            request.headers.get("origin"), request.headers.get("host"), request.url.scheme
        ):
            raise HTTPException(status_code=403, detail="not sent from the dashboard page")
        why_not = request.state.why_not or _why_not(request, own_address)
        if why_not:
            raise HTTPException(status_code=403, detail=why_not)
        store = RoutineStore(routines_path())
        try:
            return submit(routine_requests_dir(), store, action, wait_seconds=wait_seconds, **what)
        except OSError as e:
            raise HTTPException(
                status_code=503, detail="this install takes no routine requests"
            ) from e

    def press(request: Request, action: str, **what: Any) -> Response:
        """Ask root and answer with how it went: a redirect for the page, JSON
        for the app."""
        rid, outcome, last = ask_root(request, action, **what)
        if _wants_json(request):
            return JSONResponse({"id": rid, "outcome": outcome, "error": last.get("error")})
        # 303: a reload of the page must not press the button again.
        if outcome == "ok":
            outcome = {"extra": "given"}.get(action, action if action in _NOTICES else outcome)
        target = "/" if outcome == "refused" else f"/?notice={outcome}"
        return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)

    @app.post("/routine")
    def switch_routine(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_button_form),
    ) -> Response:
        routine, until = form.get("routine", ""), form.get("until") or None
        if routine == "schedule":
            action, routine, until = "stop", None, None
        elif routine == "end-break":  # never what lies under it
            action, routine, until = "stop", BREAK, None
        elif routine in ROUTINES:
            action = "start"
        else:
            raise HTTPException(status_code=400, detail="unknown routine")
        return press(request, action, routine=routine, until=until)

    @app.post("/extra")
    def extra_time(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_button_form),
    ) -> Response:
        games, until = form.get("games") or None, form.get("until") or None
        if (games is None) == (until is None):
            raise HTTPException(status_code=400, detail="give minutes of games or a closing time")
        if games is None:
            return press(request, "extra", until=until)
        if not (games.isascii() and games.isdigit() and 1 <= int(games) <= EXTRA_GAMES_MAX):
            raise HTTPException(
                status_code=400, detail=f"games must be 1 to {EXTRA_GAMES_MAX} minutes"
            )
        return press(request, "extra", games=int(games))

    @app.post("/games")
    def switch_games(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_button_form),
    ) -> Response:
        if form.get("games") not in ("off", "on"):
            raise HTTPException(status_code=400, detail="games must be off or on")
        return press(request, f"games-{form['games']}")

    @app.post("/youtube")
    def switch_youtube(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_button_form),
    ) -> Response:
        if form.get("youtube") not in ("block", "allow", "usual"):
            raise HTTPException(status_code=400, detail="youtube must be block, allow or usual")
        return press(request, f"youtube-{form['youtube']}")

    @app.post("/todo")
    def answer_todo(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_button_form),
    ) -> Response:
        if form.get("todo") not in ("approve", "send-back"):
            raise HTTPException(status_code=400, detail="todo must be approve or send-back")
        if not form.get("task"):
            raise HTTPException(status_code=400, detail="say which task")
        try:
            day = date.fromisoformat(form.get("day", "")).isoformat()
        except ValueError:
            raise HTTPException(status_code=400, detail="day must be YYYY-MM-DD") from None
        return press(request, f"todo-{form['todo']}", task=form["task"], day=day)

    def task_page(request: Request, status_code: int = 200, **context: Any) -> HTMLResponse:
        now = datetime.now()
        return templates.TemplateResponse(
            request,
            "tasks.html",
            {
                "today": now.date().isoformat(),
                "tomorrow": (now.date() + timedelta(days=1)).isoformat(),
                "why_not": _controls(now, request.state.why_not)["control"]["why_not"],
                "days": DAY_NAMES,
                "title_max": TITLE_MAX,
                "draft": {},
                **context,
            },
            status_code=status_code,
        )

    @app.get("/tasks", response_class=HTMLResponse)
    def tasks(
        request: Request, remove: str | None = None, _authed: str = Depends(auth)
    ) -> HTMLResponse:
        if remove is None:
            return task_page(request)
        todo = _todo(date.today(), holds=False)
        task = next(
            (
                t
                for t in (*todo["tasks"], *todo["other_tasks"])
                if t["id"] == remove and t["removable"]
            ),
            None,
        )
        return task_page(request, remove=task, error=todo["error"] or (None if task else _GONE))

    @app.post("/tasks")
    def change_tasks(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, list[str]] = Depends(_picker_form),
    ) -> Response:
        action = "task-" + form.get("do", [""])[0]
        if action not in TASK_ACTIONS:
            raise HTTPException(status_code=400, detail="choose preview, add or take off")
        draft = _task_draft(form)
        try:
            what = _task_fields(action, form)
        except ValueError as e:
            if _wants_json(request):
                raise HTTPException(status_code=400, detail=str(e)) from None
            return task_page(request, status_code=400, draft=draft, error=str(e))
        draft["title"] = what.get("title", "")
        if action != "task-try":
            return press(request, action, **what)
        rid, outcome, last = ask_root(request, action, **what)
        if _wants_json(request):
            return JSONResponse(
                {
                    "id": rid,
                    "outcome": outcome,
                    "error": last.get("error"),
                    "task_preview": last.get("preview"),
                }
            )
        if outcome == "ok":
            return task_page(request, preview=last["preview"], draft=draft, tried=what)
        return task_page(
            request, draft=draft, error=_STUDY_TROUBLE.get(outcome) or last.get("error")
        )

    def study_page(request: Request, status_code: int = 200, **more: Any) -> HTMLResponse:
        now = datetime.now()
        got = _study(now)
        store = RoutineStore(routines_path())
        both = [got for got in (store.last_request(), store.last_look()) if got is not None]
        last = max(both, key=lambda got: str(got.get("at")), default=None)
        why_not = _controls(now, request.state.why_not)["control"]["why_not"]
        context = {
            "today": now.date().isoformat(),
            "study": got,
            "ready": got["state"] == "ready" and not why_not,
            "can_look": got["fault"] not in (_NO_LIST, _NO_STUDY_APP) and not why_not,
            "several": len({w["subject"] for w in got["weeks"]}) > 1,
            "seen": when_seen(got["at"], now.date()) if got["at"] else None,
            "why_not": why_not,
            "error": _STUDY_TROUBLE.get(request.query_params.get("notice", ""))
            or _refusal(last, now, "study-"),
            "list": None,
            "picks": (),
            "opens": True,
            "preview": None,
            "remove": None,
            **more,
        }
        return templates.TemplateResponse(request, "study.html", context, status_code)

    @app.get("/study", response_class=HTMLResponse)
    def study(
        request: Request, remove: str | None = None, _authed: str = Depends(auth)
    ) -> HTMLResponse:
        if remove is None:
            # From "Change" on the preview: what was ticked.
            query = request.query_params
            ticked, opens = query.getlist("picks"), query.get("opens") != "0"
            return study_page(request, picks=ticked, opens=opens)
        # Only the question: nothing is removed by opening a page.
        task = next((t for t in _study(datetime.now())["on_list"] if t["id"] == remove), None)
        return study_page(request, remove=task, **({} if task else {"error": _GONE}))

    @app.get("/api/study")
    def api_study(_authed: str = Depends(auth)) -> dict[str, Any]:
        return _study(datetime.now())

    @app.post("/study")
    def change_study(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, list[str]] = Depends(_picker_form),
    ) -> Response:
        do = form.get("study", [""])[0]
        if do not in ("look", "try", "add", "remove"):
            raise HTTPException(status_code=400, detail="study must be look, try, add or remove")
        what = _study_fields(do, form)
        picks = what.get("picks", ())
        kept = {"picks": picks, "opens": what.get("opens", True), "list": what.get("list")}
        if do in ("try", "add") and not 1 <= len(picks) <= PICKS_MAX:
            text = f"Tick {PICKS_MAX} at most." if picks else "Tick a week or a theme first."
            if _wants_json(request):
                raise HTTPException(status_code=400, detail=text)
            return study_page(request, 400, error=text, **kept)
        rid, outcome, last = ask_root(request, f"study-{do}", **what)
        if _wants_json(request):
            body = {"id": rid, "outcome": outcome, "error": last.get("error")}
            return JSONResponse({**body, "preview": last.get("preview")} if do == "try" else body)
        if do == "try":
            # Nothing has changed, so this may be reloaded.
            if outcome == "ok":
                return study_page(request, error=None, preview=last.get("preview"), **kept)
            error = _STUDY_TROUBLE.get(outcome) or _refusal(last, datetime.now(), "study-")
            return study_page(request, error=error, **kept)
        if outcome == "ok" and do != "look":
            target = f"/?notice=study-{do}"
        else:
            target = f"/study?notice={outcome}" if outcome in _STUDY_TROUBLE else "/study"
        return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)

    @app.get("/api/state")
    def api_state(request: Request, _authed: str = Depends(auth)) -> dict[str, Any]:
        now = datetime.now()
        day = today(now)
        shown = ("start", "end", "duration_seconds", "category")
        return {
            "api": API_VERSION,
            "now": now.astimezone().isoformat(timespec="seconds"),
            "date": day["date"],
            **_controls(now, request.state.why_not),
            "heartbeat": day["heartbeat"],
            "capture_problems": day["capture_problems"],
            "programs": read_questions(programs_path(), programs_seen_path(), now.date()),
            "seconds_per_category": day["seconds_per_category"],
            "conflicts": [
                {**{k: c[k] for k in shown}, "subject": c["conflict_subject"]}
                for c in day["conflicts"]
            ],
            "school_break": day["school_break"],
        }

    @app.get("/api/day")
    def api_day(day: str | None = None, _authed: str = Depends(auth)) -> dict[str, Any]:
        return day_summary(session_factory, _parse_day(day), capture_interval_seconds())

    @app.get("/api/captures")
    def api_captures(
        day: str | None = None,
        _authed: str = Depends(auth),
    ) -> list[dict[str, Any]]:
        target = _parse_day(day)
        return load_captures(session_factory, target)

    @app.get("/api/stats")
    def api_stats(
        day: str | None = None,
        _authed: str = Depends(auth),
    ) -> dict[str, Any]:
        target = _parse_day(day)
        captures = load_captures(session_factory, target)
        blocks = build_blocks(captures, capture_interval_seconds())
        return {
            "date": target.isoformat(),
            **compute_stats_from_blocks(captures, blocks),
        }

    return app


def _why_not(request: Request, own_address: Callable[[str], bool]) -> str | None:
    """Why this connection may not switch routines, for the parent to read."""
    if _from_relay(request) or _from_portal(request):
        return None
    host, port = request.scope.get("server") or ("", None)
    if not is_privileged(port):
        return (
            "Routines can be switched here only when the dashboard runs on a port below "
            "1024 (FAMILYMON_DASH_PORT=443), which nobody else on the laptop can take over."
        )
    if from_this_machine(request.client.host if request.client else "", host, own_address):
        return "Routines cannot be switched from the laptop itself; use another device."
    return None


API_VERSION = 1

# What the page says after a press. The web block follows a moment later, so
# these pages reload once by themselves.
_NOTICES = {
    "ok": "Switched. The block follows within a few seconds.",
    "given": "Given for today.",
    "games-off": "No games today. Games close in two to three minutes.",
    "games-on": "Games are allowed again.",
    "youtube-block": "YouTube closes within a few seconds.",
    "youtube-allow": "YouTube opens within a few seconds.",
    "youtube-usual": "The usual rules for YouTube apply again.",
    "todo-approve": "Approved.",
    "todo-send-back": "Sent back: not done yet.",
    "task-add": "Added to the to-do list.",
    "task-remove": "Taken off the to-do list.",
    "study-add": "Added to the to-do list.",
    "study-remove": "Removed from the to-do list.",
    "pending": "The laptop is still working on it.",
}
# The same for /study, where a press shows its result on the page itself.
_STUDY_TROUBLE = {
    "timeout": "The laptop did not pick the request up. Nothing was changed.",
    "pending": "The laptop is still working on it. Look at the to-do list in a moment.",
}
_GONE = "This task is no longer on the list."
_NO_STUDY_APP = "This laptop knows no study app. Ask your agent to set it up."
_NO_LIST = "The to-do list cannot be read. Ask your agent to look at it."


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


async def _button_form(request: Request) -> dict[str, str]:
    """The fields of the button forms. Parsed here because FastAPI's Form
    needs a multipart library we do not otherwise ship."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 1024:
            raise HTTPException(status_code=413, detail="form too large")
    fields = parse_qs(body.decode("ascii", "replace"))
    known = ("routine", "until", "games", "youtube", "todo", "task", "day")
    return {k: fields[k][0][: 64 if k == "task" else 20] for k in known if k in fields}


async def _picker_form(request: Request) -> dict[str, list[str]]:
    """The fields of task forms, where some may come several times."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 4096:
            raise HTTPException(status_code=413, detail="form too large")
    return parse_qs(body.decode("ascii", "replace"), keep_blank_values=True)


def _task_draft(form: dict[str, list[str]]) -> dict[str, Any]:
    """What the parent chose, as it was, to show the form again."""
    draft = {k: form.get(k, [""])[0] for k in ("title", "every", "start", "date")}
    return {**draft, "days": form.get("days", [])}


def _task_fields(action: str, form: dict[str, list[str]]) -> dict[str, Any]:
    """Resolve the form's day choices and pass the same fields the root reader checks."""
    what = {k: form[k][0] for k in TASK_ACTIONS[action] if k in form}
    if action == "task-try":
        every, start = what.get("every"), what.get("start")
        days = form.get("days", [])
        if every == "chosen":
            if not days or any(day not in DAY_NAMES for day in days):
                raise ValueError("Choose at least one day of the week.")
            what["every"] = ",".join(day for day in DAY_NAMES if day in days)
        if start in ("today", "tomorrow"):
            try:
                day = date.fromisoformat(what.get("day", ""))
                what["start"] = (day + timedelta(days=start == "tomorrow")).isoformat()
            except ValueError, OverflowError:
                raise ValueError("Choose a start date.") from None
        elif start == "date":
            what["start"] = form.get("date", [""])[0]
    if what.get("enforced") in ("0", "1"):
        what["enforced"] = what["enforced"] == "1"
    checked = task_request("", {"action": action, **what})
    if "title" in what:
        what["title"] = checked.title
    return what


def _study_fields(do: str, form: dict[str, list[str]]) -> dict[str, Any]:
    """What root is asked with: exactly the fields of STUDY_ACTIONS. Root checks
    them again; this only gives a clear answer to a client that has it wrong."""

    def bad(detail: str) -> HTTPException:
        return HTTPException(status_code=400, detail=detail)

    def one(name: str) -> str:
        if not (got := form.get(name, [""])[0]):
            raise bad(f"{name} is missing")
        return got

    def day(name: str) -> str:
        try:
            return date.fromisoformat(one(name)).isoformat()
        except ValueError:
            raise bad(f"{name} must be YYYY-MM-DD") from None

    if do == "look":
        return {}
    if do == "remove":
        return {"day": day("day"), "task": one("task")[:64]}
    picks = [p for text in form.get("picks", []) for p in text.split(",") if p]
    if not all(PICK.fullmatch(p) for p in picks):
        raise bad("picks must be week:ID or theme:ID")
    if form.get("opens", [""])[0] not in ("1", "0"):
        raise bad("opens must be 1 or 0")
    what = {
        "day": day("day"),
        "list": one("list")[:40],
        "picks": list(dict.fromkeys(picks)),
        "opens": form["opens"][0] == "1",
    }
    return {**what, "counts_from": day("counts_from")} if do == "add" else what


def _study(now: datetime) -> dict[str, Any]:
    """What a parent can pick, as /api/study gives it. Reads files only: a look at
    the study app is root's, after a press."""
    try:
        todo, trouble = TodoStore(todo_path()).load(), None
    except (TodoError, OSError) as e:
        log.warning("to-do list: %s", e)
        todo, trouble = TodoList(), _NO_LIST
    if not study_list_path().exists():
        trouble = trouble or _NO_STUDY_APP
    listed = StudyList() if trouble else load_list(study_list_path())
    got = picker(listed, todo, load_numbers(study_path()), now.astimezone())
    return {**got, "state": "fault", "fault": trouble} if trouble else got


def _refusal(last: dict[str, Any] | None, now: datetime, about: str = "") -> str | None:
    """Why root refused the last press, if that was a moment ago, and `about` such
    an action."""
    if last is None or last.get("ok"):
        return None
    action = last.get("action")  # None: refused before anybody knew what it was
    if action is not None and not str(action).startswith(about):
        return None
    try:
        fresh = now - datetime.fromisoformat(str(last.get("at"))) < timedelta(minutes=2)
    except ValueError:
        return None
    what = {
        None: "Not done",
        "extra": "Not given",
        "todo-approve": "Not changed on the list",
        "todo-send-back": "Not changed on the list",
        "task-add": "Not added",
        "task-remove": "Not taken off",
        "study-look": "Not asked",
        "study-try": "Not added",
        "study-add": "Not added",
        "study-remove": "Not removed",
    }.get(action, "Not switched")
    return f"{what}: {last.get('error')}" if fresh else None


def _period_text(p: Period) -> str:
    until = "for the rest of the day" if p.rest_of_day else f"until {p.end:%H:%M}"
    return f"{p.label} from {p.start:%H:%M} {until}"


def _controls(
    now: datetime, why_not: str | None, *, include_pending: bool = True
) -> dict[str, Any]:
    """What holds now and what the buttons can do, as /api/state gives it; the
    box on today's page says the same in words. Whether the school block is up
    is read from the policy file Chrome itself reads (world-readable), and the
    limits from the file root keeps for us: policy.yaml is not the dashboard's
    to see."""
    store = RoutineStore(routines_path())
    manual = store.current(now) if include_pending else store.in_force(now)
    on_break = manual is not None and manual.routine == BREAK
    under = store.under_break(now) if on_break else None
    doc = read_document(CHROME_POLICY_DIR / POLICY_FILE_NAME) or {}
    block = next(iter((doc.get("3rdparty") or {}).get("extensions", {}).values()), {})
    limits = today_limits.read(limits_path(), now)
    extended = limits.pop("extended_until", None) if limits else None
    routine = None
    if manual is not None:
        routine = {
            **_period_dict(manual),
            "start": manual.start.isoformat(timespec="seconds"),
            "pending": manual.start > now,
            "then": _period_dict(under) if under and under.end > manual.end else None,
        }
    off = store.games_off(now)
    since, youtube = store.youtube_switch(now) or (now, None)
    no_youtube = blocks_youtube(doc)
    takes_requests = routine_requests_dir().is_dir()
    if not takes_requests and not why_not:
        why_not = (
            "Routines cannot be switched here: the laptop's folder for requests is missing. "
            "See 'There are no buttons' in docs/dashboard/troubleshoot.md."
        )
    return {
        "routine": routine,
        "block": {
            "up": bool(doc.get("URLBlocklist"))
            and not _only_by_hand(doc, block, off, youtube, now),
            "subject": block.get("subject") or None,
            "until": block.get("until") or None,
        },
        "limits": limits,
        "extra": {
            "games_minutes_given": store.extra_games(now.date()),
            "games_minutes_max": EXTRA_GAMES_MAX,
            "open_until": extended,
        },
        "games": {
            "off": off is not None,
            "from": off.start.isoformat(timespec="seconds") if off else None,
            "failing": _games_go_on(off, now),
        },
        "youtube": {
            "by_hand": youtube,
            "blocked": no_youtube,
            "failing": youtube is not None
            and no_youtube != (youtube == "block")
            and now - since > timedelta(minutes=3),
        },
        "todo": _todo(now.date(), holds=bool(block.get("todo"))),
        "control": {
            "enabled": takes_requests and not why_not,
            "why_not": why_not,
            "break_minutes": BREAK_MINUTES,
            # The app is updated on its own: what a press does here.
            "opens_laptop": True,
        },
        "last_request": store.last_request(),
    }


def _todo(day: date, *, holds: bool) -> dict[str, Any]:
    """The list of `day`. `holds` is Chrome's side of it, as for the school block."""
    error, todo = None, TodoList()
    try:
        todo = TodoStore(todo_path()).load()
    except (TodoError, OSError) as e:
        log.warning("to-do list: %s", e)
        error = _NO_LIST
    numbers = load_numbers(study_path())
    due = todo.due(day)
    listed = {d.task.id for d in due}
    unfinished = {t.id: t for t in todo.unfinished()}
    return {
        "holds": holds,
        "error": error,
        # Tasks can be added at /study: the policy names a study app.
        "study_tasks": study_list_path().exists(),
        "task_buttons": True,
        "other_tasks": [
            {
                "id": t.id,
                "title": t.title,
                "removable": True,
                "counts": False,
                "every": [DAY_NAMES[i] for i in t.weekdays] or None,
                "start": t.start.isoformat(),
            }
            for t in unfinished.values()
            if t.id not in listed
        ],
        "tasks": [
            {
                "id": d.task.id,
                "title": d.task.title,
                "state": d.state,
                "counts": d.holds,
                "removable": d.task.id in unfinished,
                "every": [DAY_NAMES[i] for i in d.task.weekdays] or None,
                "study": (
                    summary(d.task.study, numbers, sent_back=d.sent_back)
                    if d.task.study is not None
                    else None
                ),
            }
            for d in due
        ],
    }


def _games_go_on(off: GamesOff | None, now: datetime) -> bool:
    """Games are off, but the minute tick did not lately see that no game time
    is left, whatever the reason: they may still run. By root's own note, because
    timekpr's figures are missing just when it does not answer."""
    if off is None or now < off.start + timedelta(minutes=2):
        return False
    return off.held is None or abs(now - off.held) > timedelta(minutes=3)


def _only_by_hand(
    doc: dict, block: dict, off: GamesOff | None, youtube: str | None, now: datetime
) -> bool:
    """Is it "no games" or "no YouTube today" that blocks sites, and no lesson?"""
    if block:
        return bool(block.get("reason"))
    # A build without the extension: nothing in the file says why.
    known: set[str] = set(YOUTUBE_DOMAINS) if youtube == "block" else set()
    if off is not None and now >= off.start:
        known.update(load_domain_table(config_file("domains_starter.yaml")).get("games", []))
    return set(doc.get("URLBlocklist") or ()) <= known


def _period_dict(p: Period) -> dict[str, Any]:
    return {
        "active": p.routine,
        "label": p.label,
        "end": p.end.isoformat(timespec="seconds"),
        "rest_of_day": p.rest_of_day,
    }


def _routine_panel(now: datetime, *, notice: str | None, why_not: str | None) -> dict[str, Any]:
    """What the box on today's page shows."""
    got = _controls(now, why_not)
    last, limits = got["last_request"], got["limits"]
    store = RoutineStore(routines_path())
    manual = store.current(now)
    under = store.under_break(now) if got["routine"] and got["routine"]["then"] else None
    error = None
    if notice == "timeout":
        error = "The laptop did not pick the request up. Nothing was switched."
    elif notice != "pending" and (last or {}).get("action") not in ("study-look", "study-try"):
        error = _refusal(last, now)  # those two are told at /study
    return {
        "manual": _period_text(manual) if manual else None,
        "active": manual.routine if manual else "schedule",
        "then": _period_text(under) if under else None,
        "block": got["block"],
        "todo": got["todo"],
        "study": {
            t["id"]: describe(t["study"], now.date()) for t in got["todo"]["tasks"] if t["study"]
        },
        "limits": limits,
        "extra": got["extra"],
        "games_off_from": off_from[11:16] if (off_from := got["games"]["from"]) else None,
        "games_failing": got["games"]["failing"],
        "youtube": got["youtube"],
        # The one button: the opposite of what holds, and then the end of that.
        "youtube_next": "usual"
        if got["youtube"]["by_hand"]
        else ("allow" if got["youtube"]["blocked"] else "block"),
        "games_limited": bool(limits and limits.get("games_limited")),
        "games_choices": [
            m for m in (15, 30, 60) if got["extra"]["games_minutes_given"] + m <= EXTRA_GAMES_MAX
        ]
        if limits and limits["games_limit_seconds"] is not None and not got["games"]["off"]
        else [],
        "error": error,
        "notice": _NOTICES.get(notice or ""),
        **got["control"],
    }


def _render_timeline(
    request: Request,
    templates: Jinja2Templates,
    sessions: sessionmaker,
    target: date,
) -> HTMLResponse:
    captures = load_captures(sessions, target)
    blocks = build_blocks(captures, capture_interval_seconds())
    stats = compute_stats_from_blocks(captures, blocks)

    # Sort categories by total time descending for the stats strip.
    stats_sorted = sorted(
        stats["seconds_per_category"].items(),
        key=lambda kv: -kv[1],
    )

    # Annotate blocks that conflict with a scheduled lesson (distraction
    # category during a school block), and collect them for a summary.
    conflicts = annotate_conflicts(blocks, captures, capture_interval_seconds())
    school_break = school_break_label(target)

    templates.env.filters.setdefault("fmt_duration", _fmt_duration)
    templates.env.filters.setdefault("fmt_clock", _fmt_clock)

    from familymon.heartbeat import capture_problems, check_capture_freshness, latest_heartbeat

    # The root watcher's verdict knows whether anyone was logged in; without
    # one (dev runs, no timer) fall back to plain capture freshness.
    heartbeat = latest_heartbeat(sessions) or check_capture_freshness(sessions)
    problems = capture_problems(sessions, *day_bounds(target))

    return templates.TemplateResponse(
        request,
        "timeline.html",
        {
            "target_date": target.isoformat(),
            "prev_day": (target - timedelta(days=1)).isoformat(),
            "next_day": (target + timedelta(days=1)).isoformat(),
            "blocks": blocks,
            "stats_sorted": stats_sorted,
            "total_captures": stats["total_captures"],
            "conflicts": conflicts,
            "school_break": school_break,
            "heartbeat": heartbeat,
            "problems": problems,
            "programs": (
                read_questions(programs_path(), programs_seen_path(), target)
                if target == date.today()
                else None
            ),
            "personal_spans": personal_time_spans(blocks),
            "routines": [
                f"{r['label']} {r['start'][11:16]}\u2013{r['end'][11:16]}"
                for r in manual_routines(target)
            ],
            "routine": (
                _routine_panel(
                    datetime.now(),
                    notice=request.query_params.get("notice"),
                    why_not=request.state.why_not,
                )
                if target == date.today()
                else None
            ),
        },
    )
