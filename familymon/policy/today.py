"""Today's limits as timekpr has them, for the dashboard and the app.

The dashboard runs unprivileged and may not ask timekpr itself: membership in
timekpr's group would let it change limits too. So root writes the few figures
it needs to `limits.json` once a minute (`familymonctl enforce web-block`) and
after every extra time given, and the dashboard reads them.
"""

import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from familymon.policy.enforcement import _UNLIMITED_SECONDS, HourWindow

# Older figures are not shown: the minute tick is not running.
MAX_AGE = timedelta(minutes=3)


@dataclass(frozen=True)
class TodayInfo:
    """One user's day, from timekpr's `getUserInformation`."""

    hours: tuple[HourWindow, ...]
    daily_limit: int
    time_left: int
    games_enabled: bool
    games_limit: int
    games_left: int  # never below 0
    # What `games_left` is counted from: above the limit after a late charge,
    # below 0 after extra minutes. None: timekpr's file could not be read.
    games_spent: int | None = None
    # What counts against `daily_limit`. `time_left` cannot say whether that is
    # used up: it is 0 as soon as the allowed hours are over, too.
    time_spent: int | None = None


def clock(minutes: int) -> str:
    """Minutes after midnight as HH:MM; the end of the day is 24:00."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def minutes_open(hours: tuple[HourWindow, ...]) -> set[int]:
    """Every minute of the day that is allowed."""
    return {m for w in hours for m in range(w.hour * 60 + w.start_min, w.hour * 60 + w.end_min + 1)}


def open_until(hours: tuple[HourWindow, ...], at: time) -> int | None:
    """The minute of the day at which the allowed hours that hold `at` end
    (1440 at midnight), or None when `at` is not allowed."""
    minute = at.hour * 60 + at.minute
    first = minute
    allowed = minutes_open(hours)
    while minute in allowed:
        minute += 1
    return minute if minute > first else None


def closing_minute(hours: tuple[HourWindow, ...]) -> int:
    """The minute of the day after which nothing is allowed any more."""
    return max(minutes_open(hours), default=-1) + 1


def stays_closed(info: TodayInfo, now: datetime, rules: tuple[HourWindow, ...]) -> str | None:
    """Why the laptop is closed whatever routine is on or ends: "time" (today's
    total is used up), "today" (the hours are over; only a later closing time
    helps) or "hours" (it opens by itself later today). `rules` are the hours
    without a bedtime or a break by hand, which school and free time do end."""
    if info.time_spent is not None and info.time_spent >= info.daily_limit:
        return "time"
    if open_until(info.hours, now.time()) or open_until(rules, now.time()):
        return None
    minute = now.hour * 60 + now.minute
    return "hours" if any(m > minute for m in minutes_open(rules)) else "today"


def document(
    info: TodayInfo,
    now: datetime,
    extended_until: str | None,
    rules: tuple[HourWindow, ...] | None = None,
) -> dict[str, Any]:
    end = open_until(info.hours, now.time())
    games = info.games_enabled and info.games_limit < _UNLIMITED_SECONDS
    limited = info.daily_limit < _UNLIMITED_SECONDS
    return {
        "at": now.isoformat(timespec="seconds"),
        "games_limited": info.games_enabled,  # also on a day without a limit
        "games_left_seconds": max(info.games_left, 0) if games else None,
        "games_limit_seconds": info.games_limit if games else None,
        "time_left_seconds": max(info.time_left, 0) if limited else None,
        "open_now": end is not None,
        "open_until": clock(end) if end is not None else None,
        "stays_closed": stays_closed(info, now, info.hours if rules is None else rules),
        "extended_until": extended_until,
    }


def write(path: Path, doc: dict[str, Any]) -> None:
    from familymon.storage.perms import secure

    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(doc))
    secure(tmp, shared=True)
    tmp.replace(path)


def read(path: Path, now: datetime) -> dict[str, Any] | None:
    """The document, or None when there is none that still holds."""
    try:
        doc = json.loads(path.read_text())
        at = datetime.fromisoformat(doc["at"])
        fresh = at.date() == now.date() and abs(now - at) <= MAX_AGE
    except OSError, ValueError, KeyError, TypeError:
        return None
    return doc if fresh else None
