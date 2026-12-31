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


def _add(app, **more):
    return ops.todo_add_study(3, fetch=app, **more)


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
        ops.todo_add_study(9, fetch=app)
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
    out = run(
        "add",
        "--study-week",
        "3",
        "--study-subject",
        "maths",
        "--min-right",
        "70",
        "--ask-parent",
        "Maths",
    )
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
    from familymon.policy.todo import Goal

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
    from familymon.policy.todo import Goal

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


def test_the_unit():
    service = (UNITS / "familymon-study.service").read_text()
    fetching, applying = (
        line for line in service.splitlines() if line.startswith(("ExecStart=", "ExecStartPost="))
    )
    assert "todo study-fetch %t/familymon-study/answer.json" in fetching
    # Only the second step, which reads nothing from the network, is outside.
    assert not fetching.startswith("ExecStart=+")
    assert applying.startswith("ExecStartPost=+") and "study-apply %t/" in applying
    for line in (
        "TimeoutStartSec=120",
        "CapabilityBoundingSet=",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "RuntimeDirectoryMode=0700",
        "MemoryMax=200M",
    ):
        assert f"\n{line}\n" in service
    assert "ReadWritePaths" not in service
    build = (UNITS.parents[2] / "scripts" / "build-deb.sh").read_text()
    postinst, prerm = build.split("DEBIAN/prerm", 1)
    assert 'familymon-study.timer"' in postinst and "familymon-study.timer" in prerm
