"""Extra time for today from the dashboard and the app: more game time, a
later closing time, and the figures the dashboard shows about them."""

import functools
import json
import os
import threading
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pytest
from click.testing import CliRunner

from familymon import ops
from familymon.cli import main
from familymon.dashboard import app as app_module
from familymon.policy import today
from familymon.policy.enforcement import HourWindow, plan_changes, whole_hours
from familymon.policy.grants import GrantStore
from familymon.policy.routines import EXTRA_GAMES_MAX, take_requests, write_request
from familymon.policy.timekpr_admin import TimekprError, TimekprUnclear
from familymon.policy.today import TodayInfo, open_until
from tests.test_dashboard import _seed, sessions  # noqa: F401
from tests.test_dashboard_control import AUTH, ORIGIN, _client
from tests.test_ops import EXAMPLE
from tests.test_routines import Timekpr, _live, _mon, _store, state  # noqa: F401

OTHER_SCHEME = (
    ORIGIN["Origin"].replace("https:", "x:").replace("http:", "https:").replace("x:", "http:")
)
JSON = {**ORIGIN, "Accept": "application/json"}


class Kpr(Timekpr):
    """The fake daemon, with counters."""

    games_left = 600

    def adjust_playtime_left(self, user, delta):
        super().adjust_playtime_left(user, delta)
        self.games_left += delta

    def get_today(self, user, weekday):
        return TodayInfo(
            hours=self.live.allowed_hours[weekday],
            daily_limit=self.live.daily_limits[weekday],
            time_left=3000,
            games_enabled=True,
            games_limit=5400,
            games_left=self.games_left,
            games_spent=5400 - self.games_left,
        )


@pytest.fixture
def kpr(state):  # noqa: F811
    return Kpr(_live(ops.desired_settings(_mon(12))))


def _closes(kpr, day=0) -> str:
    return today.clock(today.closing_minute(kpr.live.allowed_hours[day]))


# ---- a later closing time ------------------------------------------------------


def test_every_closing_time_opens_exactly_until_then(state, kpr, monkeypatch):  # noqa: F811
    """From every quarter of an hour of the day, for every end after it."""
    # Reading the YAML again thousands of times is what would take long.
    monkeypatch.setattr(ops, "load_policy", functools.cache(ops.load_policy))
    monkeypatch.setattr(ops, "_policy_user", lambda: "kid")
    normal = today.closing_minute(kpr.live.allowed_hours[0])
    first = kpr.live.allowed_hours[0][0].hour * 60
    before = kpr.live
    store = GrantStore(state / "grants.json")
    told = []
    for start in range(0, 1440, 15):
        for end in sorted({*range(start + 5, 1441, 35), normal, 1440}):
            kpr.live = before
            store.restore([])
            now = _mon(*divmod(start, 60), 20)
            what = (today.clock(start), today.clock(end))
            until = today.clock(end % 1440)
            try:
                ops.extra_until(until, transport=kpr, now=now, tell=lambda *a: told.append(a))
            except ops.OpsError as e:
                assert end < normal or end <= start + ops.BEDTIME_NOTICE_MINUTES, (what, e)
                assert kpr.live == before and store._load() == [], what
                continue
            assert end >= normal, what
            is_open = {
                m
                for w in kpr.live.allowed_hours[0]
                for m in range(w.hour * 60 + w.start_min, w.hour * 60 + w.end_min + 1)
            }
            assert is_open == {*range(first, normal), *range(max(normal, start), end)}, what
            # The hourly reconciler agrees with it.
            assert plan_changes(ops.desired_settings(now), kpr.live) == [], what
    assert told[-1][1:] == ("Closing time", "The laptop is open until 24:00 today.")


def test_a_wrong_time_can_be_put_right(state, kpr):  # noqa: F811
    normal = _closes(kpr)
    ops.extra_until("23:45", transport=kpr, now=_mon(20))
    assert _closes(kpr) == "23:45"
    r = ops.extra_until("22:30", transport=kpr, now=_mon(20, 1))
    assert _closes(kpr) == "22:30" and r["open_until"] == "22:30" and r["normal"] == normal
    ops.extra_until(normal, transport=kpr, now=_mon(20, 2))
    assert _closes(kpr) == normal and GrantStore(state / "grants.json")._load() == []


def test_hours_given_on_the_command_line_stay(state, kpr):  # noqa: F811
    ops.grant("kid", until="22:14", transport=kpr, now=_mon(20))
    ops.extra_until("23:00", transport=kpr, now=_mon(20, 1))
    with pytest.raises(ops.OpsError, match="open until 22:15"):
        ops.extra_until("21:30", transport=kpr, now=_mon(20, 2))
    assert _closes(kpr) == "23:00"  # the refusal took nothing back
    ops.extra_until("22:15", transport=kpr, now=_mon(20, 3))
    assert _closes(kpr) == "22:15"
    assert [g.note for g in GrantStore(state / "grants.json")._load()] == [""]


def test_a_shorter_evening_never_cuts_at_once(state, kpr):  # noqa: F811
    ops.extra_until("23:45", transport=kpr, now=_mon(20))
    for until in ("22:31", "22:32"):
        with pytest.raises(ops.OpsError, match="only a moment away"):
            ops.extra_until(until, transport=kpr, now=_mon(22, 30, 10))
    assert _closes(kpr) == "23:45"
    ops.extra_until("22:33", transport=kpr, now=_mon(22, 30, 10))
    assert _closes(kpr) == "22:33"


def test_not_during_a_lock_by_hand(state, kpr):  # noqa: F811
    ops.routine_start("break", transport=kpr, now=_mon(18))
    with pytest.raises(ops.OpsError, match="break is on; end it first"):
        ops.extra_until("23:00", transport=kpr, now=_mon(18, 5))


def test_a_failed_closing_time_is_not_kept(state, kpr):  # noqa: F811
    ops.extra_until("22:30", transport=kpr, now=_mon(20))
    before = GrantStore(state / "grants.json")._load()

    def broken(changes):
        raise RuntimeError("no D-Bus")

    good, kpr.apply = kpr.apply, broken
    with pytest.raises(ops.OpsError, match="did not take the change"):
        ops.extra_until("23:30", transport=kpr, now=_mon(20, 1))
    assert GrantStore(state / "grants.json")._load() == before

    kpr.apply = good
    assert _closes(kpr) == "22:30"


def test_a_late_answer_is_looked_up(state, kpr):  # noqa: F811
    """timekpr took the change and only the answer got lost: also after the
    normal closing time, when nothing could be put back under a live session."""
    for now in (_mon(20), _mon(22, 30)):
        kpr.live = _live(ops.desired_settings(_mon(12)))
        good, told = Kpr.apply, []

        def late(changes, good=good):
            good(kpr, changes)
            raise TimekprUnclear("no answer")

        kpr.apply = late
        ops.extra_until("23:30", transport=kpr, now=now, tell=lambda *a, t=told: t.append(a))
        assert _closes(kpr) == "23:30" and "23:30" in told[0][2]
        [g] = GrantStore(state / "grants.json")._load()
        assert g.end == "23:29"
        GrantStore(state / "grants.json").restore([])


def test_no_answer_at_all_is_said_so(state, kpr):  # noqa: F811
    good = kpr.get_live_state
    asked = []

    def once(user):
        asked.append(1)
        if len(asked) > 1:
            raise TimeoutError
        return good(user)

    def broken(changes):
        raise TimekprUnclear("no answer")

    kpr.get_live_state, kpr.apply = once, broken
    with pytest.raises(ops.OpsError, match="look at the closing time"):
        ops.extra_until("23:30", transport=kpr, now=_mon(20))
    assert GrantStore(state / "grants.json")._load() == []


def test_a_failure_applies_nothing_else(state, kpr):  # noqa: F811
    """A shorter day that waits for the reconciler must not come in this way:
    it would lock the laptop without a notice."""
    ops.policy_write(EXAMPLE.replace("{start: 7, end: 21}", "{start: 7, end: 19}"))
    before = kpr.live

    def once(changes):
        del kpr.apply
        raise TimekprError("no D-Bus")

    kpr.apply = once
    with pytest.raises(ops.OpsError, match="closing time stays"):
        ops.extra_until("23:00", transport=kpr, now=_mon(19, 58, 50))
    assert kpr.live == before


def test_the_child_is_told_the_real_closing_time(state, kpr):  # noqa: F811
    ops.grant("kid", from_="22:45", until="23:14", transport=kpr, now=_mon(20))
    told = []
    r = ops.extra_until("22:15", transport=kpr, now=_mon(20, 1), tell=lambda *a: told.append(a))
    # timekpr holds one range per hour, so 22:00-22:15 and 22:45-23:00 join.
    real = open_until(kpr.live.allowed_hours[0], time(20, 1))
    assert r["open_until"] == today.clock(real) == "23:15" and "23:15" in told[0][2]


def test_the_night_stays_closed(state, kpr):  # noqa: F811
    ops.grant("kid", until="00:29", transport=kpr, now=_mon(0, 5))
    night = kpr.live
    ops.extra_until("22:30", transport=kpr, now=_mon(0, 10))
    hours = kpr.live.allowed_hours[0]
    assert open_until(hours, time(0, 10)) == 30 and open_until(hours, time(3)) is None
    assert open_until(hours, time(7)) == 22 * 60 + 30
    kpr.live = night
    ops.extra_until("22:00", transport=kpr, now=_mon(0, 10))
    assert kpr.live == night
    # A little longer now is something else.
    ops.extra_until("01:30", transport=kpr, now=_mon(0, 10))
    assert open_until(kpr.live.allowed_hours[0], time(0, 10)) == 90
    ops.extra_until("02:00", transport=kpr, now=_mon(1))  # the first grant is over
    assert open_until(kpr.live.allowed_hours[0], time(1)) == 120


def test_a_grant_lasts_its_whole_last_minute(state, kpr):  # noqa: F811
    """Personal time goes by it: a picture could be taken in the last minute."""
    ops.extra_until("23:00", transport=kpr, now=_mon(20))
    [g] = GrantStore(state / "grants.json")._load()
    assert g.is_active(_mon(22, 59, 59)) and not g.is_active(_mon(23, 0, 0))


def test_readers_never_miss_the_running_extension(state, kpr, monkeypatch):  # noqa: F811
    """The capture service reads the grants without the lock: a moment without
    them could end personal time."""
    ops.extra_until("23:30", transport=kpr, now=_mon(20))
    seen = []
    save = GrantStore._save
    monkeypatch.setattr(GrantStore, "_save", lambda self, g: (seen.append(len(g)), save(self, g)))
    ops.extra_until("23:45", transport=kpr, now=_mon(22, 30))
    with pytest.raises(ops.OpsError):
        ops.extra_until("21:00", transport=kpr, now=_mon(22, 31))
    assert seen and 0 not in seen


def test_shorter_rules_later_leave_no_hole(state, kpr):  # noqa: F811
    ops.extra_until("23:00", transport=kpr, now=_mon(18))
    ops.policy_write(
        EXAMPLE.replace("default: {start: 7, end: 21}", "default: {start: 7, end: 19}")
    )
    kpr.live = _live(ops.desired_settings(_mon(18, 30)))
    assert open_until(kpr.live.allowed_hours[0], time(18, 30)) == 23 * 60


def test_a_gap_in_the_evening_is_filled(state, kpr):  # noqa: F811
    ops.grant("kid", from_="22:45", until="23:14", transport=kpr, now=_mon(20))
    ops.extra_until("22:45", transport=kpr, now=_mon(20))
    assert open_until(kpr.live.allowed_hours[0], time(20)) == 23 * 60 + 15
    ops.extra_until("23:45", transport=kpr, now=_mon(20))
    assert open_until(kpr.live.allowed_hours[0], time(20)) == 23 * 60 + 45


def test_grant_notes_are_not_for_the_dashboard(state, kpr):  # noqa: F811
    ops.extra_until("23:00", transport=kpr, now=_mon(18))
    assert (state / "grants.json").stat().st_mode & 0o077 == 0


# ---- more game time ------------------------------------------------------------


def test_games_have_a_daily_maximum(state, kpr):  # noqa: F811
    told = []
    r = ops.extra_games(60, transport=kpr, now=_mon(15), tell=lambda *a: told.append(a))
    assert r["given_today"] == 60 and kpr.playtime_adjustments == [("kid", 3600)]
    assert told == [("kid", "Extra time", "60 more minutes of games today.")]
    ops.extra_games(45, transport=kpr, now=_mon(16))
    with pytest.raises(ops.OpsError, match="15 are left today"):
        ops.extra_games(30, transport=kpr, now=_mon(17))
    ops.extra_games(15, transport=kpr, now=_mon(17))
    with pytest.raises(ops.OpsError, match="used up"):
        ops.extra_games(1, transport=kpr, now=_mon(17))
    assert sum(s for _, s in kpr.playtime_adjustments) == EXTRA_GAMES_MAX * 60
    # A new day starts again, and a routine in between forgets nothing.
    ops.routine_start("free", transport=kpr, now=_mon(18))
    assert _store(state).extra_games(date(2026, 10, 12)) == EXTRA_GAMES_MAX
    ops.extra_games(30, transport=kpr, now=_mon(15) + timedelta(days=1))
    # The parent's command line has no such maximum.
    ops.grant("kid", playtime="3h", transport=kpr, now=_mon(18))


def test_games_that_were_not_given_do_not_count(state, kpr):  # noqa: F811
    def broken(user, delta):
        raise TimekprError("no timekpra")

    kpr.adjust_playtime_left = broken
    with pytest.raises(ops.OpsError, match="not given"):
        ops.extra_games(30, transport=kpr, now=_mon(15))
    assert _store(state).extra_games(date(2026, 10, 12)) == 0

    # Not known: the day's maximum must hold whatever happened.
    def unclear(user, delta):
        raise TimekprUnclear("no answer")

    kpr.adjust_playtime_left = unclear
    with pytest.raises(ops.OpsError, match="not known"):
        ops.extra_games(100, transport=kpr, now=_mon(15))
    with pytest.raises(ops.OpsError, match="20 are left"):
        ops.extra_games(30, transport=kpr, now=_mon(15))


@pytest.mark.parametrize("minutes", [0, -30, EXTRA_GAMES_MAX + 1])
def test_games_out_of_range(state, kpr, minutes):  # noqa: F811
    with pytest.raises(ops.OpsError):
        ops.extra_games(minutes, transport=kpr, now=_mon(15))


def test_no_games_without_a_budget(state, kpr):  # noqa: F811
    import yaml

    policy = yaml.safe_load(EXAMPLE)
    policy["games"]["enabled"] = False
    ops.policy_write(yaml.safe_dump(policy))
    with pytest.raises(ops.OpsError, match="no limit on games"):
        ops.extra_games(30, transport=kpr, now=_mon(15))


@pytest.mark.parametrize(
    "body",
    [
        {"action": "extra"},
        {"action": "extra", "games": 30, "until": "22:00"},
        {"action": "extra", "games": "30"},
        {"action": "extra", "games": True},
        {"action": "extra", "games": 30.5},
        {"action": "extra", "until": 22},
        {"action": "extra", "games": 30, "user": "parent"},
    ],
)
def test_bad_extra_requests_are_refused(tmp_path, body):
    import time as clock

    (tmp_path / "x.json").write_text(json.dumps(body))
    [(_, got)] = take_requests(tmp_path, clock.time())
    assert isinstance(got, str)


@pytest.mark.parametrize("what", [{"routine": "school"}, {"games": 30}, {"until": "00:00"}])
def test_a_press_before_midnight_does_not_change_the_new_day(tmp_path, what):
    midnight = datetime(2026, 10, 13).timestamp()
    action = "start" if "routine" in what else "extra"
    for sent, fine in ((midnight - 1, False), (midnight + 1, True)):
        rid = write_request(tmp_path, action, **what)
        os.utime(tmp_path / f"{rid}.json", (sent, sent))
        [(_, got)] = take_requests(tmp_path, midnight + 2)
        assert (got if fine else "the day is over") in (got, str(got)[:15])


# ---- today's figures ------------------------------------------------------------


def test_open_until():
    hours = (*whole_hours(range(7, 12)), HourWindow(12, 0, 14), *whole_hours(range(15, 24)))
    assert open_until(hours, time(7)) == open_until(hours, time(12, 14)) == 12 * 60 + 15
    assert open_until(hours, time(12, 15)) is None and open_until(hours, time(6, 59)) is None
    assert open_until(hours, time(23, 59)) == 1440 and today.clock(1440) == "24:00"


def test_limits_are_published_and_age(state, kpr):  # noqa: F811
    now = _mon(20)
    ops.extra_until("22:30", transport=kpr, now=now)
    ops.publish_limits(transport=kpr, now=now)
    path = state / "limits.json"
    doc = today.read(path, now + timedelta(minutes=2))
    assert doc["games_left_seconds"] == 600 and doc["games_limit_seconds"] == 5400
    assert doc["open_until"] == doc["extended_until"] == "22:30" and doc["open_now"]
    assert today.read(path, now + timedelta(minutes=4)) is None
    assert today.read(path, now + timedelta(days=1)) is None
    for text in ("", "[]", '{"at": 5}', "null"):
        path.write_text(text)
        assert today.read(path, now) is None


def test_hours_inside_the_normal_ones_are_no_extra_time(state, kpr):  # noqa: F811
    ops.grant("kid", until="20:59", transport=kpr, now=_mon(20))
    assert ops.publish_limits(transport=kpr, now=_mon(20))["extended_until"] is None
    ops.grant("kid", until="22:14", transport=kpr, now=_mon(20))
    assert ops.publish_limits(transport=kpr, now=_mon(20))["extended_until"] == "22:15"


def test_why_the_laptop_stays_closed(state, kpr):  # noqa: F811
    rules = (*whole_hours(range(7, 12)), *whole_hours(range(14, 21)))
    info = replace(kpr.get_today("kid", 0), hours=rules, daily_limit=7200, time_left=0)

    def why(info, hour):
        return today.document(info, _mon(hour), None, rules)["stays_closed"]

    said = {h: why(info, h) for h in (0, 6, 9, 13, 20, 21, 23)}
    assert said == {
        0: "hours", 6: "hours", 9: None, 13: "hours", 20: None, 21: "today", 23: "today"
    }  # fmt: skip
    # A bedtime by hand closes it at once, but free time ends that until 21:00.
    by_hand = replace(info, hours=whole_hours(range(7, 12)))
    assert why(by_hand, 18) is None and why(by_hand, 21) == "today"
    # Nothing left is no sign: it is 0 after closing time as well.
    assert why(replace(info, time_spent=7199), 21) == "today"
    assert (
        why(replace(info, time_spent=7200), 21) == why(replace(info, time_spent=7200), 18) == "time"
    )


def test_published_with_the_hours_without_the_bedtime_by_hand(state, kpr):  # noqa: F811
    ops.routine_start("bedtime", transport=kpr, now=_mon(18))
    doc = ops.publish_limits(transport=kpr, now=_mon(19))
    assert not doc["open_now"] and doc["stays_closed"] is None
    late = _mon(23)
    assert ops.publish_limits(transport=kpr, now=late)["stays_closed"] == "today"
    ops.routine_stop(transport=kpr, now=_mon(20))
    ops.extra_until("23:30", transport=kpr, now=_mon(20))
    assert ops.publish_limits(transport=kpr, now=late)["stays_closed"] is None


def test_publishing_never_writes_the_grants(state, kpr, monkeypatch):  # noqa: F811
    """It runs every minute without the lock: a write could undo extra time
    that is being given at that moment."""
    from familymon.policy.grants import GrantStore

    ops.grant("kid", until="21:30", transport=kpr, now=_mon(20))
    before = (state / "grants.json").read_text()
    monkeypatch.setattr(GrantStore, "_save", lambda *_: pytest.fail("wrote the grants"))
    assert ops.publish_limits(transport=kpr, now=_mon(21))["stays_closed"] is None
    assert ops.publish_limits(transport=kpr, now=_mon(22))["stays_closed"] == "today"
    assert (state / "grants.json").read_text() == before


def test_no_limit_is_not_shown_as_a_number(state, kpr):  # noqa: F811
    info = replace(kpr.get_today("kid", 0), games_enabled=False, daily_limit=86400, games_left=-5)
    doc = today.document(info, _mon(3), None)
    assert doc["games_left_seconds"] is None and doc["time_left_seconds"] is None
    assert doc["open_until"] is None and not doc["open_now"]
    info = replace(info, games_enabled=True, daily_limit=7200)
    doc = today.document(info, _mon(12), None)
    assert doc["games_left_seconds"] == 0 and doc["time_left_seconds"] == 3000


def test_figures_come_from_timekpr(monkeypatch):
    from familymon.policy import timekpr_admin

    asked = []

    async def info(user, *levels):
        asked.append(levels)
        return {
            "ALLOWED_WEEKDAYS": ["1", "2", "3"],
            "LIMITS_PER_WEEKDAYS": [7200, 86400, 3600],
            "PLAYTIME_ALLOWED_WEEKDAYS": ["1", "2", "3"],
            "PLAYTIME_LIMITS_PER_WEEKDAYS": [60, 9000, 60],
            "PLAYTIME_ENABLED": True,
            "ALLOWED_HOURS_2": {"7": {"STARTMIN": 0, "ENDMIN": 60, "UACC": 0}},
            "TIME_LEFT_DAY": 6647,
            "TIME_SPENT_BALANCE": 31,
            "PLAYTIME_LEFT_DAY": 12,
        }

    monkeypatch.setattr(timekpr_admin, "_fetch_user_info", info)
    got = timekpr_admin.LiveTimekpr().get_today("kid", 1)
    assert got == TodayInfo((HourWindow(7),), 86400, 6647, True, 9000, 12, None, 31)
    assert asked == [("F", "S")]


@pytest.mark.parametrize("spent", [5700, 5400, -600])
def test_the_time_used_comes_from_its_file(tmp_path, monkeypatch, spent):
    from familymon.policy import timekpr_admin

    Daemon(tmp_path, monkeypatch, last=date.today().isoformat(), games=spent)
    assert timekpr_admin._games_spent("kid") == spent
    (tmp_path / "work" / "kid.time").write_text("rubbish")
    assert timekpr_admin._games_spent("kid") is None


class Daemon:
    """timekpr 0.5.11 as far as the change of the day goes: configprocessor.py
    (calculateAdjustedDatesForUserControl, checkAndSetPlayTimeLeft) and the
    login in userdata.py (adjustTimeSpentFromControl)."""

    LIMIT = 5400

    def __init__(self, files, monkeypatch, *, last: str, games: int, logged_in=False, enabled=True):
        from familymon.policy import timekpr_admin

        self.last, self.games, self.logged_in = last, games, logged_in
        self.time = files / "work" / "kid.time"
        self.calls = []
        self.today = date.today().isoformat()  # as the daemon sees it
        for d in ("work", "config"):
            (files / d).mkdir()
        (files / "config" / "timekpr.kid.conf").write_text(
            "[DOCUMENTATION]\n#### 100% text\n[kid]\nLOCKOUT_TYPE = lock\n[kid.PLAYTIME]\n"
            f"PLAYTIME_ENABLED = {enabled}\n"
            f"PLAYTIME_LIMITS_PER_WEEKDAYS = {';'.join(['5400'] * 7)}\n"
        )
        self.save()
        monkeypatch.setenv("FAMILYMON_STATE_DIR", str(files / "state"))
        monkeypatch.setattr(timekpr_admin, "_FILES", files)
        monkeypatch.setattr(timekpr_admin, "_fetch_user_info", self.info)
        monkeypatch.setattr(timekpr_admin, "_timekpra", self.timekpra)

    def save(self):
        self.time.write_text(
            f"[kid]\nLAST_CHECKED = {self.last} 20:00:00\n[kid.PLAYTIME]\n"
            f"PLAYTIME_SPENT_BALANCE = {self.games}\n"
        )

    async def info(self, user, *levels):
        self.calls.append("".join(levels))
        if levels == ("R",):
            return {"ACTUAL_TIME_SPENT_DAY": 1} if self.logged_in else {}
        if not self.logged_in and self.last != self.today:
            self.last = self.today
            self.save()
        return {}

    def timekpra(self, what, args):
        assert args[0] == "--setplaytimeleft"
        sign, n = args[2], int(args[3])
        self.calls.append(sign)
        self.games = {
            "=": self.LIMIT - n,
            "+": min(self.games, self.LIMIT) - n,
            "-": min(self.games, self.LIMIT) + n,
        }[sign]
        self.save()

    def login(self) -> int:
        """Game time left after it."""
        if self.last != self.today:
            self.games = 0
        return self.LIMIT - self.games


YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


def test_a_question_before_the_login_costs_no_game_time(tmp_path, monkeypatch):
    from familymon.policy.timekpr_admin import _begin_day

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=5400)
    _begin_day("kid")
    assert d.last == date.today().isoformat() and d.login() == 5400
    assert d.calls == ["R", "=", "S"]  # reset first: broken off there, nothing is wrong
    _begin_day("kid")  # once a day is enough
    assert len(d.calls) == 3


def test_minutes_given_before_the_login_are_kept(tmp_path, monkeypatch):
    from familymon.policy.timekpr_admin import LiveTimekpr

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=5400)
    LiveTimekpr().adjust_playtime_left("kid", 1800)
    assert d.login() == 5400 + 1800


def test_nobody_logged_in_is_touched(tmp_path, monkeypatch):
    from familymon.policy.timekpr_admin import LiveTimekpr, _begin_day

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=1000, logged_in=True)
    _begin_day("kid", counters=False)
    assert d.calls == ["R"] and d.games == 1000
    # Until timekpr has written the new date down it would drop the minutes.
    with pytest.raises(TimekprError, match="half a minute") as e:
        LiveTimekpr().adjust_playtime_left("kid", 1800)
    assert not isinstance(e.value, TimekprUnclear) and d.games == 1000
    (tmp_path / "work" / "kid.time").write_text("rubbish")
    _begin_day("kid")
    assert d.calls == ["R", "R"]


def test_a_slower_process_does_not_reset_again(tmp_path, monkeypatch):
    from familymon.policy import timekpr_admin
    from familymon.policy.timekpr_admin import LiveTimekpr, _begin_day

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=5400)
    real, first = timekpr_admin._day_file, []

    def slower():
        if not first:  # between the slower one's look at the date and its lock
            first.append(1)
            LiveTimekpr().adjust_playtime_left("kid", 1800)
        return real()

    monkeypatch.setattr(timekpr_admin, "_day_file", slower)
    _begin_day("kid")
    assert d.login() == 5400 + 1800


def test_another_time_zone_resets_once_only(tmp_path, monkeypatch):
    """timekpr keeps the zone it was started with."""
    from familymon.policy.timekpr_admin import _begin_day

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=5400)
    d.today = YESTERDAY
    _begin_day("kid")
    assert d.games == 0
    d.games = 5400  # played after that
    d.save()
    _begin_day("kid")
    assert d.games == 5400


def test_the_day_begins_with_games_unlimited_too(tmp_path, monkeypatch):
    from familymon.policy.timekpr_admin import _begin_day

    d = Daemon(tmp_path, monkeypatch, last=YESTERDAY, games=5400, enabled=False)
    _begin_day("kid")
    assert d.login() == 5400  # should the budget be switched on later today


def test_the_minute_tick_publishes_whatever_the_block_does(state, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(ops, "publish_limits_quietly", lambda: calls.append(1))
    monkeypatch.setattr("familymon.policy.webblock.reconcile", lambda *a: False)
    assert CliRunner().invoke(main, ["enforce", "web-block"]).exit_code == 0 and calls == [1]

    def broken(*a):
        raise PermissionError("read-only")

    monkeypatch.setattr("familymon.policy.webblock.reconcile", broken)
    assert CliRunner().invoke(main, ["enforce", "web-block"]).exit_code == 1 and calls == [1, 1]
    CliRunner().invoke(main, ["enforce", "web-block", "--dry-run"])
    assert calls == [1, 1]


def test_figures_that_cannot_be_read_break_nothing(state, kpr):  # noqa: F811
    def broken(user, weekday):
        raise TimeoutError

    kpr.get_today = broken
    write_request(state / "requests", "extra", games=30)
    [r] = ops.routine_requests(transport=kpr)
    assert r["ok"] and not (state / "limits.json").exists()


# ---- through the dashboard -------------------------------------------------------


@pytest.fixture
def web(state, sessions, kpr, monkeypatch):  # noqa: F811
    """A dashboard whose requests a stand-in for root applies to `kpr`. The
    clock is the real one, so the laptop is open all day."""
    monkeypatch.setattr(app_module, "CHROME_POLICY_DIR", state / "chrome")
    ops.policy_write(EXAMPLE.replace("{start: 7, end: 21}", "{start: 0, end: 23}"))
    kpr.live = _live(ops.desired_settings(datetime.now()))
    done = threading.Event()

    def root():
        while not done.wait(0.02):
            if any((state / "requests").glob("*.json")):
                ops.routine_requests(transport=kpr)

    thread = threading.Thread(target=root)
    thread.start()
    yield _client(sessions)
    done.set()
    thread.join()


def test_games_through_the_api(web, kpr):
    r = web.post("/extra", data={"games": "30"}, auth=AUTH, headers=JSON)
    assert r.status_code == 200 and r.json()["outcome"] == "ok" and r.json()["error"] is None
    assert web.get("/api/state", auth=AUTH).json()["last_request"]["id"] == r.json()["id"]
    assert kpr.playtime_adjustments == [("kid", 1800)]
    s = web.get("/api/state", auth=AUTH).json()
    # The new figure is there with the answer, not a minute later.
    assert s["limits"]["games_left_seconds"] == 2400
    assert s["extra"]["games_minutes_given"] == 30
    r = web.post("/extra", data={"games": "120"}, auth=AUTH, headers=JSON).json()
    assert r["outcome"] == "refused" and "90 are left" in r["error"]


def test_games_through_the_page(web):
    r = web.post("/extra", data={"games": "60"}, auth=AUTH, headers=ORIGIN)
    assert r.status_code == 303 and r.headers["location"] == "/?notice=given"
    page = web.get("/?notice=given", auth=AUTH).text
    assert "Given for today." in page and "plus 60m extra given" in page
    assert "+60 min games" in page
    web.post("/extra", data={"games": "30"}, auth=AUTH, headers=ORIGIN)
    page = web.get("/", auth=AUTH).text
    assert "+30 min games" in page and "+60 min games" not in page  # over the day's maximum
    web.post("/extra", data={"games": "120"}, auth=AUTH, headers=ORIGIN)
    assert "Not given: the buttons give 120 minutes" in web.get("/", auth=AUTH).text


@pytest.mark.parametrize(
    "data",
    [{}, {"games": "30", "until": "22:00"}]
    + [{"games": g} for g in ("0", "121", "-5", "x", "1.5", "\u0663")],
)
def test_nonsense_never_reaches_root(web, kpr, data):
    assert web.post("/extra", data=data, auth=AUTH, headers=JSON).status_code == 400
    assert kpr.playtime_adjustments == []


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"headers": JSON}, 401),
        ({"auth": AUTH, "headers": {"Accept": "application/json"}}, 403),
        ({"auth": AUTH, "headers": {**JSON, "Origin": "https://evil.example"}}, 403),
        # Port 80 of the same address can be somebody else's.
        ({"auth": AUTH, "headers": {**JSON, "Origin": OTHER_SCHEME}}, 403),
    ],
)
def test_extra_time_has_the_same_guards(web, kpr, kwargs, code):
    assert web.post("/extra", data={"games": "30"}, **kwargs).status_code == code
    assert kpr.playtime_adjustments == []


def test_the_laptop_itself_gets_no_extra_time(state, sessions):  # noqa: F811
    c = _client(sessions, own=True)
    r = c.post("/extra", data={"games": "30"}, auth=AUTH, headers=JSON)
    assert r.status_code == 403 and "another device" in r.json()["detail"]
    s = c.get("/api/state", auth=AUTH).json()
    assert not s["control"]["enabled"] and "another device" in s["control"]["why_not"]
    assert "/extra" not in c.get("/", auth=AUTH).text


def test_routines_answer_the_app_in_json(web, state):  # noqa: F811
    r = web.post("/routine", data={"routine": "free"}, auth=AUTH, headers=JSON)
    assert r.json()["outcome"] == "ok"
    s = web.get("/api/state", auth=AUTH).json()
    assert s["routine"]["active"] == "free" and s["routine"]["rest_of_day"]
    assert s["routine"]["then"] is None and not s["routine"]["pending"]
    assert s["last_request"]["ok"]
    r = web.post("/routine", data={"routine": "end-break"}, auth=AUTH, headers=JSON).json()
    assert r["outcome"] == "refused" and "over already" in r["error"]


def test_state_when_nothing_is_known(state, sessions):  # noqa: F811
    s = _client(sessions).get("/api/state", auth=AUTH).json()
    assert s["api"] == 1 and s["routine"] is None and s["limits"] is None
    assert s["block"] == {"up": False, "subject": None, "until": None}
    assert s["last_request"] is None and s["heartbeat"]["status"] == "never"
    assert datetime.fromisoformat(s["now"]).tzinfo is not None
    # The page then offers no game minutes, but still a closing time.
    page = _client(sessions).get("/", auth=AUTH).text
    assert "min games" not in page and "Keep open" in page


def test_the_page_says_what_opens_a_closed_laptop(state, kpr, sessions):  # noqa: F811
    from familymon.config import routines_path
    from familymon.policy.routines import Period, RoutineStore

    day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    info = kpr.get_today("kid", 0)
    closed = today.document(replace(info, hours=()), datetime.now(), None)

    def page(routine: str | None, **limits) -> str:
        today.write(state / "limits.json", {**closed, **limits})
        on = [Period(routine, day, day + timedelta(days=1), "dashboard")] if routine else []
        RoutineStore(routines_path()).save(on)
        return _client(sessions).get("/", auth=AUTH).text

    opens, midnight = "School time and free time open it now", "or until midnight"
    for routine in ("free", "school", "bedtime", None):
        text = page(routine)
        assert opens in text and midnight in text, routine
        text = page(routine, stays_closed="hours")
        assert opens in text and midnight not in text, routine
        assert "for the rest of the night" in text, routine
        text = page(routine, stays_closed="time")
        assert "total time is used up" in text and opens not in text, routine
        assert opens not in page(routine, open_now=True, stays_closed=None), routine


def test_a_routine_says_when_the_total_time_is_used_up(state, kpr, monkeypatch):  # noqa: F811
    r = ops.routine_start("free", until="23:00", transport=kpr, now=_mon(22, 26))
    assert r["opens_until"] == "23:00" and not r["time_used_up"]
    info = kpr.get_today("kid", 0)
    monkeypatch.setattr(kpr, "get_today", lambda *_: replace(info, time_spent=info.daily_limit))
    r = ops.routine_start("free", until="23:10", transport=kpr, now=_mon(22, 30))
    assert r["opens_until"] is None and r["time_used_up"]
    # By day too, when the hours are not the reason.
    assert ops.routine_start("free", transport=kpr, now=_mon(19))["time_used_up"]


def test_state_names_no_app_and_no_title(state, sessions):  # noqa: F811
    _seed(sessions, datetime.now(), category="games", active_title="Secret title")
    c = _client(sessions)
    assert "Secret" not in c.get("/api/state", auth=AUTH).text
    assert "Secret" in c.get("/api/day", auth=AUTH).text
    assert c.get("/api/day?day=2020-01-01", auth=AUTH).json()["blocks"] == []
    assert c.get("/api/day?day=x", auth=AUTH).status_code == 400


def test_nothing_answers_without_the_password(state, sessions):  # noqa: F811
    c = _client(sessions)
    for path in ("/", "/api/state", "/api/day", "/api/stats", "/api/captures"):
        assert c.get(path).status_code == 401, path
    assert c.get("/openapi.json").status_code == 404


def test_the_documented_fields_are_the_real_ones(state, kpr, web):  # noqa: F811
    """docs/reference/dashboard-api.md is a contract with the app."""
    from pathlib import Path

    text = (Path(__file__).parent.parent / "docs/reference/dashboard-api.md").read_text()
    documented = json.loads(text.split("```json\n")[1].split("```")[0])
    ops.routine_start("free", transport=kpr)
    ops.routine_start("break", transport=kpr) if datetime.now().hour < 23 else None
    ops.publish_limits(transport=kpr)
    real = web.get("/api/state", auth=AUTH).json()
    assert set(real) == set(documented)
    for key in ("block", "limits", "extra", "games", "control", "heartbeat", "capture_problems"):
        assert set(real[key]) == set(documented[key]), key
    assert set(real["routine"]) == set(documented["routine"])
    if real["routine"]["then"]:
        assert set(real["routine"]["then"]) == set(documented["routine"]["then"])
