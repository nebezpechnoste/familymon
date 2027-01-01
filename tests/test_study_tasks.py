"""Study tasks on the to-do list: adding them, the look every two minutes, and what
the child and the parent see."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from familymon import ops
from familymon.child_list import render
from familymon.cli import main
from familymon.config import child_list_dir, study_path, todo_path
from familymon.policy.claims import write_claim
from familymon.policy.study import StudyError, parse_progress
from familymon.policy.todo import TodoStore
from familymon.policy.todo_rules import TodoError
from familymon.policy.webblock import parse_web_block, plan_web_block
from tests.test_claims import _states, _today, claims  # noqa: F401
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_dashboard_control import AUTH
from tests.test_extra_time import kpr, web  # noqa: F401
from tests.test_routines import EXAMPLE, state  # noqa: F401
from tests.test_study import (
    DONE,
    GOOD,
    POOR,
    _send,
    answer,
    certificates,  # noqa: F401
    serve,  # noqa: F401
    theme,
)
from tests.test_todo_dashboard import _say, _told
from tests.test_webblock import TABLE

TODAY = date.today()
UNITS = Path(__file__).parent.parent / "deploy" / "deb" / "systemd-system"


def _policy(**study):
    text = EXAMPLE + "\ntodo: {enabled: true}\nstudy: " + json.dumps({**GOOD, **study}) + "\n"
    ops.policy_write(text)


class StudyApp:
    """Stands in for the other program: its themes, or what goes wrong."""

    def __init__(self):
        self.themes = [theme("algebra", 10, 7, 5), theme("ratio", 0, 0, 0), theme("next", week=4)]
        self.fault = None
        self.asked = 0

    def __call__(self, _cfg):
        self.asked += 1
        if self.fault is not None:
            raise self.fault
        return parse_progress(json.dumps(answer(*self.themes)))

    def patch(self, monkeypatch):
        """For the command line, which asks by itself."""
        from familymon.policy import study

        monkeypatch.setattr(study, "fetch_for_new_task", self)

    def finish(self, best=DONE):
        self.themes = [theme("algebra", best=best), theme("ratio", best=best)]


@pytest.fixture
def app(state, claims, monkeypatch):  # noqa: F811
    _policy()
    # Added in school time, so that a task counts today whatever the hour of the test.
    real = ops.routine_show
    monkeypatch.setattr(ops, "routine_show", lambda now: {**real(now), "school_block": True})
    return StudyApp()


@pytest.fixture
def events(monkeypatch):
    got = []
    monkeypatch.setattr(ops, "_audit", lambda kind, data: got.append((kind, data)))
    return got


def _add(app, week=3, **more):
    """One task, with what the result says about all of them."""
    got = ops.todo_add_study(week, fetch=app, **more)
    (task,) = got.pop("tasks")
    return {**got, **task}


def _themes(app, *ids, **more):
    return ops.todo_add_study(themes=ids, fetch=app, **more)["tasks"]


def _run(*args, code=0):
    r = CliRunner().invoke(main, ["todo", *args])
    assert r.exit_code == code, r.output
    return " ".join(r.output.split())


def _look(app, tmp_path, now=None):
    out = tmp_path / "answer.json"
    out.unlink(missing_ok=True)
    ops.study_fetch(out, fetch=app, now=now)
    return ops.study_apply(out, now=now)


def _shown():
    (t,) = ops.todo_show()["tasks"]
    return t["study"]


# ---- adding ----------------------------------------------------------------------


def test_add_a_week(app):
    t = _add(app)
    assert t["title"] == "Finish Week 3"
    # It opens by itself unless a parent wants to look first.
    assert t["study"] == {"themes": ["algebra", "ratio"], "min_right": 60, "opens": True}
    assert [(x["title"], x["left"], x["total"]) for x in t["themes"]] == [
        ("Algebra", 4, 14),
        ("Ratio", 14, 14),
    ]
    assert (t["left"], t["total"], t["blocked"]) == (18, 28, False)
    # Shown at once, without waiting for the next look.
    got = _shown()
    assert (got["closed"], got["total"], got["right"], got["first"]) == (10, 28, 7, 5)
    assert (got["next"], got["finished"], got["fault"]) == ("algebra", False, None)
    (seen,) = _today()["tasks"]
    assert seen["study"]["link"] == "https://study.example/kid/t/algebra"
    assert "right" not in seen["study"]  # for the parent


def test_the_goal_does_not_move(app, tmp_path):
    _add(app)
    app.finish()
    app.themes.append(theme("late", 0, 0, 0))  # put into week 3 afterwards
    assert _look(app, tmp_path)
    assert _shown()["themes"] == ["algebra", "ratio"]


def test_a_dry_run_saves_nothing(app):
    t = _add(app, dry_run=True, ask_parent=True, min_right=80, title="Maths, week 3")
    assert (t["id"], t["title"], t["left"]) == (None, "Maths, week 3", 18)
    assert t["study"] == {"themes": ["algebra", "ratio"], "min_right": 80, "opens": False}
    assert not todo_path().exists()
    assert not study_path().exists()
    plain = ops.todo_add("Bins", dry_run=True)
    assert plain["id"] is None
    assert not todo_path().exists()


def test_what_cannot_be_added(app):
    app.themes.append(theme("cells", subject="biology"))
    with pytest.raises(ops.OpsError, match="several subjects, name one: biology, maths"):
        _add(app)
    assert _add(app, subject="Biology", dry_run=True)["study"]["themes"] == ["cells"]
    with pytest.raises(ops.OpsError, match="no questions for week 9"):
        _add(app, 9)
    app.finish()
    with pytest.raises(ops.OpsError, match="finished already, 24 of 28 right"):
        _add(app)
    app.fault = StudyError("unreachable", "the study app cannot be reached")
    with pytest.raises(ops.OpsError, match="cannot be reached"):
        _add(app)
    ops.policy_write(EXAMPLE)
    with pytest.raises(ops.OpsError, match="no `study` section"):
        _add(app)
    assert not todo_path().exists()


def test_a_week_that_is_answered_with_too_few_right(app, monkeypatch):
    """It can be added, and the command says what will come of it."""
    app.finish(POOR)
    app.patch(monkeypatch)

    def add(*more):
        r = CliRunner().invoke(main, ["todo", "add", "--study-week", "3", *more])
        assert r.exit_code == 0, r.output
        return r.output

    out = add("--dry-run")
    assert "all 28 questions are answered already, and only 6 were right (60% needed)" in out
    assert "goes straight to a parent and is not approved by itself" in out
    assert "approved by itself if" not in out
    out = add("--ask-parent")
    assert "goes straight to a parent\n" in out


def test_a_theme_that_is_missing_while_adding(app, monkeypatch):
    """The themes of a task are fixed then, so the parent must know."""
    from familymon.policy import study

    app.patch(monkeypatch)

    def add():
        r = CliRunner().invoke(main, ["todo", "add", "--study-week", "3", "--dry-run"])
        assert r.exit_code == 0, r.output
        return r.output

    assert "warning" not in add()
    app.themes.append(theme("odd", week=100))
    assert "warning: 1 theme(s) in the study app cannot be used now" in add()
    monkeypatch.setattr(
        study, "fetch_for_new_task", lambda cfg: study.Answer(app(cfg).themes, None)
    )
    assert "warning: it is not known whether the study app leaves out a theme" in add()


def test_an_unusable_theme_elsewhere_does_not_stop_a_task(app, events, tmp_path):
    _add(app)
    app.finish()
    app.themes.append(theme("odd", week=100))
    assert _look(app, tmp_path)[0]["approved"]
    assert "study_fault" not in [k for k, _ in events]


def test_an_unusable_theme_of_the_task_decides_nothing(app, events, tmp_path):
    _add(app)
    app.finish()
    app.themes[1]["title"] = "x" * 121
    assert _look(app, tmp_path) == []
    assert _states() == ["open"]
    assert _shown()["fault"] == "the study app gives no usable numbers for ratio"
    assert [k for k, _ in events].count("study_fault") == 1


def test_the_command(app, monkeypatch):
    app.patch(monkeypatch)

    def run(*args, code=0):
        r = CliRunner().invoke(main, ["todo", *args])
        assert r.exit_code == code, r.output
        return r.output

    out = run("add", "--study-week", "3", "--dry-run")
    assert "would add Finish Week 3, once" in out
    assert "Algebra (maths): 4 of 14 questions left, 7 right so far" in out
    assert "approved by itself if 60% or more are right" in out
    assert not todo_path().exists()
    out = run("add", "--study-week", "3", "--study-subject", "maths", "--min-right", "70",
              "--ask-parent", "Maths")  # fmt: skip
    assert "added" in out and "Maths, once" in out and "70% should be right" in out
    out = run("show")
    assert "10 of 28 questions, 7 right (5 at the first try), 70% needed, as of" in out
    assert "then waits for you" in out
    assert "would add Bins" in run("add", "Bins", "--dry-run")
    assert "does not go with" in run("add", "--study-week", "3", "--every", "daily", code=2)
    assert "give a TITLE" in run("add", code=2)
    for more in (["--ask-parent"], ["--min-right", "50"], ["--study-subject", "maths"]):
        assert "need --study-week" in run("add", "Bins", *more, code=2)
    run("add", "--study-week", "3", "--min-right", "101", code=2)
    run("add", "--study-week", "3", "--opens", code=2)


# ---- single themes ---------------------------------------------------------------


def test_a_task_for_each_theme(app, events, monkeypatch, tmp_path):
    changes, change = [], TodoStore.change
    monkeypatch.setattr(TodoStore, "change", lambda *a, **k: changes.append(1) or change(*a, **k))
    tasks = _themes(app, "ratio", "next", "ratio", min_right=70)
    assert len(changes) == 1  # all in one go
    assert [(t["title"], t["left"], t["total"]) for t in tasks] == [
        ("Finish: Ratio", 14, 14),
        ("Finish: Next", 4, 14),
    ]
    assert [t["study"] for t in tasks] == [
        {"themes": [i], "min_right": 70, "opens": True} for i in ("ratio", "next")
    ]
    assert [data["title"] for kind, data in events if kind == "todo_add"] == [
        "Finish: Ratio",
        "Finish: Next",
    ]
    assert {t["holds_from"] for t in tasks} == {TODAY.isoformat()}
    # Each is judged by its own theme.
    app.themes = [theme("ratio", best=DONE), theme("next", week=4)]
    (said,) = _look(app, tmp_path)
    assert (said["title"], said["approved"]) == ("Finish: Ratio", True)
    assert _states() == ["approved", "open"]


def test_themes_on_a_day_that_has_opened(app, monkeypatch):
    """None of them closes it again, also not the second one."""
    shown = ops.routine_show
    monkeypatch.setattr(ops, "routine_show", lambda now: {**shown(now), "school_block": False})
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    assert [t["holds_from"] for t in _themes(app, "algebra", "ratio")] == [tomorrow] * 2
    assert not ops.todo_show()["unfinished"]


def test_a_title_for_one_theme(app):
    (t,) = _themes(app, "ratio", title="Ratio, please", dry_run=True)
    assert (t["id"], t["title"]) == (None, "Ratio, please")
    with pytest.raises(ops.OpsError, match="one theme only"):
        _themes(app, "ratio", "algebra", title="Maths")
    app.themes[1]["title"] = "x" * 120  # as long as the study app may send it
    (t,) = _themes(app, "ratio", dry_run=True)
    assert t["title"] == "Finish: " + "x" * 111 + "…"
    assert not todo_path().exists()


def test_all_themes_or_none(app, events, monkeypatch):
    with pytest.raises(ops.OpsError) as e:
        _themes(app, "algebra", "ratoi")
    assert str(e.value).splitlines() == [
        "the study app has no questions for 'ratoi'",
        "  week 3, maths: algebra, ratio",
        "  week 4, maths: next",
    ]
    app.themes.append(theme("odd", week=100))
    with pytest.raises(ops.OpsError, match=r"'odd'(.|\n)*may be damaged"):
        _themes(app, "odd")
    app.themes[1:] = [theme("ratio", best=DONE), theme("empty", 0, 0, 0, total=0)]
    with pytest.raises(ops.OpsError, match="ratio is finished already, 12 of 14 right"):
        _themes(app, "algebra", "ratio")
    with pytest.raises(ops.OpsError, match="no questions for 'empty'"):
        _themes(app, "algebra", "empty")
    app.themes = StudyApp().themes
    ops.todo_add("Bins")
    before = todo_path().read_bytes()
    monkeypatch.setattr("familymon.policy.todo_rules.TASKS_MAX", 2)  # room for one more
    with pytest.raises(ops.OpsError, match="the list is full"):
        _themes(app, "algebra", "ratio")
    assert todo_path().read_bytes() == before
    assert [data["title"] for _, data in events] == ["Bins"]
    for nothing in ({}, {"week": 3, "themes": ["ratio"]}):
        with pytest.raises(ops.OpsError, match="not both"):
            ops.todo_add_study(fetch=app, **nothing)


def test_what_is_on_the_list_is_not_added_again(app, tmp_path):
    (ratio,) = _themes(app, "ratio")
    before = todo_path().read_bytes()
    for dry_run in (True, False):
        with pytest.raises(ops.OpsError, match=f"theme ratio is on the .*{ratio['id']}"):
            _themes(app, "algebra", "ratio", dry_run=dry_run)
    assert todo_path().read_bytes() == before
    # A week that it has only in part can be added, and says so.
    week = _add(app)
    assert [(t["id"], t["overlaps"]) for t in week["themes"]] == [
        ("algebra", []),
        ("ratio", [{"id": ratio["id"], "title": "Finish: Ratio"}]),
    ]
    with pytest.raises(ops.OpsError, match=r"theme algebra is .*: 'Finish Week 3'"):
        _themes(app, "algebra")
    with pytest.raises(ops.OpsError, match="week 3 is on the list already"):
        _add(app)
    # Off the list, or approved: no longer in the way.
    ops.todo_remove(week["id"])
    ops.todo_approve(ratio["id"])
    week = _add(app, start=TODAY + timedelta(days=1))
    assert [t["overlaps"] for t in week["themes"]] == [[], []]
    # One that begins later is on the list as well, and so is one sent back.
    with pytest.raises(ops.OpsError, match="theme algebra is on the list"):
        _themes(app, "algebra")
    ops.todo_remove(week["id"])
    ops.todo_send_back(ratio["id"])
    with pytest.raises(ops.OpsError, match="theme ratio is on the list"):
        _themes(app, "ratio")


def test_single_themes_can_cover_a_week(app):
    _themes(app, "algebra", "ratio")
    with pytest.raises(ops.OpsError, match=r"week 3 is .*'Finish: Algebra' .*'Finish: Ratio'"):
        _add(app)
    # One of the same name that a parent wrote has nothing to do with it.
    ops.todo_add("Finish: Next")
    assert _themes(app, "next")


def test_what_can_be_chosen(app):
    app.themes.append(theme("cells", best=DONE, subject="biology"))
    app.themes.append(theme("empty", 0, 0, 0, total=0))
    (ratio,) = _themes(app, "ratio")
    got = ops.todo_study(fetch=app)
    assert got["missing"] == 0
    assert [(w["week"], w["subject"], len(w["themes"])) for w in got["weeks"]] == [
        (3, "biology", 1),
        (3, "maths", 2),
        (4, "maths", 1),
    ]
    biology, maths, _ = got["weeks"]
    assert (biology["finished"], biology["covered"], biology["tasks"]) == (True, False, [])
    on_list = {"id": ratio["id"], "title": "Finish: Ratio"}
    assert (maths["closed"], maths["total"], maths["right"]) == (10, 28, 7)
    assert (maths["finished"], maths["covered"], maths["tasks"]) == (False, False, [on_list])
    algebra = {"id": "algebra", "title": "Algebra", "total": 14, "closed": 10, "right": 7}
    assert maths["themes"] == [
        {**algebra, "finished": False, "covered": False, "tasks": []},
        {"id": "ratio", "title": "Ratio", "total": 14, "closed": 0, "right": 0,
         "finished": False, "covered": True, "tasks": [on_list]},
    ]  # fmt: skip
    app.fault = StudyError("unreachable", "the study app cannot be reached")
    with pytest.raises(ops.OpsError, match="cannot be reached"):
        ops.todo_study(fetch=app)
    app.fault = None
    todo_path().write_text("{")
    with pytest.raises(ops.OpsError, match="to-do list"):
        ops.todo_study(fetch=app)


def test_the_commands_for_themes(app, monkeypatch):
    app.patch(monkeypatch)
    app.themes.append(theme("cells", best=DONE, week=5, subject="biology"))
    out = _run("add", "--study-theme", "ratio", "--study-theme", "next")
    assert "Finish: Ratio, once" in out and "Finish: Next, once" in out
    assert out.count("approved by itself if 60% or more are right") == 2
    out = _run("study")
    assert "week 3, maths: 10 of 28 questions, 7 right; partly on the list: Finish: Ratio" in out
    assert "algebra Algebra: 10 of 14 questions, 7 right ratio" in out
    assert "ratio Ratio: 0 of 14 questions, 0 right; on the list: Finish: Ratio" in out
    assert "cells Cells: 14 of 14 questions, 12 right, finished" in out
    assert "warning" not in out
    got = json.loads(CliRunner().invoke(main, ["todo", "study", "--json"]).output)
    assert got == ops.todo_study()
    out = _run("add", "--study-week", "3", "--dry-run")
    assert "note: 'Finish: Ratio' on the list has Ratio too" in out
    assert "week 4, maths: next" in _run("add", "--study-theme", "ratoi", code=1)
    assert "one theme only" in _run(
        "add", "Maths", "--study-theme", "algebra", "--study-theme", "cells", code=1
    )
    for more in (["--study-week", "3"], ["--every", "daily"], ["--study-subject", "maths"]):
        _run("add", "--study-theme", "algebra", *more, code=2)
    # A damaged theme elsewhere does not matter to one that was named.
    app.themes.append(theme("odd", week=100))
    assert "warning" not in _run("add", "--study-theme", "algebra", "--ask-parent")
    assert "warning: 1 theme(s) in the study app cannot be used now" in _run("study")


# ---- the look every two minutes --------------------------------------------------


@pytest.mark.parametrize(
    ("opens", "best", "state_", "told_"),
    [
        (True, DONE, "approved", ["Approved: Finish Week 3"]),
        (False, DONE, "claimed", []),
        (True, POOR, "claimed", []),
    ],
)
def test_a_finished_week(app, events, monkeypatch, tmp_path, opens, best, state_, told_):
    told, kicked = _told(monkeypatch), []
    monkeypatch.setattr(ops, "_kick_web_block", lambda **_: kicked.append(1))
    _add(app, ask_parent=not opens)
    kicked.clear()
    assert _look(app, tmp_path) == []
    app.finish(best)
    (said,) = _look(app, tmp_path)
    assert (said["approved"], said["right"]) == (state_ == "approved", 2 * best["right"])
    assert _states() == [state_]
    assert [t["state"] for t in _today()["tasks"]] == [state_]
    assert [summary for summary, _ in told] == told_
    assert len(kicked) == len(told_)
    # Nothing more, however often it looks.
    for _ in range(3):
        assert _look(app, tmp_path) == []
    (_, added), (kind, data) = events
    assert added["study"]["opens"] is opens
    assert kind == ("todo_approve" if state_ == "approved" else "todo_claim")
    assert (data["by"], data["total"], data["closed"]) == ("study app", 28, 28)
    assert data["right"] == 2 * best["right"]


def test_the_day_opens_only_when_all_is_done(state, claims, tmp_path):  # noqa: F811
    from familymon.policy.todo_rules import Goal

    _policy()
    app, goal = StudyApp(), Goal(("algebra", "ratio"))
    TodoStore(todo_path()).change(
        lambda t: t.add("Week 3", TODAY, study=goal).add("Bins", TODAY), TODAY
    )
    now = datetime.combine(TODAY, datetime.min.time()).replace(hour=20)
    assert ops.routine_show(now)["todo_holds"]
    app.finish()
    _look(app, tmp_path, now)
    assert _states() == ["approved", "open"]
    assert ops.routine_show(now)["todo_holds"]
    ops.todo_approve(ops.todo_show()["tasks"][1]["id"], now=now)
    assert not ops.routine_show(now)["todo_holds"]


def test_sent_back_before_it_is_finished(app, tmp_path):
    """A parent who wants to look first can say so at any time."""
    t = _add(app)
    ops.todo_send_back(t["id"])
    ops.todo_send_back(t["id"])  # once is enough
    assert len(TodoStore(todo_path()).load().log) == 1
    assert not _shown()["opens"]
    app.finish()
    assert _look(app, tmp_path) == []
    assert _states() == ["open"]


@pytest.mark.parametrize("name", ["study-goal-x", "study-approve-x"])
def test_a_request_cannot_take_an_id_of_the_study_app(app, name):
    """The dashboard's account names the files. With the first one the list could
    not be read again."""
    ops.todo_add("Bins")
    task = ops.todo_show()["tasks"][0]["id"]
    with pytest.raises(ops.OpsError, match="kept for"):
        ops._todo_say("approve", task, TODAY, "dashboard", None, entry_id=name)
    todo = TodoStore(todo_path()).load()
    assert todo.log == ()
    if name.startswith("study-goal-"):
        with pytest.raises(TodoError, match="kept for"):
            now = datetime.now().astimezone()
            todo.say("approve", task, TODAY, now=now, by="dashboard", entry_id=name)


def test_numbers_that_cannot_be_kept_stop_nothing(app, tmp_path):
    study_path().mkdir(parents=True)  # nothing can be renamed over it
    _add(app)
    assert _states() == ["open"]
    app.finish()
    assert [s["approved"] for s in _look(app, tmp_path)] == [True]
    assert _states() == ["approved"]


def test_an_ordinary_task_always_needs_a_parent(app, tmp_path):
    """Whatever the study app says, also when it has the same name."""
    ops.todo_add("Finish Week 3")
    _add(app)
    app.finish()
    assert len(_look(app, tmp_path)) == 1
    assert _states() == ["open", "approved"]
    task = ops.todo_show()["tasks"][0]["id"]
    write_claim(child_list_dir() / "claims", task, TODAY)
    assert ops.apply_claims() == 1
    assert _look(app, tmp_path) == []
    assert _states() == ["claimed", "approved"]


def test_sent_back_is_for_the_parent(app, tmp_path):
    t = _add(app)
    app.finish()
    _look(app, tmp_path)
    ops.todo_send_back(t["id"])
    before = todo_path().read_bytes()
    assert _look(app, tmp_path) == []
    assert todo_path().read_bytes() == before
    assert not _shown()["opens"]
    # Finished, so the child may ask again, and a parent approves.
    write_claim(child_list_dir() / "claims", t["id"], TODAY)
    assert ops.apply_claims() == 1
    ops.todo_approve(t["id"])
    assert _states() == ["approved"]


def test_it_asks_only_when_a_task_waits_for_it(app, tmp_path):
    out = tmp_path / "answer.json"
    assert not ops.study_fetch(out, fetch=app)  # no list at all
    ops.todo_add("Bins")
    later = _add(app, start=TODAY + timedelta(days=1))
    asked = app.asked
    assert not ops.study_fetch(out, fetch=app)
    ops.todo_remove(later["id"])
    t = _add(app)
    ops.todo_approve(t["id"])
    assert not ops.study_fetch(out, fetch=app)
    assert not out.exists()
    assert ops.study_apply(out) == []
    assert app.asked == asked + 1  # by adding
    ops.todo_send_back(t["id"])
    ops.policy_write(EXAMPLE)
    assert not ops.study_fetch(out, fetch=app)
    todo_path().write_text("{")
    _policy()
    assert not ops.study_fetch(out, fetch=app)


@pytest.mark.parametrize("kind", ["unreachable", "certificate", "answer"])
def test_a_fault_changes_nothing_and_is_told_once(app, events, tmp_path, kind):
    _add(app)
    start = datetime.now()
    app.finish()
    app.fault = StudyError(kind, "the study app has a cold")
    before = todo_path().read_bytes()
    for minutes in (2, 4, 6):
        assert _look(app, tmp_path, start + timedelta(minutes=minutes)) == []
    assert todo_path().read_bytes() == before
    got = _shown()
    # The last good numbers, with their time.
    assert (got["closed"], got["total"], got["fault"]) == (10, 28, "the study app has a cold")
    assert datetime.fromisoformat(got["at"]) <= start
    faults = [d for k, d in events if k == "study_fault"]
    assert faults == [{"fault": kind, "detail": "the study app has a cold"}]
    # Over, and the next one is a new one.
    app.fault = None
    assert _look(app, tmp_path)
    assert _shown()["fault"] is None


def test_the_same_fault_after_a_good_answer_is_a_new_one(app, events, tmp_path):
    _add(app)
    for fault in (StudyError("unreachable", "gone"), None, StudyError("unreachable", "gone")):
        app.fault = fault
        _look(app, tmp_path)
    assert [k for k, _ in events].count("study_fault") == 2


def test_a_theme_that_is_gone(app, events, tmp_path):
    _add(app)
    app.themes = [theme("algebra", best=DONE)]
    _look(app, tmp_path)
    _look(app, tmp_path)
    assert _states() == ["open"]
    got = _shown()
    assert (got["closed"], got["fault"]) == (14, "the study app gives no usable numbers for ratio")
    assert [k for k, _ in events].count("study_fault") == 1


def test_the_numbers_of_another_child_do_not_stay(app, tmp_path):
    _add(app)
    _policy(student="sister")
    app.fault = StudyError("unreachable", "gone")
    _look(app, tmp_path)
    assert _shown()["total"] is None


def test_an_answer_for_another_policy_is_not_used(app, tmp_path):
    _add(app)
    app.finish()
    out = tmp_path / "answer.json"
    assert ops.study_fetch(out, fetch=app)
    _policy(student="sister")
    assert ops.study_apply(out) == []
    assert _states() == ["open"]


def test_a_parent_approves_while_the_study_app_is_down(app, tmp_path):
    t = _add(app)
    app.fault = StudyError("unreachable", "gone")
    _look(app, tmp_path)
    assert not ops.todo_approve(t["id"])["unfinished"]


def test_from_the_server_to_the_list(app, monkeypatch, tmp_path, certificates, serve):  # noqa: F811
    """The two commands of the unit, with a real connection."""
    now = [theme("algebra"), theme("ratio")]
    healthy = {"ok": True, "problems": []}
    port, asked = serve(
        certificates["app"], lambda h: _send(healthy if h.path == "/healthz" else answer(*now))(h)
    )
    _policy(url=f"https://localhost:{port}", certificate=str(certificates["app"][0]))
    out = str(tmp_path / "answer.json")

    def run(*args):
        r = CliRunner().invoke(main, ["todo", *args])
        assert r.exit_code == 0, r.output
        return r.output

    assert "nothing to ask" in run("study-fetch", out)
    run("study-apply", out)
    assert "warning" not in run("add", "--study-week", "3")
    now[:] = [theme("algebra", best=DONE), theme("ratio", best=DONE)]
    assert "asked" in run("study-fetch", out)
    assert _states() == ["open"]  # that half only asks
    assert "approved: Finish Week 3, 24 of 28 right" in run("study-apply", out)
    assert _states() == ["approved"]
    # The rest only while adding.
    assert asked == ["/api/kid/progress", "/healthz", "/api/kid/progress"]


# ---- what the child sees ---------------------------------------------------------


def test_the_child_has_no_button_until_it_is_finished(app, tmp_path):
    t = _add(app, ask_parent=True)
    html = render(_today())
    assert "10 of 28 questions, as of " in html
    assert 'href="https://study.example/kid/t/algebra"' in html
    assert "<button" not in html
    assert "Only a parent can approve." in html
    assert "right" not in html.partition("</style>")[2]
    # Whatever the page lets through, root does not take it.
    write_claim(child_list_dir() / "claims", t["id"], TODAY)
    assert ops.apply_claims() == 0
    assert _states() == ["open"]
    app.themes = [theme("algebra", best=DONE), theme("ratio", 3, 1, 1)]
    _look(app, tmp_path)
    html = render(_today())
    assert "17 of 28" in html and "/kid/t/ratio" in html
    app.finish()
    _look(app, tmp_path)
    html = render(_today())
    assert "28 of 28" in html and "Waiting for a parent" in html and "href" not in html
    ops.todo_send_back(t["id"])
    html = render(_today())
    assert html.count("<button") == 1
    assert 'href="https://study.example/kid"' in html  # to have another look there


def test_the_child_knows_what_opens_by_itself(app):
    t = _add(app, min_right=70)
    html = render(_today())
    assert "Approved by itself when all are answered, at least 70% right" in html
    assert "Free time starts when a parent or the study app has approved everything." in html
    assert "Only a parent can approve" not in html
    ops.todo_approve(t["id"])
    ops.todo_send_back(t["id"])
    assert "Approved by itself" not in render(_today())


def test_the_child_knows_why_it_did_not_open_by_itself(app, tmp_path):
    _add(app)
    app.finish(POOR)
    _look(app, tmp_path)
    html = render(_today())
    assert "Waiting for a parent" in html
    assert "Fewer than 60% were right the first time. Ask a parent what to do next." in html
    assert 'href="https://study.example/kid"' in html
    assert "Approved by itself" not in html
    assert "Free time starts when a parent has approved everything." in html
    # A share that the page never named is for the parent, as the numbers are.
    ops.todo_remove(ops.todo_show()["tasks"][0]["id"])
    _add(app, ask_parent=True)
    _look(app, tmp_path)
    assert "were right" not in render(_today())


def test_the_page_without_numbers_and_with_old_ones(app):
    _add(app)
    got = _today()
    got["tasks"][0]["study"]["at"] = "2020-02-01T14:05:00"
    assert "as of 01.02. 14:05" in render(got)
    study_path().unlink()
    ops.publish_child_list()
    html = render(_today())
    assert "No numbers from the study app yet" in html
    assert "/kid/t/algebra" in html
    ops.policy_write(EXAMPLE)
    ops.publish_child_list()
    assert "href" not in render(_today())


def test_done_on_the_page_for_an_unfinished_week(app):
    from tests.test_child_list import _client, _done

    t = _add(app)
    assert _done(_client(child_list_dir()), t["id"]).status_code == 303
    assert list((child_list_dir() / "claims").iterdir()) == []


def test_other_texts_do_not_say_that_only_a_parent_can_open(app):
    """The study app can too. The blocked page and the notice cannot tell which."""
    package = Path(ops.__file__).parent
    for name in ("chrome_extension/blocked.js", "cli.py"):
        text = " ".join((package / name).read_text().replace('"', "").split())
        assert "parent has approved everything" not in text, name
        assert "everything on" in text and "is approved" in text


# ---- what the parent sees --------------------------------------------------------


def test_the_dashboard(web, state, monkeypatch, tmp_path):  # noqa: F811
    from familymon.policy.todo_rules import Goal

    app = StudyApp()
    _policy()
    goal = Goal(("algebra", "ratio"))
    TodoStore(todo_path()).change(
        lambda t: t.add("Week 3", TODAY, study=goal).add("Bins", TODAY), TODAY
    )
    _look(app, tmp_path)
    week, bins = web.get("/api/state", auth=AUTH).json()["todo"]["tasks"]
    assert bins["study"] is None
    got = week["study"]
    assert (got["closed"], got["total"], got["right"], got["finished"]) == (10, 28, 7, False)
    page = web.get("/", auth=AUTH).text
    assert "10 of 28 questions, 7 right (5 at the first try), 60% needed, as of" in page
    app.finish(POOR)
    _look(app, tmp_path)
    page = web.get("/", auth=AUTH).text
    assert "finished, waits for you" in page
    assert "28 of 28 questions, 6 right" in page
    assert "fewer right than the 60% you asked for" in page
    assert _say(web, "approve", week["id"]).json()["outcome"] == "ok"
    study_path().write_text("{")
    assert "no numbers from the study app yet" in web.get("/", auth=AUTH).text


# ---- the policy, the web block and the units -------------------------------------


def test_the_policy_section(state):  # noqa: F811
    assert ops.validate_policy(EXAMPLE)["summary"]["study"] is None
    _policy()
    assert ops.policy_read()["summary"]["study"] == GOOD
    with pytest.raises(ops.OpsError, match=r"study\.url"):
        _policy(url="http://study.example")


def test_the_study_app_stays_open_while_the_list_holds(app):
    """The block names sites. One that is on none of its lists stays open."""
    block = parse_web_block({"web_block": {"enabled": True}})
    plan = plan_web_block(block, None, datetime(2026, 10, 12, 15), TABLE, todo=True)
    assert plan.todo
    from familymon.policy.webblock import blocks_host

    assert not blocks_host(plan.document, "study.example")
    assert blocks_host(plan.document, "www.roblox.com")


def test_a_warning_when_the_block_closes_the_study_app(app, monkeypatch):
    app.patch(monkeypatch)
    _policy(url="https://study.discord.com")
    assert _add(app, dry_run=True)["blocked"]
    r = CliRunner().invoke(main, ["todo", "add", "--study-week", "3", "--dry-run"])
    assert "web_block.allow_domains" in r.output


@pytest.mark.parametrize(
    ("name", "command", "seconds"),
    [
        ("familymon-study", "study", 120),
        ("familymon-study-list", "study-list", 60),
    ],
)
def test_the_units(name, command, seconds):
    service = (UNITS / f"{name}.service").read_text()
    fetching, applying = (
        line for line in service.splitlines() if line.startswith(("ExecStart=", "ExecStartPost="))
    )
    assert f"todo {command}-fetch %t/{name}/answer.json" in fetching
    # Only the second step, which reads nothing from the network, is outside.
    assert not fetching.startswith("ExecStart=+")
    assert applying.startswith("ExecStartPost=+") and f"{command}-apply %t/" in applying
    for line in (
        f"TimeoutStartSec={seconds}",
        "CapabilityBoundingSet=",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "ProtectProc=invisible",
        f"RuntimeDirectory={name}",
        "RuntimeDirectoryMode=0700",
        "MemoryMax=200M",
    ):
        assert f"\n{line}\n" in service
    assert "ReadWritePaths" not in service
    build = (UNITS.parents[2] / "scripts" / "build-deb.sh").read_text()
    postinst, prerm = build.split("DEBIAN/prerm", 1)
    assert 'familymon-study.timer"' in postinst and "familymon-study.timer" in prerm
    # Only a press starts it.
    assert "familymon-study-list" not in postinst and "familymon-study-list.service" in prerm
    assert not (UNITS / "familymon-study-list.timer").exists()
