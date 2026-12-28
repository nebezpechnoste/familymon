"""No games for the rest of the day, switched by the parent: the game time left
is put aside and game sites are blocked, and nothing else changes."""

import contextlib
import json
import random
import threading
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from click.testing import CliRunner

from familymon import ops
from familymon.policy.enforcement import plan_changes
from familymon.policy.routines import GamesOff, new_period, take_requests, write_request
from familymon.policy.timekpr_admin import TimekprError, TimekprUnclear
from familymon.policy.webblock import WebBlockConfig, describe, plan_web_block
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_dashboard_control import AUTH, ORIGIN, _client
from tests.test_extra_time import JSON, Kpr, kpr, web  # noqa: F401
from tests.test_routines import Timekpr, _live, _mon, _store, state  # noqa: F401

TABLE = {
    "games": ["poki.com", "chess.com"],
    "messaging": ["discord.com"],
    "social": ["tiktok.com"],
}


class Counting(Kpr):
    """timekpr's own arithmetic (0.5.11, checkAndSetPlayTimeLeft): it keeps the
    time spent, forgets what lies above the limit at every change, and tells
    only what is left, never less than 0."""

    limit = 5400
    spent = 1200

    @property
    def games_left(self):
        return max(self.limit - self.spent, 0)

    def adjust_playtime_left(self, user, delta):
        Timekpr.adjust_playtime_left(self, user, delta)
        self.spent = min(self.spent, self.limit) - delta

    def get_today(self, user, weekday):
        got = super().get_today(user, weekday)
        return replace(got, games_limit=self.limit, games_spent=self.spent)


@pytest.fixture
def counting(state):  # noqa: F811
    return Counting(_live(ops.desired_settings(_mon(12))))


def test_games_end_after_the_notice_and_come_back(state, counting):  # noqa: F811
    told = []
    before = ops.desired_settings(_mon(15))
    r = ops.games_off(transport=counting, now=_mon(15, 0, 30), tell=lambda *a: told.append(a))
    assert r["start"].endswith("T15:02:30")
    assert told == [("kid", "No games today", told[0][2])] and "15:02" in told[0][2]
    assert ops.games_tick(transport=counting, now=_mon(15, 2)) == 0
    assert counting.games_left == 4200  # still the notice

    counting.spent += 100  # played on meanwhile: that counts
    assert ops.games_tick(transport=counting, now=_mon(15, 3)) == 4100
    assert counting.games_left == 0
    assert ops.games_tick(transport=counting, now=_mon(15, 4)) == 0
    # The reconciler has nothing to put back, and hours and limits are as before.
    assert ops.desired_settings(_mon(15, 4)) == before
    assert plan_changes(ops.desired_settings(_mon(15, 4)), counting.live) == []

    for _ in range(2):  # the charge for a browser game, in two runs
        ops.charge_games(counting, "kid", 150, now=_mon(15, 5))
    assert ops.games_tick(transport=counting, now=_mon(15, 5)) == 0
    r = ops.games_on(transport=counting, now=_mon(17), tell=lambda *a: told.append(a))
    assert r["seconds_back"] == 3800 and counting.games_left == 3800
    assert told[-1][1] == "Games are allowed again"
    assert ops.games_tick(transport=counting, now=_mon(17, 1)) == 0
    assert counting.games_left == 3800


def test_minutes_given_before_do_not_survive_it(state, counting):  # noqa: F811
    ops.extra_games(120, transport=counting, now=_mon(14))
    assert counting.games_left == 4200 + 7200
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    assert counting.games_left == 0
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 4200 + 7200


def test_a_limit_raised_meanwhile_opens_nothing(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    counting.limit += 1800
    assert ops.games_tick(transport=counting, now=_mon(15, 3)) == 1800
    assert counting.games_left == 0
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 4200 + 1800


def test_called_off_during_the_notice(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_on(transport=counting, now=_mon(15, 1))
    ops.games_tick(transport=counting, now=_mon(15, 5))
    assert counting.games_left == 4200


def test_the_next_day_is_untouched(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    counting.spent = 0  # timekpr's midnight
    for now in (_mon(23, 59), _mon(23, 59, 59), _mon(0) + timedelta(days=1)):
        assert ops.games_tick(transport=counting, now=now) == 0
    assert counting.games_left == 5400
    assert _store(state).games_off(_mon(8) + timedelta(days=1)) is None
    with pytest.raises(ops.OpsError, match="not switched off"):
        ops.games_on(transport=counting, now=_mon(8) + timedelta(days=1))
    with pytest.raises(ops.OpsError, match="over in a moment"):
        ops.games_off(transport=counting, now=_mon(23, 57) + timedelta(days=1))


def test_nothing_gives_game_time_meanwhile(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    with pytest.raises(ops.OpsError, match="off for today already"):
        ops.games_off(transport=counting, now=_mon(15, 1))
    with pytest.raises(ops.OpsError, match="games are off for today"):
        ops.extra_games(15, transport=counting, now=_mon(16))
    with pytest.raises(ops.OpsError, match="games are off for today"):
        ops.grant("kid", playtime="15m", until="22:30", transport=counting, now=_mon(16))
    assert counting.games_left == 4200 and ops.grants_active(_mon(16))["count"] == 0
    ops.grant("kid", until="22:30", transport=counting, now=_mon(16))  # hours are no games


def test_other_changes_keep_it(state, kpr):  # noqa: F811
    ops.games_off(transport=kpr, now=_mon(15))
    ops.routine_start("free", transport=kpr, now=_mon(15, 5))
    ops.routine_stop(transport=kpr, now=_mon(15, 6))
    assert _store(state).games_off(_mon(15, 7)) == GamesOff(_mon(15, 2))
    full = GamesOff(_mon(15, 2), -60, 30, 5400, _mon(15, 9))
    _store(state).save([], games_off=full)
    assert _store(state).games_off(_mon(15, 7)) == full
    assert ops.routine_show(_mon(15, 7))["games_off_from"].endswith("T15:02:00")


@pytest.mark.parametrize("taken", [False, True])
def test_a_failed_change_is_not_counted_twice(state, counting, taken):  # noqa: F811
    good = counting.adjust_playtime_left

    def broken(user, delta):
        if taken:
            good(user, delta)
        raise TimekprUnclear("no answer")

    ops.games_off(transport=counting, now=_mon(15))
    counting.adjust_playtime_left = broken
    for minute in (2, 3):
        if minute == 2 or not taken:
            with pytest.raises(TimekprError):
                ops.games_tick(transport=counting, now=_mon(15, minute))
    counting.adjust_playtime_left = good
    ops.games_tick(transport=counting, now=_mon(15, 4))
    assert counting.games_left == 0
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 4200


def test_games_that_did_not_come_back_stay_off(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))

    def broken(user, delta):
        raise TimekprError("refused")

    good, counting.adjust_playtime_left = counting.adjust_playtime_left, broken
    with pytest.raises(ops.OpsError, match="games stay off"):
        ops.games_on(transport=counting, now=_mon(16))
    assert _store(state).games_off(_mon(16)).used == 1200
    counting.adjust_playtime_left = good
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 4200


def test_nobody_saw_whether_it_was_taken(state, counting):  # noqa: F811
    """No answer to the change, and none to the question after it."""
    good, ask = counting.adjust_playtime_left, counting.get_today

    def slow(user, delta):
        good(user, delta)
        counting.get_today = down
        raise TimekprUnclear("no answer")

    def down(user, weekday):
        raise TimeoutError

    ops.games_off(transport=counting, now=_mon(15))
    counting.adjust_playtime_left = slow
    with pytest.raises(TimekprUnclear):
        ops.games_tick(transport=counting, now=_mon(15, 2))
    with pytest.raises(TimeoutError):
        ops.games_tick(transport=counting, now=_mon(15, 3))
    with pytest.raises(ops.OpsError, match="games stay off"):
        ops.games_on(transport=counting, now=_mon(15, 4))
    counting.adjust_playtime_left, counting.get_today = good, ask
    assert ops.games_on(transport=counting, now=_mon(16))["seconds_back"] == 4200
    assert counting.games_left == 4200


class Killed(BaseException):
    pass


@pytest.mark.parametrize("done", [False, True])
@pytest.mark.parametrize("raised", [0, 1800])
@pytest.mark.parametrize("giving", [False, True])
def test_a_shutdown_in_the_middle(state, counting, done, raised, giving):  # noqa: F811
    good = counting.adjust_playtime_left

    def killed(user, delta):
        if done:
            good(user, delta)
        raise Killed

    ops.games_off(transport=counting, now=_mon(15))
    if giving:
        ops.games_tick(transport=counting, now=_mon(15, 2))
    counting.adjust_playtime_left = killed
    with pytest.raises(Killed):
        (ops.games_on if giving else ops.games_tick)(transport=counting, now=_mon(15, 3))
    counting.adjust_playtime_left = good
    counting.limit += raised
    for minute in (4, 5):
        ops.games_tick(transport=counting, now=_mon(15, minute))
        assert counting.games_left == 0
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 4200 + raised


@pytest.mark.parametrize("ticks", [0, 1])
@pytest.mark.parametrize(
    ("limits", "left"), [((1800,), 600), ((600,), 0), ((1800, 3600), 2400), ((7200, 3000), 1800)]
)
def test_a_limit_changed_meanwhile_counts(state, counting, ticks, limits, left):  # noqa: F811
    """What comes back is what there would be without the switch."""
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    for i, counting.limit in enumerate(limits):
        for _ in range(ticks):
            ops.games_tick(transport=counting, now=_mon(15, 3 + i))
            assert counting.games_left <= 0
    ops.games_on(transport=counting, now=_mon(16))
    assert max(counting.games_left, 0) == left


def test_a_limit_lowered_and_put_back_later(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    counting.limit = 600
    assert ops.games_on(transport=counting, now=_mon(16))["seconds_back"] == 0
    counting.limit = 5400
    assert counting.games_left == 4200


def test_refused_and_played_on(state, counting):  # noqa: F811
    counting.spent = 5310
    good = counting.adjust_playtime_left

    def refused(user, delta):
        raise TimekprError("refused")

    ops.games_off(transport=counting, now=_mon(15))
    counting.adjust_playtime_left = refused
    with pytest.raises(TimekprError):
        ops.games_tick(transport=counting, now=_mon(15, 2))
    counting.adjust_playtime_left = good
    counting.spent += 60
    assert ops.games_tick(transport=counting, now=_mon(15, 3)) == 30
    ops.games_on(transport=counting, now=_mon(16))
    assert counting.games_left == 30


@pytest.mark.parametrize("seed", range(40))
def test_the_time_used_is_never_lost(state, counting, seed):  # noqa: F811
    """Whatever happens in whatever order: at the end the counter is where it
    would be without the switch."""
    rnd = random.Random(seed)
    good, used = counting.adjust_playtime_left, counting.spent
    ops.games_off(transport=counting, now=_mon(12))
    for minute in range(2, 300):
        now = _mon(12) + timedelta(minutes=minute)
        what = rnd.choice(["tick"] * 5 + ["limit", "charge", "play", "fail", "on"])
        off = _store(state).games_off(now)
        if what == "limit":
            counting.limit = rnd.randrange(600, 9000, 60)
        elif what == "charge" and ((off and off.used is not None) or counting.games_left):
            seconds = rnd.randrange(1, 300)
            ops.charge_games(counting, "kid", seconds, now=now)
            used += seconds
        elif what == "play" and counting.games_left:
            seconds = rnd.randrange(1, 30)
            if counting.games_left > seconds:
                counting.spent += seconds
                used += seconds
        elif what == "fail":
            how = rnd.choice(["refused", "done", "slow", "silent"])

            def broken(user, delta, how=how):
                if how == "silent":
                    return
                if how != "refused":
                    good(user, delta)
                raise (TimekprUnclear if how == "slow" else Killed)(how)

            counting.adjust_playtime_left = broken
            step = rnd.choice([ops.games_tick, ops.games_on, ops.games_off])
            with contextlib.suppress(TimekprError, ops.OpsError, Killed):
                step(transport=counting, now=now)
            counting.adjust_playtime_left = good
        elif what == "on":
            with contextlib.suppress(ops.OpsError):
                ops.games_on(transport=counting, now=now)
                assert counting.spent == used, minute
            with contextlib.suppress(ops.OpsError):
                ops.games_off(transport=counting, now=now)
        else:
            ops.games_tick(transport=counting, now=now)
    with contextlib.suppress(ops.OpsError):
        ops.games_on(transport=counting, now=_mon(18))
    assert counting.spent == used


def test_allowed_again_around_midnight(state, counting, monkeypatch):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    with pytest.raises(ops.OpsError, match="allowed again at midnight"):
        ops.games_on(transport=counting, now=_mon(23, 59, 10))

    # Pressed before midnight, but the lock came free after it.
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return _mon(0) + timedelta(days=1, seconds=5)

    monkeypatch.setattr(ops, "datetime", Clock)
    counting.spent = 0
    with pytest.raises(ops.OpsError, match="not switched off"):
        ops.games_on(transport=counting)
    assert counting.games_left == 5400


def test_not_recorded_when_timekpr_is_down(state, counting):  # noqa: F811
    def down(user, weekday):
        raise RuntimeError("no D-Bus")

    counting.get_today = down
    with pytest.raises(ops.OpsError, match="nothing switched"):
        ops.games_off(transport=counting, now=_mon(15))
    assert _store(state).games_off(_mon(15)) is None


def test_refused_while_timekpr_does_not_limit_games(state, counting):  # noqa: F811
    ask = counting.get_today
    counting.get_today = lambda *a: replace(ask(*a), games_enabled=False)
    with pytest.raises(ops.OpsError, match="not in force yet"):
        ops.games_off(transport=counting, now=_mon(15))
    counting.get_today = lambda *a: replace(ask(*a), games_spent=None)
    with pytest.raises(ops.OpsError, match="cannot be read"):
        ops.games_off(transport=counting, now=_mon(15))
    assert _store(state).games_off(_mon(15)) is None


def test_it_ends_when_the_rules_limit_games_no_more(state, counting):  # noqa: F811
    ops.games_off(transport=counting, now=_mon(15))
    ops.games_tick(transport=counting, now=_mon(15, 2))
    ask = counting.get_today
    counting.get_today = lambda *a: replace(ask(*a), games_enabled=False)
    assert ops.games_tick(transport=counting, now=_mon(15, 3)) == 0
    assert _store(state).games_off(_mon(15, 4)) is None
    assert counting.spent == 1200  # should the limit come back today


@pytest.mark.parametrize("ticks", [1, 10])
def test_timekpra_does_nothing_and_does_not_say_so(state, counting, ticks):  # noqa: F811
    good = counting.adjust_playtime_left
    counting.adjust_playtime_left = lambda *_: None
    ops.games_off(transport=counting, now=_mon(15))
    for minute in range(ticks):
        ops.games_tick(transport=counting, now=_mon(15, 2 + minute))
    counting.adjust_playtime_left = good
    ops.games_tick(transport=counting, now=_mon(15, 20))
    assert counting.games_left == 0
    counting.adjust_playtime_left = lambda *_: None
    with pytest.raises(ops.OpsError, match="games stay off"):
        ops.games_on(transport=counting, now=_mon(15, 30))
    counting.adjust_playtime_left = good
    assert ops.games_on(transport=counting, now=_mon(16))["seconds_back"] == 4200
    assert counting.games_left == 4200


def test_a_charge_waits_for_the_lock(state, counting):  # noqa: F811
    """Or it could fall between a look at the counter and its change."""
    charge = threading.Thread(target=ops.charge_games, args=(counting, "kid", 300))
    with ops._routines_locked():
        charge.start()
        charge.join(0.2)
        assert charge.is_alive() and counting.spent == 1200
    charge.join(5)
    assert counting.spent == 1500


@pytest.mark.parametrize("limits", [False, True])
@pytest.mark.parametrize(
    ("minutes", "held", "failing"),
    [
        (1, None, False),  # the tick is still to come
        (3, None, True),  # nobody could look, or timekpr did nothing
        (60, 1, False),
        (60, 10, True),  # held once, but not lately
    ],
)
def test_the_page_says_when_games_go_on(web, state, minutes, held, failing, limits):  # noqa: F811
    now = datetime.now().replace(microsecond=0)
    start = now - timedelta(minutes=minutes)
    if start.date() != now.date():
        pytest.skip("too close to midnight")
    seen = now - timedelta(minutes=held) if held else None
    _store(state).save([], games_off=GamesOff(start, 60, 5400, held=seen))
    if limits:
        ops.publish_limits(transport=Kpr(_live(ops.desired_settings(now))), now=now)
    assert web.get("/api/state", auth=AUTH).json()["games"]["failing"] is failing
    assert ("Not in force" in web.get("/", auth=AUTH).text) is failing


def test_held_is_only_noted_when_no_game_time_is_left(state, counting):  # noqa: F811
    def tick(minute):
        with contextlib.suppress(ops.OpsError):
            ops.games_tick(transport=counting, now=_mon(15, minute))
        return _store(state).games_off(_mon(15, minute))

    good, ask = counting.adjust_playtime_left, counting.get_today
    ops.games_off(transport=counting, now=_mon(15))
    counting.adjust_playtime_left = lambda *_: None  # does nothing, does not say so
    assert tick(2).held is None
    counting.adjust_playtime_left = good
    assert tick(3) == GamesOff(_mon(15, 2), 1200, 5400, held=_mon(15, 3))
    assert tick(4).held == _mon(15, 4)
    # Raised, and the counter cannot be read: nothing holds the games back.
    counting.limit = 7200
    counting.get_today = lambda *a: replace(ask(*a), games_spent=None)
    assert tick(5).held == _mon(15, 4)
    counting.get_today = ask
    assert tick(6).held == _mon(15, 6)
    # "Allow games again" that fails leaves them off, and says so.
    counting.adjust_playtime_left = lambda *_: None
    with pytest.raises(ops.OpsError, match="games stay off"):
        ops.games_on(transport=counting, now=_mon(15, 7))
    off = _store(state).games_off(_mon(15, 7))
    assert off.goal == 1200 and off.held == _mon(15, 6)
    assert tick(8).held == _mon(15, 8)


def test_the_button_is_there_on_a_day_without_a_limit(web, state, noon):  # noqa: F811
    daemon = Kpr(_live(ops.desired_settings(datetime.now())))
    ask = daemon.get_today
    daemon.get_today = lambda *a: replace(ask(*a), games_limit=86400)
    ops.publish_limits(transport=daemon)
    page = web.get("/", auth=AUTH).text
    assert ">No games today</button>" in page and "min games</button>" not in page
    assert web.get("/api/state", auth=AUTH).json()["limits"]["games_limited"] is True
    daemon.get_today = lambda *a: replace(ask(*a), games_enabled=False)
    ops.publish_limits(transport=daemon)
    assert ">No games today</button>" not in web.get("/", auth=AUTH).text


@pytest.mark.parametrize(
    "bad",
    [
        1,
        {},
        {"start": "x"},
        {"start": "2026-10-05T15:00", "used": "9"},
        {"start": "2026-10-05T15:00", "used": 9},
    ],
)
def test_a_damaged_entry_is_skipped(state, bad):  # noqa: F811
    (state / "routines.json").write_text(json.dumps({"periods": [], "games_off": bad}))
    assert _store(state).games_off(_mon(15)) is None


def test_requests(tmp_path):
    now = datetime.now().timestamp()
    for action in ("games-off", "games-on"):
        write_request(tmp_path, action)
        [(_, req)] = take_requests(tmp_path, now)
        assert (req.action, req.games, req.until, req.routine) == (action, None, None, None)


# ---- the sites -------------------------------------------------------------------


def test_only_game_sites_are_blocked():
    cfg = WebBlockConfig(enabled=True, extra_domains=("bandlab.com",), allow_domains=("chess.com",))
    plan = plan_web_block(cfg, None, _mon(15), TABLE, no_games=True)
    assert plan.block is None and plan.document["URLBlocklist"] == ["poki.com"]
    assert plan.document["IncognitoModeAvailability"] == 1  # no tab closer in there
    notice = plan_web_block(cfg, None, _mon(15), TABLE, no_private=True)
    assert notice.document["IncognitoModeAvailability"] == 1
    assert "URLBlocklist" not in notice.document and not notice.no_games
    free = replace(cfg, block_private="off")
    plan = plan_web_block(free, None, _mon(15), TABLE, no_games=True, no_private=True)
    assert "IncognitoModeAvailability" not in plan.document
    plan = plan_web_block(cfg, None, _mon(15), TABLE, no_games=True)
    assert describe(plan) == "no games today, by hand — 1 game site(s) blocked in Chrome"
    assert "URLBlocklist" not in plan_web_block(cfg, None, _mon(15), TABLE).document


def test_a_lesson_blocks_games_too_even_if_the_policy_does_not():
    cfg = WebBlockConfig(enabled=True, categories=("messaging",), extra_domains=("bandlab.com",))
    school = new_period("school", until=None, now=_mon(15))
    plan = plan_web_block(cfg, None, _mon(16), TABLE, routine=school, no_games=True)
    assert plan.document["URLBlocklist"] == ["bandlab.com", "chess.com", "discord.com", "poki.com"]


@pytest.mark.parametrize("lesson", [False, True])
def test_only_a_chrome_without_the_tab_closer_is_closed(state, monkeypatch, lesson):  # noqa: F811
    from familymon import cli, notify
    from familymon.policy import webblock
    from familymon.policy.webblock import ProcessInfo, close_forbidden, compile_masks

    (state / "policy.yaml").write_text(
        "user: kid\nweb_block: {enabled: true, forbid_apps: [discord]}\n"
    )
    chrome = "/opt/google/chrome/chrome"
    running = [
        ProcessInfo(1, 1000, chrome, chrome),
        ProcessInfo(2, 1000, chrome, f"{chrome} --disable-extensions"),
        ProcessInfo(3, 1000, "/usr/lib/firefox/firefox", "firefox"),
        ProcessInfo(4, 1000, "/usr/share/discord/Discord", "discord"),
    ]
    closed, told = [], []

    def sweep(user, cfg, *, kill):  # never a real process
        got = close_forbidden(running, cfg, compile_masks(cfg), kill=False)
        closed.extend(c.pid for c in got)
        return got

    plan = plan_web_block(
        WebBlockConfig(enabled=True),
        None,
        _mon(15),
        TABLE,
        routine=new_period("school", until=None, now=_mon(15)) if lesson else None,
        no_games=True,
    )
    monkeypatch.setattr(cli, "_sweep_forbidden", sweep)
    for tail in ("_look_after_break", "_hold_games_off", "_publish_limits"):
        monkeypatch.setattr(cli, tail, lambda: None)
    monkeypatch.setattr(webblock, "reconcile", lambda *_: False)
    monkeypatch.setattr(webblock, "plan_web_block", lambda *_, **__: plan)
    monkeypatch.setattr(notify, "send_as", lambda *a, **_: told.append(a[1]))
    r = CliRunner().invoke(cli.main, ["enforce", "web-block"])
    assert r.exit_code == 0, r.output
    assert closed == ([2, 3, 4] if lesson else [2])
    assert told == (["School time — switched on by your parent"] if lesson else ["No games today"])


# ---- through the dashboard ---------------------------------------------------------


@pytest.fixture
def noon(monkeypatch):
    """Late in the evening there is no time left for the notice."""
    if datetime.now().hour == 23 and datetime.now().minute > 54:
        pytest.skip("too close to midnight")


def test_through_the_api(web, state, noon):  # noqa: F811
    assert web.get("/api/state", auth=AUTH).json()["games"] == {
        "off": False,
        "from": None,
        "failing": False,
    }
    r = web.post("/games", data={"games": "off"}, auth=AUTH, headers=JSON).json()
    assert r["outcome"] == "ok"
    s = web.get("/api/state", auth=AUTH).json()
    assert s["games"]["off"] and s["games"]["from"] > datetime.now().isoformat()
    r = web.post("/games", data={"games": "off"}, auth=AUTH, headers=JSON).json()
    assert r["outcome"] == "refused" and "already" in r["error"]
    assert (
        web.post("/games", data={"games": "on"}, auth=AUTH, headers=JSON).json()["outcome"] == "ok"
    )
    assert not web.get("/api/state", auth=AUTH).json()["games"]["off"]


def test_through_the_page(web, state, noon):  # noqa: F811
    ops.publish_limits(transport=Kpr(_live(ops.desired_settings(datetime.now()))))
    page = web.get("/", auth=AUTH).text
    assert ">No games today</button>" in page and "Allow games again" not in page
    r = web.post("/games", data={"games": "off"}, auth=AUTH, headers=ORIGIN)
    assert r.headers["location"] == "/?notice=games-off"
    page = web.get(r.headers["location"], auth=AUTH).text
    assert "<strong>No games today</strong>, from" in page and "Allow games again" in page
    assert "Games close in two to three minutes." in page and "min games</button>" not in page


def test_it_is_no_school_block(web, state):  # noqa: F811
    (state / "chrome").mkdir()
    doc = {
        "URLBlocklist": ["poki.com"],
        "3rdparty": {"extensions": {"x": {"reason": "games", "subject": ""}}},
    }
    (state / "chrome" / app_file()).write_text(json.dumps(doc))
    assert web.get("/api/state", auth=AUTH).json()["block"]["up"] is False
    doc["3rdparty"]["extensions"]["x"] = {"reason": "", "subject": "Maths"}
    (state / "chrome" / app_file()).write_text(json.dumps(doc))
    assert web.get("/api/state", auth=AUTH).json()["block"]["up"] is True


def test_it_is_no_school_block_without_the_extension(web, state):  # noqa: F811
    (state / "chrome").mkdir()
    path = state / "chrome" / app_file()
    start = datetime.now().replace(microsecond=0) - timedelta(minutes=1)
    if start.date() != datetime.now().date():
        pytest.skip("too close to midnight")
    path.write_text(json.dumps({"URLBlocklist": ["poki.com"]}))
    assert web.get("/api/state", auth=AUTH).json()["block"]["up"] is True
    _store(state).save([], games_off=GamesOff(start))
    assert web.get("/api/state", auth=AUTH).json()["block"]["up"] is False
    path.write_text(json.dumps({"URLBlocklist": ["poki.com", "discord.com"]}))
    assert web.get("/api/state", auth=AUTH).json()["block"]["up"] is True


def app_file() -> str:
    from familymon.policy.webblock import POLICY_FILE_NAME

    return POLICY_FILE_NAME


@pytest.mark.parametrize("games", ["", "OFF", "0", "30"])
def test_nonsense_is_refused(web, games):  # noqa: F811
    assert web.post("/games", data={"games": games}, auth=AUTH, headers=JSON).status_code == 400


def test_the_same_guards(web, state, sessions):  # noqa: F811
    assert web.post("/games", data={"games": "on"}, headers=JSON).status_code == 401
    evil = {**JSON, "Origin": "https://evil.example"}
    assert web.post("/games", data={"games": "on"}, auth=AUTH, headers=evil).status_code == 403
    own = _client(sessions, own=True)
    assert own.post("/games", data={"games": "on"}, auth=AUTH, headers=JSON).status_code == 403
