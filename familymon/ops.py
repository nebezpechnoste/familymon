"""The operator surface, as functions.

One implementation per thing a parent (or the agent acting for them) does to
familymon: read the policy, validate and replace it, plan and apply the
timekpr changes, grant an hour, import the timetable, read the day, read
health. Every function returns plain data (dicts, lists, strings) and never
prints; `familymonctl` renders that as text or, with `--json`, verbatim, and
`familymonctl mcp` exposes the same functions as tools. One implementation is
what keeps the two surfaces from drifting apart.

Failures the parent should read as a sentence are raised as `OpsError`; the
callers turn it into a click error or an MCP tool error. Nothing here applies
anything the caller did not ask for: writing the policy does not run `apply`,
and `apply` keeps the live-session guard (`UnsafeNow`) unless `force` is set.
"""

import contextlib
import json
import logging
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from familymon.config import (
    _DEFAULTS_DIR,
    capture_interval_seconds,
    child_list_dir,
    config_file,
    db_path,
    limits_path,
    policy_path,
    programs_path,
    programs_seen_path,
    routine_requests_dir,
    routines_path,
    schedule_path,
    screenshots_dir,
    state_dir,
    study_list_path,
    study_path,
    todo_path,
)
from familymon.policy.enforcement import (
    _DAY_NAMES,
    _UNLIMITED_SECONDS,
    KEEPS_SESSION,
    HourWindow,
    PolicyError,
    TimekprUserSettings,
    apply_break_limits,
    apply_grants,
    break_playtime_limits,
    build_settings,
    cut_hours,
    load_policy,
    merge_hour_windows,
    parse_duration,
    plan_changes,
    plan_is_safe_now,
)
from familymon.policy.programs import (
    FINE,
    GAME,
    MANY,
    MAX_SEEN,
    NAME_MAX,
    WINDOW,
    Answer,
    Mask,
    Programs,
    SeenPrograms,
    clean,
    hidden_id,
    open_questions,
    read_questions,
    runner,
    runner_of,
)
from familymon.policy.routines import (
    BEDTIME,
    BEDTIME_NOTICE_MINUTES,
    BREAK,
    EXTRA_GAMES_MAX,
    LABELS,
    LOCKING,
    LOOKS,
    SCHOOL,
    STUDY_ACTIONS,
    TASK_ACTIONS,
    TODO_ACTIONS,
    GamesOff,
    Period,
    Request,
    RoutineStore,
    midnight_after,
    new_period,
    take_requests,
)
from familymon.storage import perms

if TYPE_CHECKING:
    from familymon.policy.today import TodayInfo

DAY_NAMES = _DAY_NAMES
log = logging.getLogger(__name__)

# Lockout while a bedtime or a break switched on by hand holds. The policy may
# say `suspend`, but a sleeping laptop cannot be reached to end it early.
MANUAL_LOCKOUT = "lock"

# Keeps the laptop from falling asleep during a break: a transient unit that
# holds a logind sleep inhibitor and ends by itself (see `_stay_awake`).
AWAKE_UNIT = "familymon-awake.service"

# From "no games today" until games close; up to a minute more, for the tick.
GAMES_NOTICE_MINUTES = 2
# Later than this a slow call to timekpr could take the new day's game time.
LAST_GAMES_TICK = time(23, 59)

# Marks the one grant of hours that the dashboard's button keeps.
DASHBOARD_NOTE = "dashboard button"


class OpsError(Exception):
    """A failure the parent should read as a sentence, not a traceback."""


class UnsafeNow(OpsError):
    """Applying now would end the child's live session; needs an explicit force."""

    def __init__(self, reasons: tuple[str, ...], *, action: str = "apply") -> None:
        self.reasons = reasons
        self.action = action
        if action == "apply":
            hint = "Re-run with force only if the parent explicitly asked, or wait for logout."
        else:
            hint = (
                "Apply the pending policy first (enforce_plan, then enforce_apply; force "
                "only if the parent explicitly asked) or wait for logout."
            )
        super().__init__(
            f"refusing to {action} — it would cut off an active session: "
            + "; ".join(reasons)
            + ". "
            + hint
        )


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _parse_mapping(text: str, what: str) -> dict:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise OpsError(f"{what} is not valid YAML: {e}") from None
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise OpsError(f"{what} must be a YAML mapping, not {type(raw).__name__}")
    return raw


def _write_atomic(path: Path, text: str, *, mode: int) -> None:
    """Write via a temp file in the same directory, then rename, so a reader
    never sees a half-written file. Mode is set before the rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text)
    tmp.chmod(mode)
    tmp.replace(path)


def _keep_previous(path: Path, *, unless_equal: str | None = None) -> str | None:
    """Copy `path` to `<path>.prev` (one level of undo) and return that path.

    With `unless_equal` (the text about to be written), a write that changes
    nothing keeps the existing `.prev` instead of overwriting the undo copy
    with the current content (a retried `policy set` must not destroy the
    undo); the result is then the existing `.prev`, or None."""
    if not path.exists():
        return None
    prev = path.with_name(path.name + ".prev")
    if unless_equal is not None and path.read_text() == unless_equal:
        return str(prev) if prev.exists() else None
    path.copy(prev, preserve_metadata=True)
    return str(prev)


def _changed_top_level(old: dict, new: dict) -> list[str]:
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))


def _audit(kind: str, data: dict) -> None:
    """Append an Event row when the DB exists. Never creates a DB just to
    log, and never fails the operation it records: by the time it runs the
    change has happened, so a locked or damaged DB is logged, not raised
    (an error here would read as "the change failed" and invite a retry)."""
    if not db_path().exists():
        return
    try:
        from familymon.storage.models import Event
        from familymon.storage.session import make_engine, make_session_factory

        with make_session_factory(make_engine(db_path()))() as s:
            s.add(Event(at=datetime.now(), kind=kind, data=data))
            s.commit()
    except Exception as e:  # broad on purpose, see docstring
        log.warning("audit event %s not written: %s", kind, e)


def _readonly_sessions():
    from familymon.storage.session import make_readonly_engine, make_session_factory

    if not db_path().exists():
        raise OpsError(f"no database at {db_path()}")
    return make_session_factory(make_readonly_engine(db_path()))


def _day(value: str | date | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise OpsError(f"day must be YYYY-MM-DD, got {value!r}") from None


def _hhmm(value: str, what: str) -> time:
    """HH:MM as a time, with the same rules as policy.yaml's personal_time."""
    from familymon.policy.personal_time import _hhmm as parse

    try:
        return parse(value, what)
    except PolicyError:
        raise OpsError(f"{what} must be HH:MM (00:00-23:59), got {value!r}") from None


def _hours_label(hours) -> str:
    """'07:00-21:59' for a contiguous run of whole hours, else timekpr's
    spelling ('7;8;22[00-30]', end exclusive), '(none)' when empty."""
    hours = tuple(hours)
    if not hours:
        return "(none)"
    contiguous_whole = all(w.whole for w in hours) and [w.hour for w in hours] == list(
        range(hours[0].hour, hours[-1].hour + 1)
    )
    if contiguous_whole:
        return f"{hours[0].hour:02d}:00-{hours[-1].hour:02d}:59"
    return ";".join(w.cli() for w in hours)


def _limit_label(seconds: int) -> str:
    return "unlimited" if seconds >= _UNLIMITED_SECONDS else f"{seconds}s"


@contextlib.contextmanager
def _routines_locked():
    """One change at a time. The CLI, the MCP server, the dashboard's request
    unit and the hourly reconciler are separate processes; a reconciler that
    planned before a bedtime was stored would undo it on applying. Not
    re-entrant."""
    import fcntl

    path = routines_path().with_name(".routines.lock")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("w") as f:
        path.chmod(0o600)
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


# ---------------------------------------------------------------------------
# Status and health
# ---------------------------------------------------------------------------


def status_summary() -> dict[str, Any]:
    """Where familymon's state is and what exists there."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        pkg_version = version("familymon")
    except PackageNotFoundError:
        pkg_version = None
    deb_version = None
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        proc = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", "familymon"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            deb_version = proc.stdout.strip()
    user = None
    with contextlib.suppress(LookupError):
        from familymon.config import monitored_user

        user = monitored_user()
    return {
        "version": pkg_version,
        "package_version": deb_version,
        "uid": os.geteuid(),
        "state_dir": str(state_dir()),
        "config_dir": str(_config_override_dir()),
        "monitored_user": user,
        "db": {"path": str(db_path()), "exists": db_path().exists()},
        "screenshots_dir": {"path": str(screenshots_dir()), "exists": screenshots_dir().exists()},
        "policy": {"path": str(policy_path()), "exists": policy_path().exists()},
        "schedule": {"path": str(schedule_path()), "exists": schedule_path().exists()},
    }


def health_summary() -> dict[str, Any]:
    """The `health` report as data, with the warnings and hard failures the
    CLI prints and the exit code it would use (0 ok, 2 privacy violation,
    4 damaged DB)."""
    from familymon import relay
    from familymon.health import compute_health
    from familymon.heartbeat import capture_problems, check_capture_freshness, latest_heartbeat
    from familymon.storage.session import make_engine, make_session_factory
    from familymon.timeline import day_bounds

    sessions = make_session_factory(make_engine(db_path()))
    r = compute_health(sessions, screenshots_dir())
    report = asdict(r)
    report["now"] = r.now.isoformat()

    warnings: list[str] = []
    if r.last_capture_age_seconds is not None and r.last_capture_age_seconds > 180:
        warnings.append("capture is stale (>3 min since last) — is capture-run alive?")
    if r.largest_gap_seconds_24h is not None and r.largest_gap_seconds_24h > 300:
        warnings.append(
            "a >5 min gap exists in the last 24h (crash, or laptop sleep — check the journal)"
        )
    if r.captures_last_24h and r.messaging_skips_24h / r.captures_last_24h > 0.10:
        warnings.append(
            "messaging full-skips are >10% of captures — either chats are often foregrounded, "
            "or a messaging window has unmappable geometry (screenshot gaps; capture "
            "rows/classification are unaffected)"
        )
    if note := relay.warning():
        warnings.append(note)
    if r.last_db_recovery:
        warnings.append(f"DB was auto-recovered: {r.last_db_recovery}")

    failures: list[str] = []
    exit_code = 0
    if r.privacy_violations:
        failures.append(
            f"PRIVACY VIOLATION: {r.privacy_violations} capture(s) with a messaging window "
            "present have an UN-redacted screenshot on disk"
        )
        exit_code = 2
    elif r.db_integrity != "ok":
        failures.append(f"DB INTEGRITY: {r.db_integrity} (automatic recovery failed)")
        exit_code = 4

    heartbeat = latest_heartbeat(sessions) or check_capture_freshness(sessions)
    return {
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "report": report,
        "warnings": warnings,
        "failures": failures,
        "heartbeat": {
            "status": heartbeat.status,
            "session": heartbeat.session,
            "age_seconds": heartbeat.age_seconds,
            "last_capture_at": (
                heartbeat.last_capture_at.isoformat() if heartbeat.last_capture_at else None
            ),
            "checked_at": heartbeat.checked_at.isoformat(),
        },
        "capture_problems_today": capture_problems(sessions, *day_bounds(date.today())),
        "unrecognised_programs": read_questions(
            programs_path(), programs_seen_path(), date.today()
        ),
    }


def events_on(day: str | date | None = None, kinds: tuple[str, ...] = ()) -> dict[str, Any]:
    """The day's operational events (heartbeats left out unless asked for)."""
    from sqlalchemy import select

    from familymon.storage.models import Event

    target = _day(day)
    start = datetime.combine(target, time.min)
    q = select(Event).where(Event.at >= start, Event.at < start + timedelta(days=1))
    q = q.where(Event.kind.in_(kinds)) if kinds else q.where(Event.kind != "heartbeat")
    with _readonly_sessions()() as s:
        rows = s.scalars(q.order_by(Event.at)).all()
    return {
        "day": target.isoformat(),
        "count": len(rows),
        "events": [{"at": ev.at.isoformat(), "kind": ev.kind, "data": ev.data} for ev in rows],
    }


def timeline(day: str | date | None = None) -> dict[str, Any]:
    """One day as the dashboard shows it: blocks (app names and titles hidden
    during personal time), totals per category, lesson conflicts, the
    watcher's verdict. Never any image."""
    from familymon.timeline import day_summary

    return day_summary(_readonly_sessions(), _day(day), capture_interval_seconds())


# ---------------------------------------------------------------------------
# Policy (policy.yaml)
# ---------------------------------------------------------------------------


def _settings_summary(settings: TimekprUserSettings) -> dict[str, Any]:
    return {
        "user": settings.user,
        "lockout": settings.lockout,
        "allowed_hours": {
            day: _hours_label(settings.allowed_hours[i]) for i, day in enumerate(DAY_NAMES)
        },
        "daily_limits": {
            day: _limit_label(settings.daily_limits[i]) for i, day in enumerate(DAY_NAMES)
        },
        "games": {
            "enabled": settings.playtime_enabled,
            "daily_limits": {
                day: _limit_label(settings.playtime_daily_limits[i])
                for i, day in enumerate(DAY_NAMES)
            },
            "extra_masks": [a.as_cli() for a in settings.playtime_activities],
        },
    }


def validate_policy(text: str) -> dict[str, Any]:
    """Run a policy document through every parser that reads policy.yaml.

    Returns {"ok", "errors", "summary"}: `errors` lists one message per
    failing section (so a document with two mistakes reports both), `summary`
    is the resolved meaning of the sections that parsed, in the words the
    parent uses (per-day windows, "unlimited", ...)."""
    from familymon.policy.personal_time import parse_personal_time
    from familymon.policy.study import parse_study
    from familymon.policy.todo import parse_todo
    from familymon.policy.webblock import parse_web_block
    from familymon.storage.retention import screenshot_days

    try:
        policy = _parse_mapping(text, "policy")
    except OpsError as e:
        return {"ok": False, "errors": [str(e)], "summary": {}}

    errors: list[str] = []
    summary: dict[str, Any] = {}
    try:
        settings = build_settings(policy)
        summary.update(_settings_summary(settings))
        for activity in settings.playtime_activities:
            try:
                re.compile(activity.mask)
            except re.error as e:
                errors.append(f"games.extra_masks: {activity.mask!r} is no valid pattern: {e}")
        on_breaks = break_playtime_limits(policy)
        if on_breaks is not None:
            summary["games"]["break_daily_limits"] = {
                day: _limit_label(on_breaks[i]) for i, day in enumerate(DAY_NAMES)
            }
    except PolicyError as e:
        errors.append(f"enforcement: {e}")
    games = policy.get("games") or {}
    if isinstance(games, dict):
        when = str(games.get("charge_browser_games_when", "visible")).strip().lower()
        if when not in ("visible", "focused"):
            errors.append(
                f"games.charge_browser_games_when must be 'visible' or 'focused', got {when!r}"
            )
        summary.setdefault("games", {})
        summary["games"]["charge_browser_games"] = bool(games.get("charge_browser_games", False))
        summary["games"]["charge_browser_games_when"] = when
    try:
        rules = parse_personal_time(policy)
        summary["personal_time"] = {
            day: (
                None
                if rule is None
                else {
                    "from": rule.start.strftime("%H:%M"),
                    "until": rule.until.strftime("%H:%M") if rule.until else "bedtime lock",
                }
            )
            for day, rule in zip(DAY_NAMES, rules, strict=True)
        }
    except PolicyError as e:
        errors.append(f"personal_time: {e}")
    try:
        wb = parse_web_block(policy)
        summary["web_block"] = {
            "enabled": wb.enabled,
            "categories": list(wb.categories),
            "extra_domains": list(wb.extra_domains),
            "allow_domains": list(wb.allow_domains),
            "forbid_other_browsers": wb.forbid_other_browsers,
            "forbid_apps": list(wb.forbid_apps),
            "block_private": wb.block_private,
            "lead_minutes": wb.lead_minutes,
            "min_break_minutes": wb.min_break_minutes,
            "morning": (
                {
                    "free_days_until": (
                        wb.morning_free_days_until.strftime("%H:%M")
                        if wb.morning_free_days_until
                        else None
                    ),
                    "break_days_until": (
                        wb.morning_break_days_until.strftime("%H:%M")
                        if wb.morning_break_days_until
                        else None
                    ),
                    "break_allow_domains": list(wb.morning_break_allow_domains),
                }
                if wb.morning
                else None
            ),
        }
    except PolicyError as e:
        errors.append(f"web_block: {e}")
    try:
        summary["todo"] = {"enabled": parse_todo(policy)}
        if summary["todo"]["enabled"] and not summary.get("web_block", {}).get("enabled", True):
            errors.append("todo.enabled needs web_block.enabled: the list holds the lesson block")
    except PolicyError as e:
        errors.append(str(e))
    try:
        study = parse_study(policy)
        summary["study"] = (
            {"url": study.url, "student": study.student, "certificate": str(study.certificate)}
            if study is not None
            else None
        )
    except PolicyError as e:
        errors.append(str(e))
    try:
        summary["retention_screenshot_days"] = screenshot_days(policy)
    except ValueError as e:
        errors.append(f"retention: {e}")
    return {"ok": not errors, "errors": errors, "summary": summary}


def policy_read() -> dict[str, Any]:
    """The policy file as it is on disk (comments included), plus its parsed
    meaning. `exists` is false when no policy has been written yet."""
    path = policy_path()
    if not path.exists():
        return {"path": str(path), "exists": False, "text": None, "summary": {}}
    text = path.read_text()
    return {"path": str(path), "exists": True, "text": text, **validate_policy(text)}


# What happens after each top-level key changes (docs/reference/config.md §2).
_POLICY_EFFECTS = {
    "user": "enforce plan, then enforce apply (or the hourly reconciler)",
    "lockout": "enforce plan, then enforce apply (or the hourly reconciler)",
    "allowed_hours": "enforce plan, then enforce apply (or the hourly reconciler)",
    "daily_limits": "enforce plan, then enforce apply (or the hourly reconciler)",
    "games": "enforce plan, then enforce apply (or the hourly reconciler); "
    "charge_browser_games* take effect at the next chargeback tick",
    "web_block": "live at the next web-block tick (every minute)",
    "retention": "next retention run (daily); preview with retention --dry-run",
    "personal_time": "live within a minute (capture and notify re-read it every tick)",
    "todo": "live at the next web-block tick (every minute)",
    "study": "live at the next look at the study app (every two minutes, while a study task "
    "is unfinished)",
}


def policy_write(text: str) -> dict[str, Any]:
    """Validate a complete policy document and make it the policy.

    The previous file is kept as policy.yaml.prev (copy it back to undo). The
    file is written exactly as given, comments and all. Nothing is applied:
    the result says, per changed key, what makes it take effect."""
    result = validate_policy(text)
    if not result["ok"]:
        raise OpsError("policy rejected: " + "; ".join(result["errors"]))
    path = policy_path()
    old: dict = {}
    if path.exists():
        with contextlib.suppress(OSError, yaml.YAMLError):
            old = yaml.safe_load(path.read_text()) or {}
            if not isinstance(old, dict):
                old = {}
    previous = _keep_previous(path, unless_equal=text)
    if previous:
        perms.secure(Path(previous))
    new = yaml.safe_load(text) or {}
    changed = _changed_top_level(old, new)
    _write_atomic(path, text, mode=0o600)
    perms.secure(path)
    _audit("policy_changed", {"changed": changed, "previous": previous})
    return {
        "path": str(path),
        "changed_keys": changed,
        "previous_saved_to": previous,
        "summary": result["summary"],
        "takes_effect": {k: _POLICY_EFFECTS.get(k, "unknown key") for k in changed},
    }


# ---------------------------------------------------------------------------
# Parent-editable config files (/etc/familymon overrides)
# ---------------------------------------------------------------------------


def _validate_extras(path: Path) -> None:
    from familymon.policy.schedule import load_extras

    try:
        load_extras(path)
    except (ValueError, KeyError, TypeError) as e:
        raise OpsError(f"schedule_extras.yaml rejected: {e}") from None


def _validate_messaging(path: Path) -> None:
    """messaging_apps.yaml is the privacy contract: the loader tolerates a
    missing or misspelled key (it reads an empty list), so the write path
    must not. Unknown keys and an empty contract are refused."""
    import re

    from familymon.capture.messaging_skip import MessagingSkipList

    raw = _parse_mapping(path.read_text(), "messaging_apps.yaml")
    unknown = set(raw) - {"window_classes", "title_patterns"}
    if unknown:
        raise OpsError(
            f"messaging_apps.yaml: unknown key(s) {sorted(unknown)}; expected window_classes "
            "and title_patterns (a misspelled key would silently empty the privacy contract)"
        )
    try:
        skip = MessagingSkipList.from_file(path)
    except (re.error, AttributeError, TypeError, ValueError) as e:
        raise OpsError(f"messaging_apps.yaml rejected: {e}") from None
    if not skip.window_classes and not skip.title_patterns:
        raise OpsError(
            "messaging_apps.yaml rejected: no window classes and no title patterns, "
            "which would capture messaging windows to image"
        )


def _validate_string_lists(name: str, keys: tuple[str, ...]):
    def check(path: Path) -> None:
        raw = _parse_mapping(path.read_text(), name)
        unknown = set(raw) - set(keys)
        if unknown:
            raise OpsError(f"{name}: unknown key(s) {sorted(unknown)}; expected {list(keys)}")
        for key in keys:
            value = raw.get(key)
            if value is None:
                continue
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise OpsError(f"{name}: {key} must be a list of strings")

    return check


def _validate_category_table(name: str):
    """domains_starter.yaml / title_brands.yaml and the parent's two *_categories.yaml:
    category -> list of strings.

    Stricter than the loaders on purpose: they skip a category they do not
    know, so a typo would silently drop that whole section; here it is an
    error. The real loader runs as well, so anything else it rejects, this
    rejects."""

    def check(path: Path) -> None:
        from familymon.analyze.categories import Category

        raw = _parse_mapping(path.read_text(), name)
        known = {c.value for c in Category}
        for cat, items in raw.items():
            if cat not in known:
                raise OpsError(f"{name}: unknown category {cat!r}; known: {sorted(known)}")
            if items is not None and (
                not isinstance(items, list) or not all(isinstance(v, str) for v in items)
            ):
                raise OpsError(f"{name}: {cat} must be a list of strings")
        try:
            if name == "domains_starter.yaml":
                from familymon.categorize.domains import DomainCategoryLookup

                DomainCategoryLookup.from_yaml(path)
            elif name == "app_categories.yaml":
                from familymon.categorize.apps import AppCategoryLookup

                AppCategoryLookup().load_overrides(path)
            elif name == "title_categories.yaml":
                from familymon.categorize.brands import BrandTitleLookup

                BrandTitleLookup().load_parent(path)
            else:
                from familymon.categorize.brands import BrandTitleLookup

                BrandTitleLookup.from_yaml(path)
        except (TypeError, ValueError) as e:
            raise OpsError(f"{name} rejected: {e}") from None

    return check


# name -> (what makes a change take effect, validator)
CONFIG_FILES: dict[str, tuple[str, Any]] = {
    "schedule_extras.yaml": (
        "not live: run schedule refresh (or schedule import)",
        _validate_extras,
    ),
    "messaging_apps.yaml": (
        "next capture tick (every probe loads it when it starts)",
        _validate_messaging,
    ),
    "game_apps.yaml": (
        "capture: next game-library scan (within 30 minutes), or restart familymon-capture.service",
        _validate_string_lists("game_apps.yaml", ("window_classes", "binaries")),
    ),
    "domains_starter.yaml": (
        "next web-block tick, notify tick and classify run",
        _validate_category_table("domains_starter.yaml"),
    ),
    "title_brands.yaml": (
        "next process start of each consumer (per tick for the timers)",
        _validate_category_table("title_brands.yaml"),
    ),
    "app_categories.yaml": (
        "new captures at the next classify run (every few minutes) and the next "
        "live-warning tick; already classified captures keep their label",
        _validate_category_table("app_categories.yaml"),
    ),
    "title_categories.yaml": (
        "new captures at the next classify run (every few minutes) and the next "
        "live-warning tick; already classified captures keep their label",
        _validate_category_table("title_categories.yaml"),
    ),
}


def _config_override_dir() -> Path:
    return Path(os.environ.get("FAMILYMON_CONFIG_DIR") or "/etc/familymon")


def config_read(name: str) -> dict[str, Any]:
    """A parent-editable config file: the override in /etc/familymon when
    there is one, else the bundled default (`overridden` says which)."""
    if name not in CONFIG_FILES:
        raise OpsError(f"unknown config file {name!r}; one of {sorted(CONFIG_FILES)}")
    path = config_file(name)
    override = _config_override_dir() / name
    return {
        "name": name,
        "path": str(path),
        "overridden": path.parent != _DEFAULTS_DIR,
        "override_path": str(override),
        "text": path.read_text(),
        "takes_effect": CONFIG_FILES[name][0],
    }


def config_write(name: str, text: str) -> dict[str, Any]:
    """Validate and write a config override to /etc/familymon (or
    $FAMILYMON_CONFIG_DIR). The previous override is kept as <name>.prev.
    Files stay world-readable: the capture probe runs as the monitored user
    and loads messaging_apps.yaml itself."""
    if name not in CONFIG_FILES:
        raise OpsError(f"unknown config file {name!r}; one of {sorted(CONFIG_FILES)}")
    effect, validator = CONFIG_FILES[name]
    target = _config_override_dir() / name
    target.parent.mkdir(parents=True, exist_ok=True)
    probe = target.with_name(f".{name}.validate")
    probe.write_text(text)
    try:
        _parse_mapping(text, name)
        validator(probe)
    finally:
        probe.unlink(missing_ok=True)
    previous = _keep_previous(target, unless_equal=text)
    _write_atomic(target, text, mode=0o644)
    _audit("config_changed", {"name": name, "previous": previous})
    return {
        "name": name,
        "path": str(target),
        "previous_saved_to": previous,
        "takes_effect": effect,
    }


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------


def _schedule_dict(schedule, path: Path, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    by_category: dict[str, int] = {}
    for b in schedule.blocks:
        by_category[b.category] = by_category.get(b.category, 0) + 1
    return {
        "path": str(path),
        "exists": True,
        "timezone": schedule.timezone,
        "blocks": [b.to_dict() for b in schedule.blocks],
        "breaks": [
            {**br.to_dict(), "label": br.label, "in_progress": br.covers(today)}
            for br in schedule.breaks
        ],
        "count": len(schedule.blocks),
        "by_category": by_category,
    }


def schedule_summary() -> dict[str, Any]:
    """The imported weekly schedule: blocks (with their category and notify
    flag) and breaks, or `exists: false` before the first import."""
    from familymon.policy.schedule import Schedule

    path = schedule_path()
    if not path.exists():
        return {"path": str(path), "exists": False, "blocks": [], "breaks": [], "count": 0}
    return _schedule_dict(Schedule.load(path), path)


def schedule_import_data(data: Any, fmt: str = "kingsinterhigh") -> dict[str, Any]:
    """Replace the schedule from a timetable export (parsed JSON), applying
    the parent's extras (exclusions, custom blocks, breaks). The previous
    schedule is kept as schedule.yaml.prev."""
    from familymon.policy.importers import parse_kingsinterhigh_week
    from familymon.policy.schedule import apply_extras, load_extras

    if fmt != "kingsinterhigh":
        raise OpsError(f"unknown timetable format {fmt!r}; only 'kingsinterhigh' is supported")
    try:
        excludes, extras, breaks = load_extras(config_file("schedule_extras.yaml"))
    except (ValueError, KeyError, TypeError) as e:
        raise OpsError(f"schedule_extras.yaml is unusable: {e}") from None
    try:
        schedule = parse_kingsinterhigh_week(data, exclude_subjects=excludes)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise OpsError(f"timetable export not understood as {fmt}: {e}") from None
    if not schedule.blocks:
        raise OpsError(
            f"timetable export not understood as {fmt}: no lessons found in it "
            "(the current schedule is kept)"
        )
    schedule = apply_extras(schedule, excludes, extras, breaks)
    previous = _keep_previous(schedule_path())
    schedule.save(schedule_path())
    out = _schedule_dict(schedule, schedule_path())
    out["previous_saved_to"] = previous
    out["imported"] = {
        "extras": len(extras),
        "excluded_subjects": excludes,
        "breaks": len(breaks),
    }
    return out


def schedule_refresh() -> dict[str, Any]:
    """Re-apply the extras file to the current schedule: lessons are kept,
    exclusions, custom blocks and breaks are rebuilt. The previous schedule
    is kept as schedule.yaml.prev."""
    from familymon.policy.schedule import Schedule, apply_extras, load_extras

    path = schedule_path()
    if not path.exists():
        raise OpsError(f"no schedule at {path} — run 'familymonctl schedule import' first")
    current = Schedule.load(path)
    lessons = Schedule(
        blocks=[b for b in current.blocks if b.category == "school"], timezone=current.timezone
    )
    try:
        excludes, extras, breaks = load_extras(config_file("schedule_extras.yaml"))
    except (ValueError, KeyError, TypeError) as e:
        raise OpsError(f"schedule_extras.yaml is unusable: {e}") from None
    schedule = apply_extras(lessons, excludes, extras, breaks)
    previous = _keep_previous(path)
    schedule.save(path)
    out = _schedule_dict(schedule, path)
    out["previous_saved_to"] = previous
    out["imported"] = {
        "extras": len(extras),
        "excluded_subjects": excludes,
        "breaks": len(breaks),
    }
    return out


# ---------------------------------------------------------------------------
# Enforcement (timekpr-next)
# ---------------------------------------------------------------------------


def _transport():
    from familymon.policy import timekpr_admin

    return timekpr_admin.LiveTimekpr()


def game_library(user: str):
    """The monitored user's games: their Steam library as scanned now, plus
    every game seen installed before (games.py, KnownGames)."""
    import pwd

    from familymon.capture.games import GameLibrary

    try:
        home = Path(pwd.getpwnam(user).pw_dir)
    except KeyError:
        raise OpsError(f"user {user!r} does not exist") from None
    return GameLibrary.from_system(home=home, known_path=state_dir() / "known_games.json")


def _break_day_test(path: Path):
    """date -> "is it inside a school break?" from schedule.yaml. No schedule,
    or one that does not parse, means no break days: the term budgets apply,
    the stricter side, and the reason is logged."""
    from familymon.policy.schedule import Schedule

    if not path.exists():
        return lambda _day: False
    try:
        schedule = Schedule.load(path)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as e:
        log.warning("schedule %s unreadable, no school-break budgets: %s", path, e)
        return lambda _day: False
    return lambda day: schedule.break_on(day) is not None


def desired_settings(now: datetime | None = None) -> TimekprUserSettings:
    """policy.yaml + the Steam scan + school breaks + today's active grants
    + a bedtime or break switched on by hand -> desired timekpr state."""
    now = now or datetime.now()
    settings = _settings_without_lock(now)
    manual = RoutineStore(routines_path()).current(now)
    if manual is not None and manual.routine in LOCKING:
        # After the grants: a lock by hand is the parent's latest word.
        settings = cut_hours(settings, manual.start, manual.end, lockout=MANUAL_LOCKOUT, now=now)
    return settings


def _settings_without_lock(
    now: datetime, *, without_grant: str | None = None, without_opening: bool = False
) -> TimekprUserSettings:
    """`desired_settings` before a bedtime or a break by hand is cut out."""
    from familymon.capture.games import GameLibrary
    from familymon.policy.grants import GrantStore, active_windows

    path = policy_path()
    if not path.exists():
        raise OpsError(
            f"no policy at {path} — write one first (familymonctl policy set, or copy "
            "/usr/share/familymon/policy_example.yaml there)"
        )
    try:
        policy = load_policy(path)
        # Scan the *monitored* user's Steam library, not the invoker's — this
        # runs as root, whose home has no Steam, which would yield zero masks.
        user = policy.get("user")
        gamelib = game_library(user) if isinstance(user, str) else GameLibrary.from_system()
        settings = build_settings(policy, gamelib.game_dirs, _program_answers().activities())
        on_breaks = break_playtime_limits(policy)
    except PolicyError as e:
        raise OpsError(f"policy.yaml is unusable: {e}") from None
    if on_breaks is not None:
        settings = apply_break_limits(
            settings, on_breaks, _break_day_test(schedule_path()), now.date()
        )
    # One-off grants widen today's window; folding them in here is what stops
    # the hourly reconciler from reverting them.
    windows = active_windows(
        GrantStore(state_dir() / "grants.json"), settings.user, now, without=without_grant
    )
    opening = () if without_opening else _opening_windows(now)
    return apply_grants(settings, [*windows, *opening], now.date())


def _opening_windows(now: datetime) -> tuple[HourWindow, ...]:
    """The time that a school or free time by hand keeps the laptop open."""
    p = RoutineStore(routines_path()).opening(now)
    return p.open_windows() if p is not None else ()


def _live_dict(user: str, live) -> dict[str, Any]:
    return {
        "user": user,
        "active_sessions": live.active_session_count,
        "lockout": live.lockout,
        "allowed_weekdays": list(live.allowed_weekdays),
        "allowed_hours": {
            day: _hours_label(live.allowed_hours[i]) for i, day in enumerate(DAY_NAMES)
        },
        "daily_limits": {
            day: _limit_label(live.daily_limits[i]) for i, day in enumerate(DAY_NAMES)
        },
        "playtime": {
            "enabled": live.playtime_enabled,
            "daily_limits": {
                day: _limit_label(live.playtime_daily_limits[i]) for i, day in enumerate(DAY_NAMES)
            },
            "activities": [
                {"mask": a.mask, "description": a.description} for a in live.playtime_activities
            ],
        },
    }


def _changes_list(changes) -> list[dict[str, str]]:
    return [{"setting": c.setting, "live": c.current, "desired": c.desired} for c in changes]


def _policy_user() -> str:
    path = policy_path()
    if not path.exists():
        raise OpsError(f"no policy at {path}; give a user name explicitly")
    try:
        user = load_policy(path).get("user")
    except PolicyError as e:
        raise OpsError(f"policy.yaml is unusable: {e}") from None
    if not isinstance(user, str) or not user:
        raise OpsError("policy.yaml has no 'user'")
    return user


def live_summary(user: str | None = None, *, transport=None) -> dict[str, Any]:
    """timekpr's current settings for the user (D-Bus), in the policy's words."""
    user = user or _policy_user()
    transport = transport or _transport()
    return _live_dict(user, transport.get_live_state(user))


def plan_summary(*, transport=None, now: datetime | None = None) -> dict[str, Any]:
    """Dry run of `apply`: the changes it would make and whether that is safe
    for a live session right now. Changes nothing."""
    now = now or datetime.now()
    desired = desired_settings(now)
    transport = transport or _transport()
    live = transport.get_live_state(desired.user)
    changes = plan_changes(desired, live)
    verdict = plan_is_safe_now(desired, live, now)
    return {
        "user": desired.user,
        "changes": _changes_list(changes),
        "count": len(changes),
        "up_to_date": not changes,
        "safe_now": verdict.safe,
        "reasons": list(verdict.reasons),
    }


@_routines_locked()
def apply_policy(*, force: bool = False, transport=None, now: datetime | None = None) -> dict:
    """Apply the policy to the live timekpr daemon (minimal diff).

    Refuses with `UnsafeNow` when a change would end the child's live
    session, unless `force` is true — which the parent must have asked for."""
    now = now or datetime.now()
    desired = desired_settings(now)
    transport = transport or _transport()
    live = transport.get_live_state(desired.user)
    changes = plan_changes(desired, live)
    if not changes:
        return {"user": desired.user, "applied": [], "count": 0, "up_to_date": True}
    verdict = plan_is_safe_now(desired, live, now)
    if not verdict.safe and not force:
        raise UnsafeNow(verdict.reasons)
    transport.apply(changes)
    _audit(
        "policy_applied",
        {"user": desired.user, "changes": [c.setting for c in changes], "forced": bool(force)},
    )
    return {
        "user": desired.user,
        "applied": _changes_list(changes),
        "count": len(changes),
        "up_to_date": False,
        "forced": bool(force) and not verdict.safe,
    }


def grants_active(now: datetime | None = None) -> dict[str, Any]:
    """Today's active one-off grants."""
    from familymon.policy.grants import GrantStore

    now = now or datetime.now()
    rows = [g for g in GrantStore(state_dir() / "grants.json")._load() if g.is_active(now)]
    return {
        "grants": [
            {"user": g.user, "day": g.day, "start": g.start, "end": g.end, "note": g.note}
            for g in rows
        ],
        "count": len(rows),
    }


@_routines_locked()
def grant(
    user: str,
    *,
    until: str | None = None,
    from_: str | None = None,
    playtime: str | None = None,
    total_time: str | None = None,
    note: str = "",
    transport=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """A one-off grant for today: `until` widens the allowed hours up to
    HH:MM (from `from_`, default now), `playtime` adds game time ("30m"),
    `total_time` adds to what `daily_limits` leaves for today.
    Applied immediately; honored by the reconciler; expires on its own.

    The grant is folded into the policy, so applying it would also apply
    whatever policy change is still pending. When that would cut the live
    session (the guard that `apply_policy` runs), only today's widened
    window is applied and the rest is reported as `deferred` for
    `apply_policy`; when even today's window would not cover the current
    time, the grant is not stored and `UnsafeNow` is raised."""
    from familymon.policy.grants import GrantStore, until_today

    if not until and not playtime and not total_time:
        raise OpsError("give until=HH:MM, playtime=<duration> and/or total_time=<duration>")
    try:  # before anything is applied: a typo must not leave half a grant
        extra = {
            name: parse_duration(value)
            for name, value in (("playtime", playtime), ("total_time", total_time))
            if value
        }
    except PolicyError as e:
        raise OpsError(str(e)) from None
    for name, secs in extra.items():
        # "none" and "unlimited" parse as a whole day; the minutes given here
        # cannot be taken back, so only a plain amount will do.
        if not 0 < secs < 86400:
            raise OpsError(f"{name} must be more than 0 and less than 24 hours, like 30m or 1h")
    policy_user = _policy_user()
    if user != policy_user:
        raise OpsError(f"policy user is {policy_user!r}, not {user!r}")
    now = now or datetime.now()
    if "playtime" in extra:
        _refuse_while_games_off(now)
    transport = transport or _transport()
    out: dict[str, Any] = {"user": user}
    if until:
        manual = RoutineStore(routines_path()).current(now)
        if manual is not None and manual.routine in LOCKING:
            raise OpsError(
                f"{manual.label.lower()} was switched on by hand; stop that first (routine stop)"
            )
        try:
            start, end = until_today(
                _hhmm(until, "until"),
                now=now,
                start=_hhmm(from_, "from") if from_ else None,
            )
        except ValueError as e:
            raise OpsError(str(e)) from None
        store = GrantStore(state_dir() / "grants.json")
        g = store.add(user, start, end, now=now, note=note)
        deferred: list[str] = []
        try:
            desired = desired_settings(now)  # policy + grants, this one included
            live = transport.get_live_state(user)
            changes = plan_changes(desired, live)
            verdict = plan_is_safe_now(desired, live, now)
            if not verdict.safe:
                # A policy change is pending that apply refused (or nobody
                # applied yet). The grant must not push it onto the live
                # session: widen today's window only, leave the rest.
                idx = now.weekday()
                today = f"allowed_hours[{_DAY_NAMES[idx]}]"
                if not any(w.covers(now.time()) for w in desired.allowed_hours[idx]):
                    raise UnsafeNow(verdict.reasons, action="apply the grant")
                deferred = [c.setting for c in changes if c.setting != today]
                changes = [c for c in changes if c.setting == today]
        except OpsError:
            store.remove(g)  # only this grant; earlier ones stay
            raise
        transport.apply(changes)
        _audit(
            "grant_hours",
            {"user": user, "day": g.day, "start": g.start, "end": g.end, "note": note},
        )
        out["hours"] = {
            "day": g.day,
            "start": g.start,
            "end": g.end,
            "timekpr_changes": _changes_list(changes),
            "deferred": deferred,
        }
    given = [f"hours until {out['hours']['end']}"] if until else []
    for name, adjust, kind in (
        ("playtime", transport.adjust_playtime_left, "grant_playtime"),
        ("total_time", transport.adjust_time_left, "grant_total_time"),
    ):
        if not (secs := extra.get(name)):
            continue
        try:
            adjust(user, secs)
        except Exception as e:
            done = f"already given, do not repeat: {', '.join(given)}" if given else "nothing given"
            raise OpsError(f"{name} was not given ({e}); {done}") from None
        _audit(kind, {"user": user, "seconds": secs, "note": note})
        out[f"{name}_seconds"] = secs
        given.append(f"{name} +{secs}s")
    return out


@_routines_locked()
def revoke_grants(user: str, *, transport=None, now: datetime | None = None) -> dict[str, Any]:
    """Drop today's hour grants for the user and converge back to policy,
    unless narrowing now would cut the active session (then the reconciler
    converges once it is safe)."""
    from familymon.policy.grants import GrantStore

    policy_user = _policy_user()
    if user != policy_user:
        raise OpsError(f"policy user is {policy_user!r}, not {user!r}")
    now = now or datetime.now()
    n = GrantStore(state_dir() / "grants.json").revoke(user, now)
    desired = desired_settings(now)
    transport = transport or _transport()
    live = transport.get_live_state(user)
    changes = plan_changes(desired, live)
    verdict = plan_is_safe_now(desired, live, now)
    if changes and not verdict.safe:
        return {
            "user": user,
            "revoked": n,
            "applied": [],
            "deferred": True,
            "reasons": list(verdict.reasons),
        }
    transport.apply(changes)
    return {"user": user, "revoked": n, "applied": _changes_list(changes), "deferred": False}


# ---------------------------------------------------------------------------
# Extra time from the dashboard and the app
# ---------------------------------------------------------------------------


def _refuse_while_locked(now: datetime) -> None:
    manual = RoutineStore(routines_path()).current(now)
    if manual is not None and manual.routine in LOCKING:
        raise OpsError(f"{manual.label.lower()} is on; end it first")


def charge_games(transport, user: str, seconds: int, now: datetime | None = None) -> None:
    """Take game time away for browser games (`enforce chargeback`). While games
    are off it is only written down: timekpr forgets what is above the limit."""
    store = RoutineStore(routines_path())
    with _routines_locked():
        off = store.games_off(now or datetime.now())
        if off is not None and off.used is not None:
            store.save(store.periods(), games_off=replace(off, used=off.used + seconds))
        else:
            transport.adjust_playtime_left(user, -seconds)


def _refuse_while_games_off(now: datetime) -> None:
    if RoutineStore(routines_path()).games_off(now) is not None:
        raise OpsError("games are off for today; allow them again first")


def extra_games(
    minutes: int,
    *,
    source: str = "dashboard",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """Add minutes to today's game time, EXTRA_GAMES_MAX a day at most.
    `grant` has no such limit; this is what the dashboard password opens."""
    from familymon.policy.timekpr_admin import TimekprUnclear

    now = now or datetime.now()
    user = _policy_user()
    if not 1 <= minutes <= EXTRA_GAMES_MAX:
        raise OpsError(f"give 1 to {EXTRA_GAMES_MAX} minutes of games")
    if not _settings_without_lock(now).playtime_enabled:
        raise OpsError("there is no limit on games, so there is nothing to add to")
    store = RoutineStore(routines_path())
    with _routines_locked():
        _refuse_while_games_off(now)
        given = store.extra_games(now.date())
        if given + minutes > EXTRA_GAMES_MAX:
            left = EXTRA_GAMES_MAX - given
            raise OpsError(
                f"the buttons give {EXTRA_GAMES_MAX} minutes of games a day at most, and "
                + (f"{left} are left today" if left else "today's are used up")
            )
        # Counted first, and put back only when they were surely not given:
        # the day's limit must err on the low side.
        store.save(store.periods(), extra_games=(now.date(), given + minutes))
        try:
            (transport or _transport()).adjust_playtime_left(user, minutes * 60)
        except TimekprUnclear as e:
            raise OpsError(
                f"it is not known whether the game time was given ({e}); look at the "
                "game time left before you press again"
            ) from None
        except Exception as e:
            store.save(store.periods(), extra_games=(now.date(), given))
            raise OpsError(f"the game time was not given ({e})") from None
    _audit("grant_playtime", {"user": user, "seconds": minutes * 60, "source": source})
    (tell or _tell_child)(user, "Extra time", f"{minutes} more minutes of games today.")
    return {"user": user, "minutes": minutes, "given_today": given + minutes}


# ---------------------------------------------------------------------------
# No games today
#
# The day's limit in timekpr stays as it is: at a limit of 0 extra minutes given
# before would still count, and the next change of the counter would forget what
# was played already. Instead the counter of the time used is set to the limit,
# and what was really used is remembered and set again afterwards. The counter
# starts afresh at midnight by itself, and the reconciler leaves it alone.
# ---------------------------------------------------------------------------


def games_off(
    *,
    source: str = "cli",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """No games for the rest of the day: after a notice of
    GAMES_NOTICE_MINUTES the game time left is taken away and game sites are
    blocked in Chrome (`games_tick`). Everything else goes on as it was."""
    user, fixed = _policy_user(), now
    if not _settings_without_lock(now or datetime.now()).playtime_enabled:
        raise OpsError("games have no limit in the policy, so they cannot be switched off")
    store = RoutineStore(routines_path())
    with _routines_locked():
        now = fixed or datetime.now()  # after waiting
        if store.games_off(now) is not None:
            raise OpsError("games are off for today already")
        # Asked before anything is recorded: with timekpr down it would not hold.
        try:
            info = (transport or _transport()).get_today(user, now.weekday())
        except Exception as e:
            raise OpsError(f"timekpr does not answer, nothing switched: {e}") from None
        if not info.games_enabled:
            raise OpsError(
                "the limit on games is not in force yet: the policy must be applied first"
            )
        if info.games_spent is None:  # nor could it be given back
            raise OpsError("timekpr's counter of the game time cannot be read, nothing switched")
        start = (now + timedelta(minutes=GAMES_NOTICE_MINUTES)).replace(microsecond=0)
        if start.date() != now.date() or start.time() >= LAST_GAMES_TICK:
            raise OpsError("the day is over in a moment; switch games off after midnight")
        store.save(store.periods(), games_off=GamesOff(start))
    _audit("games_off", {"user": user, "source": source})
    _kick_web_block()  # private windows close to new games at once
    (tell or _tell_child)(
        user,
        "No games today",
        f"Your parent switched games off for the rest of the day. They close at {start:%H:%M}. "
        "Save your game now.",
    )
    return {"user": user, "off": True, "start": start.isoformat(timespec="seconds")}


def _arrived(off: GamesOff, info: TodayInfo) -> bool:
    """Was the change made that timekpr was asked for? Playing only moves the
    counter up, so a change down shows at once, and one up when it is complete."""
    if off.goal is None or off.counter is None or info.games_spent is None:
        return False
    if off.goal > off.counter:
        return info.games_spent >= off.goal
    return info.games_spent < off.counter


def _games_used(off: GamesOff, info: TodayInfo) -> int:
    """The game time really used today, whatever the counter was set to. Also
    settles a change nobody saw the end of: a slow answer, a shutdown."""
    now = info.games_spent
    if now is None:
        raise OpsError("timekpr's counter of the game time cannot be read")
    if off.used is None or off.counter is None:
        return now
    before = off.goal if off.goal is not None and _arrived(off, info) else off.counter
    # Played since the last look. Nobody gives game time meanwhile, and charges
    # are not in the counter (`charge_games`).
    return off.used + max(now - before, 0)


def games_on(
    *,
    source: str = "cli",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """Allow games again today, with the game time that was left."""
    user, fixed = _policy_user(), now
    store = RoutineStore(routines_path())
    back = 0
    with _routines_locked():
        now = fixed or datetime.now()  # after waiting
        off = store.games_off(now)
        if off is None:
            raise OpsError("games are not switched off")
        if now.time() >= LAST_GAMES_TICK:
            raise OpsError("the day is over in a moment; games are allowed again at midnight")
        if off.used is not None:  # else it is still the notice
            try:
                transport = transport or _transport()
                info = transport.get_today(user, now.weekday())
                used = _games_used(off, info)
                if used != info.games_spent:
                    asked = replace(off, used=used, counter=info.games_spent, goal=used)
                    store.save(store.periods(), games_off=asked)
                    # timekpr counts from the limit when the counter is above it.
                    shown = min(info.games_spent, info.games_limit)
                    transport.adjust_playtime_left(user, shown - used)
                    if not _arrived(asked, transport.get_today(user, now.weekday())):
                        raise OpsError("timekpr did not make the change")
                    back = max(info.games_limit - used, 0) - (info.games_limit - shown)
            except Exception as e:
                raise OpsError(f"the game time did not come back, games stay off ({e})") from None
        store.save(store.periods(), games_off=False)
    _audit("games_on", {"user": user, "seconds": back, "source": source})
    _kick_web_block()
    (tell or _tell_child)(user, "Games are allowed again", "Your parent switched them back on.")
    return {"user": user, "off": False, "seconds_back": back}


def games_tick(*, transport=None, now: datetime | None = None) -> int:
    """Hold "no games today": every minute, with the web-block tick. Takes away
    whatever game time is left, also what a raised limit adds later, and
    remembers what was used for `games_on`. Returns the seconds taken now."""
    store, fixed = RoutineStore(routines_path()), now
    if store.games_off(now or datetime.now()) is None:  # without the lock: nearly always
        return 0
    with _routines_locked():
        now = fixed or datetime.now()  # after waiting: another change may have come first
        off = store.games_off(now)
        if off is None or now < off.start or now.time() >= LAST_GAMES_TICK:
            return 0
        user = _policy_user()
        transport = transport or _transport()
        info = transport.get_today(user, now.weekday())
        if info.games_enabled:
            used, limit = _games_used(off, info), info.games_limit
            left = max(limit - info.games_spent, 0)
            kept = replace(off, used=used, counter=info.games_spent, goal=limit if left else None)
            if not left:
                kept = replace(kept, held=now)
            # Written down first. `goal` stays until the counter was seen there:
            # timekpr may be slow, or do nothing and not say so.
            store.save(store.periods(), games_off=kept)
            if left:
                transport.adjust_playtime_left(user, -left)
                info = transport.get_today(user, now.weekday())
                if _arrived(kept, info):
                    used = _games_used(kept, info)
                    kept = replace(kept, used=used, counter=info.games_spent, goal=None, held=now)
                    store.save(store.periods(), games_off=kept)
            return left
    # The rules limit games no more, so nothing can hold them back: say so.
    games_on(source="no limit on games", transport=transport, now=fixed)
    return 0


# ---------------------------------------------------------------------------
# YouTube today
# ---------------------------------------------------------------------------


def youtube_switch(
    to: str, *, source: str = "cli", now: datetime | None = None, tell=None
) -> dict[str, Any]:
    """YouTube for the rest of the day, whatever the rules and the lessons say:
    "block" it, "allow" it, or go back to "usual". In Chrome only."""
    from familymon.policy.webblock import parse_web_block

    if to not in ("block", "allow", "usual"):
        raise OpsError("YouTube can be switched to block, allow or usual")
    user, fixed = _policy_user(), now
    try:
        enabled = parse_web_block(load_policy(policy_path())).enabled
    except PolicyError as e:
        raise OpsError(f"policy.yaml is unusable: {e}") from None
    if not enabled and to != "usual":
        raise OpsError("web_block is off in policy.yaml, so familymon does not touch YouTube")
    store = RoutineStore(routines_path())
    with _routines_locked():
        now = fixed or datetime.now()  # after waiting
        if (store.youtube(now) or "usual") == to:
            already = {"block": "blocked", "allow": "allowed"}.get(to, "as usual")
            raise OpsError(f"YouTube is {already} today already")
        store.save(store.periods(), youtube=(now, to))
    _audit("youtube", {"user": user, "to": to, "source": source})
    _kick_web_block(wait=True)
    (tell or _tell_child)(
        user,
        *{
            "block": ("No YouTube today", "Your parent blocked YouTube for the rest of the day."),
            "allow": ("YouTube is allowed", "Your parent allowed YouTube for the rest of the day."),
            "usual": ("YouTube", "The usual rules for YouTube apply again."),
        }[to],
    )
    return {"user": user, "youtube": to}


def _policy_hours(now: datetime) -> tuple[HourWindow, ...]:
    """Today's hours as policy.yaml has them, without grants and routines."""
    try:
        return build_settings(load_policy(policy_path())).allowed_hours[now.weekday()]
    except PolicyError as e:
        raise OpsError(f"policy.yaml is unusable: {e}") from None


def _normal_hours(now: datetime) -> tuple[HourWindow, ...]:
    """Today's hours from the policy and the grants, no routine. Only reads:
    `active_windows` would drop old grants from the file, and without the lock
    it could take one along that is being given this very moment."""
    from familymon.policy.grants import GrantStore

    user = _policy_user()
    grants = [
        w
        for g in GrantStore(state_dir() / "grants.json")._load()
        if g.user == user and g.is_active(now)
        for w in g.windows()
    ]
    return merge_hour_windows(_policy_hours(now), grants)


def _at(minute: int) -> time:
    return time(*divmod(minute, 60))


def extra_until(
    until: str,
    *,
    source: str = "dashboard",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """Keep the laptop open until HH:MM today (00:00 is midnight), instead of
    the normal closing time. A second call replaces the first, so a wrong time
    can be put right; the normal closing time ends the extension. Never closes
    earlier than the rules do: that is what bedtime is for."""
    from familymon.policy.grants import Grant, GrantStore
    from familymon.policy.today import clock, minutes_open, open_until

    now = now or datetime.now()
    user = _policy_user()
    at = _hhmm(until, "until")
    end = at.hour * 60 + at.minute or 1440
    minute = now.hour * 60 + now.minute
    store = GrantStore(state_dir() / "grants.json")
    with _routines_locked():
        _refuse_while_locked(now)
        # Without a routine that keeps it open: that one can be stopped, and
        # the extra time has to stay.
        rules = _settings_without_lock(now, without_grant=DASHBOARD_NOTE, without_opening=True)
        hours = rules.allowed_hours[now.weekday()]
        opens = min(minutes_open(_policy_hours(now)), default=0)
        # The stretch this is about: the one that holds the current minute, or,
        # before the laptop opens in the morning, the day's. The night stays
        # closed then, unless it is open now and the new end lies in it.
        with_it = _settings_without_lock(now).allowed_hours[now.weekday()]
        open_now = open_until(with_it, _at(minute))
        ahead = minute < opens and not (open_now and end <= opens)
        since = opens if ahead else minute
        # When it closes without this; 0 when it has closed already.
        normal = open_until(hours, _at(since)) or 0
        if end <= minute:
            raise OpsError(f"until {clock(end)} is already past (now {now:%H:%M})")
        opening = RoutineStore(routines_path()).opening(now)
        if opening is not None and opening.opens and end < _minute(opening.opens, now):
            raise OpsError(
                f"{opening.label.lower()} keeps the laptop open until "
                f"{clock(_minute(opening.opens, now))}; to close it earlier, switch "
                f"{opening.label.lower()} on again with that end"
            )
        if end < normal:
            raise OpsError(
                f"without extra time from the buttons the laptop is open until {clock(normal)}; "
                "to close it earlier, use bedtime"
            )
        if end <= minute + BEDTIME_NOTICE_MINUTES:
            raise OpsError(
                "that is only a moment away; give a later time, or use bedtime to close now"
            )
        row = None
        if end > normal:
            # From now on, so that shorter hours in the policy later today
            # leave no hole before it.
            row = Grant(
                user=user,
                day=now.date().isoformat(),
                start=clock(normal if ahead else minute),
                end=clock(end - 1),
                created_at=now.isoformat(timespec="seconds"),
                note=DASHBOARD_NOTE,
            )
        kpr = transport if transport is not None else _transport()
        before = store.replace_noted(user, DASHBOARD_NOTE, row)
        try:
            done = _converge_lock(user, now, kpr, strict=True, action="change the closing time")
        except OpsError:  # refused before anything was changed
            store.restore(before)
            raise
        except Exception as e:
            why = str(e) or type(e).__name__
            # timekpr may have taken it all the same, so look.
            wanted = desired_settings(now).allowed_hours[now.weekday()]
            store.restore(before)
            try:
                live = kpr.get_live_state(user).allowed_hours[now.weekday()]
            except Exception:
                raise OpsError(
                    f"timekpr does not answer ({why}); look at the closing time before you "
                    "press again"
                ) from None
            if minutes_open(live) != minutes_open(wanted):
                raise OpsError(
                    f"timekpr did not take the change, the closing time stays: {why}"
                ) from None
            store.replace_noted(user, DASHBOARD_NOTE, row)
            done = {"timekpr_changes": [], "deferred": False}
        # Not always `end`: hours from the command line can follow on it.
        now_open = desired_settings(now).allowed_hours[now.weekday()]
        closes = clock(open_until(now_open, _at(since)) or end)
    _audit(
        "grant_hours",
        {"user": user, "day": now.date().isoformat(), "end": closes, "source": source},
    )
    (tell or _tell_child)(user, "Closing time", f"The laptop is open until {closes} today.")
    was = clock(normal) if normal else None
    return {"user": user, "open_until": closes, "normal": was, "hours": done}


def publish_limits(*, transport=None, now: datetime | None = None) -> dict[str, Any]:
    """Write today's figures where the dashboard can read them."""
    from familymon.policy import today
    from familymon.policy.grants import GrantStore

    user = _policy_user()
    now = now or datetime.now()
    info = (transport or _transport()).get_today(user, now.weekday())
    ends = [
        int(g.end[:2]) * 60 + int(g.end[3:5]) + 1
        for g in GrantStore(state_dir() / "grants.json")._load()
        if g.user == user and g.is_active(now)
    ]
    # Hours given inside the normal ones extend nothing.
    rules = _policy_hours(now)
    extended = max(ends, default=0)
    later = extended > today.closing_minute(rules)
    no_lock = merge_hour_windows(_normal_hours(now), _opening_windows(now))
    doc = today.document(info, now, today.clock(extended) if later else None, no_lock)
    today.write(limits_path(), doc)
    return doc


def publish_limits_quietly(*, transport=None, now: datetime | None = None) -> None:
    """The same for callers whose own work is done and must not fail."""
    if transport is None and not _production():
        return
    try:
        publish_limits(transport=transport, now=now)
    except Exception as e:  # the dashboard then says that it does not know
        log.warning("today's limits not published: %s: %s", type(e).__name__, e)


# ---------------------------------------------------------------------------
# Routines switched on by hand
# ---------------------------------------------------------------------------


def _production() -> bool:
    """The deployed install, as opposed to a test or dev run: only there may
    a routine start a unit or write to the child's desktop."""
    return os.geteuid() == 0 and state_dir() == Path("/var/lib/familymon")


def _converge_lock(
    user: str,
    now: datetime,
    transport,
    *,
    strict: bool,
    notice_until: datetime | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    """Bring today's allowed hours and the lockout, and nothing else, in line
    with the routine just stored, or with a new closing time (`action` names it
    in a refusal). Other pending policy changes stay pending.

    Never cuts a live session: a lock leaves its notice inside the window.
    Should the current minute be excluded all the same, `strict` raises and
    otherwise the reconciler is left to converge later."""
    desired = desired_settings(now)
    try:
        live = transport.get_live_state(user)
    except Exception as e:  # nothing was asked of it yet
        raise OpsError(f"timekpr does not answer, nothing switched: {e}") from None
    idx = now.weekday()
    mine = {f"allowed_hours[{_DAY_NAMES[idx]}]", "lockout"}
    manual = RoutineStore(routines_path()).current(now)
    if action is None:
        action = f"start {manual.label.lower()}" if manual is not None else "switch"
    changes = [c for c in plan_changes(desired, live) if c.setting in mine]
    allowed = any(w.covers(now.time()) for w in desired.allowed_hours[idx])
    was_allowed = any(w.covers(now.time()) for w in live.allowed_hours[idx])
    if changes and live.active_session_count and was_allowed and not allowed:
        reason = f"the allowed hours exclude the current time ({now:%H:%M})"
        if strict:
            raise UnsafeNow((reason,), action=action)
        return {"timekpr_changes": [], "deferred": True}
    if strict and changes and live.active_session_count and notice_until:
        # A stricter policy still waiting to be applied must not eat the
        # notice: every minute of it that is open now has to stay open.
        minute = now.replace(second=0, microsecond=0)
        while minute < notice_until:
            at = minute.time()
            if any(w.covers(at) for w in live.allowed_hours[idx]) and not any(
                w.covers(at) for w in desired.allowed_hours[idx]
            ):
                reason = f"the allowed hours end at {at:%H:%M}, before the notice is over"
                raise UnsafeNow((reason,), action=action)
            minute += timedelta(minutes=1)
    if strict:
        transport.apply(changes)
        return {"timekpr_changes": _changes_list(changes), "deferred": False}
    # Reopening: hours first, so a failure halfway leaves `lock` on the cut
    # hours and not `suspend`, out of the parent's reach. Once the hours are
    # back the routine is over; the lockout can wait for the reconciler, and
    # must when it would end a session that is still locked out.
    lockout = [c for c in changes if c.setting == "lockout"]
    done = [c for c in changes if c.setting != "lockout"]
    transport.apply(done)
    if live.active_session_count and not allowed and desired.lockout not in KEEPS_SESSION:
        return {"timekpr_changes": _changes_list(done), "deferred": bool(lockout)}
    try:
        transport.apply(lockout)
    except Exception as e:
        log.warning("lockout not put back, the reconciler will: %s", e)
        return {"timekpr_changes": _changes_list(done), "deferred": True}
    return {"timekpr_changes": _changes_list([*done, *lockout]), "deferred": False}


def _period_dict(p: Period) -> dict[str, Any]:
    return {
        "routine": p.routine,
        "label": p.label,
        "start": p.start.isoformat(timespec="seconds"),
        "end": p.end.isoformat(timespec="seconds"),
        "until": None if p.rest_of_day else p.end.strftime("%H:%M"),
        "source": p.source,
        "note": p.note,
    }


def _tell_child(user: str, summary: str, body: str) -> None:
    """Best effort and brief: the child owns the socket this talks to and
    could let it hang."""
    if not _production():
        return
    from familymon.notify import send_as

    try:
        send_as(user, summary, body, timeout_seconds=3)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("routine notice not delivered: %s", e)


def _kick_web_block(*, wait: bool = False) -> None:
    """Run the web-block tick now instead of at the next minute. `wait` until
    Chrome's policy follows what was just stored, because the buttons' next
    labels come from it: normally a fraction of a second. Not long, though: a
    tick can hang on the child's session, and the dashboard waits for us."""
    import time as clock

    if not _production():
        return
    deadline = clock.monotonic() + (3 if wait else 10)

    def systemctl(*argv: str) -> str:
        done = subprocess.run(
            ["systemctl", *argv, "familymon-webblock.service"],
            check=False,
            timeout=max(deadline - clock.monotonic(), 0.1),
            capture_output=True,
            text=True,
        )
        if argv[0] == "start" and done.returncode:
            log.warning("web-block tick failed or was refused: %s", (done.stderr or "").strip())
        return (done.stdout or "").strip()

    try:
        if not wait:
            systemctl("start", "--no-block")
            return
        if systemctl("is-active") == "activating":
            systemctl("start")  # joins the running tick, which may have read the old state
        systemctl("start")
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("web-block tick not started, the timer will do it: %s", e)


def _hours_taken(user: str, now: datetime, transport) -> bool | None:
    """Whether timekpr has today's hours as they are wanted; None: no answer."""
    from familymon.policy.today import minutes_open

    try:
        live = (transport or _transport()).get_live_state(user).allowed_hours[now.weekday()]
    except Exception:
        return None
    return minutes_open(live) == minutes_open(desired_settings(now).allowed_hours[now.weekday()])


def _switch_routine(user: str, build, now: datetime, transport) -> tuple[Period | None, dict]:
    """Store what `build(current)` returns (a new period, or None to go back
    to the schedule) and converge timekpr when a lock begins or ends. If that
    fails the file is put back, so a routine is never recorded that does not
    hold; `unsure` says so when nobody can tell. A break touches only itself:
    what it lies on stays as it is."""
    store = RoutineStore(routines_path())
    with _routines_locked():
        before, pending = store.periods(), store.break_pending()
        previous = store.current(now)
        period = build(previous)
        was_break = previous is not None and previous.routine == BREAK
        if period is not None and period.routine == BREAK:
            # A break with a new end replaces the old one, start included.
            kept = store.ended(now, only=BREAK)
            kept = [p for p in kept if p.routine != BREAK or p.end <= period.start]
            kept.append(period)
        elif period is not None:
            # The same for a bedtime.
            kept = [p for p in store.ended(now) if p.end <= period.start]
            opening = store.opening(now)
            if opening is not None and period.start > now:
                # Outside the normal hours only this keeps the laptop open: it
                # goes on until the notice is over.
                kept = [p for p in kept if p.start != opening.start]
                left = opening.until(min(opening.end, period.start))
                kept.append(replace(left, closing=True))
            if period.start < now and period.routine not in LOCKING:
                # What is left of one that began earlier: breaks that lay on
                # it stay on record.
                kept = [
                    p
                    for p in store.ended(now)
                    if (p.start, p.routine) != (period.start, period.routine)
                ]
            kept = sorted([*kept, period], key=lambda p: p.start)
        else:
            kept = store.ended(now, only=BREAK if was_break else None)
        begins_break = period is not None and period.routine == BREAK
        store.save(kept, break_pending=begins_break or pending)
        hours: dict[str, Any] = {"timekpr_changes": [], "deferred": False}
        unsure: str | None = None
        # Not what is left of one that the parent ends.
        fresh = period is not None and all(
            (p.start, p.routine) != (period.start, period.routine) for p in before
        )
        begins = period is not None and period.routine in LOCKING
        opened = store.opening(now) or any(p.opens and p.opens > now for p in before)
        if begins or opened or (previous is not None and previous.routine in LOCKING):
            try:
                transport = transport if transport is not None else _transport()
                hours = _converge_lock(
                    user, now, transport, strict=begins, notice_until=period and period.start
                )
            except Exception as e:  # D-Bus, timekpra, anything: never record what does not hold
                # An opening may hold although the answer was lost, and could
                # not be taken back under a session: then it is on.
                look = opened and not begins and not isinstance(e, OpsError)
                taken = _hours_taken(user, now, transport) if look else False
                if taken is None and fresh:
                    # Nobody knows. It stays on record, so that going back to
                    # the schedule closes a laptop that did open.
                    unsure = (
                        f"timekpr stopped answering ({e}), so look whether the laptop is open; "
                        f"{period.label.lower()} stays on until you go back to the schedule"
                    )
                    taken = True
                if not taken:
                    store.save(before, break_pending=pending)
                    try:  # half of it may have been applied
                        _converge_lock(user, now, transport, strict=False)
                    except Exception as again:
                        log.warning("timekpr not put back, the reconciler will: %s", again)
                    if isinstance(e, OpsError):
                        raise
                    if taken is None:
                        raise OpsError(
                            f"timekpr stopped answering ({e}); look whether the laptop is open, "
                            "and press again"
                        ) from None
                    raise OpsError(
                        f"timekpr did not take the change, nothing switched: {e}"
                    ) from None
                log.warning("timekpr took the change or nobody knows, its answer was lost: %s", e)
        if was_break or begins_break:
            _stay_awake(period if begins_break else None, now)
    return previous, {"period": period, "hours": hours, "unsure": unsure}


def _awake_command(p: Period, now: datetime) -> list[str]:
    seconds = max(1, int((p.end - now).total_seconds()))
    return [
        "systemd-run",
        "--quiet",
        "--collect",
        f"--unit={AWAKE_UNIT}",
        "--description=familymon keeps the laptop awake during a break",
        "systemd-inhibit",
        # The lid too: at the login screen no desktop looks after it, and
        # logind does not count a `sleep` hold there.
        "--what=sleep:handle-lid-switch",
        "--mode=block",
        "--who=familymon",
        f"--why=Break until {p.end:%H:%M}",
        "sleep",
        str(seconds),
    ]


def _stay_awake(p: Period | None, now: datetime, *, renew: bool = True) -> None:
    """Hold off sleep until the break `p` is over; None lets go. Best effort:
    without it the break still locks, only the laptop may fall asleep. With
    `renew` false a hold that is there already is left alone."""
    if not _production():
        return

    def run(*argv: str) -> int:
        return subprocess.run(argv, check=False, timeout=10, capture_output=True).returncode

    try:
        if p is not None and not renew and run("systemctl", "is-active", "-q", AWAKE_UNIT) == 0:
            return
        run("systemctl", "stop", AWAKE_UNIT)
        if p is not None and (rc := run(*_awake_command(p, now))) != 0:
            log.warning("the laptop may fall asleep during the break: systemd-run exit %d", rc)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("the laptop may fall asleep during the break: %s", e)


def routine_tick(*, transport=None, now: datetime | None = None) -> dict[str, Any] | None:
    """What a break needs from outside while it runs; every minute, with the
    web-block tick. timekpr takes one minute range per hour, so a break within
    one clock hour is given in two steps: the minutes before it first, and
    those after it once it has begun. Afterwards the hours and the lockout go
    back to the policy at once instead of at the next hourly run, however late
    that is (the laptop may have been off). None when there is nothing to do."""
    store = RoutineStore(routines_path())
    if not store.break_pending():  # without the lock: nearly every tick ends here
        return None
    with _routines_locked():
        now = now or datetime.now()  # after waiting: another change may have come first
        current = store.current(now)
        running = current if current is not None and current.routine == BREAK else None
        if running is not None and now < running.start:
            return None
        if running is not None:
            still = _shorten_break(store, running, now)
            _stay_awake(still, now, renew=still != running)
            running = still
        else:
            _stay_awake(None, now)
        done = _converge_lock(
            _policy_user(),
            now,
            transport if transport is not None else _transport(),
            strict=False,
        )
        if running is None and not done["deferred"]:
            store.save(store.periods(), break_pending=False)
        return done


def _open_until(p: Period, now: datetime) -> datetime:
    """How far the break `p` fits into the day's allowed hours, from now or
    from its start; that very minute when they are over already."""
    windows = _settings_without_lock(now).allowed_hours[p.start.weekday()]
    end = max(p.start, now.replace(second=0, microsecond=0))
    while end < p.end and any(w.covers(end.time()) for w in windows):
        end += timedelta(minutes=1)
    return end


def _notice_end(now: datetime) -> datetime:
    """Two to three minutes from now, on the minute, as timekpr needs it."""
    end = now + timedelta(minutes=BEDTIME_NOTICE_MINUTES, seconds=59)
    return end.replace(second=0, microsecond=0)


def _minute(when: datetime, now: datetime) -> int:
    """`when` in minutes of the day of `now`; the next midnight is 1440."""
    return (when.date() - now.date()).days * 24 * 60 + when.hour * 60 + when.minute


def _closes_with(p: Period, now: datetime) -> int:
    """The minute at which the laptop closes when `p` lies on the normal hours;
    0 when it is closed now."""
    from familymon.policy.today import open_until

    return open_until(merge_hour_windows(_normal_hours(now), p.open_windows()), now.time()) or 0


def _live_open_until(now: datetime, transport) -> int:
    """The minute at which timekpr closes the laptop as things are; 0 when it
    is closed now. Later than the files say when a stricter rule or extra hours
    taken back wait for the session to end."""
    from familymon.policy.today import open_until

    try:
        live = (transport or _transport()).get_live_state(_policy_user())
    except Exception as e:  # opening it needs timekpr too, and that will say so
        log.warning("timekpr's hours not known: %s: %s", type(e).__name__, e)
        return 0
    return open_until(live.allowed_hours[now.weekday()], now.time()) or 0


def _opening(p: Period, now: datetime, transport, *, to_midnight: bool = False) -> Period:
    """School or free time `p`, which the parent can start at any time: with an
    end the laptop is open until then, also past its bedtime. Without one the
    closing time stays as it is, but a closed laptop opens: until it would open
    by itself, or for the rest of the day. Never for a moment only: that would
    lock the child out without a notice."""
    from familymon.policy.today import clock, minutes_open

    first, soon = _minute(p.start, now), _minute(_notice_end(now), now)
    running = RoutineStore(routines_path()).opening(now)
    closing = running is not None and running.closing
    if p.rest_of_day and not to_midnight:
        if running is not None and not closing:
            return replace(p, opens=running.opens)
        normal = minutes_open(_normal_hours(now))
        last, closes = first, _closes_with(p, now)
        # Closed, or the parent is closing it: a press now is to keep it open,
        # until the hours that follow or midnight.
        if closes == 0 or (closing and closes <= soon):
            gap = max(first, closes)
            last = min((m for m in normal if m >= gap), default=24 * 60)
        if last > first and (live := _live_open_until(now, transport)) > soon:
            last = min(last, live)
    else:
        # The rules only: extra hours can be taken back, and the end holds.
        normal = minutes_open(_policy_hours(now))
        last = _minute(p.end, now)
    if not all(m in normal for m in range(first, last)):
        p = replace(p, opens=midnight_after(now) - timedelta(minutes=24 * 60 - last))
    # 23:59 is the latest end there is: no later one could be given.
    if not p.rest_of_day and last < 24 * 60 - 1 and (p.opens or running):
        closes = _closes_with(p, now)
        if closes < soon:
            # Not bedtime: before the morning that would lock the whole day.
            close = ", or go back to the schedule to close it" if running else ""
            raise OpsError(
                f"the laptop would close at {clock(closes)}, only a moment away; give a later "
                f"end{close}"
            )
    return p


def _opens_until(p: Period, now: datetime) -> str | None:
    """When the laptop closes with `p`, if it would be closed for a part of that
    time without it. Later than the end of `p` when the normal hours follow."""
    from familymon.policy.today import minutes_open

    normal = minutes_open(_normal_hours(now))
    if p.opens is None or minutes_open(p.open_windows()) <= normal:
        return None
    closes = _closes_with(p, now) % (24 * 60)
    return f"{closes // 60:02d}:{closes % 60:02d}"


def _time_used_up(user: str, now: datetime, transport) -> bool:
    """Whether today's total time is used up, so that no routine opens the
    laptop. False when timekpr does not say."""
    from familymon.policy.today import stays_closed

    try:
        info = (transport or _transport()).get_today(user, now.weekday())
    except Exception as e:
        log.warning("today's total time not known: %s: %s", type(e).__name__, e)
        return False
    return stays_closed(info, now, ()) == "time"


def _closing_notice(p: Period, now: datetime) -> Period | None:
    """What is left of `p` when the parent ends it: nothing, or two to three
    minutes when the laptop would close before that without `p`."""
    from familymon.policy.today import minutes_open

    if p.opens is None or now >= p.opens:
        return None
    left = replace(p.until(min(_notice_end(now), p.opens)), closing=True)
    minute = now.hour * 60 + now.minute
    ahead = {m for m in minutes_open(left.open_windows()) if m >= minute}
    return None if ahead <= minutes_open(_normal_hours(now)) else left


def _within_hours(p: Period, now: datetime) -> Period:
    """The break `p`, ending when the day's allowed hours do at the latest."""
    end = _open_until(p, now)
    if end <= max(p.start, now):
        raise OpsError(
            f"by the rules the laptop is closed at {end:%H:%M}, "
            "and a break fits only inside the allowed hours"
        )
    return replace(p, end=end)


def _shorten_break(store: RoutineStore, p: Period, now: datetime) -> Period | None:
    """Hours taken away while the break `p` runs (extra time revoked, stricter
    rules) shorten it too; None when they are over already."""
    end = _open_until(p, now)
    if end >= p.end:
        return p
    kept = store.ended(now, only=BREAK)
    if end <= now:
        store.save(kept)
        return None
    short = replace(p, end=end)
    store.save([*(q for q in kept if q.routine != BREAK or q.start != p.start), short])
    return short


def routine_start(
    routine: str,
    *,
    until: str | None = None,
    note: str = "",
    source: str = "cli",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """Switch a routine on by hand, now, over whatever the schedule says:
    `school` (the lesson block), `free` (no lesson block), `bedtime` (locks
    after a short notice) or `break` (the same for a while, with the laptop
    kept awake). Until HH:MM today, else for the rest of the day, a break for
    half an hour; 00:00 is midnight. School and free time open a laptop that is closed by its
    normal hours (`opens_until`); see `_opening`. Replaces a routine already
    switched on, except that a break leaves it running underneath
    (`continues`). `tell(user, summary, body)` delivers the child's notice
    (default: at once)."""
    from familymon.policy.webblock import parse_web_block

    now = now or datetime.now()
    user = _policy_user()
    end = _hhmm(until, "until") if until else None
    # 00:00 is midnight, as in `extra_until`. A break needs a time of today.
    to_midnight = end == time(0) and routine != BREAK
    if to_midnight:
        end = None
    if routine == SCHOOL:
        try:
            enabled = parse_web_block(load_policy(policy_path())).enabled
        except PolicyError as e:
            raise OpsError(f"policy.yaml is unusable: {e}") from None
        if not enabled:
            raise OpsError("web_block is off in policy.yaml, so school time would block nothing")

    def build(current: Period | None) -> Period:
        if routine == BREAK and current is not None and current.routine == BEDTIME:
            raise OpsError("bedtime was switched on by hand, so the laptop is locked already")
        try:
            p = new_period(routine, until=end, now=now, source=source, note=note, current=current)
        except ValueError as e:
            raise OpsError(str(e)) from None
        if routine == BREAK:
            return _within_hours(p, now)
        return p if routine == BEDTIME else _opening(p, now, transport, to_midnight=to_midnight)

    previous, done = _switch_routine(user, build, now, transport)
    period = done["period"]
    unsure = {"unconfirmed": True} if done["unsure"] else {}
    _audit("routine_start", {"user": user, **_period_dict(period), **unsure})
    _kick_web_block(wait=True)
    (tell or _tell_child)(user, *_routine_notice(period, now))
    if done["unsure"]:
        raise OpsError(done["unsure"])
    under = _continues(period, now)
    # A break replaces nothing but an earlier break.
    replaced = previous if routine != BREAK or (previous and previous.routine == BREAK) else None
    opens = _opens_until(period, now)
    used_up = routine not in LOCKING and _time_used_up(user, now, transport)
    return {
        "user": user,
        **_period_dict(period),
        "opens_until": None if used_up else opens,
        "time_used_up": used_up,
        "replaced": _period_dict(replaced) if replaced else None,
        "continues": _period_dict(under) if under else None,
        "hours": done["hours"],
    }


def _continues(p: Period | None, now: datetime) -> Period | None:
    """The routine by hand that still holds when the break `p` is over."""
    if p is None or p.routine != BREAK:
        return None
    under = RoutineStore(routines_path()).under_break(now)
    return under if under is not None and under.end > p.end else None


def _routine_notice(p: Period, now: datetime) -> tuple[str, str]:
    until = "for the rest of the day" if p.rest_of_day else f"until {p.end:%H:%M}"
    if p.routine in LOCKING and now < p.start:
        return p.label, (
            f"Switched on by your parent: the laptop locks at {p.start:%H:%M} {until}. "
            "Save your work now."
        )
    return p.label, f"Switched on by your parent {until}."


def routine_stop(
    *,
    only: str | None = None,
    source: str = "cli",
    transport=None,
    now: datetime | None = None,
    tell=None,
) -> dict[str, Any]:
    """End the routine switched on by hand; the schedule applies again. A
    break ends alone: school or free time underneath goes on (`continues`).
    School or free time that alone keeps the laptop open ends after a notice of
    two to three minutes (`closes`). With `only`, refuse when something else is
    on by now: a button pressed twice, or on a page left open, must not end
    what lies under the break."""
    now = now or datetime.now()
    user = _policy_user()

    def build(current: Period | None) -> Period | None:
        if only is not None and (current is None or current.routine != only):
            raise OpsError(f"the {LABELS[only].lower()} is over already")
        if current is None or current.routine == BREAK:
            return None
        # A bedtime taken back in its notice: what it was about to end.
        opening = RoutineStore(routines_path()).opening(now)
        return _closing_notice(opening or current, now)

    previous, done = _switch_routine(user, build, now, transport)
    if previous is None:
        nothing = {"stopped": None, "closes": None, "continues": None}
        return {"user": user, **nothing, "hours": done["hours"]}
    _audit("routine_stop", {"user": user, "source": source, "routine": previous.routine})
    _kick_web_block(wait=True)
    left = done["period"]
    under = RoutineStore(routines_path()).current(now) if left is None else None
    then = f"{under.label} goes on." if under else "Your normal schedule applies again."
    # Not when the normal hours begin at the end of the notice, or in the same
    # clock hour: timekpr then leaves it open.
    closes = None
    if left is not None and _closes_with(left, now) <= _minute(left.end, now):
        closes = f"{left.end:%H:%M}"
        then = f"The laptop closes at {closes}. Save your work now."
    (tell or _tell_child)(user, f"{previous.label} is over", then)
    return {
        "user": user,
        "stopped": _period_dict(previous),
        "closes": closes,
        "continues": _period_dict(under) if under else None,
        "hours": done["hours"],
    }


def routine_show(now: datetime | None = None) -> dict[str, Any]:
    """What applies right now, whether by hand or by schedule, and today's
    manual periods."""
    from familymon.policy.routines import load_effective_schedule
    from familymon.policy.schedule import Schedule
    from familymon.policy.todo import list_holds
    from familymon.policy.webblock import describe, load_domain_table, parse_web_block
    from familymon.policy.webblock import plan_web_block as plan_block

    now = now or datetime.now()
    store = RoutineStore(routines_path())
    manual = store.current(now)
    schedule: Schedule | None = None
    try:
        if schedule_path().exists():
            schedule = load_effective_schedule(schedule_path(), store)
        policy = load_policy(policy_path()) if policy_path().exists() else None
        cfg = parse_web_block(policy) if policy is not None else None
        table = load_domain_table(config_file("domains_starter.yaml"))
    except (PolicyError, ValueError, OSError, yaml.YAMLError) as e:
        raise OpsError(f"cannot work out what applies now: {e}") from None
    block_by = store.under_break(now)
    off = store.games_off(now)
    no_games = off is not None and now >= off.start
    youtube = store.youtube(now)
    todo, todo_error = list_holds(policy or {}, todo_path(), now.date())
    plan = (
        plan_block(
            cfg,
            schedule,
            now,
            table,
            routine=block_by,
            no_games=no_games,
            youtube=youtube,
            todo=todo,
        )
        if cfg is not None
        else None
    )
    under = _continues(manual, now)
    day = now.date()
    return {
        "now": now.isoformat(timespec="minutes"),
        "manual": _period_dict(manual) if manual else None,
        "continues": _period_dict(under) if under else None,
        "school_block": bool(plan is not None and plan.block is not None),
        "web_block": describe(plan) if plan is not None else None,
        "today": [_period_dict(p) for p in store.periods() if p.start.date() == day],
        "games_off_from": off.start.isoformat(timespec="seconds") if off else None,
        "youtube": youtube or "usual",
        "todo_holds": bool(plan is not None and plan.todo),
        "todo_error": todo_error,
    }


# ---------------------------------------------------------------------------
# To-do list. The web-block tick holds the day in school time by it.
# ---------------------------------------------------------------------------


# What a parent chose from is no longer what is there.
CHANGED = "Something changed since you looked. Please look again."


def _every(text: str) -> tuple[int, ...]:
    """ "daily", "weekdays", "weekends" or days such as "mon,thu"."""
    groups = {"daily": range(7), "weekdays": range(5), "weekends": range(5, 7)}
    word = text.strip().lower()
    if word in groups:
        return tuple(groups[word])
    out = []
    for part in word.split(","):
        found = [i for i, day in enumerate(DAY_NAMES) if part.strip() in (day, day[:3])]
        if not found:
            raise OpsError(f"{text!r}: give daily, weekdays, weekends or days such as mon,thu")
        out += found
    return tuple(out)


def _todo_change(how, now: datetime):
    """The list as `how` made it: saving it may drop a task that is long over,
    also the one that was changed."""
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TodoError

    made = []

    def keep(todo):
        made.append(how(todo))
        return made[-1]

    try:
        TodoStore(todo_path()).change(keep, now.date())
    except TodoError as e:
        raise OpsError(str(e)) from None
    publish_child_list(now)
    return made[-1]


def publish_child_list(now: datetime | None = None) -> None:
    """Today's list for the child's own page (familymon/child_list.py), which may
    see nothing else. Neither a change of the list, saved by now, nor the lesson
    rules fail by it, whatever goes wrong."""
    if not child_list_dir().is_dir():
        return  # the page is not installed here
    try:
        _write_child_list(child_list_dir() / "today.json", now or datetime.now())
    except Exception as e:
        log.warning("the child's list was not written: %s: %s", type(e).__name__, e)


def _child_study(due, numbers, cfg) -> dict[str, Any]:
    """What the child's page shows of a study task. How many were right is for the
    parent."""
    from familymon.policy.study import summary

    got = summary(due.task.study, numbers, sent_back=due.sent_back)
    link = None
    if cfg is not None:
        link = cfg.theme_url(got["next"]) if got["next"] else cfg.source
    shown = ("closed", "total", "finished", "at", "opens", "min_right")
    # Only where the page has named the share: why the day did not open by itself.
    too_few = got["opens"] and got["finished"] and not got["enough"]
    return {**{k: got[k] for k in shown}, "too_few": too_few, "link": link}


def _study_config():
    """The `study` section, or None: also when the policy cannot be used, which
    others report."""
    from familymon.policy.study import parse_study

    try:
        return parse_study(load_policy(policy_path()))
    except PolicyError, OSError, ValueError, yaml.YAMLError:
        return None


def _write_child_list(path: Path, now: datetime) -> None:
    import fcntl

    from familymon.policy.study import load_numbers
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TodoError

    try:
        holds = routine_show(now)["todo_holds"]
    except Exception as e:  # any of the files it reads; the tasks matter more
        log.warning("the child's list does not say what holds the day: %s: %s", type(e).__name__, e)
        holds = False
    got: dict[str, Any] = {"day": now.date().isoformat(), "error": False, "tasks": []}
    # Read and written in one go: the minute tick must not put an older list over
    # the one that a claim has just changed.
    # Root only: whoever can open a lock file can also hold it.
    fd = os.open(state_dir() / ".child-list.lock", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            due = TodoStore(todo_path()).load().due(now.date())
            got["tasks"] = [
                {"id": d.task.id, "title": d.task.title, "state": d.state, "counts": d.holds}
                for d in due
            ]
            if any(d.task.study is not None for d in due):
                numbers, cfg = load_numbers(study_path()), _study_config()
                for d, shown in zip(due, got["tasks"], strict=True):
                    if d.task.study is not None:
                        shown["study"] = _child_study(d, numbers, cfg)
        except TodoError, OSError:
            got["error"] = True
        got["holds"] = holds and any(t["counts"] for t in got["tasks"])
        text = json.dumps(got, ensure_ascii=False)
        if path.is_file() and path.read_text() == text:
            return
        tmp = path.with_name(".today.tmp")
        try:
            tmp.write_text(text)
            perms.secure(tmp, shared=True, group=perms.LIST_GROUP)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _task_dict(t, numbers=None, *, sent_back: bool = False) -> dict[str, Any]:
    from familymon.policy.study import summary

    d = {
        "id": t.id,
        "title": t.title,
        "every": [DAY_NAMES[i] for i in t.weekdays] or None,
        "start": t.start.isoformat(),
        "holds_from": t.holds_from.isoformat(),
    }
    if t.study is not None:
        d["study"] = (
            t.study.to_dict() if numbers is None else summary(t.study, numbers, sent_back=sent_back)
        )
    return d


def _todo_switches() -> tuple[bool, bool]:
    """Is the list switched on, and does it hold a day: that needs the web block."""
    from familymon.policy.todo import parse_todo
    from familymon.policy.webblock import parse_web_block

    try:
        policy = load_policy(policy_path()) if policy_path().exists() else {}
        enabled = parse_todo(policy)
        return enabled, enabled and parse_web_block(policy).enabled
    except (PolicyError, OSError, yaml.YAMLError) as e:
        raise OpsError(f"cannot show the to-do list: {e}") from None


def todo_show(day: str | date | None = None) -> dict[str, Any]:
    """The list of `day` (default today) and how each task stands. `unfinished`:
    a parent has yet to approve something that counts on that day."""
    from familymon.policy.study import load_numbers
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TodoError

    when = _day(day)
    try:
        todo = TodoStore(todo_path()).load()
    except (TodoError, OSError) as e:
        raise OpsError(f"cannot show the to-do list: {e}") from None
    enabled, enforced = _todo_switches()
    due = todo.due(when)
    numbers = load_numbers(study_path())
    listed = {d.task.id for d in due}
    return {
        "day": when.isoformat(),
        "tasks": [
            {
                **_task_dict(d.task, numbers, sent_back=d.sent_back),
                "state": d.state,
                "counts": d.holds,
            }
            for d in due
        ],
        "other_tasks": [
            _task_dict(t, numbers)
            for t in todo.tasks
            if t.id not in listed and t.ended is None and (t.repeats or t.start > when)
        ],
        "unfinished": any(d.holds for d in due),
        "enabled": enabled,
        "enforced": enforced,
    }


def todo_add(
    title: str,
    *,
    every: str | None = None,
    start: str | date | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    task_id: str | None = None,
    counts_from: date | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Put a task on the list: one-off, or repeating with `every`. On a day that
    has opened already it is shown at once and counts from the next day. A dry
    run saves nothing."""
    days = _every(every) if every is not None else ()
    now = now or datetime.now()
    (task,) = _put_on_list(
        [(title, None)],
        days=days,
        start=start,
        dry_run=dry_run,
        now=now,
        task_id=task_id,
        counts_from=counts_from,
        source=source,
    )
    return task


def _put_on_list(
    new,
    *,
    days=(),
    start: str | date | None,
    dry_run: bool,
    now: datetime,
    check=None,
    counts_from: date | None = None,
    source: str | None = None,
    task_id: str | None = None,
) -> list[dict[str, Any]]:
    """Add a task for each title and study goal (or None) of `new`: all of them in
    one change, or none. `check` sees the list just before, with nobody in between,
    and may refuse with a TodoError. So does another first day than `counts_from`,
    the one a parent has seen. `source` is for the log."""
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TASKS_MAX, TodoError

    today = now.date()
    first = today if start is None else _day(start)
    if first < today:
        raise OpsError(f"{first} is over; start today or later")
    added = True

    def how(todo):
        nonlocal added
        existing = next((t for t in todo.tasks if t.id == task_id), None) if task_id else None
        if existing is not None:
            ((title, goal),) = new
            if (existing.title, existing.study, existing.start, existing.weekdays) != (
                title,
                goal,
                first,
                tuple(sorted(set(days))),
            ) or existing.holds_from != counts_from:
                raise TodoError(CHANGED)
            added = False
            return todo  # even if it has been taken off since
        # They stay in the file for a year, and every tick reads it.
        if source is not None and todo.over_on(today) >= TASKS_MAX:
            raise TodoError("too many tasks were added and finished or taken off today")
        if check is not None:
            check(todo)
        school_time = first == today and routine_show(now)["school_block"]
        holds_from = todo.counts_from(first, today, school_time=school_time)
        if counts_from not in (None, holds_from):
            raise TodoError(CHANGED)
        for title, goal in new:
            todo = todo.add(title, first, days, holds_from=holds_from, study=goal, task_id=task_id)
        return todo

    if dry_run:
        try:
            todo = how(TodoStore(todo_path()).load())
        except TodoError as e:
            raise OpsError(str(e)) from None
        return [{**_task_dict(t), "id": None} for t in todo.tasks[-len(new) :]]
    todo = _todo_change(how, now)
    if not added:
        return [_task_dict(todo.task(task_id))]
    tasks = [_task_dict(t) for t in todo.tasks[-len(new) :]]
    for task in tasks:
        _audit("todo_add", {**task, "source": source} if source else task)
    _kick_web_block(wait=source is not None)
    return tasks


def _need_study_config():
    """The `study` section of the policy, or an OpsError that says what is wrong."""
    from familymon.policy.study import parse_study

    try:
        cfg = parse_study(load_policy(policy_path())) if policy_path().exists() else None
    except (PolicyError, OSError, yaml.YAMLError) as e:
        raise OpsError(f"cannot read the policy: {e}") from None
    if cfg is None:
        raise OpsError("the policy has no `study` section, which says where the study app is")
    return cfg


def _ask_study_app(fetch):
    """The `study` section and what there is to choose from."""
    from familymon.policy import study

    cfg = _need_study_config()
    try:
        return cfg, (fetch or study.fetch_for_new_task)(cfg)
    except study.StudyError as e:
        raise OpsError(str(e)) from None


def todo_study(*, fetch=None) -> dict[str, Any]:
    """What `todo_add_study` can put on the list, by fresh numbers: each week of a
    subject with its themes. `tasks`: the unfinished tasks that have a theme
    already; `covered`: they have all of it, so it cannot be added again. `missing`
    as in `todo_add_study`. Changes nothing."""
    from familymon.policy import study
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TodoError

    _, got = _ask_study_app(fetch)
    try:
        taken = study.on_list(TodoStore(todo_path()).load())
    except (TodoError, OSError) as e:
        raise OpsError(f"cannot read the to-do list: {e}") from None

    def state(themes) -> dict[str, Any]:
        tasks = {t.id: t.title for theme in themes for t in taken.get(theme.id, ())}
        return {
            "total": sum(t.total for t in themes),
            "closed": sum(t.best.closed for t in themes),
            "right": sum(t.best.right for t in themes),
            "finished": all(t.finished for t in themes),
            "covered": all(t.id in taken for t in themes),
            "tasks": [{"id": i, "title": title} for i, title in tasks.items()],
        }

    return {
        "weeks": [
            {
                "week": week,
                "subject": subject,
                **state(themes),
                "themes": [{"id": t.id, "title": t.title, **state([t])} for t in themes],
            }
            for (week, subject), themes in study.by_week(got.themes).items()
        ],
        "missing": got.missing,
    }


def todo_add_study(
    week: int | None = None,
    *,
    themes: Sequence[str] = (),
    subject: str | None = None,
    title: str | None = None,
    min_right: int | None = None,
    ask_parent: bool = False,
    start: str | date | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    fetch=None,
) -> dict[str, Any]:
    """Put "finish this" on the list: one task for a whole week, or one for each of
    `themes` (their ids), all of them or none. The study app approves such a task
    when enough is right, with `ask_parent` a parent does.

    The themes of a week are read from the study app now and stay as they are. What
    unfinished tasks have completely is refused. Each of the `tasks` in the result
    says in `themes` and `left` what there is to do, and in a theme's `overlaps`
    which other tasks have it too. `missing`: how many themes, of whatever week, the
    study app has but cannot use now (None: not known); `blocked` when the web block
    closes the study app."""
    from familymon.policy import study
    from familymon.policy.todo_rules import MIN_RIGHT, Goal, TodoError, progress

    if (week is None) == (not themes):
        raise OpsError("give a week of the study app or themes of it, not both")
    now = now or datetime.now()
    cfg, got = _ask_study_app(fetch)
    least = MIN_RIGHT if min_right is None else min_right
    try:
        if week is not None:
            chosen = study.choose(got.themes, week, subject)
            picks = [(f"week {week}", title or f"Finish Week {week}", chosen)]
        else:
            picks = [
                (f"theme {t.id}", title or study.theme_title(t), (t,))
                for t in study.pick(got, themes)
            ]
        if title and len(picks) > 1:
            raise ValueError("a title of your own goes with one theme only")
        goals = [Goal(tuple(t.id for t in part), least, not ask_parent) for _, _, part in picks]
    except (TodoError, ValueError) as e:
        raise OpsError(str(e)) from None
    known = {t.id: t for t in got.themes}
    far = [p for goal in goals if (p := progress(goal, known)) is not None]  # never None
    if done := [
        f"{name} is finished already, {p.best.right} of {p.total} right"
        for (name, _, _), p in zip(picks, far, strict=True)
        if p.finished and p.enough
    ]:
        raise OpsError("; ".join(done))
    taken: dict[str, list] = {}

    def check(todo) -> None:
        taken.update(study.on_list(todo))
        again = []
        for name, _, part in picks:
            if all(t.id in taken for t in part):
                tasks = {task.id: task.title for t in part for task in taken[t.id]}
                having = ", ".join(f"{text!r} ({i})" for i, text in tasks.items())
                again.append(f"{name} is on the list already: {having}")
        if again:
            raise TodoError("; ".join(again) + ". To change a task, remove it first")

    new = [(name, goal) for (_, name, _), goal in zip(picks, goals, strict=True)]
    tasks = _put_on_list(new, start=start, dry_run=dry_run, now=now, check=check)
    if not dry_run:
        _keep_numbers(cfg, got.themes, now)
        publish_child_list(now)
    return {
        "tasks": [
            {
                **task,
                "themes": [
                    {
                        "id": t.id,
                        "title": t.title,
                        "subject": t.subject,
                        "total": t.total,
                        "left": t.total - t.best.closed,
                        "right": t.best.right,
                        "overlaps": [
                            {"id": other.id, "title": other.title} for other in taken.get(t.id, ())
                        ],
                    }
                    for t in part
                ],
                "total": p.total,
                "left": p.left,
                "right": p.best.right,
            }
            for task, (_, _, part), p in zip(tasks, picks, far, strict=True)
        ],
        "missing": got.missing,
        "blocked": _study_app_is_blocked(cfg.host),
        "host": cfg.host,
    }


def todo_add_studies(
    picks: Sequence[str],
    *,
    listed_at: str,
    opens: bool,
    counts_from: date | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """What a parent ticked on the dashboard: "week:ID", the week that this theme is
    in, or "theme:ID", a task for each, all of them or none. Nothing is asked now:
    they must be in the stored list, and it must be the one the parent has seen
    (`listed_at`). Without `counts_from` this is the preview and saves nothing; with
    it, it must still be the first day that counts."""
    from familymon.policy import study
    from familymon.policy.todo_rules import MIN_RIGHT, Goal, TodoError, progress

    now = now or datetime.now()
    cfg = _need_study_config()
    enforced = _todo_switches()[1]
    listed = study.load_list(study_list_path())
    if (
        listed.source != cfg.source
        or listed.name != listed_at
        or not listed.younger_than(study.LIST_SECONDS, now.astimezone())
    ):
        raise OpsError(CHANGED)
    try:
        chosen = study.picked(listed.themes, picks)
        goals = [Goal(tuple(t.id for t in part), MIN_RIGHT, opens) for _, part in chosen]
    except (TodoError, ValueError) as e:
        raise OpsError(str(e)) from None
    themes = [t for _, part in chosen for t in part]
    ids = [t.id for t in themes]
    if twice := next((t for t in themes if ids.count(t.id) > 1), None):
        raise OpsError(f'"{twice.title}" is in two of your choices. Tick the week or the theme.')

    def check(todo) -> None:
        taken = study.on_list(todo)
        for title, part in chosen:
            if why := study.why_not(part, taken):
                raise TodoError(f"{title}: {why}")

    tasks = _put_on_list(
        [(title, goal) for (title, _), goal in zip(chosen, goals, strict=True)],
        start=None,
        dry_run=counts_from is None,
        now=now,
        check=check,
        counts_from=counts_from,
        source="dashboard",
    )
    if counts_from is not None:
        _keep_listed_numbers(cfg, themes, listed.at)
        publish_child_list(now)
    known = {t.id: t for t in themes}
    far = [progress(goal, known) for goal in goals]
    return {
        "tasks": [
            {
                "title": task["title"],
                "themes": len(goal.themes),
                "total": p.total,
                "left": p.left,
                "right": p.best.right,
            }
            for task, goal, p in zip(tasks, goals, far, strict=True)
        ],
        "counts_from": tasks[0]["holds_from"],
        "opens": opens,
        "min_right": MIN_RIGHT,
        "missing": listed.missing,
        "blocked": _study_app_is_blocked(cfg.host),
        "enforced": enforced,
    }


def _keep_listed_numbers(cfg, themes, at: datetime) -> None:
    """The numbers of new tasks from the stored list, which is of `at`: never over
    newer ones. What went wrong at the last look at the tasks stays."""
    from familymon.policy.study import Numbers, change_numbers

    at = at.astimezone().replace(tzinfo=None)

    def how(numbers):
        if numbers.source != cfg.source:
            numbers = Numbers(cfg.source)
        seen = numbers.seen
        new = [t for t in themes if t.id not in seen or seen[t.id].at < at]
        return numbers.updated(new, at, {*seen, *(t.id for t in new)})

    try:
        change_numbers(study_path(), how)
    except OSError as e:
        log.warning("the numbers of the study app were not kept: %s", e)


def _study_app_is_blocked(host: str) -> bool:
    """Would the lesson block, which the list holds, close the study app?"""
    from familymon.policy.webblock import (
        blocks_host,
        build_blocklist,
        load_domain_table,
        parse_web_block,
    )

    try:
        block = parse_web_block(load_policy(policy_path()))
        blocked, allowed = build_blocklist(
            block, load_domain_table(config_file("domains_starter.yaml"))
        )
    except PolicyError, OSError, yaml.YAMLError:
        return False
    return block.enabled and blocks_host({"URLBlocklist": blocked, "URLAllowlist": allowed}, host)


def _keep_numbers(cfg, themes, now: datetime, fault: tuple[str, str] | None = None) -> bool:
    """Write down what the study app said: the numbers of every theme that a task
    names, or, with `themes` None, only the fault. True when this fault is new."""
    from dataclasses import replace as changed

    from familymon.policy.study import Fault, Numbers, change_numbers
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import TodoError

    try:
        tasks = TodoStore(todo_path()).load().tasks
    except TodoError:
        return False  # nobody knows which ones; the web-block tick reports the list
    wanted = {i for t in tasks if t.study is not None for i in t.study.themes}

    def how(numbers):
        if numbers.source != cfg.source:
            numbers = Numbers(cfg.source)  # another child's must not stand in for them
        if themes is not None:
            numbers = numbers.updated(themes, now, wanted)
        if fault is None:
            return changed(numbers, fault=None)
        kind, text = fault
        same = numbers.fault is not None and numbers.fault.kind == kind
        since = numbers.fault.since if same else now
        return changed(numbers, fault=Fault(kind, text, since))

    try:
        before, after = change_numbers(study_path(), how)
    except OSError as e:
        # Only the pages need them: neither an added task nor a finished one waits for it.
        log.warning("the numbers of the study app were not kept: %s", e)
        return False
    return after.fault is not None and (
        before.fault is None or before.fault.kind != after.fault.kind
    )


def _study_tasks(now: datetime) -> list:
    """The unfinished study tasks of today; none when the list cannot be read."""
    from familymon.policy.todo import TodoStore
    from familymon.policy.todo_rules import APPROVED, TodoError

    try:
        due = TodoStore(todo_path()).load().due(now.date())
    except TodoError:
        return []
    return [d.task for d in due if d.task.study is not None and d.state != APPROVED]


def study_fetch(out: Path, *, now: datetime | None = None, fetch=None) -> bool:
    """Ask the study app, if a task of today waits for it, and leave the answer or
    the fault in `out` for `study_apply`. This half talks to the network, so its
    unit lets it write nothing else (familymon-study.service)."""
    from familymon.policy import study

    now = now or datetime.now()
    if not _study_tasks(now) or (cfg := _study_config()) is None:
        return False
    _leave_answer(out, cfg, fetch or study.fetch)
    return True


def _leave_answer(out: Path, cfg, ask) -> None:
    from familymon.policy.study import StudyError

    got: dict[str, Any] = {"source": cfg.source, "themes": None, "missing": None, "fault": None}
    try:
        answer = ask(cfg)
        got["themes"], got["missing"] = [t.to_dict() for t in answer.themes], answer.missing
    except StudyError as e:
        got["fault"] = [e.kind, str(e)]
    _write_atomic(out, json.dumps(got), mode=0o600)


def study_apply(answer: Path, *, now: datetime | None = None, tell=None) -> list[dict[str, Any]]:
    """Judge today's study tasks by what `study_fetch` left, and say what changed."""
    from familymon.policy import study
    from familymon.policy.todo_rules import APPROVE, judge, progress

    now = now or datetime.now()
    cfg = _study_config()
    try:
        got = json.loads(answer.read_text())
    except FileNotFoundError:
        return []
    if cfg is None or got["source"] != cfg.source:
        return []  # the policy has changed in between
    tasks = _study_tasks(now)
    themes, fault = None, tuple(got["fault"]) if got["fault"] else None
    if fault is None:
        themes = {t.id: t for t in map(study.parse_theme, got["themes"])}
        gone = sorted({i for t in tasks for i in t.study.themes} - set(themes))
        if gone:
            names = ", ".join(gone)[:100]
            fault = ("theme", f"the study app gives no usable numbers for {names}")
    if _keep_numbers(cfg, themes.values() if themes is not None else None, now, fault):
        assert fault is not None
        _audit("study_fault", {"fault": fault[0], "detail": fault[1]})
        log.warning("study app: %s", fault[1])
    said = []
    for task in tasks if themes is not None else ():
        before: list = []

        def how(todo, task=task, before=before):
            before.append(todo)
            return judge(todo, task, themes, now.astimezone())

        try:
            todo = _todo_change(how, now)
        except OpsError as e:
            log.warning("study task not judged: %s", e)
            continue
        if todo is before[0]:
            continue
        entry = todo.log[-1]
        p = progress(task.study, themes)
        numbers = {"total": p.total, "closed": p.best.closed, "right": p.best.right}
        _after_saying(
            todo, entry.said, task.id, entry.day, entry.by, now, numbers=numbers, tell=tell
        )
        said.append({"title": task.title, "approved": entry.said == APPROVE, **numbers})
    publish_child_list(now)
    return said


# ---- the list a parent picks from on the dashboard (familymon-study-list.service)


def keep_study_list() -> None:
    """The minute tick: the list is there while the policy names a study app, which
    is how the dashboard knows, and never holds what another one has said."""
    from familymon.policy.study import change_list, parse_study
    from familymon.policy.todo import file_lock

    path = study_list_path()
    try:
        cfg = parse_study(load_policy(policy_path()))
    except (PolicyError, OSError, ValueError, yaml.YAMLError) as e:
        log.warning("the list from the study app stays as it is: %s", e)
        return
    if cfg is not None:
        change_list(path, cfg.source, lambda listed: listed)
    elif path.exists():
        with file_lock(path):
            path.unlink(missing_ok=True)


def study_look(*, now: datetime | None = None) -> bool:
    """A parent wants to see what the study app has. Starts the unit that asks it
    and does not wait. False when a good list is fresh, or it is being asked."""
    from familymon.policy.study import ANSWER_SECONDS, change_list

    cfg = _need_study_config()
    moment = (now or datetime.now()).astimezone().replace(microsecond=0)
    asks = []

    def how(listed):
        good = listed.fault is None and listed.asked_at is None
        if listed.asking(moment) or (good and listed.younger_than(ANSWER_SECONDS, moment)):
            return listed
        asks.append(True)
        return replace(listed, asked_at=moment)

    change_list(study_list_path(), cfg.source, how)
    if not asks:
        return False
    if _production() and not _start_study_list_unit():
        change_list(study_list_path(), cfg.source, lambda listed: replace(listed, asked_at=None))
        raise OpsError("the laptop could not start the look at the study app, see the journal")
    return True


def _start_study_list_unit() -> bool:
    argv = ["systemctl", "start", "--no-block", "familymon-study-list.service"]
    try:
        done = subprocess.run(argv, check=False, timeout=10, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("the study app is not asked: %s", e)
        return False
    if done.returncode:
        log.warning("the study app is not asked: %s", (done.stderr or "").strip())
    return done.returncode == 0


def study_list_fetch(out: Path, *, fetch=None) -> bool:
    """Ask the study app for all it has, for `study_list_apply`. As `study_fetch`,
    but only a parent's look starts it."""
    from familymon.policy.study import fetch_for_new_task

    if (cfg := _study_config()) is None:
        return False
    _leave_answer(out, cfg, fetch or fetch_for_new_task)
    return True


def study_list_apply(answer: Path, *, now: datetime | None = None) -> bool:
    """Keep what `study_list_fetch` left, for the dashboard. It judges no task."""
    from familymon.policy.study import Fault, change_list, parse_theme

    moment = (now or datetime.now()).astimezone().replace(microsecond=0)
    cfg = _study_config()
    try:
        got = json.loads(answer.read_text())
    except FileNotFoundError:
        return False
    if cfg is None or got["source"] != cfg.source:
        return False  # the policy has changed in between
    if got["fault"]:
        kind, text = map(str, got["fault"])
        log.warning("study app: %s", text)
        new = {"fault": Fault(kind, text, moment)}
    else:
        themes = tuple(map(parse_theme, got["themes"]))
        missing = got["missing"] if type(got["missing"]) is int else None
        new = {"at": moment, "themes": themes, "missing": missing, "fault": None}
    change_list(study_list_path(), cfg.source, lambda old: replace(old, asked_at=None, **new))
    return True


def todo_remove(
    task_id: str, *, now: datetime | None = None, source: str | None = None
) -> dict[str, Any]:
    """Take a task off the list from today on; earlier days keep it."""
    return _take_off_list(task_id, now or datetime.now(), source)


def _take_off_list(
    task_id: str, now: datetime, source: str | None = None, *, study_only: bool = False
) -> dict[str, Any]:
    """From the dashboard, take off only unfinished tasks."""
    from familymon.policy.todo_rules import TodoError

    def how(todo):
        if source is not None:
            there = {t.id: t.study for t in todo.unfinished()}
            if task_id not in there:
                raise TodoError("this task is finished or no longer on the list")
            if study_only and there[task_id] is None:
                raise TodoError("only a study task can be removed here")
        return todo.remove(task_id, now.date())

    task = _todo_change(how, now).task(task_id)
    event = {"id": task.id, "title": task.title}
    _audit("todo_remove", {**event, "source": source} if source else event)
    _kick_web_block(wait=source is not None)
    return _task_dict(task)


def _child() -> str | None:
    """Whom to tell. None without a usable policy: that must not fail a change
    that has been made."""
    try:
        return _policy_user()
    except OpsError, OSError, ValueError, yaml.YAMLError:
        return None


def _todo_say(
    said,
    task_id: str,
    day,
    by: str,
    now: datetime | None,
    *,
    entry_id: str | None = None,
    tell=None,
) -> dict[str, Any]:
    now = now or datetime.now()
    when = now.date() if day is None else _day(day)
    if entry_id is not None and entry_id.startswith("study-"):
        # The dashboard's account names the files that these come from.
        raise OpsError("that id is kept for the study app")

    todo = _todo_change(
        lambda t: t.say(said, task_id, when, now=now.astimezone(), by=by, entry_id=entry_id), now
    )
    _after_saying(todo, said, task_id, when, by, now, tell=tell)
    return {
        **_task_dict(todo.task(task_id)),
        "day": when.isoformat(),
        "unfinished": todo.holds(when),
    }


def _after_saying(
    todo, said, task_id: str, when: date, by: str, now: datetime, *, numbers=None, tell=None
) -> None:
    """What follows once it is saved: the event, the block and the notice."""
    from html import escape

    task = todo.task(task_id)
    event = {"id": task.id, "title": task.title, "day": when.isoformat(), "by": by}
    _audit(f"todo_{said}", {**event, **(numbers or {})})
    if said == "claim":
        return  # it opens nothing
    # A page that waits takes its next labels from Chrome's policy.
    _kick_web_block(wait=tell is not None)
    if when == now.date() and (child := _child()) is not None:
        due = todo.due(when)
        left = sum(d.holds for d in due)
        if said == "send_back":
            # Desktops read the body as markup, the summary not.
            notice = ("Not done yet", f"Please have another look: {escape(task.title)}")
        elif left:
            notice = (f"Approved: {task.title}", f"{left} left on your to-do list for today.")
        elif any(d.state != "approved" for d in due):
            notice = (f"Approved: {task.title}", "That was the last one that counts today.")
        else:
            notice = (f"Approved: {task.title}", "Everything on today's to-do list is approved.")
        (tell or _tell_child)(child, *notice)


def todo_approve(
    task_id: str,
    *,
    day: str | date | None = None,
    by: str = "parent",
    now: datetime | None = None,
) -> dict[str, Any]:
    """A parent says that the task is done, for `day` (default today)."""
    return _todo_say("approve", task_id, day, by, now)


def todo_send_back(
    task_id: str,
    *,
    day: str | date | None = None,
    by: str = "parent",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Not done after all: takes back the child's "done" or an approval."""
    return _todo_say("send_back", task_id, day, by, now)


def todo_claim(
    task_id: str,
    day: date,
    *,
    by: str = "child",
    entry_id: str | None = None,
    now: datetime | None = None,
) -> bool:
    """The child says "done": a parent has to look. It opens nothing, so no tick
    and no notice. False when the task stood like that already or is approved;
    then nothing is written down, however often it is said. A sender that may
    send twice gives an `entry_id`, and has to bound how often it calls."""
    from familymon.policy.study import load_numbers, summary

    now = now or datetime.now()
    if day != now.date():
        raise OpsError("that was the list of another day")
    before = []
    numbers = load_numbers(study_path())

    def how(todo):
        before.append(todo)
        goal = next((t.study for t in todo.tasks if t.id == task_id), None)
        if goal is not None and not summary(goal, numbers)["finished"]:
            raise OpsError("the study app says when this task is done")
        return todo.say("claim", task_id, day, now=now.astimezone(), by=by, entry_id=entry_id)

    todo = _todo_change(how, now)
    if todo is before[0]:
        return False
    _after_saying(todo, "claim", task_id, day, by, now)
    return True


def apply_claims(now: datetime | None = None) -> int:
    """What the child's page left (familymon-claims.service): how many tasks now
    wait for a parent that did not before."""
    import time as clock

    from familymon.policy.claims import clear_old, take_claims

    changed, directory, started = 0, child_list_dir() / "claims", clock.time()
    for task, day in take_claims(directory, started):
        try:
            changed += todo_claim(task, day, now=now)
        except OpsError as e:
            log.warning("claim refused: %s", e)
        except Exception as e:  # the file is gone; the other claims still count
            log.warning("claim not carried out: %s: %s", type(e).__name__, e)
    clear_old(directory, started)
    return changed


def _study_request(req: Request, now: datetime) -> dict[str, Any] | None:
    """One of STUDY_ACTIONS. The preview of a try, else nothing."""
    if req.action == "study-look":
        study_look(now=now)
        return None
    if req.day != now.date():
        raise OpsError("that was the list of another day; open today's first")
    if req.action == "study-remove":
        _take_off_list(req.task or "", now, source="dashboard", study_only=True)
        return None
    got = todo_add_studies(
        req.picks,
        listed_at=req.list or "",
        opens=req.opens is True,
        counts_from=req.counts_from,
        now=now,
    )
    return got if req.action == "study-try" else None


def _task_request(req: Request, now: datetime) -> dict[str, Any] | None:
    """The same add and remove as the CLI, with the day and preview checked."""
    today = now.date()
    if req.day != today:
        raise OpsError("that was the list of another day; open today's first")
    if req.action == "task-remove":
        todo_remove(req.task or "", now=now, source="dashboard")
        return None
    preview = req.action == "task-try"
    enforced = _todo_switches()[1]
    if not preview and req.enforced != enforced:
        raise OpsError(CHANGED)
    task = todo_add(
        req.title or "",
        every=req.every or None,
        start=req.start,
        dry_run=preview,
        now=now,
        task_id=req.task,
        counts_from=req.counts_from,
        source="dashboard",
    )
    if not preview:
        return None
    earliest = date.fromisoformat(task["holds_from"])
    first_count: date | None = earliest
    days = task["every"]
    if days:
        offset = min((DAY_NAMES.index(day) - earliest.weekday()) % 7 for day in days)
        ordinal = earliest.toordinal() + offset
        first_count = date.fromordinal(ordinal) if ordinal <= date.max.toordinal() else None
    return {
        **task,
        "id": req.id,
        "enforced": enforced,
        "first_count": first_count.isoformat() if first_count else None,
    }


def routine_requests(*, transport=None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Carry out the requests the dashboard left (familymon-routine.service)
    and record how the last one went, for the dashboard to show."""
    import time as clock

    out = []
    for rid, req in take_requests(routine_requests_dir(), clock.time()):
        error: str | None = None
        preview: dict[str, Any] | None = None
        notices: list[tuple[str, str, str]] = []

        def later(*notice: str, into=notices) -> None:
            into.append(notice)

        if not isinstance(req, Request):
            error = req
        else:
            try:
                if req.action == "extra":
                    how = {"transport": transport, "now": now, "tell": later}
                    if req.games is not None:
                        extra_games(req.games, **how)
                    else:
                        extra_until(req.until or "", **how)
                elif req.action == "games-off":
                    games_off(source="dashboard", transport=transport, now=now, tell=later)
                elif req.action == "games-on":
                    games_on(source="dashboard", transport=transport, now=now, tell=later)
                elif req.action.startswith("youtube-"):
                    youtube_switch(
                        req.action.removeprefix("youtube-"), source="dashboard", now=now, tell=later
                    )
                elif (said := TODO_ACTIONS.get(req.action)) is not None:
                    moment = now or datetime.now()
                    if req.day != moment.date():
                        raise OpsError("that was the list of another day; open today's first")
                    # The request's id: a press counts once.
                    _todo_say(
                        said,
                        req.task or "",
                        req.day,
                        "dashboard",
                        moment,
                        entry_id=rid,
                        tell=later,
                    )
                elif req.action in STUDY_ACTIONS:
                    preview = _study_request(req, now or datetime.now())
                elif req.action in TASK_ACTIONS:
                    preview = _task_request(req, now or datetime.now())
                elif req.action == "stop":
                    routine_stop(
                        only=req.routine,
                        source="dashboard",
                        transport=transport,
                        now=now,
                        tell=later,
                    )
                else:
                    routine_start(
                        req.routine or "",
                        until=req.until,
                        source="dashboard",
                        transport=transport,
                        now=now,
                        tell=later,
                    )
            except OpsError as e:
                error = str(e)
            except Exception as e:  # the page must not wait for an answer that never comes
                log.exception("routine request %s failed", rid)
                error = f"internal error ({type(e).__name__}), see the journal"
        about_tasks = isinstance(req, Request) and req.action in (*STUDY_ACTIONS, *TASK_ACTIONS)
        if error is None and not about_tasks:
            # Before the answer: the page reads them right after it.
            publish_limits_quietly(transport=transport, now=now)
        result = {
            "id": rid,
            "action": req.action if isinstance(req, Request) else None,
            "ok": error is None,
            "error": error,
            "at": (now or datetime.now()).isoformat(timespec="seconds"),
        }
        if preview is not None:
            result["preview"] = preview
        store = RoutineStore(routines_path())
        kept_as = "last_look" if result["action"] in LOOKS else "last_request"
        with _routines_locked():
            store.save(store.periods(), **{kept_as: result})
        # Only now: the page is waiting, and this can be slow.
        for notice in notices:
            _tell_child(*notice)
        out.append(result)
    return out


def _program_answers() -> Programs:
    try:
        return Programs.load(programs_path())
    except (OSError, ValueError) as e:
        raise OpsError(f"programs.yaml is unusable: {e}") from None


def known_programs():
    """What the recorder needs to know about programs (capture/programs.py).
    The answers count also while the policy cannot be used."""
    from familymon.capture.programs import Known

    answers = Programs.load(programs_path())
    try:
        masks = build_settings(load_policy(policy_path())).playtime_activities
    except (OSError, PolicyError, yaml.YAMLError) as e:  # said by personal time's gate
        log.debug("programs: no game masks from the policy: %s", e)
        masks = ()
    return Known(answers, tuple(Mask(a.mask) for a in masks))


def _shown_file(a: Answer) -> str:
    return hidden_id(a.file) if a.hidden else a.file


def _answer_dict(a: Answer) -> dict[str, Any]:
    return {
        "file": _shown_file(a),
        "is": a.verdict,
        "name": a.label,
        "since": a.since,
        "close_in_school": a.verdict == GAME and a.close_in_school,
    }


def programs_list() -> dict[str, Any]:
    """Every open question about a program, and the parent's answers."""
    answers, seen = _program_answers(), SeenPrograms.load(programs_seen_path())
    asked = open_questions(seen, answers, date.today(), shown=MAX_SEEN + 1, ids=True)["open"]
    return {"open": asked, "answers": [_answer_dict(a) for a in answers.answers]}


_SYSTEM_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/opt", "/snap", "/etc", "/var")


def _in_system(path: str | Path) -> bool:
    # Everybody may write to /var/tmp.
    path = Path(path)
    return not path.is_relative_to("/var/tmp") and any(path.is_relative_to(d) for d in _SYSTEM_DIRS)


def _program_file(file: str) -> str:
    """The identity or folder to keep, or a sentence why not."""
    if file.startswith(WINDOW):
        return file
    if not file.startswith("/"):
        raise OpsError(f"give the full path from `programs list`, not {file!r}")
    folder = file.endswith("/") or Path(file).is_dir()
    path = os.path.normpath(file)
    if not folder:
        return path
    import pwd

    above = Path(path)
    wide = len(above.parts) < 3 or _in_system(above) or path == "/var/tmp"
    with contextlib.suppress(KeyError, OpsError):
        home = Path(pwd.getpwnam(_policy_user()).pw_dir)
        hidden = above.parent == home and above.name.startswith(".")
        wide = wide or home.is_relative_to(above) or hidden
    if wide:
        raise OpsError(
            "that folder holds far more than one program; name the file or its own folder"
        )
    return f"{path}/"


def _is_system_game(path: str) -> bool:
    from familymon.analyze.categories import Category
    from familymon.categorize.apps import AppCategoryLookup

    return AppCategoryLookup.from_system().lookup(Path(path).name) is Category.GAMES


def program_mark(
    file: str,
    verdict: str,
    *,
    name: str | None = None,
    close_in_school: bool = True,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The parent's answer about a program, "game" or "fine". One answer for
    the recording, the game budget and school time; `effects` says what it does."""
    from familymon.policy.todo import file_lock

    if dry_run:
        return _program_mark(file, verdict, name, close_in_school, True, now or datetime.now())
    with file_lock(programs_path()):
        return _program_mark(file, verdict, name, close_in_school, False, now or datetime.now())


def _program_mark(
    file: str, verdict: str, name: str | None, close_in_school: bool, dry_run: bool, now: datetime
) -> dict[str, Any]:
    if verdict not in (GAME, FINE):
        raise OpsError(f"a program is {GAME!r} or {FINE!r}, not {verdict!r}")
    answers = _program_answers()
    asked = SeenPrograms.load(programs_seen_path()).programs
    hidden = file.startswith("hidden:")
    if hidden:
        known = (*asked, *(a.file for a in answers.answers if a.hidden))
        target = next((k for k in known if hidden_id(k) == file), None)
        if target is None:
            raise OpsError(f"no question or answer {file!r}; see `programs list`")
    else:
        # As it was seen: a folder can be a program too (`love ~/game`).
        target = file if file in asked else _program_file(file)
    if target in (MANY, "/"):
        raise OpsError("many different programs have no answer in common; mark them one by one")
    folder = target.endswith("/")
    # What the recorder asked about was not installed, wherever it seems to lie
    # (a sandbox of the child's has a /usr of its own).
    ours = _in_system(target)
    old = next((a for a in answers.answers if a.file == target), None)
    known = target in asked or old is not None or _is_system_game(target)
    if not folder and ours and not known:
        raise OpsError(
            f"{file if hidden else target} belongs to the system and is not listed as a game "
            "there; if it is one, use games.extra_masks in the policy"
        )
    # The recorder forgets a program once it has an answer; the answer does not.
    seen = asked.get(target)
    run_by = seen.run_by if seen else old.run_by if old else runner_of(target)
    answer = Answer(
        target,
        verdict,
        clean(name or (seen.name if seen and seen.named else old.name if old else ""), NAME_MAX),
        now.date().isoformat(),
        None if folder or target.startswith(WINDOW) else run_by,
        close_in_school,
        hidden,
    )
    effects = _program_effects(answer)
    if verdict == GAME and ours and not _is_system_game(target):
        effects.append("a program of the system at the same path counts as this game too")
    if not dry_run:
        _keep_previous(programs_path())
        answers = answers.with_answer(answer)
        answers.save(programs_path())
        data = {"file": _shown_file(answer), "is": verdict, "name": answer.label}
        _audit("program_marked", data)
        effects += _relabel_today(answers, now.date())
    return {**_answer_dict(answer), "dry_run": dry_run, "effects": effects}


def _program_effects(a: Answer) -> list[str]:
    if a.verdict == FINE:
        wide = ["everything put into this folder later passes too"] if a.file.endswith("/") else []
        return [
            "no question about it any more; it costs no game time. A game from Steam or "
            "games.extra_masks stays one, as timekpr goes on charging it",
            *wide,
        ]
    out = ["recorded as a game from the next capture on"]
    if a.pattern() is None:
        out.append(
            "costs game time by what is recorded, within minutes; it has no file, so it can "
            "not be closed, neither in school time nor when the game time is used up"
        )
        return out
    if not a.run_by and runner(a.file):
        out.append("it runs other programs, so all that it runs counts too")
    out.append(
        "costs game time from now on, by what is recorded; what was played before is not "
        "charged. After enforce plan and enforce apply (or the hourly reconciler) timekpr counts "
        "it and closes it when the game time is used up. Where timekpr cannot see it, such as a "
        "script started by its bare name, it goes on by what is recorded and is not closed then"
    )
    out.append(
        "closed within a minute whenever the school block is up"
        if a.close_in_school
        else "stays open in school time"
    )
    return out


def _relabel_today(answers: Programs, day: date) -> list[str]:
    """Bring today's captures in line with the answers, both ways. The
    classifier labels what changed anew within minutes. What was recorded
    before an answer is never charged (storage/models.py)."""
    if not db_path().exists():
        return []
    from sqlalchemy import or_, select

    from familymon.storage.models import BY_ANSWER, BY_LATER_ANSWER, BY_RECORDER, Capture
    from familymon.storage.session import make_engine, make_session_factory
    from familymon.timeline import day_bounds

    def is_game(file: str | None, run_in: str | None) -> bool:
        found = answers.judge(file, run_in)[1] if file else None
        return found is not None and found.verdict == GAME

    def flagged(window: dict, file: str | None, run_in: str | None) -> dict:
        """With or without the mark that a game's name makes it no game."""
        found = answers.judge(file, run_in)[1] if file else None
        fine = found is not None and found.verdict == FINE
        return window if fine == window.get("no_game", False) else window | {"no_game": fine}

    by_answers = (BY_ANSWER, BY_RECORDER, BY_LATER_ANSWER)
    start, end = day_bounds(day)
    more = fewer = 0
    with make_session_factory(make_engine(db_path()))() as s:
        rows = s.scalars(
            select(Capture).where(
                Capture.captured_at >= start,
                Capture.captured_at < end,
                or_(Capture.game_running.is_(False), Capture.game_by.in_(by_answers)),
            )
        )
        for row in rows:
            old, frame = row.windows or [], row.active_frame or {}
            windows = [flagged(w, w.get("exe"), w.get("run_in")) for w in old]
            active = flagged(frame, row.active_exe, frame.get("run_in"))
            game = is_game(row.active_exe, frame.get("run_in")) or any(
                is_game(w.get("exe"), w.get("run_in")) for w in old
            )
            if (game, windows, active) == (row.game_running, old, frame):
                continue
            was = row.game_running
            if game != was:
                row.game_running = game
                more, fewer = more + game, fewer + (not game)
            # Not when only the mark is new: a browser game beside it is charged.
            shown = zip([*old, frame], [*windows, active], strict=True)
            taken_back = any(a.get("no_game") and not b.get("no_game") for a, b in shown)
            if game != was or taken_back:
                row.game_by = BY_LATER_ANSWER
            row.windows, row.classification = windows, None
            row.active_frame = active or row.active_frame
        s.commit()
    out = [f"{more} capture(s) of today count as games on the timeline soon"] if more else []
    if fewer:
        out.append(
            f"{fewer} capture(s) of today count as games no more; time charged stays charged"
        )
    return out


def program_forget(file: str) -> dict[str, Any]:
    """Take the answer about a program back."""
    from familymon.policy.todo import file_lock

    with file_lock(programs_path()):
        return _program_forget(file)


def _program_forget(file: str) -> dict[str, Any]:
    answers = _program_answers()
    old = next((a for a in answers.answers if file in (a.file, _shown_file(a))), None)
    if old is None:
        raise OpsError(f"no answer about {file!r}; see `programs list`")
    _keep_previous(programs_path())
    answers = answers.without(old.file)
    answers.save(programs_path())
    data = {"file": _shown_file(old), "is": old.verdict, "name": old.label}
    _audit("program_forgotten", data)
    effects = ["asked about again after five minutes of use in a day, if nothing else names it"]
    if old.verdict == GAME and old.pattern() is not None:
        effects.append("costs no game time after enforce plan and enforce apply")
    effects += _relabel_today(answers, date.today())
    return {**_answer_dict(old), "effects": effects}


def games_known() -> dict[str, Any]:
    """The game dirs familymon budgets: remembered ones plus those installed now."""
    from familymon.capture.games import load_known_games

    dirs = sorted(load_known_games(state_dir() / "known_games.json"))
    return {
        "games": [{"dir": d, "installed": Path(d).is_dir()} for d in dirs],
        "count": len(dirs),
    }


def games_forget(dirs: tuple[str, ...] | list[str]) -> dict[str, Any]:
    """Stop budgeting these remembered game dirs (a still-installed one is
    re-added at the next scan). The previous list is kept as
    known_games.json.prev."""
    from familymon.capture.games import load_known_games, save_known_games

    path = state_dir() / "known_games.json"
    known = load_known_games(path)
    missing = [d for d in dirs if d not in known]
    if missing:
        raise OpsError(f"not remembered: {', '.join(missing)}")
    previous = _keep_previous(path)
    save_known_games(path, known - set(dirs))
    return {
        "forgotten": list(dirs),
        "remaining": len(known) - len(dirs),
        "previous_saved_to": previous,
    }


# ---------------------------------------------------------------------------
# Personal time
# ---------------------------------------------------------------------------


def personal_time_summary(
    day: str | date | None = None, *, now: datetime | None = None
) -> dict[str, Any]:
    """Today's personal-time window and what it covered on `day`: captures
    taken without a screenshot whose app and title are hidden, and the game
    minutes among them."""
    from sqlalchemy import func, select

    from familymon.policy.personal_time import current_window
    from familymon.storage.models import Capture, Classification

    now = now or datetime.now()
    window = None
    if policy_path().exists():
        try:
            window = current_window(
                now,
                policy_path=policy_path(),
                grants_path=state_dir() / "grants.json",
                routines_path=routines_path(),
            )
        except Exception as e:
            raise OpsError(f"personal_time in policy.yaml is unusable: {e}") from None
    out: dict[str, Any] = {
        "now": now.isoformat(timespec="minutes"),
        "window": None
        if window is None
        else {
            "start": window.start.isoformat(timespec="minutes"),
            "end": window.end.isoformat(timespec="minutes"),
            "ends_at_bedtime": window.ends_at_bedtime,
            "label": window.label(),
        },
        "active_now": window is not None and window.active(now),
    }
    target = _day(day) if day else now.date()
    out["day"] = target.isoformat()
    if not db_path().exists():
        out |= {"hidden_captures": 0, "hidden_game_captures": 0, "hidden_game_minutes": 0}
        return out
    start = datetime.combine(target, time.min)
    in_window = (
        Capture.personal_time.is_(True),
        Capture.captured_at >= start,
        Capture.captured_at < start + timedelta(days=1),
    )
    with _readonly_sessions()() as s:
        total = s.scalar(select(func.count()).where(*in_window)) or 0
        games = (
            s.scalar(
                select(func.count())
                .select_from(Capture)
                .join(Classification, Classification.capture_id == Capture.id)
                .where(*in_window, Classification.category == "games")
            )
            or 0
        )
    out.update(
        {
            "hidden_captures": total,
            "hidden_game_captures": games,
            "hidden_game_minutes": round(games * capture_interval_seconds() / 60),
        }
    )
    return out


def to_json(data: Any) -> str:
    return json.dumps(data, indent=1, sort_keys=True, default=str)
