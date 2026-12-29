"""Routines switched on by hand: periods, the effective schedule, the web
block, timekpr hours, and the request files the dashboard leaves for root."""

import functools
import json
import os
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from familymon import ops
from familymon.cli import main
from familymon.policy.conflicts import find_conflicts
from familymon.policy.enforcement import HourWindow, cut_hours, plan_changes, whole_hours
from familymon.policy.routines import (
    BEDTIME,
    BREAK,
    FREE,
    SCHOOL,
    Period,
    Request,
    RoutineStore,
    load_effective_schedule,
    new_period,
    take_requests,
    write_request,
)
from familymon.policy.schedule import Schedule, ScheduleBlock, SchoolBreak
from familymon.policy.webblock import describe, parse_web_block, plan_web_block
from tests.test_ops import EXAMPLE, FakeTimekpr, _no_steam, _open_live

TABLE = {
    "messaging": ["web.whatsapp.com", "whatsapp.com", "discord.com"],
    "social": ["tiktok.com"],
    "games": ["roblox.com"],
}
# Monday 2026-10-12: Maths 09:20-10:00, Physics 14:00-14:40.
SCHED = Schedule(
    blocks=[
        ScheduleBlock("Monday", time(9, 20), time(10, 0), "Maths", notify=True),
        ScheduleBlock("Monday", time(9, 20), time(10, 0), "Vocabulary", category="study"),
        ScheduleBlock("Monday", time(14, 0), time(14, 40), "Physics"),
    ],
    breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
)


def _mon(h, m=0, s=0):
    return datetime(2026, 10, 12, h, m, s)


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    state = tmp_path / "state"
    (state / "requests").mkdir(parents=True)
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(state))
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("FAMILYMON_USER", raising=False)
    _no_steam(monkeypatch)
    ops.policy_write(EXAMPLE)
    return state


def _store(state: Path) -> RoutineStore:
    return RoutineStore(state / "routines.json")


# ---- periods -----------------------------------------------------------------


def test_new_period_ends_at_until_or_midnight():
    p = new_period(SCHOOL, until=time(15, 0), now=_mon(13, 5, 30))
    assert (p.start, p.end, p.rest_of_day) == (_mon(13, 5, 30), _mon(15), False)
    p = new_period(FREE, until=None, now=_mon(13))
    assert p.end == datetime(2026, 10, 13) and p.rest_of_day
    assert p.covers(_mon(23, 59, 59)) and not p.covers(p.end)
    with pytest.raises(ValueError, match="already past"):
        new_period(FREE, until=time(12, 0), now=_mon(13))
    with pytest.raises(ValueError, match="unknown routine"):
        new_period("party", until=None, now=_mon(13))


def test_bedtime_gives_at_least_the_notice():
    for s in (0, 1, 59):
        p = new_period(BEDTIME, until=None, now=_mon(19, 10, s))
        assert timedelta(minutes=2) <= p.start - _mon(19, 10, s) <= timedelta(minutes=3)
        assert p.start.second == 0
    with pytest.raises(ValueError, match="next clock hour"):
        new_period(BEDTIME, until=time(19, 40), now=_mon(19, 10))
    with pytest.raises(ValueError, match="the day is over"):
        new_period(BEDTIME, until=None, now=_mon(23, 58, 30))


def test_store_keeps_history_and_never_overlaps(tmp_path):
    store = RoutineStore(tmp_path / "routines.json")
    assert store.periods() == [] and store.current(_mon(9)) is None
    school = new_period(SCHOOL, until=time(15, 0), now=_mon(9), source="cli")
    store.save([school])
    assert store.current(_mon(14, 59)) == school and store.current(_mon(15)) is None
    # Stopping at noon truncates it; the past stays on record.
    [cut] = store.ended(_mon(12))
    assert (cut.start, cut.end) == (_mon(9), _mon(12))
    assert store.ended(_mon(9)) == []  # never held
    assert store.ended(_mon(9) + timedelta(days=500)) == []
    # A bedtime counts as current during its notice, and stopping it then
    # leaves nothing behind.
    store.save([new_period(BEDTIME, until=None, now=_mon(19))])
    assert store.current(_mon(19)).routine == BEDTIME
    assert store.ended(_mon(19, 1)) == []


def test_store_survives_damage(tmp_path):
    path = tmp_path / "routines.json"
    for text in ("", "[]", "{", '{"periods": 7}', '{"periods": [1, {"routine": "x"}]}'):
        path.write_text(text)
        assert RoutineStore(path).periods() == []
    good = new_period(FREE, until=None, now=_mon(9)).to_dict()
    bad = {**good, "end": good["start"]}
    path.write_text(json.dumps({"periods": [bad, good]}))
    assert len(RoutineStore(path).periods()) == 1


# ---- the schedule and the web block ------------------------------------------


def test_free_time_lifts_lessons_only_while_it_holds(tmp_path):
    SCHED.save(tmp_path / "schedule.yaml")
    store = RoutineStore(tmp_path / "routines.json")
    store.save([Period(FREE, _mon(9, 30), _mon(12))])
    s = load_effective_schedule(tmp_path / "schedule.yaml", store)
    assert s.block_at(_mon(9, 25), category="school").subject == "Maths"
    assert s.block_at(_mon(9, 30), category="school") is None
    assert s.block_at(_mon(9, 30)).subject == "Vocabulary"  # other categories stay
    assert s.block_at(_mon(14, 5), category="school").subject == "Physics"
    # A game during the lifted part is no conflict, before it still is.
    found = find_conflicts(
        s, [(_mon(9, 25), "games", "x"), (_mon(9, 40), "games", "x"), (_mon(14, 5), "games", "x")]
    )
    assert [c.start for c in found] == [_mon(9, 25), _mon(14, 5)]
    # Reminders of a lifted lesson are not sent.
    store.save([Period(FREE, _mon(9), _mon(12))])
    s = load_effective_schedule(tmp_path / "schedule.yaml", store)
    assert s.starting_at(_mon(9, 20)) == [] and SCHED.starting_at(_mon(9, 20))


def _cfg(**morning):
    return parse_web_block({"web_block": {"enabled": True, "lead_minutes": 2, "morning": morning}})


def test_manual_school_raises_the_block_and_free_drops_it():
    cfg = _cfg(
        free_days_until="10:45", break_days_until="15:00", break_allow_domains=["whatsapp.com"]
    )
    school = Period(SCHOOL, _mon(16), _mon(18))
    assert plan_web_block(cfg, SCHED, _mon(16, 30), TABLE).block is None
    plan = plan_web_block(cfg, SCHED, _mon(16, 30), TABLE, routine=school)
    assert plan.block.subject == "School time" and plan.block.end == time(18, 0)
    assert "whatsapp.com" in plan.document["URLBlocklist"]
    assert describe(plan).startswith("school time switched on by hand until 18:00")
    # No timetable at all: the parent's word is enough.
    assert plan_web_block(cfg, None, _mon(16, 30), TABLE, routine=school).block is not None
    # During a lesson the lesson is what the page names.
    allday = Period(SCHOOL, _mon(13), datetime(2026, 10, 13))
    assert plan_web_block(cfg, SCHED, _mon(14, 5), TABLE, routine=allday).block.subject == "Physics"
    assert "the end of the day" in describe(
        plan_web_block(cfg, SCHED, _mon(20), TABLE, routine=allday)
    )
    # Free time beats the lesson, its lead window and the morning rule.
    free = Period(FREE, _mon(7), datetime(2026, 10, 13))
    for when in (_mon(7, 30), _mon(9, 18), _mon(9, 30), _mon(13, 59), _mon(14, 5)):
        assert plan_web_block(cfg, SCHED, when, TABLE).block is not None
        plan = plan_web_block(cfg, SCHED, when, TABLE, routine=free)
        assert plan.block is None and "URLBlocklist" not in plan.document
    assert describe(plan).startswith("free time switched on by hand")
    # Bedtime leaves the web block to the schedule.
    bed = Period(BEDTIME, _mon(9), datetime(2026, 10, 13))
    assert plan_web_block(cfg, SCHED, _mon(9, 30), TABLE, routine=bed).block.subject == "Maths"


def test_manual_school_on_a_break_day_keeps_the_break_exceptions():
    cfg = _cfg(break_days_until="15:00", break_allow_domains=["whatsapp.com"])
    now = datetime(2026, 10, 20, 17, 0)
    p = Period(SCHOOL, now, now + timedelta(hours=1))
    urls = plan_web_block(cfg, SCHED, now, TABLE, routine=p).document["URLBlocklist"]
    assert "discord.com" in urls and not any("whatsapp" in u for u in urls)


# ---- timekpr hours -----------------------------------------------------------


def test_cut_hours_keeps_what_is_outside(state: Path):
    base = ops.desired_settings(_mon(12))
    assert base.allowed_hours[0] == whole_hours(range(7, 22))
    midnight = datetime(2026, 10, 13)
    s = cut_hours(base, _mon(19, 13), midnight, lockout="lock")
    assert s.allowed_hours[0] == (*whole_hours(range(7, 19)), HourWindow(19, 0, 12))
    assert s.lockout == "lock" and s.allowed_hours[1:] == base.allowed_hours[1:]
    s = cut_hours(base, _mon(19), _mon(20, 30), lockout="lock")
    assert s.allowed_hours[0] == (
        *whole_hours(range(7, 19)),
        HourWindow(20, 30, 59),
        HourWindow(21),
    )
    # Nothing left: timekpr needs at least one entry.
    s = cut_hours(base, _mon(6), midnight, lockout="lock")
    assert s.allowed_hours[0] == (HourWindow(0, 0, 0),)


def _live(settings, sessions=1):
    from dataclasses import replace

    live = _open_live(sessions=sessions)
    return replace(
        live,
        allowed_hours=settings.allowed_hours,
        lockout=settings.lockout,
        playtime_enabled=settings.playtime_enabled,
        playtime_daily_limits=settings.playtime_daily_limits,
        playtime_activities=settings.playtime_activities,
    )


def test_bedtime_locks_after_the_notice_and_stop_reopens(state: Path):
    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: suspend"))
    now = _mon(19, 10, 5)
    fake = FakeTimekpr(_live(ops.desired_settings(now)))
    r = ops.routine_start("bedtime", transport=fake, now=now)
    assert r["start"].endswith("19:13:00") and r["until"] is None
    assert [c.setting for c in fake.applied] == ["lockout", "allowed_hours[monday]"]
    assert fake.applied[1].cli_args[-1].endswith("18;19[00-13]")
    # The reconciler agrees with it for the rest of the day, then lets go.
    fake.live = _live(ops.desired_settings(now))
    for when in (_mon(19, 11), _mon(19, 30), _mon(23, 59)):
        assert plan_changes(ops.desired_settings(when), fake.live) == []
    assert ops.desired_settings(datetime(2026, 10, 13, 8)).allowed_hours[0] == whole_hours(
        range(7, 22)
    )
    # A grant must not quietly lose against it.
    with pytest.raises(ops.OpsError, match="bedtime was switched on by hand"):
        ops.grant("kid", until="21:30", transport=fake, now=_mon(19, 30))
    # A second bedtime moves the end and gives no second notice, also to a
    # time in this very hour; it replaces the first on record.
    with pytest.raises(ops.OpsError, match="already past"):
        ops.routine_start("bedtime", until="19:20", transport=fake, now=_mon(19, 30))
    ops.routine_start("bedtime", until="19:50", transport=fake, now=_mon(19, 30))
    assert ops.desired_settings(_mon(19, 30)).allowed_hours[0][-3:] == (
        HourWindow(19, 50, 59),
        HourWindow(20),
        HourWindow(21),
    )
    r = ops.routine_start("bedtime", until="20:30", transport=fake, now=_mon(19, 30))
    assert r["start"].endswith("19:13:00") and r["until"] == "20:30"
    assert len(_store(state).periods()) == 1
    fake.live, fake.applied = _live(ops.desired_settings(_mon(19, 30))), []
    r = ops.routine_stop(transport=fake, now=_mon(19, 40))
    assert r["stopped"]["routine"] == "bedtime"
    assert [(c.setting, c.desired) for c in fake.applied] == [
        ("allowed_hours[monday]", ";".join(map(str, range(7, 22)))),
        ("lockout", "suspend"),
    ]
    assert ops.routine_stop(transport=fake, now=_mon(19, 41))["stopped"] is None


def test_bedtime_leaves_other_pending_changes_alone(state: Path):
    # Live differs from the policy in budgets and in every other day, too.
    fake = FakeTimekpr(_open_live(sessions=1))
    ops.routine_start("bedtime", transport=fake, now=_mon(19, 10))
    assert {c.setting for c in fake.applied} <= {"lockout", "allowed_hours[monday]"}


@pytest.mark.parametrize("where", ["read", "write"])
def test_a_failed_bedtime_is_not_recorded(state: Path, where):
    from dbus_next.errors import DBusError

    from familymon.policy.timekpr_admin import TimekprError

    class Broken(FakeTimekpr):
        def get_live_state(self, user):
            if where == "read":
                raise DBusError("org.x", "no daemon")
            return self.live

        def apply(self, changes):
            self.applied.extend(changes)
            raise TimekprError("no daemon")

    fake = Broken(_open_live(sessions=1))
    ops.routine_start("free", now=_mon(19))
    with pytest.raises(ops.OpsError, match="nothing switched: no daemon"):
        ops.routine_start("bedtime", transport=fake, now=_mon(19, 10))
    assert _store(state).current(_mon(19, 10)).routine == FREE
    if where == "write":  # and what was half applied is put back
        assert ";".join(map(str, range(7, 22))) in [c.desired for c in fake.applied[-2:]]


def _timekpr_accepts(entry: str) -> bool:
    """timekpr-next 0.5.11, findHourStartEndMinutes: the end must be later."""
    if "[" not in entry:
        return 0 <= int(entry) <= 23
    minutes = entry[entry.index("[") + 1 : -1].split("-")
    return 0 <= int(minutes[0]) < int(minutes[1]) <= 60


def test_every_bedtime_is_spelled_so_that_timekpr_takes_it(state: Path):
    base = ops.desired_settings(_mon(12))
    for minute in range(24 * 60 - 3):
        now = _mon(0) + timedelta(minutes=minute, seconds=30)
        for until in (None, time(20, 59), time(20, 1), time(23, 59)):
            try:
                p = new_period(BEDTIME, until=until, now=now)
            except ValueError:
                continue
            hours = cut_hours(base, p.start, p.end, lockout="lock").allowed_hours[0]
            assert hours and all(_timekpr_accepts(w.cli()) for w in hours), (now, until, hours)
            for w in hours:
                t = _mon(w.hour, w.start_min)
                assert t < p.start or t >= p.end or w == HourWindow(0, 0, 0)


def test_stop_leaves_a_lockout_that_would_end_the_session_to_the_morning(state: Path):
    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: terminate"))
    fake = FakeTimekpr(_live(ops.desired_settings(_mon(19))))
    ops.routine_start("bedtime", transport=fake, now=_mon(21, 30))
    fake.live, fake.applied = _live(ops.desired_settings(_mon(21, 40))), []
    out = ops.routine_stop(transport=fake, now=_mon(22, 10))
    assert out["hours"]["deferred"]
    assert [c.setting for c in fake.applied] == ["allowed_hours[monday]"]


def test_a_stop_counts_once_the_hours_are_back(state: Path):
    from familymon.policy.timekpr_admin import TimekprError

    class NoLockout(FakeTimekpr):
        def apply(self, changes):
            if any(c.setting == "lockout" for c in changes):
                raise TimekprError("no daemon")
            super().apply(changes)

    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: suspend"))
    fake = FakeTimekpr(_live(ops.desired_settings(_mon(19))))
    ops.routine_start("bedtime", transport=fake, now=_mon(19, 10))
    broken = NoLockout(_live(ops.desired_settings(_mon(19, 30))))
    out = ops.routine_stop(transport=broken, now=_mon(19, 30))
    assert out["hours"]["deferred"] and _store(state).current(_mon(19, 30)) is None
    assert [c.setting for c in broken.applied] == ["allowed_hours[monday]"]


@pytest.mark.parametrize("now", [_mon(21, 58, 59), _mon(21, 59, 59), _mon(22, 30, 5)])
def test_bedtime_is_refused_when_the_notice_would_be_cut(state: Path, now):
    """The laptop is open past the policy's hours (an extension taken back, a
    stricter policy pending). Converging would lock at once, not after the
    notice the child is promised."""
    ops.policy_write(EXAMPLE)
    fake = FakeTimekpr(_open_live(sessions=1))
    with pytest.raises(ops.UnsafeNow, match="start bedtime"):
        ops.routine_start("bedtime", transport=fake, now=now)
    assert _store(state).periods() == []
    # At the normal end of the day nothing is taken away: no refusal.
    fake = FakeTimekpr(_live(ops.desired_settings(now)))
    ops.routine_start("bedtime", transport=fake, now=now)


def test_the_reconciler_recovers_during_the_night_after(state: Path):
    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: suspend"))
    cut = _live(ops.desired_settings(_mon(19)))
    fake = FakeTimekpr(cut)
    ops.routine_start("bedtime", transport=fake, now=_mon(19, 10))
    fake.live, fake.applied = _live(ops.desired_settings(_mon(19, 10))), []
    night = datetime(2026, 10, 13, 0, 30)
    assert ops.apply_policy(transport=fake, now=night)["count"] == 2
    assert {c.setting for c in fake.applied} == {"lockout", "allowed_hours[monday]"}
    # A lockout that would end the locked session waits for the morning.
    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: terminate"))
    with pytest.raises(ops.UnsafeNow):
        ops.apply_policy(transport=fake, now=night)


# ---- breaks ------------------------------------------------------------------


class Timekpr(FakeTimekpr):
    """Keeps what it is told, like the daemon, and refuses what it would."""

    def apply(self, changes):
        from dataclasses import replace

        super().apply(changes)
        for c in changes:
            if c.setting == "lockout":
                self.live = replace(self.live, lockout=c.desired)
                continue
            assert c.setting.startswith("allowed_hours["), c
            *_, day, spec = c.cli_args
            hours = []
            for entry in spec.split(";"):
                assert _timekpr_accepts(entry), entry
                hour, _, minutes = entry.partition("[")
                a, b = (int(x) for x in (minutes[:-1] or "0-60").split("-"))
                hours.append(HourWindow(int(hour), a, b - 1))
            days = list(self.live.allowed_hours)
            days[int(day) - 1] = tuple(hours)
            self.live = replace(self.live, allowed_hours=tuple(days))

    def open(self, when: datetime) -> bool:
        return any(w.covers(when.time()) for w in self.live.allowed_hours[when.weekday()])


def _suspend_policy() -> None:
    ops.policy_write(EXAMPLE.replace("lockout: lock", "lockout: suspend"))


def _locked_minutes(fake: Timekpr, since: datetime, minutes: int) -> list[str]:
    """Play the minute timer; which minutes was the laptop locked?"""
    out = []
    for i in range(minutes):
        when = since.replace(second=0) + timedelta(minutes=i)
        # As timekpr finds it on the minute, before the tick has run.
        before = fake.open(when)
        ops.routine_tick(transport=fake, now=when + timedelta(seconds=1))
        assert before == fake.open(when), when
        if not before:
            out.append(f"{when:%H:%M}")
    return out


def test_every_break_locks_exactly_its_minutes(state: Path, monkeypatch):
    """At every minute of an hour, short and long, within one clock hour or
    not: open during the notice, locked for the break, open again after it,
    and the policy is back in place without the hourly reconciler."""
    _suspend_policy()
    # Reading the YAML is most of the time of the 26,000 ticks below.
    monkeypatch.setattr(ops, "load_policy", functools.cache(ops.load_policy))
    for minute in range(60):
        for until in (None, 5, 47, 95):
            (state / "routines.json").unlink(missing_ok=True)
            now = _mon(17, minute, 30)
            fake = Timekpr(_live(ops.desired_settings(now)))
            policy = fake.live
            hhmm = f"{now + timedelta(minutes=until):%H:%M}" if until else None
            r = ops.routine_start("break", until=hhmm, transport=fake, now=now)
            start, end = (datetime.fromisoformat(r[k]) for k in ("start", "end"))
            assert timedelta(minutes=2) <= start - now <= timedelta(minutes=3)
            assert until or end - start == timedelta(minutes=30)
            assert fake.live.lockout == "lock" and fake.open(now)
            expected = []
            t = start
            while t < end:
                expected.append(f"{t:%H:%M}")
                t += timedelta(minutes=1)
            assert _locked_minutes(fake, now, 110) == expected, (now, until)
            assert fake.live == policy, (now, until)


def test_a_break_ends_when_told(state: Path):
    _suspend_policy()
    policy = _live(ops.desired_settings(_mon(17)))
    for stop in (_mon(17, 11), _mon(17, 13), _mon(17, 25), _mon(17, 42, 59)):
        (state / "routines.json").unlink(missing_ok=True)
        fake = Timekpr(policy)
        ops.routine_start("break", transport=fake, now=_mon(17, 10, 5))
        _locked_minutes(fake, _mon(17, 10), (stop - _mon(17, 10)).seconds // 60)
        r = ops.routine_stop(transport=fake, now=stop)
        assert r["stopped"]["routine"] == "break" and r["continues"] is None
        assert fake.live == policy and ops.routine_show(stop)["manual"] is None
        assert _locked_minutes(fake, stop, 60) == []


def test_a_break_lies_on_top_of_free_time(state: Path):
    fake = Timekpr(_live(ops.desired_settings(_mon(9))))
    ops.routine_start("free", until="18:00", transport=fake, now=_mon(9))
    r = ops.routine_start("break", transport=fake, now=_mon(9, 10))
    assert r["replaced"] is None and r["continues"]["until"] == "18:00"
    store = _store(state)
    # The lesson block follows what is underneath, also during the notice.
    assert store.current(_mon(9, 25)).routine == BREAK
    assert store.under_break(_mon(9, 25)).routine == FREE
    assert ops.routine_show(_mon(9, 25))["school_block"] is False
    # Longer, then over by itself: free time still holds.
    r = ops.routine_start("break", until="9:50", transport=fake, now=_mon(9, 25))
    assert r["start"].endswith("09:12:00") and r["replaced"]["routine"] == "break"
    assert [p.routine for p in store.periods()] == [FREE, BREAK]
    assert store.current(_mon(9, 50)).routine == FREE
    # Ended by hand: free time goes on.
    told = []
    r = ops.routine_stop(transport=fake, now=_mon(9, 30), tell=lambda *a: told.append(a))
    assert r["continues"]["routine"] == "free" and "Free time goes on" in told[0][2]
    assert store.current(_mon(9, 31)).routine == FREE
    assert [(p.start, p.end) for p in store.periods()] == [
        (_mon(9), _mon(18)),
        (_mon(9, 12), _mon(9, 30)),
    ]
    # Free time that is over before the break is does not come back.
    ops.routine_start("free", until="10:20", transport=fake, now=_mon(10))
    r = ops.routine_start("break", transport=fake, now=_mon(10, 5))
    assert r["continues"] is None and r["replaced"] is None
    assert store.current(_mon(10, 38)) is None


def test_ending_the_break_twice_leaves_what_is_under_it(state: Path):
    fake = Timekpr(_live(ops.desired_settings(_mon(17))))
    ops.routine_start("free", transport=fake, now=_mon(17))
    ops.routine_start("break", until="17:20", transport=fake, now=_mon(17, 1))
    requests = state / "requests"
    for _ in range(2):
        write_request(requests, "stop", routine="break")
    ok = [r["error"] for r in ops.routine_requests(transport=fake, now=_mon(17, 10))]
    assert ok == [None, "the break is over already"]
    # Also on a page left open until after the break.
    ops.routine_start("break", until="17:30", transport=fake, now=_mon(17, 11))
    write_request(requests, "stop", routine="break")
    [late] = ops.routine_requests(transport=fake, now=_mon(17, 30, 5))
    assert late["error"] == "the break is over already"
    assert _store(state).current(_mon(17, 30, 5)).routine == FREE
    write_request(requests, "stop")
    assert ops.routine_requests(transport=fake, now=_mon(17, 31))[0]["ok"]
    assert _store(state).current(_mon(17, 31)) is None


def test_another_routine_replaces_the_break_and_what_is_under_it(state: Path):
    fake = Timekpr(_live(ops.desired_settings(_mon(17))))
    ops.routine_start("free", transport=fake, now=_mon(17))
    ops.routine_start("break", transport=fake, now=_mon(17, 10))
    _locked_minutes(fake, _mon(17, 10), 10)
    r = ops.routine_start("school", until="19:00", transport=fake, now=_mon(17, 20))
    assert r["replaced"]["routine"] == "break" and r["continues"] is None
    assert fake.open(_mon(17, 20)) and _store(state).current(_mon(17, 20)).routine == SCHOOL
    assert _store(state).current(_mon(19)) is None


def test_bedtime_and_breaks(state: Path):
    _suspend_policy()
    fake = Timekpr(_live(ops.desired_settings(_mon(19))))
    ops.routine_start("break", transport=fake, now=_mon(19, 10))
    _locked_minutes(fake, _mon(19, 10), 10)
    # Straight on to bedtime: no second notice, the laptop stays locked.
    ops.routine_start("bedtime", transport=fake, now=_mon(19, 20, 30))
    assert not any(fake.open(_mon(19, 20) + timedelta(minutes=i)) for i in range(279))
    with pytest.raises(ops.OpsError, match="locked already"):
        ops.routine_start("break", transport=fake, now=_mon(19, 30))
    ops.routine_stop(transport=fake, now=_mon(19, 40))
    # A bedtime asked for during the notice of a break keeps that notice.
    ops.routine_start("break", transport=fake, now=_mon(20, 10))
    r = ops.routine_start("bedtime", transport=fake, now=_mon(20, 11))
    assert r["start"].endswith("20:12:00") and fake.open(_mon(20, 11))


def test_a_break_never_outlasts_the_allowed_hours(state: Path):
    """From closing time on the policy's own lockout applies."""
    _suspend_policy()
    fake = Timekpr(_live(ops.desired_settings(_mon(21))))
    policy = fake.live
    r = ops.routine_start("break", until="23:30", transport=fake, now=_mon(21, 20))
    assert r["until"] == "22:00"
    _locked_minutes(fake, _mon(21, 20), 45)
    assert fake.live == policy and not fake.open(_mon(22, 5))
    (state / "routines.json").unlink()  # the next ones happen earlier that day
    with pytest.raises(ops.OpsError, match="closed at 22:01"):
        ops.routine_start("break", transport=fake, now=_mon(21, 58, 30))
    with pytest.raises(ops.OpsError, match="locks at 17:12, so give a later end"):
        ops.routine_start("break", until="17:12", transport=fake, now=_mon(17, 10))
    ops.routine_start("break", transport=fake, now=_mon(17, 10))
    with pytest.raises(ops.OpsError, match="break was switched on by hand"):
        ops.grant("kid", until="22:30", transport=fake, now=_mon(17, 20))


def test_the_reconciler_agrees_with_a_break(state: Path):
    _suspend_policy()
    fake = Timekpr(_live(ops.desired_settings(_mon(17))))
    ops.routine_start("break", transport=fake, now=_mon(17, 10))
    for minute in range(10, 60):
        ops.routine_tick(transport=fake, now=_mon(17, minute, 1))
        assert ops.apply_policy(transport=fake, now=_mon(17, minute, 2))["count"] == 0, minute


def test_a_break_still_ends_when_ticks_are_missed(state: Path):
    _suspend_policy()
    fake = Timekpr(_live(ops.desired_settings(_mon(17))))
    policy = fake.live
    ops.routine_start("break", transport=fake, now=_mon(17, 10))
    # Nothing ran until after the end: the next tick opens the laptop.
    assert not fake.open(_mon(17, 45))
    ops.routine_tick(transport=fake, now=_mon(17, 45, 1))
    assert fake.live == policy
    assert ops.routine_tick(transport=fake, now=_mon(17, 46)) is None

    # The laptop was off from the notice until long after the end.
    ops.routine_start("break", transport=fake, now=_mon(18, 1, 5))
    assert not fake.open(_mon(18, 50))
    ops.routine_tick(transport=fake, now=_mon(18, 50))
    assert fake.live == policy and not _store(state).break_pending()


def test_a_break_shrinks_with_the_allowed_hours(state: Path):
    _suspend_policy()
    fake = Timekpr(_live(ops.desired_settings(_mon(21))))
    policy = fake.live
    ops.grant("kid", until="23:58", transport=fake, now=_mon(21, 30))
    r = ops.routine_start("break", until="23:30", transport=fake, now=_mon(21, 40))
    assert r["until"] == "23:30"
    ops.routine_tick(transport=fake, now=_mon(21, 50))
    ops.revoke_grants("kid", transport=fake, now=_mon(21, 50, 10))
    ops.routine_tick(transport=fake, now=_mon(21, 51))
    assert ops.routine_show(_mon(21, 51))["manual"]["until"] == "22:00"
    ops.routine_tick(transport=fake, now=_mon(22, 0, 1))
    assert fake.live == policy
    # The same when the hours are over already.
    ops.grant("kid", until="23:58", transport=fake, now=_mon(22, 1))
    ops.routine_start("break", until="23:30", transport=fake, now=_mon(22, 1))
    ops.routine_tick(transport=fake, now=_mon(22, 10))
    ops.revoke_grants("kid", transport=fake, now=_mon(22, 15))
    ops.routine_tick(transport=fake, now=_mon(22, 16))
    assert fake.live == policy and ops.routine_show(_mon(22, 16))["manual"] is None


def test_a_break_can_be_extended_after_the_grant_it_began_in(state: Path):
    fake = Timekpr(_live(ops.desired_settings(_mon(6))))
    ops.grant("kid", from_="06:30", until="06:59", transport=fake, now=_mon(6, 30))
    ops.routine_start("break", transport=fake, now=_mon(6, 50))
    ops.routine_tick(transport=fake, now=_mon(6, 52))
    r = ops.routine_start("break", until="07:45", transport=fake, now=_mon(7, 5, 30))
    assert r["start"].endswith("06:52:00") and r["until"] == "07:45"


def test_the_laptop_stays_awake_for_the_break_only(state: Path, monkeypatch):
    calls, active = [], []

    def run(argv, **_):
        import subprocess

        calls.append(argv)
        if argv[0] == "systemd-run":
            active.append(argv)
        elif argv[1] == "stop":
            active.clear()
        rc = 3 if argv[1] == "is-active" and not active else 0
        return subprocess.CompletedProcess(argv, rc)

    fake = Timekpr(_live(ops.desired_settings(_mon(17))))
    ops.routine_start("break", transport=fake, now=_mon(17, 10))  # a dev run touches no unit
    monkeypatch.setattr(ops, "_production", lambda: True)
    monkeypatch.setattr(ops, "_kick_web_block", lambda **_: None)
    monkeypatch.setattr(ops.subprocess, "run", run)
    quiet = {"transport": fake, "tell": lambda *_: None}
    ops.routine_tick(transport=fake, now=_mon(17, 12))  # e.g. after a reboot
    [argv] = active
    assert (
        argv[-1] == str(30 * 60)
        and "--what=sleep:handle-lid-switch" in argv
        and "--mode=block" in argv
    )
    ops.routine_tick(transport=fake, now=_mon(17, 13))
    assert active == [argv]  # left alone
    ops.routine_start("break", until="18:12", now=_mon(17, 20), **quiet)
    assert active[0][-1] == str(52 * 60) and len(active) == 1
    ops.routine_stop(now=_mon(17, 30), **quiet)
    assert active == []
    # A hold that outlived its break (the laptop slept) is let go.
    active.append(argv)
    ops.routine_tick(transport=fake, now=_mon(17, 31))
    assert active == [] and ops.routine_tick(transport=fake, now=_mon(17, 32)) is None
    calls.clear()
    ops.routine_start("bedtime", now=_mon(17, 40), **quiet)
    assert calls == []  # bedtime may fall asleep


# ---- operations --------------------------------------------------------------


def test_switching_and_stopping(state: Path):
    fake = FakeTimekpr(_open_live(sessions=1))
    r = ops.routine_start("school", until="16:00", note="essay", transport=fake, now=_mon(13))
    assert r["until"] == "16:00" and r["replaced"] is None and fake.applied == []
    r = ops.routine_start("free", transport=fake, now=_mon(14))
    assert r["replaced"]["routine"] == "school"
    assert [(p.routine, p.start, p.end) for p in _store(state).periods()] == [
        (SCHOOL, _mon(13), _mon(14)),
        (FREE, _mon(14), datetime(2026, 10, 13)),
    ]
    shown = ops.routine_show(_mon(14, 30))
    assert shown["manual"]["routine"] == "free" and shown["school_block"] is False
    assert len(shown["today"]) == 2
    ops.routine_stop(transport=fake, now=_mon(15))
    assert ops.routine_show(_mon(15))["manual"] is None
    with pytest.raises(ops.OpsError, match="already past"):
        ops.routine_start("school", until="12:00", now=_mon(13))
    with pytest.raises(ops.OpsError, match="HH:MM"):
        ops.routine_start("school", until="noon", now=_mon(13))


def test_school_needs_a_web_block(state: Path):
    ops.policy_write(EXAMPLE.replace("web_block:\n  enabled: true", "web_block:\n  enabled: false"))
    with pytest.raises(ops.OpsError, match="would block nothing"):
        ops.routine_start("school", now=_mon(13))


def test_cli_round_trip(state: Path):
    env = {"FAMILYMON_STATE_DIR": str(state)}
    r = CliRunner().invoke(main, ["routine", "show"], env=env)
    assert r.exit_code == 0 and "the schedule applies" in r.output
    r = CliRunner().invoke(main, ["routine", "start", "free"], env=env)
    assert r.exit_code == 0 and "for the rest of the day" in r.output
    r = CliRunner().invoke(main, ["enforce", "web-block", "--dry-run"], env=env)
    assert "free time switched on by hand" in r.output, r.output
    r = CliRunner().invoke(main, ["routine", "stop"], env=env)
    assert "stopped Free time" in r.output
    r = CliRunner().invoke(main, ["routine", "stop"], env=env)
    assert r.exit_code == 0 and "nothing was switched on" in r.output
    assert CliRunner().invoke(main, ["routine", "start", "party"], env=env).exit_code == 2


def test_cli_names_what_goes_on_after_a_break(state: Path, monkeypatch):
    import familymon.cli as cli

    at = {"now": _mon(17, 0)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at["now"]

    fake = Timekpr(_live(ops.desired_settings(at["now"])))
    monkeypatch.setattr(ops, "datetime", Clock)
    monkeypatch.setattr(ops, "_transport", lambda: fake)

    def run(*args):
        r = CliRunner().invoke(main, ["routine", *args])
        assert r.exit_code == 0, r.output
        return r.output

    run("start", "free")
    out = run("start", "break", "--until", "17:20")
    assert "Break" in out and "after that: Free time" in out and "replaces" not in out
    assert "after that: Free time" in run("show")
    at["now"] = _mon(17, 3, 1)
    cli._look_after_break()
    assert fake.live.allowed_hours[0][10] == HourWindow(17, 20, 59)
    assert "stopped Break; Free time goes on" in run("stop")
    assert "stopped Free time; the schedule applies again" in run("stop")


def test_a_failing_break_tick_does_not_stop_the_web_block(state: Path, monkeypatch, capsys):
    from familymon.cli import _look_after_break

    def broken(**_):
        raise RuntimeError("no bus")

    monkeypatch.setattr(ops, "routine_tick", broken)
    _look_after_break()
    assert "break: RuntimeError: no bus" in capsys.readouterr().err


# ---- request files -----------------------------------------------------------


def test_requests_are_applied_and_answered(state: Path):
    requests = state / "requests"
    now = datetime.now().replace(hour=13, minute=0)
    rid = write_request(requests, "start", routine="free", until="15:00")
    [r] = ops.routine_requests(now=now)
    assert r["id"] == rid and r["ok"] and list(requests.iterdir()) == []
    current = _store(state).current(now)
    assert current.routine == FREE and current.source == "dashboard"
    assert _store(state).last_request()["id"] == rid
    write_request(requests, "start", routine="school", until="03:00")
    [r] = ops.routine_requests(now=now)
    assert not r["ok"] and "already past" in r["error"]
    assert _store(state).current(now) == current  # untouched by the refusal
    write_request(requests, "stop")
    assert ops.routine_requests(now=now)[0]["ok"] and _store(state).current(now) is None


def test_bad_requests_are_refused_and_always_consumed(tmp_path):
    d = tmp_path / "requests"
    d.mkdir()
    secret = tmp_path / "secret"
    secret.write_text('{"action": "start", "routine": "free"}')
    (d / "link.json").symlink_to(secret)
    (d / "dir.json").mkdir()
    (d / "dir.json" / "x").write_text("x")
    os.mkfifo(d / "fifo.json")
    for name, text in {
        "text": "hello",
        "list": "[]",
        "nested": "[" * 1000,
        "binary": "\udcff",
        "extra": '{"action": "start", "routine": "free", "force": true}',
        "action": '{"action": "policy"}',
        "routine": '{"action": "start", "routine": "../x"}',
        "until": '{"action": "start", "routine": "free", "until": ["15:00"]}',
        "large": json.dumps({"action": "stop", "until": "x" * 2000}),
        "old": '{"action": "stop"}',
    }.items():
        (d / f"{name}.json").write_bytes(text.encode("utf-8", "surrogateescape"))
    os.utime(d / "old.json", (clock.time() - 3600,) * 2)
    got = dict(take_requests(d, clock.time()))
    assert len(got) == 13 and all(isinstance(v, str) for v in got.values()), got
    assert list(d.iterdir()) == [] and secret.exists()


def test_a_directory_that_cannot_be_deleted_does_not_come_back(tmp_path, monkeypatch):
    from familymon.policy import routines

    (tmp_path / "x.json" / "a").mkdir(parents=True)
    monkeypatch.setattr(routines.shutil, "rmtree", lambda *a, **k: None)
    assert len(take_requests(tmp_path, clock.time())) == 1
    assert take_requests(tmp_path, clock.time()) == [] and list(tmp_path.glob("*.json")) == []


def test_a_request_taken_back_is_not_carried_out(tmp_path, monkeypatch):
    from familymon.policy import routines

    write_request(tmp_path, "start", routine=FREE)
    real = routines._read_request

    def read_then_withdrawn(path, now):
        got = real(path, now)
        path.unlink()
        return got

    monkeypatch.setattr(routines, "_read_request", read_then_withdrawn)
    assert take_requests(tmp_path, clock.time()) == []


def test_the_answer_is_recorded_before_the_child_is_told(state: Path, monkeypatch):
    told = []
    monkeypatch.setattr(
        ops, "_tell_child", lambda *n: told.append((n[1], _store(state).last_request()))
    )
    rid = write_request(state / "requests", "start", routine="free")
    ops.routine_requests(now=datetime.now().replace(hour=13))
    [(summary, last)] = told
    assert summary == "Free time" and last["id"] == rid and last["ok"]


def test_the_day_summary_names_manual_routines(state: Path):
    from familymon.timeline import manual_routines

    ops.routine_start("free", until="15:00", now=_mon(13))
    assert manual_routines(date(2026, 10, 12))[0]["label"] == "Free time"
    assert manual_routines(date(2026, 10, 13)) == []


def test_requests_come_out_oldest_first(tmp_path):
    now = clock.time()
    ids = [write_request(tmp_path, "start", routine=r) for r in (SCHOOL, FREE)]
    ids.append(write_request(tmp_path, "stop"))
    for i, rid in enumerate(ids):
        os.utime(tmp_path / f"{rid}.json", (now - 10 + i,) * 2)
    got = take_requests(tmp_path, now)
    assert [rid for rid, _ in got] == ids
    assert got[2][1] == Request(ids[2], "stop")
