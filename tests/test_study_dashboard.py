"""Picking tasks from the study app on the dashboard and in the app: the list that
root keeps for it, the four requests, and the page."""

import json
import time as clock
from datetime import date, datetime, timedelta

import pytest

from familymon import ops
from familymon.config import (
    routine_requests_dir,
    routines_path,
    study_list_path,
    study_path,
    todo_path,
)
from familymon.policy.routines import (
    REQUEST_MAX_BYTES,
    Request,
    RoutineStore,
    take_requests,
    write_request,
)
from familymon.policy.study import (
    NO_ANSWER,
    PICKS_MAX,
    StudyError,
    load_list,
    load_numbers,
    picker,
)
from familymon.policy.todo import Goal, TodoStore
from tests.test_claims import claims  # noqa: F401
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_extra_time import JSON, kpr, web  # noqa: F401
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
from tests.test_study_tasks import StudyApp, _look, _policy, _run, app, events  # noqa: F401

TODAY = date.today().isoformat()
TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def _choice(now=None):
    todo, numbers = TodoStore(todo_path()).load(), load_numbers(study_path())
    now = (now or datetime.now()).astimezone()
    return picker(load_list(study_list_path()), todo, numbers, now)


def _pick_list(app, tmp_path, now=None):  # noqa: F811
    """A parent looks, and the unit asks. The name of the list."""
    out = tmp_path / "list.json"
    out.unlink(missing_ok=True)
    ops.study_look(now=now)
    ops.study_list_fetch(out, fetch=app)
    ops.study_list_apply(out, now=now)
    return load_list(study_list_path()).name


def _rows(got):
    """The picks and the reasons against them, by title."""
    out = {}
    for w in got["weeks"]:
        for row in (w, *w["themes"]):
            assert (row["pick"] is None) != (row["why_not"] is None)
            out[row["title"]] = row["pick"] or row["why_not"]
    return out


def _add(listed, *picks, opens=True, counts_from=None, now=None):
    return ops.todo_add_studies(
        picks,
        listed_at=listed,
        opens=opens,
        counts_from=date.fromisoformat(counts_from) if counts_from else None,
        now=now,
    )


def _tasks():
    return TodoStore(todo_path()).load().unfinished()


def _numbers(theme_id):
    return load_numbers(study_path()).seen[theme_id].theme.best.closed


# ---- the list --------------------------------------------------------------------


def test_the_list_is_there_while_the_policy_names_a_study_app(state, tmp_path):  # noqa: F811
    ops.keep_study_list()
    assert not study_list_path().exists()
    assert not (state / ".study_list.json.lock").exists()
    _policy()
    ops.keep_study_list()
    assert _choice()["state"] == "never"
    _pick_list(StudyApp(), tmp_path)
    before = study_list_path().read_bytes()
    ops.keep_study_list()
    assert study_list_path().read_bytes() == before
    _policy(student="sibling")  # whose numbers are others
    ops.keep_study_list()
    assert (_choice()["state"], _choice()["weeks"]) == ("never", [])
    study_list_path().write_text("{")
    ops.keep_study_list()
    assert json.loads(study_list_path().read_text())["source"].endswith("/sibling")
    # A policy that cannot be read says nothing about the study app.
    good = (state / "policy.yaml").read_text()
    (state / "policy.yaml").write_text("a: [")
    ops.keep_study_list()
    assert study_list_path().exists()
    (state / "policy.yaml").write_text(good)
    ops.policy_write(EXAMPLE)
    ops.keep_study_list()
    assert not study_list_path().exists()


def test_a_look(app, tmp_path):  # noqa: F811
    now = datetime.now()
    assert ops.study_look(now=now)
    assert _choice(now)["state"] == "asking"
    assert not ops.study_look(now=now + timedelta(seconds=5))  # one is enough
    out = tmp_path / "list.json"
    assert ops.study_list_fetch(out, fetch=app)
    ops.study_list_apply(out, now=now + timedelta(seconds=6))
    got = _choice(now + timedelta(seconds=7))
    assert (got["state"], got["missing"], got["fault"]) == ("ready", 0, None)
    assert got["at"] == (now + timedelta(seconds=6)).astimezone().isoformat(timespec="seconds")
    # Fresh enough for a while; after a minute it is asked again.
    assert not ops.study_look(now=now + timedelta(seconds=30))
    assert _choice(now + timedelta(seconds=30))["state"] == "ready"
    assert ops.study_look(now=now + timedelta(seconds=70))
    assert _tasks() == ()


def test_an_old_list(app, tmp_path):  # noqa: F811
    now = datetime.now()
    _pick_list(app, tmp_path, now)
    assert _choice(now + timedelta(minutes=9))["state"] == "ready"
    assert _choice(now + timedelta(minutes=11))["state"] == "old"
    assert _choice(now - timedelta(minutes=1))["state"] == "old"  # the clock was put back


def test_a_fault_keeps_the_themes(app, tmp_path):  # noqa: F811
    now = datetime.now() - timedelta(minutes=3)
    name = _pick_list(app, tmp_path, now)
    app.fault = StudyError("unreachable", "the study app cannot be reached (OSError)")
    _pick_list(app, tmp_path, now + timedelta(minutes=2))
    got = _choice(now + timedelta(minutes=2))
    assert got["state"] == "fault"
    assert got["fault"] == ("The study app cannot be reached (OSError). Nothing was changed.")
    assert got["at"] == name and len(got["weeks"]) == 2
    # It may be asked again at once.
    assert ops.study_look(now=now + timedelta(minutes=2, seconds=5))
    app.fault = None
    _pick_list(app, tmp_path, now + timedelta(minutes=4))
    assert _choice(now + timedelta(minutes=4))["state"] == "ready"


def test_no_answer_ends_after_a_minute(app):  # noqa: F811
    now = datetime.now()
    ops.study_look(now=now)
    assert _choice(now + timedelta(seconds=59))["state"] == "asking"
    got = _choice(now + timedelta(seconds=60))
    assert (got["state"], got["fault"]) == ("fault", NO_ANSWER)
    assert ops.study_look(now=now + timedelta(seconds=61))


def test_an_answer_for_another_policy_is_not_kept(app, tmp_path):  # noqa: F811
    out = tmp_path / "list.json"
    ops.study_look()
    ops.study_list_fetch(out, fetch=app)
    _policy(student="sibling")
    assert not ops.study_list_apply(out)
    assert _choice()["weeks"] == []


def test_the_unit_that_does_not_start(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ops, "_production", lambda: True)
    monkeypatch.setattr(ops, "_start_study_list_unit", lambda: False)
    with pytest.raises(ops.OpsError, match="could not start"):
        ops.study_look()
    assert _choice()["state"] == "never"


def test_from_the_server_to_the_choice(app, tmp_path, certificates, serve):  # noqa: F811
    """The two commands of the unit, with a real connection."""
    broken = {"ok": False, "problems": ["kid/themes/x.json: no title"]}
    port, _ = serve(
        certificates["app"],
        lambda h: _send(broken if h.path == "/healthz" else answer(theme("ratio")))(h),
    )
    _policy(url=f"https://localhost:{port}", certificate=str(certificates["app"][0]))
    out = str(tmp_path / "answer.json")
    ops.study_look()
    assert "asked" in _run("study-list-fetch", out)
    assert _choice()["state"] == "asking"
    assert "kept" in _run("study-list-apply", out)
    got = _choice()
    assert (got["state"], got["missing"], got["weeks"][0]["pick"]) == ("ready", 1, "week:ratio")


# ---- what can be picked ----------------------------------------------------------


def test_what_there_is(app, tmp_path):  # noqa: F811
    _pick_list(app, tmp_path)
    got = _choice()
    assert got["weeks"][0] == {
        "week": 3,
        "subject": "maths",
        "title": "Week 3",
        "closed": 10,
        "total": 28,
        "right": 7,
        "pick": "week:algebra",
        "why_not": None,
        "themes": [
            {
                "id": "algebra",
                "title": "Algebra",
                "closed": 10,
                "total": 14,
                "right": 7,
                "pick": "theme:algebra",
                "why_not": None,
            },
            {
                "id": "ratio",
                "title": "Ratio",
                "closed": 0,
                "total": 14,
                "right": 0,
                "pick": "theme:ratio",
                "why_not": None,
            },
        ],
    }


def test_what_is_finished_or_on_the_list(app, tmp_path):  # noqa: F811
    app.themes = [
        theme("a", 0, 0, 0),
        theme("b", 0, 0, 0),
        theme("c", best=POOR, week=4),
        theme("d", 0, 0, 0, week=4),
        theme("e", best=DONE, week=5),
        theme("none", 0, 0, 0, week=6, total=0),
    ]
    name = _pick_list(app, tmp_path)
    _add(name, "week:b", counts_from=TODAY)
    _add(name, "theme:d", counts_from=TODAY)
    assert _rows(_choice()) == {
        "Week 3": "already on the list",
        "A": 'on the list with "Finish Week 3"',
        "B": 'on the list with "Finish Week 3"',
        "Week 4": "already on the list",  # and the rest is finished
        "C": "finished, 3 of 14 right",
        "D": "already on the list",
        "Week 5": "finished, 12 of 14 right",
        "E": "finished, 12 of 14 right",
    }
    assert [(t["title"], t["closed"], t["total"]) for t in _choice()["on_list"]] == [
        ("Finish Week 3", 0, 28),
        ("Finish: D", 0, 14),
    ]
    ops.todo_approve(_choice()["on_list"][1]["id"])
    assert [t["title"] for t in _choice()["on_list"]] == ["Finish Week 3"]
    assert _rows(_choice())["D"] == "theme:d"


def test_a_week_and_its_theme(app, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path)
    with pytest.raises(ops.OpsError, match='"Ratio" is in two of your choices'):
        _add(name, "week:algebra", "theme:ratio")
    with pytest.raises(ops.OpsError, match="in two of your choices"):
        _add(name, "week:algebra", "week:ratio")
    _add(name, "theme:ratio", counts_from=TODAY)
    why = "One theme is on the list already. Tick the others, or remove it first."
    assert _rows(_choice())["Week 3"] == why
    with pytest.raises(ops.OpsError, match="Finish Week 3: One theme is on the list"):
        _add(name, "week:algebra")
    _add(name, "theme:algebra", counts_from=TODAY)
    assert _rows(_choice())["Week 3"] == "already on the list"


def test_weeks_of_two_subjects(app, tmp_path):  # noqa: F811
    app.themes = [theme("a"), theme("b", subject="biology"), theme("c", week=4)]
    name = _pick_list(app, tmp_path)
    got = _add(name, "week:a", "week:b", "week:c")
    assert [t["title"] for t in got["tasks"]] == [
        "Finish Week 3, maths",
        "Finish Week 3, biology",
        "Finish Week 4",
    ]


# ---- adding ----------------------------------------------------------------------


def test_the_preview_is_what_happens(app, events, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path)
    got = _add(name, "week:ratio", "theme:next", opens=False)
    assert got == {
        "tasks": [
            {"title": "Finish Week 3", "themes": 2, "total": 28, "left": 18, "right": 7},
            {"title": "Finish: Next", "themes": 1, "total": 14, "left": 4, "right": 8},
        ],
        "counts_from": TODAY,
        "opens": False,
        "min_right": 60,
        "missing": 0,
        "blocked": False,
        "enforced": True,
    }
    assert _tasks() == () and not study_path().exists() and events == []
    asked = app.asked
    done = _add(name, "week:ratio", "theme:next", opens=False, counts_from=got["counts_from"])
    assert done == got and app.asked == asked
    week, single = _tasks()
    assert week.study == Goal(("algebra", "ratio"), 60, False)
    assert single.study == Goal(("next",), 60, False)
    assert [t.holds_from.isoformat() for t in (week, single)] == [TODAY, TODAY]
    assert _numbers("algebra") == 10
    assert [(k, d["title"], d["source"]) for k, d in events] == [
        ("todo_add", "Finish Week 3", "dashboard"),
        ("todo_add", "Finish: Next", "dashboard"),
    ]


def test_all_or_nothing(app, tmp_path):  # noqa: F811
    app.themes.append(theme("done", best=DONE, week=5))
    name = _pick_list(app, tmp_path)
    for picks, why in (
        (("theme:ratio", "theme:done"), "Finish: Done: finished, 12 of 14 right"),
        (("theme:ratio", "week:done"), "Finish Week 5: finished"),
        (("theme:ratio", "theme:other"), "no questions for 'other'"),
    ):
        with pytest.raises(ops.OpsError, match=why):
            _add(name, *picks, counts_from=TODAY)
    assert _tasks() == ()


def test_the_limits_of_the_list(app, tmp_path):  # noqa: F811
    app.themes = [theme(f"t{i}", 0, 0, 0) for i in range(51)] + [theme("x", week=4)]
    name = _pick_list(app, tmp_path)
    with pytest.raises(ops.OpsError, match="1 to 50 themes"):
        _add(name, "week:t0", counts_from=TODAY)

    def fill(todo):
        for i in range(99):
            todo = todo.add(f"Task {i}", date.today())
        return todo

    TodoStore(todo_path()).change(fill, date.today())
    with pytest.raises(ops.OpsError, match="the list is full"):
        _add(name, "theme:t0", "theme:t1", counts_from=TODAY)
    assert len(_tasks()) == 99


def test_only_the_list_that_the_parent_saw(app, tmp_path, monkeypatch):  # noqa: F811
    now = datetime.now()
    old = _pick_list(app, tmp_path, now - timedelta(minutes=5))
    new = _pick_list(app, tmp_path, now - timedelta(minutes=2))
    for name, at in ((old, now), ("", now), (new, now + timedelta(minutes=9))):
        with pytest.raises(ops.OpsError, match="Something changed since you looked"):
            _add(name, "theme:ratio", now=at)
    assert _add(new, "theme:ratio", now=now)["tasks"]
    _policy(student="sibling")
    with pytest.raises(ops.OpsError, match="Something changed since you looked"):
        _add(new, "theme:ratio", now=now)


def test_a_damaged_list_adds_nothing(app, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path)
    got = json.loads(study_list_path().read_text())
    got["themes"][0]["total"] = -1
    study_list_path().write_text(json.dumps(got))
    assert (_choice()["state"], _choice()["weeks"]) == ("never", [])
    with pytest.raises(ops.OpsError, match="Something changed"):
        _add(name, "theme:ratio", counts_from=TODAY)


def test_newer_numbers_stay(app, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path, datetime.now() - timedelta(minutes=5))
    TodoStore(todo_path()).change(
        lambda t: t.add("Both", date.today(), study=Goal(("algebra", "next"))), date.today()
    )
    app.themes[0] = theme("algebra", 12, 9, 6)
    _look(app, tmp_path)
    ops.todo_approve(_tasks()[0].id)  # so that the themes can be picked
    app.fault = StudyError("answer", "the study app's answer is no JSON")
    TodoStore(todo_path()).change(
        lambda t: t.add("Other", date.today(), study=Goal(("next",))), date.today()
    )
    _look(app, tmp_path)
    assert load_numbers(study_path()).fault is not None
    _add(name, "week:ratio", counts_from=TODAY)
    assert (_numbers("algebra"), _numbers("ratio")) == (12, 0)
    # Nobody has asked again, so what was wrong still is.
    assert load_numbers(study_path()).fault is not None
    assert [t["closed"] for t in _choice()["on_list"]] == [10, 12]


@pytest.fixture
def lesson(app, monkeypatch):  # noqa: F811
    """Is there a school block now? The `app` fixture says yes."""
    real, now = ops.routine_show, {"school_block": True}
    monkeypatch.setattr(ops, "routine_show", lambda at: {**real(at), **now})
    return now


def test_a_day_that_has_opened(app, lesson, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path)
    lesson["school_block"] = False
    assert _add(name, "theme:ratio")["counts_from"] == TOMORROW
    # A lesson has begun, or ended, between the preview and "Add".
    with pytest.raises(ops.OpsError, match="Something changed since you looked"):
        _add(name, "theme:ratio", counts_from=TODAY)
    lesson["school_block"] = True
    with pytest.raises(ops.OpsError, match="Something changed since you looked"):
        _add(name, "theme:ratio", counts_from=TOMORROW)
    assert _tasks() == ()
    lesson["school_block"] = False
    _add(name, "theme:ratio", "theme:next", counts_from=TOMORROW)
    assert [t.holds_from.isoformat() for t in _tasks()] == [TOMORROW, TOMORROW]
    # The list holds the day by another task, so a new one counts as well.
    TodoStore(todo_path()).change(lambda t: t.add("Bins", date.today()), date.today())
    assert _add(name, "theme:algebra")["counts_from"] == TODAY


def test_a_list_that_is_switched_off(app, tmp_path):  # noqa: F811
    ops.policy_write(EXAMPLE + "\nstudy: " + json.dumps(GOOD) + "\n")
    name = _pick_list(app, tmp_path)
    assert not _add(name, "theme:ratio")["enforced"]


# ---- the requests ----------------------------------------------------------------


def _forge(**fields):
    """What the dashboard's account could write; root reads it."""
    path = routine_requests_dir() / "0123456789abcdef.json"
    path.write_text(json.dumps(fields))
    [(_, got)] = take_requests(routine_requests_dir(), clock.time())
    return got


TRY = {"action": "study-try", "day": TODAY, "list": "x", "picks": ["week:a"], "opens": True}
ADD = {**TRY, "action": "study-add", "counts_from": TODAY}
REMOVE = {"action": "study-remove", "day": TODAY, "task": "a"}


def _but(d, *without, **other):
    return {**{k: v for k, v in d.items() if k not in without}, **other}


def test_good_requests(state):  # noqa: F811
    assert _forge(action="study-look") == Request("0123456789abcdef", "study-look")
    got = _forge(**ADD)
    assert (got.day, got.list, got.picks) == (date.today(), "x", ("week:a",))
    assert (got.opens, got.counts_from) == (True, date.today())
    assert _forge(**_but(TRY, opens=False)).opens is False
    assert _forge(**REMOVE).task == "a"


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "study-look", "day": TODAY},
        {"action": "study-look", "url": "https://elsewhere.example"},
        {"action": "study-list"},
        {"action": ["study-look"]},
        {"action": {"study-look": 1}},
        *(_but(ADD, field) for field in ADD),
        _but(TRY, counts_from=TODAY),
        _but(ADD, title="Free time"),
        _but(ADD, min_right=0),
        _but(ADD, routine="free"),
        _but(ADD, task="a"),
        *(_but(ADD, opens=v) for v in (1, 0, "1", "true", None, [])),
        *(_but(ADD, day=v) for v in ("soon", "", 5, None, [TODAY])),
        *(_but(ADD, counts_from=v) for v in ("soon", "", 5, None, True)),
        *(_but(ADD, list=v) for v in ("", 5, None, ["x"])),
        *(_but(ADD, picks=v) for v in ([], "week:a", None, {"week:a": 1}, [["week:a"]], [5])),
        *(
            _but(ADD, picks=[v])
            for v in (
                "a",
                "week:",
                "task:a",
                "week:../a",
                "week:a/b",
                "week:a,b",
                "week:a\n",
                " week:a",
                "week:.a",
                "week:\u00e9",
                "week:" + "a" * 65,
            )
        ),
        _but(ADD, picks=["week:a", "week:a"]),
        _but(ADD, picks=[f"theme:{i}" for i in range(PICKS_MAX + 1)]),
        _but(REMOVE, "task"),
        _but(REMOVE, "day"),
        _but(REMOVE, task=""),
        _but(REMOVE, task=["a"]),
        _but(REMOVE, by="parent"),
    ],
)
def test_forged_requests(state, bad):  # noqa: F811
    assert isinstance(_forge(**bad), str)
    assert list(routine_requests_dir().iterdir()) == []


def test_the_longest_request_fits(state):  # noqa: F811
    picks = [f"theme:{i}{'a' * 63}" for i in range(PICKS_MAX)]
    what = {"day": TODAY, "list": datetime.now().astimezone().isoformat(timespec="seconds")}
    rid = write_request(
        routine_requests_dir(),
        "study-add",
        **what,
        picks=picks,
        opens=False,
        counts_from=TODAY,
    )
    size = (routine_requests_dir() / f"{rid}.json").stat().st_size
    assert size <= REQUEST_MAX_BYTES
    [(_, got)] = take_requests(routine_requests_dir(), clock.time())
    assert got.picks == tuple(picks)


def _ask(action, **what):
    write_request(routine_requests_dir(), action, **what)
    [done] = ops.routine_requests()
    return done


def test_root_carries_them_out(app, tmp_path):  # noqa: F811
    assert _ask("study-look")["ok"]
    name = _pick_list(app, tmp_path)
    what = {"day": TODAY, "list": name, "picks": ["week:ratio"], "opens": True}
    done = _ask("study-try", **what)
    assert done["ok"] and done["preview"]["counts_from"] == TODAY
    assert RoutineStore(routines_path()).last_request() == done
    assert _tasks() == ()
    done = _ask("study-add", **what, counts_from=TODAY)
    assert done["ok"] and "preview" not in done
    (task,) = _tasks()
    # The same file once more, as somebody could write it.
    again = _ask("study-add", **what, counts_from=TODAY)
    assert not again["ok"] and "already on the list" in again["error"]
    assert _ask("study-remove", day=TODAY, task=task.id)["ok"]
    assert _tasks() == ()


def test_another_day_is_refused(app, tmp_path):  # noqa: F811
    name = _pick_list(app, tmp_path)
    _add(name, "theme:next", counts_from=TODAY)
    what = {"list": name, "picks": ["week:ratio"], "opens": True}
    for day in ((date.today() - timedelta(days=1)).isoformat(), TOMORROW):
        for action, more in (
            ("study-try", what),
            ("study-add", {**what, "counts_from": day}),
            ("study-remove", {"task": _tasks()[0].id}),
        ):
            done = _ask(action, day=day, **more)
            assert not done["ok"] and "another day" in done["error"]
    assert len(_tasks()) == 1


def test_only_an_unfinished_study_task_can_be_removed(app, events, tmp_path):  # noqa: F811
    _add(_pick_list(app, tmp_path), "theme:ratio", "theme:next", counts_from=TODAY)
    ratio, following = _tasks()
    bins = ops.todo_add("Bins")["id"]
    ops.todo_approve(following.id)
    for task in (bins, following.id, "gone"):
        done = _ask("study-remove", day=TODAY, task=task)
        assert not done["ok"] and "only an unfinished study task" in done["error"]
    assert [t.id for t in _tasks()] == [ratio.id, bins]
    assert _ask("study-remove", day=TODAY, task=ratio.id)["ok"]
    assert events[-1] == (
        "todo_remove",
        {"id": ratio.id, "title": "Finish: Ratio", "source": "dashboard"},
    )
    assert not _ask("study-remove", day=TODAY, task=ratio.id)["ok"]
    ops.todo_remove(bins)  # the command line still can
    assert "source" not in events[-1][1]


def test_removing_opens_the_day(app, tmp_path):  # noqa: F811
    _add(_pick_list(app, tmp_path), "theme:ratio", counts_from=TODAY)
    assert TodoStore(todo_path()).load().holds(date.today())
    _ask("study-remove", day=TODAY, task=_tasks()[0].id)
    assert not TodoStore(todo_path()).load().holds(date.today())
    assert _rows(_choice())["Ratio"] == "theme:ratio"
