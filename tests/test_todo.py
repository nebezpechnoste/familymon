"""The to-do list and its gate: only a parent's approval opens anything."""

import random
from datetime import date, datetime, timedelta

import pytest

from familymon.policy.enforcement import PolicyError
from familymon.policy.todo import (
    APPROVED,
    CLAIMED,
    KEEP_DAYS,
    OPEN,
    TASKS_MAX,
    TITLE_MAX,
    TodoError,
    TodoList,
    TodoStore,
    clean_title,
    parse_todo,
)

MON = date(2026, 6, 1)
TUE = MON + timedelta(days=1)
BOTH = frozenset({"games", "youtube"})
DAILY = range(7)


def at(day: date, hour: int = 15) -> datetime:
    return datetime(day.year, day.month, day.day, hour)


def states(todo: TodoList, day: date) -> dict[str, str]:
    return {d.task.title: d.state for d in todo.due(day)}


def ids(todo: TodoList) -> dict[str, str]:
    return {t.title: t.id for t in todo.tasks}


@pytest.fixture
def todo() -> TodoList:
    return TodoList().add("Dishwasher", MON, DAILY).add("Bananas", MON)


def test_an_empty_list_closes_nothing():
    assert TodoList().gate(BOTH, MON).closes == frozenset()


def test_a_claim_opens_nothing_and_the_approval_of_all_does(todo):
    a, b = ids(todo).values()
    todo = todo.claim(a, MON, at(MON)).claim(b, MON, at(MON))
    assert states(todo, MON) == {"Dishwasher": CLAIMED, "Bananas": CLAIMED}
    assert todo.gate(BOTH, MON).closes == BOTH
    todo = todo.approve(a, MON, at(MON))
    assert todo.gate(BOTH, MON).closes == BOTH
    assert [d.task.title for d in todo.gate(BOTH, MON).waiting] == ["Bananas"]
    todo = todo.approve(b, MON, at(MON))
    assert todo.gate(BOTH, MON) == type(todo.gate(BOTH, MON))(frozenset(), ())


def test_a_repeating_task_starts_afresh_every_day(todo):
    a = ids(todo)["Dishwasher"]
    todo = todo.approve(a, MON, at(MON))
    assert states(todo, MON)["Dishwasher"] == APPROVED
    assert states(todo, TUE)["Dishwasher"] == OPEN


def test_a_repeating_task_keeps_to_its_weekdays():
    todo = TodoList().add("Bins", MON, [1, 1])
    assert not todo.due(MON)
    assert states(todo, TUE) == {"Bins": OPEN}
    with pytest.raises(TodoError, match="not on the list"):
        todo.approve(todo.tasks[0].id, MON, at(MON))


def test_a_one_off_stays_until_it_is_approved_and_is_over_the_next_day(todo):
    b = ids(todo)["Bananas"]
    todo = todo.claim(b, MON, at(MON))
    assert states(todo, TUE)["Bananas"] == CLAIMED  # nobody looked yet
    todo = todo.approve(b, TUE, at(TUE))
    assert states(todo, TUE)["Bananas"] == APPROVED
    assert "Bananas" not in states(todo, TUE + timedelta(days=1))
    assert len(todo.marks) == 1


def test_an_approval_for_yesterday_does_not_open_today():
    todo = TodoList().add("Dishwasher", MON, DAILY)
    todo = todo.approve(todo.tasks[0].id, MON, at(TUE))
    assert todo.gate(BOTH, MON).closes == frozenset()
    assert todo.gate(BOTH, TUE).closes == BOTH


def test_a_late_or_repeated_claim_takes_nothing_back(todo):
    a = ids(todo)["Dishwasher"]
    todo = todo.approve(a, MON, at(MON))
    assert todo.claim(a, MON, at(MON, 16)) is todo


def test_a_late_claim_for_a_one_off_does_not_undo_its_approval(todo):
    b = ids(todo)["Bananas"]
    todo = todo.approve(b, TUE, at(TUE))
    assert todo.claim(b, MON, at(TUE, 16)) is todo


def test_a_one_off_claimed_today_and_approved_for_yesterday_is_over(todo):
    b = ids(todo)["Bananas"]
    todo = todo.claim(b, TUE, at(TUE)).approve(b, MON, at(TUE))
    assert "Bananas" not in states(todo, TUE)
    assert [m.state for m in todo.marks] == [APPROVED]


def test_nothing_can_be_said_about_a_day_to_come(todo):
    a = ids(todo)["Dishwasher"]
    for say in (todo.claim, todo.approve):
        with pytest.raises(TodoError, match="not come yet"):
            say(a, TUE, at(MON))


def test_sent_back(todo):
    a = ids(todo)["Dishwasher"]
    with pytest.raises(TodoError, match="nobody said"):
        todo.send_back(a, MON)
    for say in (todo.claim, todo.approve):
        assert states(say(a, MON, at(MON)).send_back(a, MON), MON)["Dishwasher"] == OPEN


def test_a_parent_opens_one_day_in_spite_of_the_list(todo):
    todo = todo.open_anyway(MON)
    assert todo.gate(BOTH, MON).closes == frozenset()
    assert len(todo.gate(BOTH, MON).waiting) == 2
    assert todo.gate(BOTH, TUE).closes == BOTH
    assert todo.close_again().gate(BOTH, MON).closes == BOTH


def test_a_removed_task_leaves_earlier_days_alone(todo):
    a = ids(todo)["Dishwasher"]
    todo = todo.remove(a, TUE)
    assert "Dishwasher" in states(todo, MON)
    assert "Dishwasher" not in states(todo, TUE)
    with pytest.raises(TodoError, match="already"):
        todo.remove(a, TUE)
    with pytest.raises(TodoError, match="no task"):
        todo.remove("nope", TUE)


def test_titles_are_one_plain_line():
    assert clean_title("  buy\n\tbananas \x07") == "buy bananas"
    assert clean_title("abc\u202exyz") == "abcxyz"
    assert clean_title("🦸‍♂️ Spelling") == "🦸‍♂️ Spelling"
    for bad in ("", " \n ", "\u202e", "x" * (TITLE_MAX + 1)):
        with pytest.raises(TodoError):
            clean_title(bad)


def test_the_list_has_an_end():
    todo = TodoList()
    for n in range(TASKS_MAX):
        todo = todo.add(f"Task {n}", MON)
    with pytest.raises(TodoError, match="full"):
        todo.add("One more", MON)
    assert todo.remove(todo.tasks[0].id, MON).add("One more", MON)


def test_finished_one_offs_do_not_fill_the_list():
    todo = TodoList()
    for n in range(TASKS_MAX + 5):
        todo = todo.add(f"Task {n}", MON)
        todo = todo.approve(todo.tasks[-1].id, MON, at(MON))
    assert not todo.gate(BOTH, MON).closes


@pytest.mark.parametrize("bad", [[7], [-1], [True], ["mon"]])
def test_bad_weekdays(bad):
    with pytest.raises(TodoError, match="weekdays"):
        TodoList().add("Bins", MON, bad)


def test_the_policy_section():
    assert parse_todo({}) == parse_todo({"todo": False}) == frozenset()
    assert parse_todo({"todo": {"closes": ["games", "youtube"]}}) == BOTH
    assert parse_todo({"todo": {"closes": []}}) == frozenset()
    for bad in (
        True,
        [],
        {},
        {"closes": "games"},
        {"closes": ["tv"]},
        {"closes": [[]]},
        {"closes": ["games"], "enabled": True},
    ):
        with pytest.raises(PolicyError):
            parse_todo({"todo": bad})


def test_the_file(tmp_path, todo):
    store = TodoStore(tmp_path / "state" / "todo.json")
    assert store.load() == TodoList()
    a, b = ids(todo).values()
    todo = todo.claim(a, MON, at(MON)).approve(b, MON, at(MON)).open_anyway(MON).remove(a, TUE)
    store.save(todo, MON)
    assert store.load() == todo
    assert store.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "null",
        "{}",
        '{"tasks": [], "marks": [{}]}',
        '{"tasks": [3], "marks": []}',
        '{"tasks": [{"id": "a", "title": "x", "start": 5}], "marks": []}',
    ],
)
def test_a_damaged_file_is_never_an_empty_list(tmp_path, text):
    path = tmp_path / "todo.json"
    path.write_text(text)
    with pytest.raises(TodoError, match="cannot be read"):
        TodoStore(path).load()


def test_old_things_are_dropped_and_no_finished_one_off_comes_back(todo):
    a, b = ids(todo).values()
    todo = todo.approve(a, MON, at(MON)).approve(b, MON, at(MON))
    much_later = MON + timedelta(days=KEEP_DAYS + 1)
    kept = todo.pruned(much_later)
    assert [t.title for t in kept.tasks] == ["Dishwasher"]
    assert not kept.marks
    assert states(kept, much_later) == {"Dishwasher": OPEN}


def test_no_order_of_claims_opens_a_day_without_a_parent(tmp_path):
    """Whatever the child sends, and however the file is written in between,
    the gate opens on exactly the days a parent approved everything for."""
    rng = random.Random(7)
    store = TodoStore(tmp_path / "todo.json")
    for _ in range(200):
        todo = TodoList().add("A", MON, DAILY).add("B", MON, [0, 2, 4]).add("C", MON)
        approved: set[tuple[str, date]] = set()
        for n in range(6):
            today = MON + timedelta(days=n)
            for _ in range(rng.randrange(6)):
                task, day = rng.choice(todo.tasks), MON + timedelta(days=rng.randrange(7))
                try:
                    if rng.random() < 0.7:
                        todo = todo.claim(task.id, day, at(today))
                    else:
                        todo = todo.approve(task.id, day, at(today))
                        approved.add((task.id, day))
                except TodoError:
                    pass
            store.save(todo, today)
            assert store.load() == todo
            for m in todo.marks:
                assert m.state == CLAIMED or (m.task, m.day) in approved
            # ... and no approval is lost, whatever is claimed after it.
            assert {t for t, _ in approved} == {m.task for m in todo.marks if m.state == APPROVED}
            for d in todo.due(today):
                if (d.task.id, today) not in approved:
                    assert d.state != APPROVED
                    assert todo.gate(BOTH, today).closes == BOTH
