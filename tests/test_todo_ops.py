"""The to-do commands, and the day staying in school time until the list is approved."""

import json
import threading
from datetime import datetime, timedelta

import pytest
from click.testing import CliRunner
from sqlalchemy import select

from familymon import cli, notify, ops
from familymon.cli import main
from familymon.config import db_path, routines_path, todo_path
from familymon.policy import webblock
from familymon.policy.routines import RoutineStore, new_period
from familymon.policy.schedule import Schedule, ScheduleBlock
from familymon.policy.todo import TodoStore
from familymon.policy.webblock import WebBlockConfig, describe, plan_web_block
from familymon.storage.models import Event
from familymon.storage.session import make_engine, make_session_factory
from tests.test_routines import EXAMPLE, _mon, state  # noqa: F401
from tests.test_webblock import EXT, SCHED, TABLE

pytestmark = pytest.mark.usefixtures("state")

TODAY = _mon(15).date()


@pytest.fixture
def school_time(monkeypatch):
    """Is the block up at the moment of adding?"""
    now = {"school_block": True}
    monkeypatch.setattr(ops, "routine_show", lambda _now: now)
    return now


def show(day=TODAY):
    return {t["title"]: t["state"] for t in ops.todo_show(day)["tasks"]}


def test_add_approve_and_send_back(school_time):
    a = ops.todo_add("Dishwasher", every="daily", now=_mon(12))
    b = ops.todo_add("Bananas", now=_mon(12))
    assert ops.todo_approve(a["id"], now=_mon(13))["unfinished"]
    assert not ops.todo_approve(b["id"], now=_mon(13))["unfinished"]
    assert show() == {"Dishwasher": "approved", "Bananas": "approved"}
    assert ops.todo_send_back(b["id"], now=_mon(14))["unfinished"]
    assert show() == {"Dishwasher": "approved", "Bananas": "open"}
    ops.todo_remove(b["id"], now=_mon(14))
    assert show() == {"Dishwasher": "approved"}
    r = ops.todo_show(TODAY)
    assert (r["unfinished"], r["enforced"]) == (False, False)


def test_a_task_added_after_the_day_opened_counts_from_the_next_day(school_time):
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    early = ops.todo_add("In school time", now=_mon(9))
    assert early["holds_from"] == TODAY.isoformat()
    school_time["school_block"] = False
    # The list holds the day itself, so it has not opened.
    assert ops.todo_add("Unfinished", now=_mon(16))["holds_from"] == TODAY.isoformat()
    for t in ops.todo_show(TODAY)["tasks"]:
        ops.todo_approve(t["id"], now=_mon(17))
    assert ops.todo_add("Too late", now=_mon(18))["holds_from"] == tomorrow
    r = ops.todo_show(TODAY)
    assert show()["Too late"] == "open"
    assert not r["unfinished"]
    assert ops.todo_show(tomorrow)["unfinished"]


def test_the_real_school_block_decides():
    # No timetable and no routine by hand: the afternoon is open.
    assert ops.todo_add("Tidy up", now=_mon(15))["holds_from"] > TODAY.isoformat()


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("daily", 7),
        ("Weekdays", 5),
        ("weekends", 2),
        ("mon,thu", 2),
        ("Monday, thursday", 2),
    ],
)
def test_every(school_time, text, days):
    assert len(ops.todo_add("Bins", every=text, now=_mon(9))["every"]) == days


def test_what_makes_no_sense_is_refused(school_time):
    for bad in ("", "mo", "mon;tue", "8"):
        with pytest.raises(ops.OpsError, match="give daily"):
            ops.todo_add("Bins", every=bad, now=_mon(9))
    with pytest.raises(ops.OpsError, match="is over"):
        ops.todo_add("Bins", start=TODAY - timedelta(days=1), now=_mon(9))
    with pytest.raises(ops.OpsError, match="needs a title"):
        ops.todo_add(" ", now=_mon(9))
    with pytest.raises(ops.OpsError, match="no task"):
        ops.todo_approve("nope", now=_mon(9))
    assert not todo_path().exists()


def test_a_damaged_list_is_reported_and_left_alone(school_time):
    todo_path().write_text("{")
    for call in (
        lambda: ops.todo_show(TODAY),
        lambda: ops.todo_add("Bins", now=_mon(9)),
        lambda: ops.todo_approve("a", now=_mon(9)),
    ):
        with pytest.raises(ops.OpsError, match="cannot be read"):
            call()
    assert todo_path().read_text() == "{"


def test_a_policy_that_is_no_yaml_is_a_sentence():
    (todo_path().parent / "policy.yaml").write_text("a: [")
    with pytest.raises(ops.OpsError, match="cannot show"):
        ops.todo_show(TODAY)


def test_a_task_removed_before_its_first_day_is_gone(school_time):
    t = ops.todo_add("Later", start=TODAY + timedelta(days=2), now=_mon(9))
    assert [o["title"] for o in ops.todo_show(TODAY)["other_tasks"]] == ["Later"]
    ops.todo_remove(t["id"], now=_mon(10))
    assert ops.todo_show(TODAY)["other_tasks"] == []


def test_removing_a_task_that_is_long_over(school_time):
    """Saving drops it from the file, and that is no error."""
    old = ops.todo_add("Bananas", now=_mon(9))
    ops.todo_approve(old["id"], now=_mon(9))
    daily = ops.todo_add("Dishwasher", every="daily", now=_mon(9))
    for n in range(1, 401):
        store = TodoStore(todo_path())
        when = _mon(9) + timedelta(days=n)
        if n % 40 == 0:  # often enough that the clock is not taken for a wrong one
            store.change(
                lambda t, w=when: t.say(
                    "approve", daily["id"], w.date(), now=w.astimezone(), by="p"
                ),
                when.date(),
            )
    late = _mon(9) + timedelta(days=401)
    assert ops.todo_remove(old["id"], now=late)["title"] == "Bananas"
    assert old["id"] not in {t.id for t in TodoStore(todo_path()).load().tasks}


def test_changes_at_the_same_time_all_survive(school_time):
    names = [f"Task {n}" for n in range(12)]
    threads = [
        threading.Thread(target=ops.todo_add, args=(n,), kwargs={"now": _mon(9)}) for n in names
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(show()) == sorted(names)


def test_each_change_is_an_event(school_time):
    make_engine(db_path())
    t = ops.todo_add("Bananas", now=_mon(9))
    ops.todo_approve(t["id"], now=_mon(9))
    ops.todo_send_back(t["id"], now=_mon(9))
    ops.todo_remove(t["id"], now=_mon(9))
    with make_session_factory(make_engine(db_path()))() as s:
        got = [(e.kind, e.data["title"]) for e in s.scalars(select(Event).order_by(Event.id))]
    kinds = ["todo_add", "todo_approve", "todo_send_back", "todo_remove"]
    assert got == [(k, "Bananas") for k in kinds]


def test_the_policy_section_is_checked():
    assert ops.validate_policy(EXAMPLE)["summary"]["todo"] == {"enabled": False}
    good = ops.validate_policy(EXAMPLE + "\ntodo: {enabled: true}\n")
    assert good["ok"]
    assert good["summary"]["todo"] == {"enabled": True}
    with pytest.raises(ops.OpsError, match="todo must be"):
        ops.policy_write(EXAMPLE + "\ntodo: {enabled: maybe}\n")
    r = ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")
    assert "every minute" in r["takes_effect"]["todo"]
    # Without the lesson block there is nothing that the list could hold.
    alone = ops.validate_policy("web_block: {enabled: false}\ntodo: {enabled: true}\n")
    assert any("needs web_block.enabled" in e for e in alone["errors"])


# ---- the hold --------------------------------------------------------------------

CFG = WebBlockConfig(enabled=True)


def _ours(plan):
    return plan.document["3rdparty"]["extensions"][EXT.id]


def _enable():
    ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")


@pytest.mark.parametrize("now", [_mon(15), _mon(15) + timedelta(days=5)])  # Monday, Saturday
@pytest.mark.parametrize("schedule", [SCHED, None])
def test_an_unfinished_list_is_school_time(now, schedule):
    plan = plan_web_block(CFG, schedule, now, TABLE, extension=EXT, todo=True)
    by_hand = plan_web_block(
        CFG, None, now, TABLE, extension=EXT, routine=new_period("school", until=None, now=now)
    )
    assert plan.block is not None
    assert plan.todo
    assert plan.blocked == by_hand.blocked
    assert plan.document["URLBlocklist"] == by_hand.document["URLBlocklist"]
    assert "youtube.com" not in plan.blocked  # the parent's choice for now
    assert "until the to-do list is approved" in describe(plan)
    ours = _ours(plan)
    assert (ours["todo"], ours["until"], ours["active"]) == (True, "", True)
    assert "todo" not in _ours(by_hand)


def test_a_lesson_goes_first_and_the_list_after_it():
    lesson = plan_web_block(CFG, SCHED, _mon(9, 30), TABLE, extension=EXT, todo=True)
    assert lesson == plan_web_block(CFG, SCHED, _mon(9, 30), TABLE, extension=EXT)
    assert plan_web_block(CFG, SCHED, _mon(12), TABLE, todo=True).todo
    assert plan_web_block(CFG, SCHED, _mon(12), TABLE).block is None


def test_free_time_by_hand_lifts_the_list():
    free = new_period("free", until=None, now=_mon(15))
    plan = plan_web_block(CFG, SCHED, _mon(15), TABLE, routine=free, todo=True)
    assert plan.block is None
    assert not plan.todo


def test_the_buttons_for_youtube_and_games_still_count():
    plan = plan_web_block(CFG, None, _mon(15), TABLE, extension=EXT, todo=True, youtube="block")
    assert "youtube.com" in plan.blocked
    assert _ours(plan)["no_youtube"]
    games = plan_web_block(CFG, None, _mon(15), TABLE, todo=True, no_games=True)
    assert games.todo
    assert games.no_games


def test_with_the_lesson_block_off_the_list_does_nothing():
    off = plan_web_block(WebBlockConfig(enabled=False), None, _mon(15), TABLE, todo=True)
    assert off.document is None


def test_the_day_opens_with_the_last_approval():
    _enable()
    a = ops.todo_add("Dishwasher", every="daily", now=_mon(9))
    ops.todo_add("Later", start=TODAY + timedelta(days=2), now=_mon(9))
    # The day was open when it was added, so it holds from the next day on.
    assert not ops.routine_show(_mon(15))["todo_holds"]
    tue = _mon(15) + timedelta(days=1)
    r = ops.routine_show(tue)
    assert r["todo_holds"]
    assert r["school_block"]
    assert ops.todo_show(tue.date())["enforced"]
    ops.todo_approve(a["id"], now=tue)
    assert not ops.routine_show(tue)["school_block"]
    ops.todo_send_back(a["id"], now=tue)
    assert ops.routine_show(tue)["school_block"]


def test_the_list_holds_only_when_the_policy_says_so(school_time):
    ops.todo_add("Dishwasher", now=_mon(9))
    school_time.clear()
    assert not ops.todo_show(TODAY)["enforced"]
    from familymon.policy.todo import list_holds

    assert list_holds({}, todo_path(), TODAY) == (False, None)
    assert list_holds({"todo": {"enabled": True}}, todo_path(), TODAY) == (True, None)


def test_a_damaged_list_holds_and_says_so_but_free_time_opens():
    _enable()
    todo_path().write_text("{")
    r = ops.routine_show(_mon(15))
    assert r["todo_holds"]
    assert "cannot be read" in r["todo_error"]
    RoutineStore(routines_path()).save([new_period("free", until=None, now=_mon(15))])
    assert not ops.routine_show(_mon(15))["school_block"]


@pytest.mark.parametrize("damaged", [False, True])
def test_the_tick(monkeypatch, damaged):
    """The real command, with the file, the sweep and the notice faked."""
    _enable()
    make_engine(db_path())
    if damaged:
        todo_path().write_text("{")
    else:
        ops.todo_add("Dishwasher", start=datetime.now().date(), now=datetime.now())
        d = json.loads(todo_path().read_text())
        d["tasks"][0]["holds_from"] = d["tasks"][0]["start"]
        todo_path().write_text(json.dumps(d))
    written, told = [], []
    monkeypatch.setattr(webblock, "reconcile", lambda _p, doc: written.append(doc) or True)
    closed = [webblock.Closed(1, "/usr/lib/firefox/firefox", "browser")]
    monkeypatch.setattr(cli, "_sweep_forbidden", lambda *_, **__: closed)
    for tail in ("_look_after_break", "_hold_games_off", "_publish_limits"):
        monkeypatch.setattr(cli, tail, lambda: None)
    monkeypatch.setattr(notify, "send_as", lambda *a, **_: told.append(a[1]))
    r = CliRunner().invoke(main, ["enforce", "web-block"])
    assert r.exit_code == 0, r.output
    assert "URLBlocklist" in written[0]
    assert "until the to-do list is approved" in r.output
    assert ("cannot be used" in r.output) == damaged
    assert told == ["Your to-do list isn't approved yet"]
    with make_session_factory(make_engine(db_path()))() as s:
        (event,) = s.scalars(select(Event).where(Event.kind == "web_block"))
    assert event.data["todo"]
    assert ("todo_error" in event.data) == damaged


def test_a_damaged_list_leaves_the_lesson_alone():
    _enable()
    todo_path().write_text("{")
    lesson = Schedule(blocks=[ScheduleBlock("Monday", _mon(9).time(), _mon(10).time(), "Maths")])
    plan = plan_web_block(CFG, lesson, _mon(9, 30), TABLE, todo=True)
    assert plan.block.subject == "Maths"


def test_the_commands():
    def run(*args):
        r = CliRunner().invoke(main, ["todo", *args])
        assert r.exit_code == 0, r.output
        return r.output

    assert "added" in run("add", "Dishwasher", "--every", "daily")
    assert "nothing" in run("show", "--day", "2020-01-01")
    (task,) = json.loads(run("show", "--json"))["tasks"]
    assert "Dishwasher" in run("show")
    assert "approved: Dishwasher" in run("approve", task["id"])
    assert "sent back: Dishwasher" in run("send-back", task["id"])
    assert "removed" in run("remove", task["id"])
    bad = CliRunner().invoke(main, ["todo", "approve", "nope"])
    assert bad.exit_code != 0
    assert "there is no task" in bad.output
