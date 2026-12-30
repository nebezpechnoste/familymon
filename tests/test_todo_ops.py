"""The to-do commands. They keep the list; nothing closes because of it yet."""

import json
import threading
from datetime import timedelta

import pytest
from click.testing import CliRunner
from sqlalchemy import select

from familymon import ops
from familymon.cli import main
from familymon.config import db_path, todo_path
from familymon.storage.models import Event
from familymon.storage.session import make_engine, make_session_factory
from tests.test_routines import EXAMPLE, _mon, state  # noqa: F401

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
    assert "does not hold" in r["takes_effect"]["todo"]


def test_an_unfinished_list_closes_nothing_yet():
    before = ops.routine_show(_mon(15))
    ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")
    ops.todo_add("Bananas", start=TODAY, now=_mon(9))
    assert ops.routine_show(_mon(15)) == before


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
