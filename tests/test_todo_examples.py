"""The shared examples of the to-do list (docs/develop/testing-and-shipping.md), and
that the rules stand alone, so that another program can take the file as it is."""

import ast
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from familymon.policy import todo_rules
from familymon.policy.todo_rules import Counts, Goal, Theme, TodoError, TodoList, judge

EXAMPLES = json.loads((Path(__file__).parent / "data/todo_examples.json").read_text())["examples"]


@pytest.fixture(params=["UTC", "Pacific/Auckland"])
def computer_zone(request, monkeypatch):
    """The computer's own zone must not matter."""
    with monkeypatch.context() as m:
        m.setenv("TZ", request.param)
        time.tzset()
        yield
    time.tzset()


def _theme(name: str, total: int, closed: int, right: int) -> Theme:
    counts = Counts(closed, right, 0)
    return Theme(name, name, "maths", 1, total, counts, counts)


def _step(todo: TodoList, now: datetime, do: str, step: dict) -> TodoList:
    """Takes out of `step` all that it uses."""
    today = now.date()
    if do == "look":
        return todo
    if do == "study":
        themes = {name: _theme(name, **n) for name, n in step.pop("themes").items()}
        for due in todo.due(today):
            todo = judge(todo, due.task, themes, now)
        return todo
    task = step.pop("task")
    if do == "remove":
        return todo.remove(task, today)
    if do == "add":
        start = date.fromisoformat(step.pop("start", today.isoformat()))
        study = step.pop("study", None)
        return todo.add(
            task,
            start,
            step.pop("weekdays", ()),
            holds_from=todo.counts_from(start, today, school_time=step.pop("school_time")),
            task_id=task,
            study=Goal.from_dict(study) if study else None,
        )
    day = date.fromisoformat(step.pop("day"))
    return todo.say(do, task, day, now=now, by="somebody", entry_id=step.pop("id"))


def _check(todo: TodoList, today: date, then: dict) -> None:
    if "today" in then:
        assert today.isoformat() == then.pop("today")
    for text, expected in then.pop("days", {}).items():
        day = date.fromisoformat(text)
        tasks = {d.task.id: d.state for d in todo.due(day)}
        assert {"holds": todo.holds(day), "tasks": tasks} == expected, text
    if "held" in then:
        ahead = [today + timedelta(days=n) for n in range(14)]
        assert [d.isoformat() for d in ahead if todo.holds(d)] == then.pop("held")
    assert not then, "a field that nobody checks"


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e["name"])
def test_example(example, computer_zone):
    todo, zone = TodoList(), ZoneInfo(example["zone"])
    for step in json.loads(json.dumps(example["steps"])):  # a copy, it is used up
        now = datetime.fromisoformat(step.pop("at")).astimezone(zone)
        do, gives, then = step.pop("do"), step.pop("gives", None), step.pop("then", {})
        before = todo
        try:
            todo = _step(todo, now, do, step)
            got = "nothing new" if todo is before else "changed"
        except TodoError:
            got = "refused"
            step.clear()
        assert got == gives or (do == "look" and gives is None)
        assert not step, "a field that nobody used"
        _check(todo, now.date(), then)
        assert TodoList.from_dict(json.loads(json.dumps(todo.to_dict()))) == todo


def test_the_rules_stand_alone():
    """Nothing of familymon, no files, locks or network, and no clock."""
    source = Path(todo_rules.__file__).read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add("." * node.level + (node.module or ""))
    assert imported <= {
        "collections.abc",
        "dataclasses",
        "datetime",
        "json",
        "secrets",
        "typing",
        "unicodedata",
    }
    for asks in (".now(", ".today(", ".astimezone(", "open("):
        assert asks not in source
