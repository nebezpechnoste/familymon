"""timekpr-next transport: read live state over D-Bus, write via `timekpra`.

Why the split (see README "Enforcement direction"): timekpr 0.5.10's admin CLI
prints every enabled boolean as False (`str(dbus.Boolean(True))` is "1", which
its formatter compares against "true"), so reads MUST go over D-Bus. Writes go
through the `timekpra` CLI, which is stable, versioned, and validates input.

Runs on the target machine as root (or a `timekpr`-group member) — the daemon
listens on the *system* bus and checks caller privilege.

The pure planning logic lives in `enforcement.py`; this module only converts
D-Bus shapes to `LiveState` and executes `Change` lists.
"""

import asyncio
import configparser
import contextlib
import fcntl
import logging
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from dbus_next import BusType, Variant
from dbus_next.aio import MessageBus

from familymon.config import state_dir
from familymon.policy.enforcement import Change, HourWindow, LiveState, PlayTimeActivity
from familymon.policy.today import TodayInfo

logger = logging.getLogger(__name__)

_BUS_NAME = "com.timekpr.server"
_OBJ_PATH = "/com/timekpr/server"
_USER_ADMIN_IFACE = "com.timekpr.server.user.admin"

# timekpr's own files, for what its answers do not tell. Read only.
_FILES = Path("/var/lib/timekpr")
# A daemon that is on the bus but does not answer must not hold up the caller.
_ANSWER_SECONDS = 5
# Only one timekpra runs at a time; another one does nothing and exits 0.
_BUSY_TRIES = 5

_ALL_DAYS = ("1", "2", "3", "4", "5", "6", "7")


class TimekprError(RuntimeError):
    pass


class TimekprUnclear(TimekprError):
    """No answer in time: the change may or may not have been made."""


def _unwrap(value):
    """Recursively strip dbus_next Variants to plain Python values."""
    match value:
        case Variant(value=inner):
            return _unwrap(inner)
        case dict():
            return {k: _unwrap(v) for k, v in value.items()}
        case list():
            return [_unwrap(v) for v in value]
        case _:
            return value


async def _fetch_user_info(user: str, *levels: str) -> dict:
    """timekpr's own names for the levels: "F" is the whole configuration,
    "S" the saved counters of today, "R" what it holds in memory (nothing for
    somebody who is not logged in)."""
    async with asyncio.timeout(_ANSWER_SECONDS):
        return await _ask_user_info(user, levels or ("F",))


async def _ask_user_info(user: str, levels: tuple[str, ...]) -> dict:
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        introspection = await bus.introspect(_BUS_NAME, _OBJ_PATH)
        obj = bus.get_proxy_object(_BUS_NAME, _OBJ_PATH, introspection)
        iface = obj.get_interface(_USER_ADMIN_IFACE)
        out: dict = {}
        for level in levels:
            result, message, config = await iface.call_get_user_information(user, level)
            if result != 0:
                raise TimekprError(f"getUserInformation({user!r}) failed: {message}")
            out |= {k: _unwrap(v) for k, v in config.items()}
        return out
    finally:
        bus.disconnect()


def games_counted(user: str) -> int | None:
    """How many of the user's processes timekpr counts as games right now, None
    when it does not say. In a thread, as the recorder has a loop running."""
    with ThreadPoolExecutor(1) as pool:
        try:
            info = pool.submit(lambda: asyncio.run(_fetch_user_info(user, "R"))).result()
            # With no game time left it says 0 while it closes the games.
            if int(info["ACTUAL_PLAYTIME_LEFT_DAY"]) <= 0:
                return None
            return int(info["ACTUAL_ACTIVE_PLAYTIME_ACTIVITY_COUNT"])
        except Exception as e:  # recording goes on without it
            logger.debug("timekpr does not say how many games it counts: %s", e)
            return None


def _section(path: Path, name: str) -> dict[str, str]:
    """One section of a timekpr file; empty when there is none to read."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(path.read_text())
        return dict(parser[name])
    except OSError, ValueError, KeyError, configparser.Error:
        return {}


def _last_checked(user: str) -> str:
    """The date in the user's counter file, or "" when there is none."""
    return _section(_FILES / "work" / f"{user}.time", user).get("last_checked", "")[:10]


def _games_spent(user: str) -> int | None:
    """Today's game time as timekpr counts it. Its answers give only what is
    left, and never less than 0."""
    section = _section(_FILES / "work" / f"{user}.time", f"{user}.PLAYTIME")
    try:
        return int(section["playtime_spent_balance"])
    except KeyError, ValueError:
        return None


@contextlib.contextmanager
def _day_file():
    """One process at a time, or a slower one would reset the game time after
    another had given some. Holds "USER DATE" of the last day begun."""
    path = state_dir() / ".timekpr-day"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a+") as f:
        path.chmod(0o600)
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        yield f


def _begin_day(user: str, *, counters: bool = True) -> None:
    """Give somebody who has not logged in today a full game budget, as their
    login would. `counters`: the caller reads or changes today's counters.

    timekpr 0.5.11 starts a new day at login, by the date in the user's
    counter file. Asking it ("F" or "S") about a user who is not logged in
    writes today's date there and resets the total time, but not the game time
    (calculateAdjustedDatesForUserControl). The login then sees no new day and
    goes on with yesterday's game time. Minutes given before the login are lost
    the other way round: the login resets them.

    So before the first question or change of a day: reset the game time, then
    ask, which writes the date. Broken off in between, nothing is wrong yet."""
    today = date.today().isoformat()
    if not (last := _last_checked(user)) or last >= today:
        return
    with _day_file() as f:
        if _last_checked(user) >= today:
            return  # another process was faster
        if asyncio.run(_fetch_user_info(user, "R")):
            # Logged in: timekpr begins the day by itself, but writes it down
            # up to half a minute later and until then drops any change.
            if counters:
                raise TimekprError("timekpr is still beginning the day; try again in half a minute")
            return
        done = f"{user} {today}"
        if f.read() == done:
            # timekpr lives in another time zone, see below. Once is enough:
            # a second reset would give back what was played today.
            return
        config = _section(_FILES / "config" / f"timekpr.{user}.conf", f"{user}.PLAYTIME")
        limits = config.get("playtime_limits_per_weekdays", "").split(";")
        limit = limits[date.today().weekday()].strip() if len(limits) == 7 else ""
        if limit.isdigit():  # also while PlayTime is off: it may come on later today
            _timekpra("begin the day", ["--setplaytimeleft", user, "=", limit])
        elif config.get("playtime_enabled") == "True":
            logger.warning("no game limit for %s in %s: day not begun", user, _FILES)
            return
        asyncio.run(_fetch_user_info(user, "S"))
        f.truncate(0)
        f.write(done)
    if _last_checked(user) < today:
        logger.warning("timekpr has another date than %s; restart timekpr.service", today)


def _timekpra(what: str, args: list[str]) -> None:
    for _ in range(_BUSY_TRIES):
        if _run_timekpra(what, args):
            return
        time.sleep(1)
    raise TimekprError(f"another timekpra is running, close it first ({what})")


def _run_timekpra(what: str, args: list[str]) -> bool:
    """False: it did nothing, because another one was running."""
    argv = ["timekpra", *args]
    logger.info("%s: %s", what, " ".join(argv))
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise TimekprUnclear(f"timekpra gave no answer ({what})") from None
    except (OSError, ValueError) as e:  # not there, or an argument it cannot take
        raise TimekprError(f"timekpra did not start ({what}): {e}") from None
    # timekpra exits 0 even for some errors; it prints failures to
    # stdout/stderr. Trust the exit code first, then scan output.
    output = (proc.stdout + proc.stderr).lower()
    if "noreply" in output or "did not receive a reply" in output:
        raise TimekprUnclear(f"timekpr gave no answer ({what})")
    if "is already running for user" in output:
        return False
    if (
        proc.returncode != 0
        or "unexpected error" in output
        or "failed to obtain connection" in output
    ):
        raise TimekprError(
            f"timekpra failed ({what}, rc={proc.returncode}): {proc.stdout} {proc.stderr}"
        )
    return True


def _every_hour(hours: str) -> str:
    """`hours`, and the last minute of every other hour of the day.

    timekpr 0.5.11 keeps the end minute of an hour that is taken away
    (adjustLimitsFromConfig). With 22[00-30] gone it still finds "ends at 30"
    there, and when the hour before is not open to its end, getTimeLimits
    fails on it: "open until 22:30", then bedtime at 20:00. Such a write goes
    through first, for a moment, and leaves every end minute at 60."""
    windows = {
        int(re.match(r"!?(\d+)", w)[1]): w
        for w in hours.split(";")
        if w[:1].isdigit() or w[:1] == "!"
    }
    return ";".join(windows.get(h, f"{h}[59-60]") for h in range(24))


def _normalize_day_aligned(
    allowed_days: list, limits: list, what: str
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """timekpr aligns a limits array with its allowed-days array; re-spread
    both onto a fixed 7-day (Mon..Sun) axis, 0 for disallowed days."""
    days = tuple(int(d) for d in allowed_days)
    if len(limits) != len(days):
        raise TimekprError(f"{what}: {len(limits)} limits for {len(days)} allowed days")
    by_day = dict(zip(days, (int(s) for s in limits), strict=True))
    return days, tuple(by_day.get(d, 0) for d in range(1, 8))


def _normalize_hours(config: dict) -> tuple[tuple[HourWindow, ...], ...]:
    out = []
    for day in _ALL_DAYS:
        raw = config.get(f"ALLOWED_HOURS_{day}") or {}
        # Value shape: {"22": {"STARTMIN": 0, "ENDMIN": 14, "UACC": 0}, ...}.
        # ENDMIN is exclusive; 60 is the end of the hour (see HourWindow).
        windows = []
        for h, spec in raw.items():
            spec = spec or {}
            smin = int(spec.get("STARTMIN", 0) or 0)
            emin = int(spec.get("ENDMIN", 60) if spec.get("ENDMIN") is not None else 60)
            windows.append(HourWindow(int(h), smin, min(emin, 60) - 1))
        out.append(tuple(sorted(windows)))
    return tuple(out)


def _normalize_activities(raw: list) -> tuple[PlayTimeActivity, ...]:
    acts = []
    for pair in raw or []:
        mask = str(pair[0]) if pair else ""
        desc = str(pair[1]) if len(pair) > 1 else ""
        if mask:
            acts.append(PlayTimeActivity(mask=mask, description=desc))
    return tuple(acts)


def _count_user_sessions(user: str) -> int:
    """Active logind sessions for `user`, via loginctl (no root needed)."""
    try:
        proc = subprocess.run(
            ["loginctl", "list-sessions", "--no-legend"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as e:
        # Fail SAFE: if we can't tell, assume a session exists so the
        # safety guard stays engaged rather than waved off.
        logger.warning("loginctl failed (%s); assuming an active session", e)
        return 1
    count = 0
    for line in proc.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] == user:
            count += 1
    return count


class LiveTimekpr:
    """The real transport. Everything here talks to the local system."""

    def get_live_state(self, user: str) -> LiveState:
        _begin_day(user, counters=False)
        config = asyncio.run(_fetch_user_info(user))

        allowed_days, daily_limits = _normalize_day_aligned(
            config.get("ALLOWED_WEEKDAYS") or [],
            config.get("LIMITS_PER_WEEKDAYS") or [],
            "daily limits",
        )
        pt_days, pt_limits = _normalize_day_aligned(
            config.get("PLAYTIME_ALLOWED_WEEKDAYS") or [],
            config.get("PLAYTIME_LIMITS_PER_WEEKDAYS") or [],
            "PlayTime limits",
        )
        return LiveState(
            allowed_weekdays=allowed_days,
            allowed_hours=_normalize_hours(config),
            daily_limits=daily_limits,
            lockout=str(config.get("LOCKOUT_TYPE", "")),
            playtime_enabled=bool(config.get("PLAYTIME_ENABLED", False)),
            playtime_allowed_weekdays=pt_days,
            playtime_daily_limits=pt_limits,
            playtime_activities=_normalize_activities(config.get("PLAYTIME_ACTIVITIES")),
            active_session_count=_count_user_sessions(user),
        )

    def get_today(self, user: str, weekday: int) -> TodayInfo:
        """Today's hours, limits and what is left of them."""
        _begin_day(user)
        config = asyncio.run(_fetch_user_info(user, "F", "S"))
        _, limits = _normalize_day_aligned(
            config.get("ALLOWED_WEEKDAYS") or [],
            config.get("LIMITS_PER_WEEKDAYS") or [],
            "daily limits",
        )
        _, games = _normalize_day_aligned(
            config.get("PLAYTIME_ALLOWED_WEEKDAYS") or [],
            config.get("PLAYTIME_LIMITS_PER_WEEKDAYS") or [],
            "PlayTime limits",
        )
        return TodayInfo(
            hours=_normalize_hours(config)[weekday],
            daily_limit=limits[weekday],
            time_left=int(config["TIME_LEFT_DAY"]),
            games_enabled=bool(config.get("PLAYTIME_ENABLED", False)),
            games_limit=games[weekday],
            games_left=int(config["PLAYTIME_LEFT_DAY"]),
            games_spent=_games_spent(user),
            time_spent=int(spent)
            if (spent := config.get("TIME_SPENT_BALANCE")) is not None
            else None,
        )

    def adjust_playtime_left(self, user: str, delta_seconds: int) -> None:
        """`timekpra --setplaytimeleft USER +/- N` — the realtime lever used by
        the browser-game charge-back. Negative delta deducts."""
        self._adjust("--setplaytimeleft", "PlayTime", user, delta_seconds)

    def adjust_time_left(self, user: str, delta_seconds: int) -> None:
        """`timekpra --settimeleft USER +/- N`: today's total time, the counter
        that `daily_limits` fills. The allowed hours still apply."""
        self._adjust("--settimeleft", "time", user, delta_seconds)

    def _adjust(self, option: str, what: str, user: str, delta_seconds: int) -> None:
        if delta_seconds == 0:
            return
        _begin_day(user)
        sign = "-" if delta_seconds < 0 else "+"
        _timekpra(f"adjust {what} left", [option, user, sign, str(abs(int(delta_seconds)))])

    def apply(self, changes: list[Change]) -> None:
        """Execute changes in order; abort on the first failure (the order is
        chosen so an interrupted apply leaves the least dangerous state).

        Except for the list of games: its names come from the child's home, so
        a list that timekpr refuses must not keep the limits and the hours
        after it from being set. It still fails the whole apply at the end."""
        games_failed: TimekprError | None = None
        for change in changes:
            what, args = f"apply {change.setting}", list(change.cli_args)
            try:
                _timekpra(what, args)
            except TimekprUnclear:
                raise
            except TimekprError as e:
                if args[0] == "--setplaytimeactivities":
                    logger.error("%s; going on with the other changes", e)
                    games_failed = e
                    continue
                if args[0] != "--setallowedhours":
                    raise
                # A leftover minute in timekpr's memory? See _every_hour.
                _timekpra(f"{what}, clear old minutes", [*args[:3], _every_hour(args[3])])
                _timekpra(what, args)
        if games_failed is not None:
            raise TimekprError(f"{games_failed} (every other change was made)")
