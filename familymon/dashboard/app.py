"""FastAPI dashboard — per-day activity timeline.

Renders a day's timeline of classified captures, a capture-liveness heartbeat
banner, and any lesson-time conflicts.

Auth is HTTP Basic; credentials come from FAMILYMON_DASH_USER /
FAMILYMON_DASH_PASS env vars. The app refuses to start without them.

Binding defaults to 127.0.0.1; set FAMILYMON_DASH_BIND=0.0.0.0 (or a specific
LAN address) to expose on the LAN. We never bind anywhere by accident — the
CLI surfaces the chosen bind in its startup log so misconfiguration is
visible.

Routes:
  GET /                — today's timeline (HTML)
  GET /d/{YYYY-MM-DD}  — a specific day's timeline (HTML)
  GET /api/captures    — captures + classifications for the day (JSON)
  GET /api/stats       — seconds-per-category aggregation (JSON)
  POST /routine        — switch a routine on or off (dashboard/control.py)
"""

import os
import secrets
from base64 import b64encode
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import sessionmaker

from familymon.config import (
    capture_interval_seconds,
    db_path,
    routine_requests_dir,
    routines_path,
)
from familymon.dashboard.control import (
    Throttle,
    from_this_machine,
    is_own_address,
    is_privileged,
    same_origin,
    submit,
)
from familymon.policy.routines import BREAK, BREAK_MINUTES, ROUTINES, Period, RoutineStore
from familymon.policy.webblock import CHROME_POLICY_DIR, POLICY_FILE_NAME, read_document
from familymon.storage.session import make_readonly_engine, make_session_factory
from familymon.timeline import (
    annotate_conflicts,
    build_blocks,
    compute_stats_from_blocks,
    day_bounds,
    load_captures,
    manual_routines,
    personal_time_spans,
    school_break_label,
)

TEMPLATES_DIR = Path(__file__).parent / "templates"
LOGO = Path(__file__).parent / "logo.svg"


def _make_auth_dependency(user: str, pwd: str, throttle: Throttle) -> Callable[..., str]:
    security = HTTPBasic(realm="familymon")

    # Use the default-value form (`= Depends(security)`) rather than
    # Annotated[..., Depends(security)] — under Python 3.14's deferred
    # annotation evaluation (PEP 649), the closure-captured `security` /
    # `auth` symbols aren't resolved at type-hint extraction time, and
    # FastAPI then mistakes the parameter for a query string instead of a
    # dependency. The default-value form is captured at function-definition
    # time and works regardless.
    def check(request: Request, creds: HTTPBasicCredentials = Depends(security)) -> str:
        client = request.client.host if request.client else ""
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

    app = FastAPI(title="familymon", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    # Inside the page, so that it needs no route and no second login.
    templates.env.globals["logo"] = "data:image/svg+xml;base64," + b64encode(
        LOGO.read_bytes()
    ).decode("ascii")
    auth = _make_auth_dependency(user, pwd, Throttle())

    @app.middleware("http")
    async def guard(request: Request, call_next) -> Response:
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

    @app.post("/routine")
    def switch_routine(
        request: Request,
        _authed: str = Depends(auth),
        form: dict[str, str] = Depends(_routine_form),
    ) -> RedirectResponse:
        if not same_origin(request.headers.get("origin"), request.headers.get("host")):
            raise HTTPException(status_code=403, detail="not sent from the dashboard page")
        why_not = request.state.why_not or _why_not(request, own_address)
        if why_not:
            raise HTTPException(status_code=403, detail=why_not)
        routine, until = form.get("routine", ""), form.get("until") or None
        if routine == "schedule":
            action, routine, until = "stop", None, None
        elif routine == "end-break":  # never what lies under it
            action, routine, until = "stop", BREAK, None
        elif routine in ROUTINES:
            action = "start"
        else:
            raise HTTPException(status_code=400, detail="unknown routine")
        try:
            outcome = submit(
                routine_requests_dir(),
                RoutineStore(routines_path()),
                action,
                routine=routine,
                until=until,
                wait_seconds=wait_seconds,
            )
        except OSError as e:
            raise HTTPException(
                status_code=503, detail="this install takes no routine requests"
            ) from e
        # 303: a reload of the page must not press the button again.
        target = "/" if outcome == "refused" else f"/?notice={outcome}"
        return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)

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
    host, port = request.scope.get("server") or ("", None)
    if not is_privileged(port):
        return (
            "Routines can be switched here only when the dashboard runs on a port below "
            "1024 (FAMILYMON_DASH_PORT=443), which nobody else on the laptop can take over."
        )
    if from_this_machine(request.client.host if request.client else "", host, own_address):
        return "Routines cannot be switched from the laptop itself; use another device."
    return None


# What the page says after a press. The web block follows a moment later, so
# these pages reload once by themselves.
_NOTICES = {
    "ok": "Switched. The block follows within a few seconds.",
    "pending": "The laptop is still working on it.",
}


async def _routine_form(request: Request) -> dict[str, str]:
    """The two fields of the routine form. Parsed here because FastAPI's Form
    needs a multipart library we do not otherwise ship."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 1024:
            raise HTTPException(status_code=413, detail="form too large")
    fields = parse_qs(body.decode("ascii", "replace"))
    return {k: fields[k][0][:20] for k in ("routine", "until") if k in fields}


def _period_text(p: Period) -> str:
    until = "for the rest of the day" if p.rest_of_day else f"until {p.end:%H:%M}"
    return f"{p.label} from {p.start:%H:%M} {until}"


def _routine_panel(now: datetime, *, notice: str | None, why_not: str | None) -> dict[str, Any]:
    """What the routine box on today's page shows. Whether the school block is
    up is read from the policy file Chrome itself reads (world-readable);
    policy.yaml is not the dashboard's to see."""
    store = RoutineStore(routines_path())
    manual = store.current(now)
    on_break = manual is not None and manual.routine == BREAK
    under = store.under_break(now) if on_break else None
    doc = read_document(CHROME_POLICY_DIR / POLICY_FILE_NAME) or {}
    block = next(iter((doc.get("3rdparty") or {}).get("extensions", {}).values()), {})
    last = store.last_request()
    takes_requests = routine_requests_dir().is_dir()
    if not takes_requests and not why_not:
        why_not = (
            "Routines cannot be switched here: the laptop's folder for requests is missing. "
            "See 'There are no buttons' in docs/dashboard/troubleshoot.md."
        )
    error = None
    if notice == "timeout":
        error = "The laptop did not pick the request up. Nothing was switched."
    elif last is not None and not last.get("ok"):
        try:
            fresh = now - datetime.fromisoformat(str(last.get("at"))) < timedelta(minutes=2)
        except ValueError:
            fresh = False
        error = f"Not switched: {last.get('error')}" if fresh else None
    return {
        "manual": _period_text(manual) if manual else None,
        "active": manual.routine if manual else "schedule",
        "then": _period_text(under) if under and under.end > manual.end else None,
        "break_minutes": BREAK_MINUTES,
        "blocked": bool(doc.get("URLBlocklist")),
        "subject": block.get("subject") or "",
        "until": block.get("until") or "",
        "error": error,
        "notice": _NOTICES.get(notice or ""),
        "why_not": why_not,
        "enabled": takes_requests and not why_not,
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
