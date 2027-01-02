"""Runtime configuration: where state lives, default intervals.

Production runs as root with all state under /var/lib/familymon, out of the
monitored user's reach (docs/develop/tamper-resistance.md). The read-only
dashboard runs as the `familymon` system user and finds the same directory
through FAMILYMON_STATE_DIR. Dev runs (non-root) put state under
XDG_STATE_HOME (~/.local/state/familymon by default).
"""

import os
from pathlib import Path


def state_dir() -> Path:
    override = os.environ.get("FAMILYMON_STATE_DIR")
    if override:
        return Path(override)
    if os.geteuid() == 0:
        return Path("/var/lib/familymon")
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "familymon"


def db_path() -> Path:
    return state_dir() / "captures.db"


def screenshots_dir() -> Path:
    return state_dir() / "screenshots"


def schedule_path() -> Path:
    return state_dir() / "schedule.yaml"


def routines_path() -> Path:
    """Manual routine periods (policy/routines.py)."""
    return state_dir() / "routines.json"


def routine_requests_dir() -> Path:
    """Where the unprivileged dashboard leaves routine requests for root."""
    return state_dir() / "requests"


def todo_path() -> Path:
    """The child's to-do list and what was said about it (policy/todo.py)."""
    return state_dir() / "todo.json"


def study_path() -> Path:
    """The last numbers from the study app (policy/study.py)."""
    return state_dir() / "study.json"


def study_list_path() -> Path:
    """What a parent can pick from the study app on the dashboard (policy/study.py).
    It is there when, and only when, the policy names a study app."""
    return state_dir() / "study_list.json"


# The page with the child's own list listens here, on the laptop only. The socket
# unit, the menu entry and the extension's blocked page name it too.
CHILD_LIST_PORT = 8770


def child_list_dir() -> Path:
    """What the page with the child's own list may see and write: today.json, a
    copy of today's tasks, and claims/. Beside the state directory, which the
    account of that page cannot enter."""
    state = state_dir()
    return state.with_name(f"{state.name}-list")


def limits_path() -> Path:
    """Today's limits as timekpr has them, for the dashboard (policy/today.py)."""
    return state_dir() / "limits.json"


def policy_path() -> Path:
    """Parent-editable enforcement policy driving timekpr-next."""
    return state_dir() / "policy.yaml"


def programs_path() -> Path:
    """The parent's answers about single programs (policy/programs.py). Beside
    the policy and not in /etc/familymon: the child must not read what passes."""
    return state_dir() / "programs.yaml"


def programs_seen_path() -> Path:
    """Unrecognised programs: today's minutes and the open questions."""
    return state_dir() / "programs_seen.json"


def monitored_user() -> str:
    """The account familymon watches: FAMILYMON_USER, else `user` in
    policy.yaml. Raises LookupError when neither names one."""
    override = os.environ.get("FAMILYMON_USER")
    if override:
        return override
    import yaml

    try:
        raw = yaml.safe_load(policy_path().read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise LookupError(f"no monitored user: cannot read {policy_path()} ({e})") from None
    user = raw.get("user") if isinstance(raw, dict) else None
    if not isinstance(user, str) or not user:
        raise LookupError(f"no monitored user: {policy_path()} has no 'user'")
    return user


_DEFAULTS_DIR = Path(__file__).parent / "defaults"


def config_file(name: str) -> Path:
    """Resolve a bundled-config YAML with a parent-editable override layer.

    Order: $FAMILYMON_CONFIG_DIR/<name> (tests, custom setups) →
    /etc/familymon/<name> (deployed override, e.g. the messaging-app privacy
    contract, survives package upgrades) → the bundled default shipped inside
    the package. The bundled copy always exists, so this never returns a
    missing path unless the name itself is wrong.
    """
    override_dir = os.environ.get("FAMILYMON_CONFIG_DIR")
    candidates = [Path(override_dir) / name] if override_dir else []
    candidates.append(Path("/etc/familymon") / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return _DEFAULTS_DIR / name


def capture_interval_seconds() -> float:
    return float(os.environ.get("FAMILYMON_INTERVAL", "60"))
