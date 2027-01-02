"""Lesson-time web blocking through Chrome's managed policy.

While a school block is in progress, familymon writes a `URLBlocklist` into
Chrome's machine-wide policy file; outside lessons the key is dropped. Chrome
enforces it inside the browser (its "blocked by your administrator" page),
the file is root-owned so the monitored user can't edit it, and Chrome
watches the directory and reloads policy within seconds — no restart.

Scope mirrors the conflict detector's always-distraction set: messaging,
social, games. `video` is deliberately spared — a lesson may use YouTube —
and streaming video during a lesson is still *flagged*, just not blocked.
Conferencing endpoints a school may use (Meet, Zoom, Teams) are never
blocked, even though the domain table files them under messaging.

Chrome applies the list to navigations only; a tab already open when the
block starts is moved to a block page by the force-installed extension
(familymon/chrome_extension), which needs a few seconds after the file
changes. `lead_minutes` raises the block that many minutes before the lesson
so both have landed by the time it starts. `morning` applies the same block
from the start of the day until the first lesson has ended (on a day without
lessons, until `free_days_until`, or `break_days_until` inside a school
break, where `break_allow_domains` can stay open), so the day starts with
school. A routine the parent switched on by hand (policy/routines.py) goes
before all of this: `school` raises the block now, `free` keeps it down.
Known gaps, by design for now:
native apps (Telegram Desktop, Steam, Sober) are timekpr's domain; the file
only governs Chrome (the only browser on the target — the Firefox snap was
removed).

The reconciler is stateless: desired content is a pure function of
(policy.yaml, schedule, now), compared against what's on disk, written only
on change. A missed tick or reboot self-corrects on the next minute.
"""

import contextlib
import json
import os
import re
import signal
import tempfile
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

import yaml

from familymon.analyze.categories import Category
from familymon.policy.crx import ExtensionRef
from familymon.policy.enforcement import PolicyError
from familymon.policy.programs import GAME, WINDOW, Programs, clean
from familymon.policy.routines import FREE, SCHOOL, Period
from familymon.policy.schedule import Schedule, ScheduleBlock

# Chrome reads every file in this directory (any name), lexically merged.
CHROME_POLICY_DIR = Path("/etc/opt/chrome/policies/managed")
POLICY_FILE_NAME = "familymon.json"

DEFAULT_BLOCK_CATEGORIES: tuple[str, ...] = ("messaging", "social", "games")

# Never blocked, whatever the domain table says: school conferencing, and the
# host that signing in to a Google account passes through, which a blocked
# youtube.com would take along.
NEVER_BLOCK: tuple[str, ...] = (
    "accounts.youtube.com",
    "meet.google.com",
    "teams.microsoft.com",
    "zoom.us",
)

# Always-on base policy: the browser must use the system resolver so a
# future DNS layer (and its query log) sees everything. No behaviour change
# today — Chrome's "automatic" mode never upgrades a LAN router to DoH.
BASE_POLICY: dict = {
    "DnsOverHttpsMode": "off",
    "EncryptedClientHelloEnabled": False,
    # 0 = no DevTools on policy-installed extensions (ours), allowed elsewhere.
    # Pinned so the lesson-block extension cannot be poked at from inside.
    "DeveloperToolsAvailability": 0,
}

# Added while private windows are blocked: Incognito off, Guest profile off.
PRIVATE_WINDOWS_POLICY: dict = {
    "IncognitoModeAvailability": 1,
    "BrowserGuestModeEnabled": False,
}


@dataclass(frozen=True)
class WebBlockConfig:
    enabled: bool = False
    categories: tuple[str, ...] = DEFAULT_BLOCK_CATEGORIES
    extra_domains: tuple[str, ...] = ()
    allow_domains: tuple[str, ...] = ()
    # Close other browsers during a lesson — they would bypass the Chrome policy.
    forbid_other_browsers: bool = True
    # Extra process masks to close during a lesson (games.extra_masks syntax:
    # regex full-matched against "exe cmdline", bare fragments wrapped in .*).
    forbid_apps: tuple[str, ...] = ()
    # Programs that the parent called a game (programs.yaml, not policy.yaml).
    forbid_programs: Programs = field(default_factory=Programs)
    # Private windows (Incognito, Guest) run the URL block but not our
    # tab-closing extension, and an incognito tab opened before the lesson is
    # otherwise invisible to it: "lessons" disables them while a lesson is in
    # progress, "always" at all times, "off" never.
    block_private: str = "lessons"
    # Raise the block this many minutes before each lesson: Chrome reloads the
    # policy file a few seconds after it changes and the extension sweeps open
    # tabs after that, so a block written at the first second of the lesson
    # leaves a chat tab live for a moment. 0 = exactly at the lesson start.
    lead_minutes: int = 0
    # Morning rule: the block set applies from the start of the day until the
    # first lesson of the day has ended. On a day without lessons (weekend,
    # holiday, or a break suspending them) it ends at `morning_free_days_until`
    # (None: no morning block on such days).
    morning: bool = False
    morning_free_days_until: clock_time | None = None
    # On a day without lessons inside a school break (any break in the
    # schedule) the rule ends here instead of `morning_free_days_until`, so a
    # holiday morning can be longer than a term weekend's (None: same value).
    morning_break_days_until: clock_time | None = None
    # Sites that stay open while the rule holds the block on such a break day
    # (never during a lesson, nor on a term weekend).
    morning_break_allow_domains: tuple[str, ...] = ()
    # A break shorter than this between two lessons stays blocked (0 = off).
    min_break_minutes: int = 0


# The synthetic block's subject (what the extension's page and notices say).
MORNING_SUBJECT = "Morning quiet time"
# The same on a school-break day, where the rule may run into the afternoon,
# and for school time switched on by hand.
BREAK_DAY_SUBJECT = "School time"
# The to-do list holds the day in school time.
TODO_SUBJECT = "To-do list"
NO_GAMES_SUBJECT = "No games today"
NO_YOUTUBE_SUBJECT = "No YouTube today"
# Everything the YouTube switch covers, YouTube Music included.
YOUTUBE_DOMAINS: tuple[str, ...] = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "youtubekids.com",
)

PRIVATE_MODES: tuple[str, ...] = ("lessons", "always", "off")

# A longer lead would swallow the break before a lesson.
MAX_LEAD_MINUTES = 30
# Breaks this long or longer are always unblocked.
MAX_BREAK_MINUTES = 60


_MASK_RE = re.compile(r"^([^\[\]]+?)\s*(?:\[([^\[\]]*)\])?$")


def _parse_masks(node: object, what: str) -> tuple[str, ...]:
    if node is None:
        return ()
    if not isinstance(node, list):
        raise PolicyError(f"{what} must be a list: {node!r}")
    out = []
    for item in node:
        m = _MASK_RE.match(str(item).strip())
        if not m or ";" in m.group(1):
            raise PolicyError(f"bad mask in {what} (no ';' or nested '[]'): {item!r}")
        mask = m.group(1).strip()
        if not mask.startswith(".*"):
            mask = f".*{mask}.*"
        try:
            re.compile(mask)
        except re.error as e:
            raise PolicyError(f"bad regex in {what}: {item!r} ({e})") from None
        out.append(mask)
    return tuple(out)


def _str_list(node: object, what: str) -> tuple[str, ...]:
    if node is None:
        return ()
    if isinstance(node, str):
        node = [node]
    if not isinstance(node, list):
        raise PolicyError(f"{what} must be a list of strings: {node!r}")
    out = []
    for item in node:
        if not isinstance(item, str) or not item.strip():
            raise PolicyError(f"{what} entries must be non-empty strings: {item!r}")
        text = item.strip().lower()
        if any(ch.isspace() for ch in text):
            raise PolicyError(f"{what} entry contains whitespace: {item!r}")
        out.append(text)
    return tuple(out)


def _parse_hhmm(value: object, what: str) -> clock_time:
    """'HH:MM' -> time. YAML 1.1 reads an unquoted 10:45 as the base-60
    integer 645, so that form is accepted too."""
    if isinstance(value, bool):
        raise PolicyError(f"{what} must be a time 'HH:MM': {value!r}")
    if isinstance(value, int):
        hours, minutes = divmod(value, 60)
    elif isinstance(value, str) and ":" in value:
        h, _, m = value.strip().partition(":")
        if not (h.isdigit() and m.isdigit()):
            raise PolicyError(f"{what} must be a time 'HH:MM': {value!r}")
        hours, minutes = int(h), int(m)
    else:
        raise PolicyError(f"{what} must be a time 'HH:MM': {value!r}")
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise PolicyError(f"{what} must be a time 'HH:MM': {value!r}")
    return clock_time(hours, minutes)


def _parse_morning(
    node: object,
) -> tuple[bool, clock_time | None, clock_time | None, tuple[str, ...]]:
    if node is None:
        return False, None, None, ()
    if not isinstance(node, dict):
        raise PolicyError(f"web_block.morning must be a mapping: {node!r}")
    enabled = node.get("enabled", True)
    if not isinstance(enabled, bool):
        raise PolicyError(f"web_block.morning.enabled must be true/false: {enabled!r}")
    until = node.get("free_days_until")
    free_until = (
        _parse_hhmm(until, "web_block.morning.free_days_until") if until is not None else None
    )
    on_breaks = node.get("break_days_until")
    break_until = (
        _parse_hhmm(on_breaks, "web_block.morning.break_days_until")
        if on_breaks is not None
        else None
    )
    break_allow = _str_list(
        node.get("break_allow_domains"), "web_block.morning.break_allow_domains"
    )
    return enabled, free_until, break_until, break_allow


def parse_web_block(policy: dict) -> WebBlockConfig:
    """policy.yaml dict -> WebBlockConfig (disabled when the section is absent)."""
    node = policy.get("web_block")
    if node is None:
        return WebBlockConfig()
    if not isinstance(node, dict):
        raise PolicyError(f"web_block must be a mapping: {node!r}")
    enabled = node.get("enabled", False)
    if not isinstance(enabled, bool):
        raise PolicyError(f"web_block.enabled must be true/false: {enabled!r}")
    categories = _str_list(
        node.get("categories", list(DEFAULT_BLOCK_CATEGORIES)), "web_block.categories"
    )
    known = {c.value for c in Category}
    unknown = [c for c in categories if c not in known]
    if unknown:
        raise PolicyError(f"web_block.categories has unknown categor(y/ies): {unknown}")
    forbid = node.get("forbid_other_browsers", True)
    if not isinstance(forbid, bool):
        raise PolicyError(f"web_block.forbid_other_browsers must be true/false: {forbid!r}")
    private = node.get("block_private", "lessons")
    if private is False:  # YAML reads a bare `off` as false
        private = "off"
    if private not in PRIVATE_MODES:
        raise PolicyError(
            f"web_block.block_private must be one of {list(PRIVATE_MODES)}: {private!r}"
        )
    lead = node.get("lead_minutes", 0)
    if isinstance(lead, bool) or not isinstance(lead, int) or not 0 <= lead <= MAX_LEAD_MINUTES:
        raise PolicyError(
            f"web_block.lead_minutes must be a whole number of minutes, "
            f"0-{MAX_LEAD_MINUTES}: {lead!r}"
        )
    min_break = node.get("min_break_minutes", 0)
    if (
        isinstance(min_break, bool)
        or not isinstance(min_break, int)
        or not 0 <= min_break <= MAX_BREAK_MINUTES
    ):
        raise PolicyError(
            f"web_block.min_break_minutes must be a whole number of minutes, "
            f"0-{MAX_BREAK_MINUTES}: {min_break!r}"
        )
    morning, free_until, break_until, break_allow = _parse_morning(node.get("morning"))
    return WebBlockConfig(
        enabled=enabled,
        categories=categories,
        extra_domains=_str_list(node.get("extra_domains"), "web_block.extra_domains"),
        allow_domains=_str_list(node.get("allow_domains"), "web_block.allow_domains"),
        forbid_other_browsers=forbid,
        forbid_apps=_parse_masks(node.get("forbid_apps"), "web_block.forbid_apps"),
        block_private=private,
        lead_minutes=lead,
        morning=morning,
        morning_free_days_until=free_until,
        morning_break_days_until=break_until,
        morning_break_allow_domains=break_allow,
        min_break_minutes=min_break,
    )


def load_domain_table(path: Path) -> dict[str, list[str]]:
    """Raw category -> [domain, ...] mapping from a domains YAML, in file
    order. (The classifier's lookup is first-match and loses duplicates; for
    blocking we want every listed domain of the chosen categories.)"""
    raw = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise PolicyError(f"domain table is not a mapping: {path}")
    table: dict[str, list[str]] = {}
    for cat, domains in raw.items():
        table[str(cat)] = [
            str(d).strip().lower().rstrip(".") for d in (domains or []) if str(d).strip()
        ]
    return table


def _under(host: str, domains: Sequence[str]) -> bool:
    return any(host == d or host.endswith(f".{d}") for d in domains)


def build_blocklist(
    cfg: WebBlockConfig,
    table: dict[str, list[str]],
    also_allow: Sequence[str] = (),
    also_block: Sequence[str] = (),
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(blocked, allowed) Chrome URL patterns. A bare host pattern covers the
    host and all its subdomains, which is exactly how the domain table is
    written. Sorted + deduplicated so the on-disk document is stable.

    `also_allow` opens further hosts with their subdomains. Listed subdomains
    are dropped from the block set too: Chrome lets the more specific pattern
    win, so an allowed parent alone would not open them. `also_block` wins over
    `allow_domains`: the parent blocked it by hand."""
    opened = {a for a in {*cfg.allow_domains, *also_allow} if not _under(a, also_block)}
    allowed = sorted(opened | set(NEVER_BLOCK))
    exempt = set(allowed)
    blocked: set[str] = set()
    for cat in cfg.categories:
        blocked.update(table.get(cat, []))
    blocked.update(cfg.extra_domains)
    blocked -= exempt
    blocked = {d for d in blocked if not any(d.endswith(f".{a}") for a in also_allow)}
    blocked.update(also_block)
    return tuple(sorted(blocked)), tuple(allowed)


def blocks_youtube(document: dict) -> bool:
    """Does Chrome with this policy block YouTube's own page?"""
    return blocks_host(document, "www.youtube.com")


def blocks_host(document: dict, name: str) -> bool:
    """As Chrome decides it: the longest pattern that covers the host wins, and a
    tie allows."""

    def longest(key: str) -> int:
        """-1 for none, 0 for "*"."""
        found = [-1]
        for pattern in document.get(key) or ():
            host, _, path = pattern.rpartition("://")[2].partition("/")
            host = host.lstrip(".")
            if not path.strip("*") and (host == "*" or _under(name, (host,))):
                found.append(0 if host == "*" else len(host))
        return max(found)

    return longest("URLBlocklist") > longest("URLAllowlist")


def chrome_policy_document(
    blocked: Sequence[str],
    allowed: Sequence[str],
    *,
    extension: ExtensionRef | None = None,
    block: ScheduleBlock | None = None,
    private_windows: bool = False,
    upcoming: bool = False,
    reason: str = "",
    no_youtube: bool = False,
    todo: bool = False,
) -> dict:
    """The JSON Chrome loads. Without `blocked` only the base policy remains —
    dropping the key is how a policy is unset.

    With a packaged extension the document also force-installs it and hands
    it the same block set through `3rdparty` (its managed storage), so tabs
    that were already open when the lesson started get closed too.
    URLBlocklist alone only stops *new* navigations. `upcoming` means the
    block is up ahead of the lesson (`lead_minutes`); the extension's page
    then says when the lesson starts instead of calling it in progress.
    `reason` is set when there is no lesson block and only what the parent
    switched off for the day is blocked: "games", "youtube" or "games youtube".
    `no_youtube`: the parent blocked YouTube for the day, lesson or not, so its
    page must not promise it back after the lesson.
    `todo`: the to-do list alone holds `block`; it has no time at which it ends.
    """
    doc = dict(BASE_POLICY)
    if private_windows:
        doc.update(PRIVATE_WINDOWS_POLICY)
    if blocked:
        doc["URLBlocklist"] = list(blocked)
        if allowed:
            doc["URLAllowlist"] = list(allowed)
    if extension is not None:
        doc["ExtensionInstallForcelist"] = [extension.forcelist_entry]
        doc["3rdparty"] = {
            "extensions": {
                extension.id: {
                    "active": bool(blocked),
                    "blocked": list(blocked),
                    "allowed": list(allowed) if blocked else [],
                    "subject": block.subject if block is not None else "",
                    "until": f"{block.end:%H:%M}" if block is not None and not todo else "",
                    "starts": f"{block.start:%H:%M}" if upcoming and block is not None else "",
                    **({"reason": reason} if reason else {}),
                    **({"no_youtube": True} if no_youtube else {}),
                    **({"todo": True} if todo else {}),
                }
            }
        }
    return doc


@dataclass(frozen=True)
class WebBlockPlan:
    # The lesson in progress, or the one about to start (None outside both).
    block: ScheduleBlock | None
    # Desired file content; None means "our file must not exist" (disabled).
    document: dict | None
    blocked: tuple[str, ...] = ()
    # The packaged tab-closing extension, when the install shipped one.
    extension: ExtensionRef | None = None
    # True while the block is up ahead of the lesson (`lead_minutes`).
    upcoming: bool = False
    # True while the morning rule holds the block (`block` is then synthetic).
    morning: bool = False
    # True while a break too short to unblock (`min_break_minutes`) holds it;
    # `block` is then the next lesson and `upcoming` is also true.
    short_break: bool = False
    # The manual routine that decided this plan: `school` holds the block
    # (`block` is synthetic unless a lesson is on), `free` keeps it down.
    manual: Period | None = None
    # Games are off for the day: game sites are in `blocked`, lesson or not.
    no_games: bool = False
    # YouTube switched by hand for the day: "block", "allow" or None.
    youtube: str | None = None
    # True while nothing but the unfinished to-do list holds the block.
    todo: bool = False

    @property
    def by_hand(self) -> tuple[str, ...]:
        """What the parent switched off for the day, lesson or not."""
        return (("games",) if self.no_games else ()) + (
            ("youtube",) if self.youtube == "block" else ()
        )


def lessons_today(schedule: Schedule, now: datetime) -> list[ScheduleBlock]:
    """Today's `school` blocks in start order, minus any a break suspends."""
    return sorted(
        (
            b
            for b in schedule.blocks
            if b.category == "school"
            and b.day_index == now.weekday()
            and schedule.suspended(b, now) is None
        ),
        key=lambda b: b.start,
    )


def is_break_day(schedule: Schedule, now: datetime) -> bool:
    """A day inside a school break that has no lessons left on it."""
    return schedule.break_on(now) is not None and not lessons_today(schedule, now)


def morning_block(
    schedule: Schedule,
    now: datetime,
    free_days_until: clock_time | None,
    break_days_until: clock_time | None = None,
) -> ScheduleBlock | None:
    """The synthetic block of the morning rule, or None once it has ended.

    On a day with lessons it runs from midnight to the end of the first one;
    lessons suspended by a break do not count, so a holiday is a free day. On
    a free day it runs until `free_days_until` (None: no morning block), or
    until `break_days_until` when one is set and a break covers the day.
    """
    lessons = lessons_today(schedule, now)
    break_day = is_break_day(schedule, now)
    if lessons:
        end: clock_time | None = lessons[0].end
    elif break_days_until is not None and break_day:
        end = break_days_until
    else:
        end = free_days_until
    if end is None or now.time() >= end:
        return None
    subject = BREAK_DAY_SUBJECT if break_day else MORNING_SUBJECT
    return ScheduleBlock(now.strftime("%A"), clock_time(0, 0), end, subject, category="school")


def manual_school_block(period: Period) -> ScheduleBlock:
    """The synthetic block of a school routine switched on by hand."""
    end = clock_time(23, 59) if period.rest_of_day else period.end.time()
    return ScheduleBlock(
        period.start.strftime("%A"),
        period.start.time(),
        end,
        BREAK_DAY_SUBJECT,
        category="school",
    )


def todo_block(now: datetime) -> ScheduleBlock:
    """The synthetic block of an unfinished to-do list: the whole day."""
    return ScheduleBlock(
        now.strftime("%A"), clock_time(0, 0), clock_time(23, 59), TODO_SUBJECT, category="school"
    )


def upcoming_block(
    schedule: Schedule, now: datetime, lead_minutes: int, min_break_minutes: int
) -> tuple[ScheduleBlock | None, bool]:
    """The next lesson of today when the block should already be up for it:
    within `lead_minutes` of its start, or when the break since the previous
    lesson is shorter than `min_break_minutes`. Returns (block, short_break)."""
    lessons = lessons_today(schedule, now)
    t = now.time()
    nxt = next((b for b in lessons if b.start > t), None)
    if nxt is None:
        return None, False
    start = datetime.combine(now.date(), nxt.start)
    if lead_minutes and start - now <= timedelta(minutes=lead_minutes):
        return nxt, False
    prev = max((b for b in lessons if b.end <= t), key=lambda b: b.end, default=None)
    if prev is not None and min_break_minutes:
        gap = start - datetime.combine(now.date(), prev.end)
        if gap < timedelta(minutes=min_break_minutes):
            return nxt, True
    return None, False


def plan_web_block(
    cfg: WebBlockConfig,
    schedule: Schedule | None,
    now: datetime,
    table: dict[str, list[str]],
    *,
    extension: ExtensionRef | None = None,
    routine: Period | None = None,
    no_games: bool = False,
    no_private: bool = False,
    youtube: str | None = None,
    todo: bool = False,
) -> WebBlockPlan:
    """`todo`: the to-do list of the day is unfinished. It holds the block when
    nothing else does, on any day; free time switched on by hand lifts it."""
    if not cfg.enabled:
        return WebBlockPlan(block=None, document=None)
    manual = routine if routine is not None and routine.routine in (SCHOOL, FREE) else None
    lifted = manual is not None and manual.routine == FREE
    if lifted:
        schedule = None  # nothing on the timetable counts, lead window included
    block = schedule.block_at(now, category="school") if schedule is not None else None
    upcoming = morning = short_break = False
    forced = False
    if block is None and manual is not None and not lifted:
        block = manual_school_block(manual)
        forced = True
    if block is None and schedule is not None and cfg.morning:
        block = morning_block(
            schedule, now, cfg.morning_free_days_until, cfg.morning_break_days_until
        )
        morning = block is not None
    if block is None and schedule is not None and (cfg.lead_minutes or cfg.min_break_minutes):
        block, short_break = upcoming_block(schedule, now, cfg.lead_minutes, cfg.min_break_minutes)
        upcoming = block is not None
    todo = todo and block is None and not lifted
    if todo:
        block = todo_block(now)
    break_allow = (
        cfg.morning_break_allow_domains
        if (morning or forced or todo) and schedule is not None and is_break_day(schedule, now)
        else ()
    )
    by_hand = no_games or youtube == "block"
    if by_hand and block is None:
        cfg = replace(cfg, categories=(), extra_domains=())  # nothing but what is switched off
    if no_games:
        cfg = replace(cfg, categories=tuple(dict.fromkeys((*cfg.categories, "games"))))
    blocked, allowed = build_blocklist(
        cfg,
        table,
        (*break_allow, *(YOUTUBE_DOMAINS if youtube == "allow" else ())),
        YOUTUBE_DOMAINS if youtube == "block" else (),
    )
    private = cfg.block_private == "always" or (
        # `no_private`: games are off or about to be. The extension that closes
        # open tabs does not run in private windows.
        cfg.block_private == "lessons" and (block is not None or by_hand or no_private)
    )
    if block is None:
        plan = WebBlockPlan(
            block=None,
            document=None,
            blocked=blocked,
            extension=extension,
            manual=manual,
            no_games=no_games,
            youtube=youtube,
        )
        return replace(
            plan,
            document=chrome_policy_document(
                blocked if by_hand else (),
                allowed if by_hand else (),
                extension=extension,
                private_windows=private,
                reason=" ".join(plan.by_hand),
                no_youtube=youtube == "block",
            ),
        )
    return WebBlockPlan(
        block=block,
        manual=manual,
        upcoming=upcoming,
        morning=morning,
        short_break=short_break,
        document=chrome_policy_document(
            blocked,
            allowed,
            extension=extension,
            block=block,
            private_windows=private,
            upcoming=upcoming,
            no_youtube=youtube == "block",
            todo=todo,
        ),
        blocked=blocked,
        extension=extension,
        no_games=no_games,
        youtube=youtube,
        todo=todo,
    )


def describe_extension(extension: ExtensionRef | None) -> str:
    if extension is None:
        return "open-tab closer: not packaged (this build ships no Chrome extension)"
    return (
        f"open-tab closer: extension {extension.id} v{extension.version} via {extension.update_url}"
    )


def read_document(path: Path) -> dict | None:
    """Current on-disk document, or None when missing/unreadable/not JSON."""
    try:
        loaded = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    return loaded if isinstance(loaded, dict) else None


def reconcile(path: Path, document: dict | None) -> bool:
    """Make `path` hold `document` (or not exist). Returns True if anything
    changed on disk.

    The temp file is written *outside* the managed dir (its parent) and
    renamed in: Chrome loads every file in that directory, so a half-written
    sibling could be picked up as policy.
    """
    current = read_document(path)
    if document is None:
        if path.exists():
            path.unlink(missing_ok=True)
            return True
        return False
    if current == document:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own: a button on the dashboard can meet the timer's run.
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def _until(period: Period) -> str:
    return "the end of the day" if period.rest_of_day else f"{period.end:%H:%M}"


def describe(plan: WebBlockPlan) -> str:
    text = _describe(plan)
    if plan.document is not None and plan.youtube == "allow":
        return f"{text}; YouTube allowed for today by hand"
    if plan.block is not None and plan.youtube == "block":
        return f"{text}; YouTube blocked for today by hand"
    return text


def _describe(plan: WebBlockPlan) -> str:
    if plan.document is None:
        return "web_block disabled — Chrome policy file removed if present"
    if plan.block is None and plan.by_hand:
        what = {
            ("games",): "no games today",
            ("youtube",): "no YouTube today",
        }.get(plan.by_hand, "no games and no YouTube today")
        sites = "game site(s)" if plan.by_hand == ("games",) else "site(s)"
        return f"{what}, by hand — {len(plan.blocked)} {sites} blocked in Chrome"
    if plan.block is None and plan.manual is not None:
        return (
            f"free time switched on by hand until {_until(plan.manual)} \u2014 "
            f"{len(plan.blocked)} domain(s) unblocked"
        )
    if plan.block is None:
        return f"no lesson in progress — {len(plan.blocked)} domain(s) unblocked"
    b = plan.block
    if plan.todo:
        return (
            "school time until the to-do list is approved \u2014 "
            f"{len(plan.blocked)} domain(s) blocked in Chrome"
        )
    if plan.manual is not None:
        return (
            f"school time switched on by hand until {_until(plan.manual)} \u2014 "
            f"{len(plan.blocked)} domain(s) blocked in Chrome"
        )
    if plan.morning:
        return (
            f"{b.subject.lower()} until {b.end:%H:%M} \u2014 "
            f"{len(plan.blocked)} domain(s) blocked in Chrome"
        )
    if plan.short_break:
        phase = f"short break, lesson starts at {b.start:%H:%M}"
    elif plan.upcoming:
        phase = f"lesson starts at {b.start:%H:%M}"
    else:
        phase = "lesson in progress"
    return (
        f"{phase}: {b.subject} {b.start:%H:%M}\u2013{b.end:%H:%M} \u2014 "
        f"{len(plan.blocked)} domain(s) blocked in Chrome"
    )


def domains_preview(domains: Iterable[str], limit: int = 12) -> str:
    items = list(domains)
    head = ", ".join(items[:limit])
    return head + (f", … (+{len(items) - limit})" if len(items) > limit else "")


# ---------------------------------------------------------------------------
# Other browsers / forbidden apps during a lesson.
#
# The Chrome policy only governs Chrome; any other browser would walk around
# it. timekpr can't express "not during lessons" (PlayTime masks carry day
# budgets, no time-of-day windows, and share the game budget), so the same
# per-minute tick closes them itself: every process of the monitored user
# whose exe path has a path component naming a known browser (deb, snap,
# AppImage and tarball forms all keep the name in the path), or whose
# FLATPAK_ID is a known browser, or that matches a parent-supplied mask.
# Chrome is never on the list. Matching is by path *component* (exact or
# followed by - . _), not substring: "zenity" is not "zen", "cooperation"
# is not "opera".
# ---------------------------------------------------------------------------

DEFAULT_FORBIDDEN_BROWSERS: tuple[str, ...] = (
    "firefox",
    "librewolf",
    "waterfox",
    "floorp",
    "palemoon",
    "seamonkey",
    "basilisk",
    "mullvad-browser",
    "tor-browser",
    "zen-browser",
    "zen_browser",
    "chromium",
    "brave",
    "vivaldi",
    "opera",
    "msedge",
    "microsoft-edge",
    "thorium",
    "epiphany",
    "falkon",
    "konqueror",
    "qutebrowser",
    "midori",
    "otter-browser",
)

DEFAULT_FORBIDDEN_FLATPAKS: tuple[str, ...] = (
    "org.mozilla.firefox",
    "io.gitlab.librewolf-community",
    "one.ablaze.floorp",
    "app.zen_browser.zen",
    "net.mullvad.mullvadbrowser",
    "org.torproject.torbrowser-launcher",
    "org.chromium.chromium",
    "com.github.eloston.ungoogledchromium",
    "io.github.ungoogled_software.ungoogled_chromium",
    "com.brave.browser",
    "com.vivaldi.vivaldi",
    "com.opera.opera",
    "com.microsoft.edge",
    "org.gnome.epiphany",
    "org.kde.falkon",
    "org.kde.konqueror",
    "org.qutebrowser.qutebrowser",
)


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    uid: int
    exe: str  # resolved executable path
    cmdline: str  # arguments, space-joined
    flatpak_id: str | None = None  # FLATPAK_ID from the environment, if sandboxed
    # Its own file as the parent's answers name it (capture/programs.py).
    program: str | None = None


def _component_hit(exe: str, names: Sequence[str]) -> str | None:
    for comp in (c.lower() for c in exe.split("/") if c):
        for name in names:
            if comp == name or comp.startswith((f"{name}-", f"{name}.", f"{name}_")):
                return name
    return None


def compile_masks(cfg: WebBlockConfig) -> list[re.Pattern]:
    return [re.compile(m, re.IGNORECASE | re.DOTALL) for m in cfg.forbid_apps]


# Chrome itself is never a forbidden browser, but launched with any of these
# switches it runs without the force-installed tab closer (verified on the
# target: no extension loads under --disable-extensions). Such a Chrome is
# closed during lessons like any other bypass.
CHROME_BYPASS_SWITCHES: tuple[str, ...] = ("--disable-extensions",)
CHROME_BYPASS_RULE = "chrome (extensions disabled)"


def _chrome_bypass(proc: ProcessInfo) -> str | None:
    if _component_hit(proc.exe, ("chrome", "google-chrome")) is None:
        return None
    for arg in proc.cmdline.split():
        if any(arg.startswith(sw) for sw in CHROME_BYPASS_SWITCHES):
            return CHROME_BYPASS_RULE
    return None


_PROGRAM_RULE = "program:"


def forbidden_rule(
    proc: ProcessInfo, cfg: WebBlockConfig, patterns: Sequence[re.Pattern]
) -> str | None:
    """The rule that forbids this process during a lesson, or None."""
    bypass = _chrome_bypass(proc)
    if bypass:
        return bypass
    if cfg.forbid_other_browsers:
        if proc.flatpak_id and proc.flatpak_id.lower() in DEFAULT_FORBIDDEN_FLATPAKS:
            return proc.flatpak_id
        hit = _component_hit(proc.exe, DEFAULT_FORBIDDEN_BROWSERS)
        if hit:
            return hit
    # A name for a window without a file fits no process.
    file = proc.exe if (proc.program or WINDOW).startswith(WINDOW) else proc.program
    _, answer = cfg.forbid_programs.judge(clean(file), clean(proc.exe))
    if answer is not None and answer.verdict == GAME and answer.close_in_school:
        return f"{_PROGRAM_RULE}{answer.label}"
    hay = f"{proc.exe} {proc.cmdline}"
    for pat in patterns:
        if pat.fullmatch(hay):
            return pat.pattern
    return None


def process_uid(status: bytes) -> int | None:
    """The real uid from /proc/PID/status. The first line holds the process's
    name, which the child chooses: any bytes but a newline, so neither text
    decoding nor splitting at a carriage return is safe. (The owner of
    /proc/PID will not do: a process can make that root.)"""
    for line in status.split(b"\n")[1:]:
        if line.startswith(b"Uid:"):
            fields = line.split()
            return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else None
    return None


def scan_processes(
    uid: int, proc_root: Path = Path("/proc"), *, programs: bool = False
) -> list[ProcessInfo]:
    """Live processes of `uid` (ours excluded). Unreadable entries are skipped.
    `programs`: also work out which script or AppImage each one is."""
    from familymon.capture.programs import identify

    out: list[ProcessInfo] = []
    me = os.getpid()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            puid = process_uid((entry / "status").read_bytes())
        except OSError:
            continue
        if puid != uid:
            continue
        try:
            # Printable whatever the path holds: it goes into logs and events.
            link = os.fsencode((entry / "exe").readlink())
            exe = link.decode("utf-8", "replace").removesuffix(" (deleted)")
        except OSError:
            continue  # kernel thread, zombie, or not ours to see
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            raw = b""
        cmdline = raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
        flatpak_id = None
        try:
            for item in (entry / "environ").read_bytes().split(b"\0"):
                if item.startswith(b"FLATPAK_ID="):
                    flatpak_id = item[len(b"FLATPAK_ID=") :].decode("utf-8", "replace")
                    break
        except OSError:
            pass
        pid = int(entry.name)
        program = identify(None, pid, uid, proc=proc_root).identity if programs else None
        out.append(ProcessInfo(int(entry.name), puid, exe, cmdline, flatpak_id, program))
    return out


def _alive(pid: int, proc_root: Path) -> bool:
    try:
        stat = (proc_root / str(pid) / "stat").read_bytes()
    except OSError:
        return False
    # "pid (comm) S ..." — comm is any bytes at all; state follows the last ')'.
    return not stat.rpartition(b")")[2].lstrip().startswith(b"Z")


@dataclass(frozen=True)
class Closed:
    pid: int
    exe: str
    rule: str
    forced: bool = False  # survived SIGTERM, got SIGKILL

    @property
    def name(self) -> str:
        """What the child and the parent read: "discord", never the pattern."""
        if self.rule.startswith(_PROGRAM_RULE):
            return self.rule.removeprefix(_PROGRAM_RULE)
        if self.rule.startswith(".*"):  # a mask from forbid_apps (_parse_masks)
            plain = self.rule.removeprefix(".*").removesuffix(".*")
            plain = re.sub(r"\\([^\w\s])", r"\1", plain)
            if not re.fullmatch(r"\w[\w .-]*", plain):  # a real pattern
                return Path(self.exe).name or plain
            flatpak = re.fullmatch(r"(?:org|com|net|io|app|dev|de)(?:\.[A-Za-z_][\w-]*)+", plain)
            return plain.split(".")[-1] if flatpak and plain.count(".") >= 2 else plain
        return self.rule.split(".")[-1] if "." in self.rule and " " not in self.rule else self.rule


def close_forbidden(
    procs: Sequence[ProcessInfo],
    cfg: WebBlockConfig,
    patterns: Sequence[re.Pattern],
    *,
    kill: bool = True,
    grace_seconds: float = 3.0,
    proc_root: Path = Path("/proc"),
) -> list[Closed]:
    """Terminate every forbidden process (SIGTERM, then SIGKILL after the
    grace period). With kill=False just report what would be closed."""
    hits = [(p, rule) for p in procs if (rule := forbidden_rule(p, cfg, patterns))]
    if not hits or not kill:
        return [Closed(p.pid, p.exe, rule) for p, rule in hits]
    for p, _ in hits:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(p.pid, signal.SIGTERM)
    deadline = time.monotonic() + grace_seconds
    survivors = {p.pid for p, _ in hits}
    while survivors and time.monotonic() < deadline:
        survivors = {pid for pid in survivors if _alive(pid, proc_root)}
        if survivors:
            time.sleep(0.2)
    for pid in survivors:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    return [Closed(p.pid, p.exe, rule, forced=p.pid in survivors) for p, rule in hits]
