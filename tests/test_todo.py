"""The to-do list: the day stays in school time until a parent approved it all."""

import json
import multiprocessing
import random
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from familymon.policy.enforcement import PolicyError
from familymon.policy.todo import TodoStore, parse_todo
from familymon.policy.todo_rules import (
    APPROVED,
    CLAIMED,
    KEEP_DAYS,
    OPEN,
    TASKS_MAX,
    TITLE_MAX,
    TodoError,
    TodoList,
    clean_title,
)

BERLIN = ZoneInfo("Europe/Berlin")
MON = date(2026, 6, 1)
TUE = MON + timedelta(days=1)
WED = MON + timedelta(days=2)
DAILY = range(7)


def at(day: date, hour: int = 15) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=BERLIN)


def claim(todo, task, day, now=None, entry=None):
    return todo.say("claim", task, day, now=now or at(day), by="child", entry_id=entry)


def approve(todo, task, day, now=None, entry=None):
    return todo.say("approve", task, day, now=now or at(day), by="parent", entry_id=entry)


def send_back(todo, task, day, now=None, entry=None):
    return todo.say("send_back", task, day, now=now or at(day), by="parent", entry_id=entry)


def states(todo: TodoList, day: date) -> dict[str, str]:
    return {d.task.title: d.state for d in todo.due(day)}


@pytest.fixture
def todo() -> TodoList:
    """`a` repeats daily, `b` is a one-off."""
    return TodoList().add("Dishwasher", MON, DAILY, task_id="a").add("Bananas", MON, task_id="b")


def test_an_empty_list_holds_nothing():
    assert not TodoList().holds(MON)


def test_claims_open_nothing_and_the_approval_of_all_does(todo):
    todo = claim(claim(todo, "a", MON), "b", MON)
    assert states(todo, MON) == {"Dishwasher": CLAIMED, "Bananas": CLAIMED}
    assert todo.holds(MON)
    todo = approve(todo, "a", MON)
    assert todo.holds(MON)
    todo = approve(todo, "b", MON)
    assert not todo.holds(MON)
    assert todo.holds(TUE)


def test_a_repeating_task_keeps_to_its_weekdays_and_is_not_carried_over():
    todo = TodoList().add("Bins", MON, [1, 1], task_id="a")
    assert [todo.holds(d) for d in (MON, TUE, WED)] == [False, True, False]
    with pytest.raises(TodoError, match="not on the list"):
        approve(todo, "a", MON)


def test_a_one_off_stays_until_it_is_approved_and_is_over_the_next_day(todo):
    todo = claim(todo, "b", MON)
    assert states(todo, TUE)["Bananas"] == CLAIMED  # nobody looked yet
    todo = approve(todo, "b", TUE)
    assert states(todo, MON)["Bananas"] == OPEN
    assert states(todo, TUE)["Bananas"] == APPROVED
    assert "Bananas" not in states(todo, WED)


def test_an_approval_for_yesterday_does_not_open_today():
    todo = approve(TodoList().add("Dishwasher", MON, DAILY, task_id="a"), "a", MON, at(TUE))
    assert not todo.holds(MON)
    assert todo.holds(TUE)


def test_a_task_added_to_an_open_day_does_not_close_it(todo):
    todo = approve(approve(todo, "a", MON), "b", MON)
    todo = todo.add("Tidy up", MON, holds_from=TUE, task_id="c")
    assert states(todo, MON)["Tidy up"] == OPEN
    assert not todo.holds(MON)
    assert approve(todo, "a", TUE).holds(TUE)
    assert not approve(approve(todo, "a", TUE), "c", MON, at(TUE)).holds(TUE)


def test_a_task_cannot_hold_before_it_starts():
    assert TodoList().add("Bins", TUE, holds_from=MON).tasks[0].holds_from == TUE


def test_a_late_claim_does_not_undo_an_approval(todo):
    todo = approve(approve(todo, "a", MON), "b", TUE)
    assert claim(todo, "a", MON, at(TUE)) is todo
    assert claim(todo, "b", MON, at(TUE)) is todo


def test_a_one_off_claimed_today_and_approved_for_yesterday_is_over(todo):
    todo = approve(claim(todo, "b", TUE), "b", MON, at(TUE))
    assert "Bananas" not in states(todo, TUE)


def test_what_is_sent_twice_counts_once(todo):
    # The approval comes again after another parent took it back.
    done = approve(todo, "a", MON, entry="1")
    back = send_back(done, "a", MON, entry="2")
    assert states(back, MON)["Dishwasher"] == OPEN
    assert approve(back, "a", MON, entry="1") is back
    # The "not done" comes again after the task was done properly.
    again = approve(claim(back, "a", MON, entry="3"), "a", MON, entry="4")
    assert send_back(again, "a", MON, entry="2") is again
    assert states(again, MON)["Dishwasher"] == APPROVED
    assert [(e.said, e.by) for e in again.log] == [
        ("approve", "parent"),
        ("send_back", "parent"),
        ("claim", "child"),
        ("approve", "parent"),
    ]
    assert again.add("Dishwasher", MON, DAILY, task_id="a") is again


def test_a_second_approval_sent_twice_does_not_open_the_day_again(todo):
    both = approve(approve(todo, "a", MON, entry="1"), "a", MON, entry="2")
    back = send_back(both, "a", MON, entry="3")
    assert approve(back, "a", MON, entry="2") is back
    assert states(back, MON)["Dishwasher"] == OPEN


def test_two_parents_may_say_the_same(todo):
    once = approve(todo, "b", MON)
    assert approve(once, "b", TUE) is once
    gone = once.remove("a", TUE)
    assert gone.remove("a", WED) is gone
    assert send_back(todo, "a", MON) is todo


def test_nothing_can_be_said_about_a_day_to_come(todo):
    for say in (claim, approve):
        with pytest.raises(TodoError, match="not come yet"):
            say(todo, "a", TUE, at(MON))


@pytest.fixture
def computer_in_utc(monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("TZ", "UTC")
        time.tzset()
        yield
    time.tzset()


def test_the_day_is_the_familys_and_not_the_computers(todo, computer_in_utc):
    past_midnight = datetime(2026, 6, 2, 0, 30, tzinfo=BERLIN)
    assert approve(todo, "a", TUE, past_midnight).log[0].day == TUE
    evening = datetime(2026, 6, 1, 21, 0, tzinfo=ZoneInfo("America/New_York"))
    assert evening.astimezone(UTC).date() == TUE
    with pytest.raises(TodoError, match="not come yet"):
        approve(todo, "a", TUE, evening)
    with pytest.raises(ValueError, match="time zone"):
        approve(todo, "a", MON, evening.replace(tzinfo=None))


def test_a_removed_task_leaves_earlier_days_alone(todo):
    todo = todo.remove("a", TUE)
    assert "Dishwasher" in states(todo, MON)
    assert "Dishwasher" not in states(todo, TUE)
    with pytest.raises(TodoError, match="no task"):
        todo.remove("nope", TUE)


def test_titles_are_one_line_that_can_be_seen():
    assert clean_title("  buy\n\tbananas \x07 now") == "buy bananas now"
    assert clean_title("abc\u202exyz\U000e0041") == "abcxyz"
    assert clean_title("🦸‍♂️ Spelling") == "🦸‍♂️ Spelling"
    for bad in ("", " \n ", "\u202e", "\u200b", "\u200d", "\u3164", "x" * (TITLE_MAX + 1)):
        with pytest.raises(TodoError):
            clean_title(bad)


def test_the_list_has_an_end_but_finished_one_offs_do_not_fill_it():
    todo = TodoList()
    for n in range(TASKS_MAX + 5):
        todo = approve(todo.add(f"Done {n}", MON, task_id=f"d{n}"), f"d{n}", MON)
    for n in range(TASKS_MAX):
        todo = todo.add(f"Task {n}", MON, task_id=f"t{n}")
    with pytest.raises(TodoError, match="full"):
        todo.add("One more", MON)
    assert todo.remove("t0", MON).add("One more", MON)


@pytest.mark.parametrize("bad", [[7], [-1], [True], ["mon"]])
def test_bad_weekdays(bad):
    with pytest.raises(TodoError, match="weekdays"):
        TodoList().add("Bins", MON, bad)


def test_the_policy_section():
    assert not parse_todo({})
    assert not parse_todo({"todo": False})
    assert not parse_todo({"todo": {"enabled": False}})
    assert parse_todo({"todo": {"enabled": True}})
    for bad in (True, [], {}, {"enabled": "maybe"}, {"enabled": True, "closes": ["games"]}):
        with pytest.raises(PolicyError):
            parse_todo({"todo": bad})


def test_the_file(tmp_path, todo):
    store = TodoStore(tmp_path / "state" / "todo.json")
    assert store.load() == TodoList()
    todo = approve(claim(todo, "a", MON), "b", MON).remove("a", TUE)
    assert store.change(lambda _: todo, MON) == todo == store.load()
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in store.path.parent.iterdir()) == [".todo.json.lock", "todo.json"]


GOOD = {"id": "a", "title": "x", "start": "2026-06-01", "holds_from": "2026-06-01", "weekdays": []}


@pytest.mark.parametrize(
    "bad",
    [
        [],
        None,
        {},
        {"version": 1, "tasks": {}, "log": []},
        {"version": 1, "tasks": "", "log": ""},
        {"version": 1, "tasks": [], "log": {}},
        {"version": 2, "tasks": [], "log": []},
        {"version": 1, "tasks": [], "log": [], "opened": "2026-06-01"},
        {"version": 1, "tasks": [], "log": [{}]},
        {"version": 1, "tasks": [3], "log": []},
        {"version": 1, "tasks": [{**GOOD, "start": 5}], "log": []},
        {"version": 1, "tasks": [{**GOOD, "end": "2026-06-02"}], "log": []},
        {"version": 1, "tasks": [GOOD, GOOD], "log": []},
    ],
)
def test_a_damaged_file_is_never_an_empty_list_and_is_left_alone(tmp_path, bad):
    path = tmp_path / "todo.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(TodoError, match="cannot be read"):
        TodoStore(path).change(lambda t: t.add("x", MON), MON)
    assert json.loads(path.read_text()) == bad


def test_other_damage(tmp_path):
    path = tmp_path / "todo.json"
    for text in ("", "{", "[" * 200_000):
        path.write_text(text)
        with pytest.raises(TodoError, match="cannot be read"):
            TodoStore(path).load()


def test_old_things_are_dropped_and_no_finished_one_off_comes_back(todo):
    later = MON + timedelta(days=KEEP_DAYS + 5)
    todo = approve(approve(approve(todo, "a", MON), "b", MON), "a", later)
    kept = todo.pruned(later)
    assert [t.id for t in kept.tasks] == ["a"]
    assert [e.day for e in kept.log] == [later]


def test_a_wrong_clock_deletes_nothing(todo):
    todo = approve(approve(todo, "a", MON), "b", MON)
    assert todo.pruned(MON + timedelta(days=5000)) == todo


def _approve_many(path, names):
    for name in names:
        TodoStore(path).change(lambda t, n=name: approve(t, n, MON), MON)


def test_two_programs_at_once_lose_nothing(tmp_path):
    path = tmp_path / "todo.json"
    names = [f"t{n}" for n in range(60)]
    todo = TodoList()
    for n in names:
        todo = todo.add(n, MON, task_id=n)
    TodoStore(path).change(lambda _: todo, MON)
    run = multiprocessing.get_context("spawn").Process
    both = [run(target=_approve_many, args=(path, names[i::2])) for i in (0, 1)]
    for p in both:
        p.start()
    for p in both:
        p.join(30)
    assert [p.exitcode for p in both] == [0, 0]
    assert not TodoStore(path).load().holds(MON)


def test_only_what_a_parent_said_last_opens_a_day():
    """Against a plain model: per task and day, what was said last by a parent."""
    rng = random.Random(7)
    for _ in range(300):
        todo = TodoList().add("A", MON, DAILY, task_id="a").add("B", MON, [0, 2, 4], task_id="b")
        done: set[tuple[str, date]] = set()
        sent: list[tuple] = []
        for n in range(6):
            today = MON + timedelta(days=n)
            for _ in range(rng.randrange(8)):
                if sent and rng.random() < 0.3:
                    how, *what = rng.choice(sent)  # delivered once more
                    assert how(todo, *what) is todo
                    continue
                how = rng.choice([claim, claim, approve, send_back])
                what = (rng.choice("ab"), MON + timedelta(days=rng.randrange(7)), at(today))
                what = (*what, str(len(sent)))
                try:
                    todo = how(todo, *what)
                except TodoError:
                    continue
                sent.append((how, *what))
                if how is approve:
                    done.add(what[:2])
                elif how is send_back:
                    done.discard(what[:2])
            assert TodoList.from_dict(json.loads(json.dumps(todo.to_dict()))) == todo
            for day in (MON + timedelta(days=k) for k in range(7)):
                due = {d.task.id: d.state == APPROVED for d in todo.due(day)}
                assert due == {t: (t, day) in done for t in due}
                assert todo.holds(day) == (not all(due.values()))
