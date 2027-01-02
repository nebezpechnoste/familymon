"""The to-do list on the dashboard and in the app: a parent approves a task or
sends it back, and root checks what the page sent."""

import json
import socket
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta

import pytest
import uvicorn

from familymon import ops
from familymon.config import routine_requests_dir, todo_path
from familymon.dashboard import app as dashboard
from familymon.policy.enforcement import _DAY_NAMES as DAYS
from familymon.policy.routines import take_requests, write_request
from familymon.policy.todo import TodoStore
from familymon.policy.webblock import POLICY_FILE_NAME
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_dashboard_control import AUTH, ORIGIN
from tests.test_extra_time import JSON, kpr, web  # noqa: F401
from tests.test_routines import EXAMPLE, _mon, state  # noqa: F401

TODAY = date.today().isoformat()


def _add(*titles, claimed=()):
    """Tasks that count today, whatever the time of the test."""
    now, ids = datetime.now().astimezone(), []

    def how(t):
        for title in titles:
            t = t.add(title, now.date())
            ids.append(t.tasks[-1].id)
            if title in claimed:
                t = t.say("claim", ids[-1], now.date(), now=now, by="child")
        return t

    TodoStore(todo_path()).change(how, now.date())
    return ids


def _say(web, said, task, day=TODAY, headers=JSON, auth=AUTH):  # noqa: F811
    return web.post(
        "/todo", data={"todo": said, "task": task, "day": day}, auth=auth, headers=headers
    )


def _shown(web):  # noqa: F811
    todo = web.get("/api/state", auth=AUTH).json()["todo"]
    return {t["title"]: (t["state"], t["counts"]) for t in todo["tasks"]}


def test_through_the_api(web):  # noqa: F811
    assert web.get("/api/state", auth=AUTH).json()["todo"] == {
        "holds": False,
        "error": None,
        "study_tasks": False,
        "task_buttons": True,
        "tasks": [],
        "other_tasks": [],
    }
    a, b = _add("Dishwasher", "Bananas", claimed=["Bananas"])
    assert _shown(web) == {"Dishwasher": ("open", True), "Bananas": ("claimed", True)}
    r = _say(web, "approve", a).json()
    assert r["outcome"] == "ok"
    assert _shown(web)["Dishwasher"] == ("approved", False)
    entry = TodoStore(todo_path()).load().log[-1]
    # The press's own id, so that it counts once.
    assert (entry.id, entry.by, entry.said) == (r["id"], "dashboard", "approve")
    assert web.get("/api/state", auth=AUTH).json()["last_request"]["action"] == "todo-approve"
    assert _say(web, "send-back", b).json()["outcome"] == "ok"
    assert _say(web, "send-back", a).json()["outcome"] == "ok"
    assert _shown(web) == {"Dishwasher": ("open", True), "Bananas": ("open", True)}


def test_what_is_refused(web):  # noqa: F811
    (a,) = _add("Dishwasher")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r = _say(web, "approve", a, day=yesterday).json()
    assert r["outcome"] == "refused"
    assert "another day" in r["error"]
    r = _say(web, "approve", "f" * 64).json()
    assert r["outcome"] == "refused"
    assert "there is no task" in r["error"]
    assert _say(web, "claim", a).status_code == 400
    assert _say(web, "approve", "").status_code == 400
    assert _say(web, "approve", a, day="today").status_code == 400
    assert _say(web, "approve", a, auth=None).status_code == 401
    assert _say(web, "approve", a, headers={}).status_code == 403
    assert _shown(web) == {"Dishwasher": ("open", True)}


def test_through_the_page(web):  # noqa: F811
    page = web.get("/", auth=AUTH).text
    assert "Add a task" in page and "Add study tasks" not in page
    a, _ = _add("Dishwasher <b>", "Bananas", claimed=["Bananas"])
    page = web.get("/", auth=AUTH).text
    assert "Dishwasher &lt;b&gt;" in page
    assert "Dishwasher <b>" not in page
    assert page.count('value="approve"') == 2
    assert page.count('value="send-back"') == 1
    assert "says it is done" in page
    r = _say(web, "approve", a, headers=ORIGIN)
    assert r.headers["location"] == "/?notice=todo-approve"
    page = web.get(r.headers["location"], auth=AUTH).text
    assert "Approved." in page
    assert page.count('value="approve"') == 1
    assert page.count('value="send-back"') == 2
    _say(web, "approve", "gone", headers=ORIGIN)
    assert "Not changed on the list: there is no task" in web.get("/", auth=AUTH).text
    # Another day's page has no list.
    old = web.get(f"/d/{date.today() - timedelta(days=1)}", auth=AUTH).text
    assert "Dishwasher" not in old


def test_a_task_that_does_not_count_yet_says_so(web):  # noqa: F811
    today = date.today()
    TodoStore(todo_path()).change(
        lambda t: t.add("Late", today, holds_from=today + timedelta(days=1)), today
    )
    assert _shown(web) == {"Late": ("open", False)}
    assert "does not count today" in web.get("/", auth=AUTH).text


def test_a_damaged_list_leaves_the_page_working(web):  # noqa: F811
    todo_path().write_text("{")
    todo = web.get("/api/state", auth=AUTH).json()["todo"]
    assert todo["tasks"] == []
    assert "cannot be read" in todo["error"]
    page = web.get("/", auth=AUTH).text
    assert todo["error"] in page
    assert 'value="free"' in page  # the way out


def test_the_page_says_what_holds(web, state):  # noqa: F811
    (state / "chrome").mkdir()
    ours = {"subject": "To-do list", "until": "", "todo": True}
    doc = {"URLBlocklist": ["poki.com"], "3rdparty": {"extensions": {"x": ours}}}
    (state / "chrome" / POLICY_FILE_NAME).write_text(json.dumps(doc))
    got = web.get("/api/state", auth=AUTH).json()
    assert got["todo"]["holds"]
    assert got["block"] == {"up": True, "subject": "To-do list", "until": None}
    assert "School time until the to-do list is approved." in web.get("/", auth=AUTH).text


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "todo-approve"},
        {"action": "todo-approve", "task": "a"},
        {"action": "todo-approve", "task": 5, "day": TODAY},
        {"action": "todo-approve", "task": "a", "day": "soon"},
        {"action": "todo-approve", "task": "", "day": TODAY},
        {"action": "todo-claim", "task": "a", "day": TODAY},
        {"action": "todo-approve", "task": "a", "day": TODAY, "by": "parent"},
    ],
)
def test_root_checks_the_request_itself(state, bad):  # noqa: F811
    (routine_requests_dir() / "0123456789abcdef.json").write_text(json.dumps(bad))
    [(_, got)] = take_requests(routine_requests_dir(), datetime.now().timestamp())
    assert isinstance(got, str)


def test_the_child_is_told(state, monkeypatch):  # noqa: F811
    told = []
    monkeypatch.setattr(ops, "_tell_child", lambda *a: told.append(a))
    a, b = _add("Dishwasher", "Bananas")
    for said, task in (("approve", a), ("approve", b), ("send-back", b)):
        write_request(routine_requests_dir(), f"todo-{said}", task=task, day=TODAY)
        [done] = ops.routine_requests()
        assert done["ok"], done
    assert told == [
        ("kid", "Approved: Dishwasher", "1 left on your to-do list for today."),
        ("kid", "Approved: Bananas", "Everything on today's to-do list is approved."),
        ("kid", "Not done yet", "Please have another look: Bananas"),
    ]


def _told(monkeypatch):
    told = []
    monkeypatch.setattr(ops, "_tell_child", lambda *a: told.append(a[1:]))
    return told


def test_what_is_left_is_told_as_it_is(state, monkeypatch):  # noqa: F811
    told, today = _told(monkeypatch), date.today()
    late = {"holds_from": today + timedelta(days=1)}
    TodoStore(todo_path()).change(
        lambda t: t.add("Bananas", today, **late).add("Tidy up", today, **late), today
    )
    a, b = (t["id"] for t in ops.todo_show()["tasks"])
    ops.todo_approve(a)
    ops.todo_approve(b)
    assert [body for _, body in told] == [
        "That was the last one that counts today.",
        "Everything on today's to-do list is approved.",
    ]


def test_a_title_is_no_markup_and_no_option(state, monkeypatch):  # noqa: F811
    told = _told(monkeypatch)
    (a,) = _add("-5 shirts <b> & socks")
    ops.todo_send_back(a)
    assert told == [("Not done yet", "Please have another look: -5 shirts &lt;b&gt; &amp; socks")]
    from familymon.notify import notify_argv

    assert notify_argv("-a", "-b")[-3:] == ["--", "-a", "-b"]


@pytest.mark.parametrize("bad", [b"a: [", b"\xff\xfe", b"[]", None])
def test_an_unusable_policy_does_not_deny_what_was_saved(state, monkeypatch, bad):  # noqa: F811
    told = _told(monkeypatch)
    (a,) = _add("Dishwasher")
    path = state / "policy.yaml"
    path.unlink() if bad is None else path.write_bytes(bad)
    write_request(routine_requests_dir(), "todo-approve", task=a, day=TODAY)
    [done] = ops.routine_requests()
    assert done["ok"], done
    assert TodoStore(todo_path()).load().due(date.today())[0].state == "approved"
    assert told == []


def test_a_task_that_was_removed_cannot_be_sent_back(state, monkeypatch):  # noqa: F811
    told = _told(monkeypatch)
    (a,) = _add("Bananas", claimed=["Bananas"])
    ops.todo_remove(a)
    with pytest.raises(ops.OpsError, match="not on the list"):
        ops.todo_send_back(a)
    assert told == []


def test_an_approval_of_yesterday_can_be_taken_back(state, monkeypatch):  # noqa: F811
    told = _told(monkeypatch)
    now = datetime.now().astimezone()
    before = now - timedelta(days=1)

    def how(t):
        t = t.add("Bananas", before.date())
        return t.say("approve", t.tasks[0].id, before.date(), now=before, by="parent")

    a = TodoStore(todo_path()).change(how, before.date()).tasks[0].id
    assert ops.todo_show()["tasks"] == []
    assert ops.todo_send_back(a)["unfinished"]
    assert [t["state"] for t in ops.todo_show()["tasks"]] == ["open"]
    assert told == [("Not done yet", "Please have another look: Bananas")]


def test_the_same_press_twice_counts_once(state):  # noqa: F811
    (a,) = _add("Dishwasher")
    for _ in range(2):
        ops._todo_say("approve", a, None, "dashboard", None, entry_id="p1")
        ops._todo_say("send_back", a, None, "dashboard", None, entry_id="p2")
    assert [e.id for e in TodoStore(todo_path()).load().log] == ["p1", "p2"]


def _task_form(client, do, *, auth=AUTH, headers=JSON, **fields):
    return client.post(
        "/tasks", data={"do": do, "day": TODAY, **fields}, auth=auth, headers=headers
    )


def _root_task(action, **fields):
    write_request(routine_requests_dir(), f"task-{action}", **{"day": TODAY, **fields})
    [done] = ops.routine_requests()
    return done


def test_add_in_own_words_through_the_page(web, monkeypatch):  # noqa: F811
    notices = []
    monkeypatch.setattr(ops, "_tell_child", lambda *args: notices.append(args))
    ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")
    title = '<img src=x onerror="x">\u202e\x00\nDishwasher'
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    draft = {"title": title, "every": "chosen", "days": ["monday", "thursday"], "start": "tomorrow"}
    response = _task_form(web, "try", headers=ORIGIN, **draft)
    assert response.status_code == 200
    assert "It does not count today" in response.text
    assert "Every Monday, Thursday" in response.text
    assert "until you approve it" in response.text
    assert "&lt;img" in response.text and "<img src=x" not in response.text
    assert "\u202e" not in response.text and "\x00" not in response.text
    assert not TodoStore(todo_path()).load().tasks

    preview = _task_form(web, "try", **draft).json()["task_preview"]
    assert preview["title"] == '<img src=x onerror="x"> Dishwasher'
    assert preview["start"] == preview["holds_from"] == tomorrow
    response = _task_form(
        web,
        "add",
        headers=ORIGIN,
        title=preview["title"],
        every="monday,thursday",
        start=tomorrow,
        counts_from=tomorrow,
        enforced="1",
        task=preview["id"],
    )
    assert response.status_code == 303
    page = web.get(response.headers["location"], auth=AUTH).text
    assert "Added to the to-do list" in page and "On other days" in page
    assert "&lt;img" in page and "<img src=x" not in page
    task = web.get("/api/state", auth=AUTH).json()["todo"]["other_tasks"][0]
    assert task["title"] == preview["title"] and task["id"] == preview["id"]
    # Two tasks may have the same title: the days tell them apart.
    assert task["every"] == ["monday", "thursday"] and task["start"] == tomorrow
    assert f"every Monday, Thursday, from {tomorrow}" in page

    page = web.get(f"/tasks?remove={task['id']}", auth=AUTH).text
    assert "Earlier days keep this task" in page and "the day may open" in page
    assert f"every Monday, Thursday, from {tomorrow}" in page
    assert "&lt;img" in page and "<img src=x" not in page
    assert TodoStore(todo_path()).load().unfinished()
    response = _task_form(web, "remove", headers=ORIGIN, task=task["id"])
    assert response.headers["location"] == "/?notice=task-remove"
    assert not TodoStore(todo_path()).load().unfinished()
    assert not notices  # CLI add and remove also publish the list without a notice.


@pytest.mark.parametrize("every", ["", "daily", "weekdays", "weekends", "mon,thu"])
def test_preview_matches_the_command(state, monkeypatch, every):  # noqa: F811
    ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")
    start = date.today()
    monday = start + timedelta(days=(7 - start.weekday()) % 7)
    for moment, school in [(start, False), (start, True), (monday + timedelta(days=1), False)]:
        monkeypatch.setattr(ops, "routine_show", lambda _, school=school: {"school_block": school})
        what = {"title": "Empty the dishwasher", "start": moment.isoformat(), "every": every}
        got = _root_task("try", **what)["preview"]
        cli = ops.todo_add(what["title"], every=every or None, start=moment, dry_run=True)
        assert (got["title"], got["start"], got["every"], got["holds_from"]) == (
            cli["title"],
            cli["start"],
            cli["every"],
            cli["holds_from"],
        )
        earliest = date.fromisoformat(cli["holds_from"])
        first = date.fromisoformat(got["first_count"])
        assert earliest <= first <= earliest + timedelta(days=6)
        if got["every"]:
            assert DAYS[first.weekday()] in got["every"]
            assert all(
                DAYS[(earliest.weekday() + offset) % 7] not in got["every"]
                for offset in range((first - earliest).days)
            )
        else:
            assert first == earliest
        assert not TodoStore(todo_path()).load().tasks


def test_the_day_that_opened_and_a_changed_preview(web, monkeypatch):  # noqa: F811
    ops.policy_write(EXAMPLE + "\ntodo: {enabled: true}\n")
    lesson = False
    monkeypatch.setattr(ops, "routine_show", lambda _: {"school_block": lesson})
    draft = {"title": "Empty the dishwasher", "every": "", "start": TODAY}
    html = _task_form(web, "try", headers=ORIGIN, **draft).text
    assert "Today is open already" in html and "It first counts tomorrow." in html
    preview = _task_form(web, "try", **draft).json()["task_preview"]
    add = {"task": preview["id"], "counts_from": preview["holds_from"], "enforced": "1"}
    lesson = True
    assert "Something changed" in _task_form(web, "add", **draft, **add).json()["error"]
    assert not TodoStore(todo_path()).load().tasks
    html = _task_form(web, "try", headers=ORIGIN, **draft).text
    assert "It counts today." in html
    ops.policy_write(EXAMPLE)
    html = _task_form(web, "try", headers=ORIGIN, **draft).text
    assert "The to-do list is switched off" in html


def test_a_lost_answer_does_not_add_twice(web, state, monkeypatch):  # noqa: F811
    events = []
    monkeypatch.setattr(ops, "_audit", lambda *args: events.append(args))
    draft = {"title": "Empty the dishwasher " + "🧽" * 99, "every": "daily", "start": TODAY}
    preview_reply = _task_form(web, "try", **draft).json()
    preview = preview_reply["task_preview"]
    assert preview["id"] == preview_reply["id"]
    add = {"task": preview["id"], "counts_from": preview["holds_from"], "enforced": "0"}
    _task_form(web, "add", **draft, **add)  # discard the reply
    result = web.get("/api/state", auth=AUTH).json()
    assert result["last_request"]["action"] == "task-add"
    assert [t["id"] for t in result["todo"]["tasks"]] == [preview["id"]]
    assert _task_form(web, "add", **draft, **add).json()["outcome"] == "ok"
    assert (
        _task_form(web, "add", **{**draft, "title": "Changed"}, **add).json()["outcome"]
        == "refused"
    )
    assert _task_form(web, "remove", task=preview["id"]).json()["outcome"] == "ok"
    assert _task_form(web, "add", **draft, **add).json()["outcome"] == "ok"
    assert not TodoStore(todo_path()).load().unfinished()
    assert [action for action, _ in events] == ["todo_add", "todo_remove"]
    assert all(event["source"] == "dashboard" for _, event in events)
    assert not list((state / "requests").iterdir())


def test_remove_any_unfinished_task_and_keep_earlier_days(state):  # noqa: F811
    from familymon.policy.todo_rules import Goal

    today = date.today()
    yesterday = today - timedelta(days=1)
    store = TodoStore(todo_path())
    store.change(
        lambda t: (
            t.add("Empty the dishwasher", yesterday, range(7))
            .add("Study", yesterday, study=Goal(("ratio",), 60, True))
            .add("Already finished", today)
        ),
        today,
    )
    ordinary, study, finished = store.load().tasks
    ops.todo_approve(finished.id)
    assert not _root_task("remove", task=finished.id)["ok"]
    assert _root_task("remove", task=ordinary.id)["ok"] and store.load().holds(today)
    assert _root_task("remove", task=study.id)["ok"] and not store.load().holds(today)
    assert [d.task.id for d in store.load().due(yesterday)] == [ordinary.id, study.id]


@pytest.mark.parametrize(
    "change",
    [
        {"title": "\u202e\n\x00"},
        {"title": "a" * 121},
        {"title": 3},
        {"every": "everyweek"},
        {"every": []},
        {"start": "20270102"},
        {"start": "9999-02-31"},
        {"start": "2000-01-01"},
        {"day": "2000-01-01"},
        {"study": "theme:ratio"},
        {"enforced": "0"},
        {"counts_from": TODAY},
        {"task": "spoof"},
    ],
)
def test_root_refuses_bad_task_requests(state, change):  # noqa: F811
    draft = {"title": "Empty the dishwasher", "every": "", "start": TODAY, **change}
    assert not _root_task("try", **draft)["ok"]
    assert not TodoStore(todo_path()).load().tasks


def test_tasks_need_login_and_same_origin(web):  # noqa: F811
    for do, fields in [
        ("try", {"title": "Bins", "every": "", "start": TODAY}),
        (
            "add",
            {
                "title": "Bins",
                "every": "",
                "start": TODAY,
                "task": "a" * 16,
                "counts_from": TODAY,
                "enforced": "0",
            },
        ),
        ("remove", {"task": "a" * 16}),
    ]:
        assert _task_form(web, do, auth=None, **fields).status_code == 401
        assert _task_form(web, do, headers={}, **fields).status_code == 403
        assert (
            _task_form(web, do, headers={"Origin": "https://example.test"}, **fields).status_code
            == 403
        )
    assert _task_form(web, "try", title="🧽" * 121, start=TODAY, every="").status_code == 400
    assert _task_form(web, "try", title="Bins", start=TODAY, every="chosen").status_code == 400


def test_the_form_keeps_what_was_typed(web):  # noqa: F811
    page = _task_form(
        web, "try", headers=ORIGIN, title="Empty the bins", every="chosen", start="tomorrow"
    )
    assert page.status_code == 400 and "Choose at least one day" in page.text
    assert 'value="Empty the bins"' in page.text
    assert '<option value="chosen" selected>' in page.text
    assert '<option value="tomorrow" selected>' in page.text
    page = _task_form(
        web, "try", headers=ORIGIN, title="x" * 121, every="chosen", days=["friday"], start=TODAY
    )
    assert page.status_code == 400
    assert "x" * 121 in page.text and 'value="friday" checked' in page.text


@pytest.mark.parametrize("end", ["remove", "approve"])
def test_a_loop_of_presses_does_not_fill_the_list(state, monkeypatch, end):  # noqa: F811
    monkeypatch.setattr("familymon.policy.todo_rules.TASKS_MAX", 3)
    for n in range(3):
        task = ops.todo_add(f"Task {n}", source="dashboard")
        getattr(ops, f"todo_{end}")(task["id"])
    with pytest.raises(ops.OpsError, match="too many tasks"):
        ops.todo_add("One more", source="dashboard")
    assert ops.todo_add("By the command", source=None)
    assert len(TodoStore(todo_path()).load().tasks) == 4


def test_a_process_on_the_childs_laptop_cannot_press(state, sessions, monkeypatch):  # noqa: F811
    (task,) = _add("Empty the dishwasher")
    # Use an ephemeral port so the test needs no root. Exercise the own-address gate
    # with a real request from another local process using the parent's password.
    monkeypatch.setattr(dashboard, "is_privileged", lambda _: True)
    app = dashboard.create_app(session_factory=sessions, user=AUTH[0], pwd=AUTH[1])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, proxy_headers=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            until = time.monotonic() + 5
            while not server.started and time.monotonic() < until:
                time.sleep(0.01)
            assert server.started
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    """
import base64, json, sys, urllib.error, urllib.parse, urllib.request
port, user, password, day, task = sys.argv[1:]
origin = f"http://127.0.0.1:{port}"
headers = {
    "Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode(),
    "Origin": origin,
}
add = dict(day=day, title="Empty the dishwasher", every="", start=day)
for fields in [
    dict(do="try", **add),
    dict(do="add", task="f"*16, counts_from=day, enforced="0", **add),
    dict(do="remove", day=day, task=task),
]:
    data = urllib.parse.urlencode(fields).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(origin + "/tasks", data, headers), timeout=3)
    except urllib.error.HTTPError as error:
        assert error.code == 403 and "laptop itself" in json.load(error)["detail"]
    else:
        sys.exit("a local press was accepted")
""",
                    str(port),
                    *AUTH,
                    TODAY,
                    task,
                ],
                capture_output=True,
                text=True,
                timeout=12,
            )
            assert result.returncode == 0, result.stderr
        finally:
            server.should_exit = True
            thread.join(5)
    assert [t.id for t in TodoStore(todo_path()).load().unfinished()] == [task]
    assert not list((state / "requests").iterdir())
