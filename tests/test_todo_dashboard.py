"""The to-do list on the dashboard and in the app: a parent approves a task or
sends it back, and root checks what the page sent."""

import json
from datetime import date, datetime, timedelta

import pytest

from familymon import ops
from familymon.config import routine_requests_dir, todo_path
from familymon.policy.routines import take_requests, write_request
from familymon.policy.todo import TodoStore
from familymon.policy.webblock import POLICY_FILE_NAME
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_dashboard_control import AUTH, ORIGIN
from tests.test_extra_time import JSON, kpr, web  # noqa: F401
from tests.test_routines import _mon, state  # noqa: F401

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
        "tasks": [],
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
    assert "To-do list" not in web.get("/", auth=AUTH).text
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
