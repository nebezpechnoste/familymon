"""The child says "done": root takes it as a claim, whatever the file says."""

import json
import os
import time
from datetime import date, datetime, timedelta

import pytest

from familymon import ops
from familymon.config import child_list_dir, todo_path
from familymon.policy.claims import claim_file, take_claims, write_claim
from familymon.policy.todo import TodoStore
from tests.test_routines import state  # noqa: F401
from tests.test_todo_dashboard import _add, _told

TODAY = date.today()


@pytest.fixture
def claims(state):  # noqa: F811
    path = child_list_dir() / "claims"
    path.mkdir(parents=True)
    return path


def _states():
    return [d.state for d in TodoStore(todo_path()).load().due(TODAY)]


def _today():
    return json.loads((child_list_dir() / "today.json").read_text())


def _put(claims, raw, name="x.json"):
    path = claims / name
    path.write_bytes(raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    return path


def test_a_claim_waits_for_a_parent_and_opens_nothing(state, claims, monkeypatch):  # noqa: F811
    told, kicked, events = _told(monkeypatch), [], []
    a, _ = _add("Dishwasher", "Bananas")
    monkeypatch.setattr(ops, "_kick_web_block", lambda **_: kicked.append(1))
    monkeypatch.setattr(ops, "_audit", lambda kind, data: events.append((kind, data["title"])))
    write_claim(claims, a, TODAY)
    assert ops.apply_claims() == 1
    assert _states() == ["claimed", "open"]
    assert TodoStore(todo_path()).load().holds(TODAY)
    assert (told, kicked, events) == ([], [], [("todo_claim", "Dishwasher")])
    assert list(claims.iterdir()) == []
    assert [t["state"] for t in _today()["tasks"]] == ["claimed", "open"]


def test_saying_it_again_writes_nothing_down(state, claims, monkeypatch):  # noqa: F811
    (a,) = _add("Dishwasher")
    ops.todo_claim(a, TODAY)
    before = todo_path().read_bytes()
    monkeypatch.setattr(ops, "_audit", lambda *_: pytest.fail("an event for nothing"))
    for _ in range(5):
        write_claim(claims, a, TODAY)
        assert ops.apply_claims() == 0
    assert todo_path().read_bytes() == before


def test_a_claim_after_an_approval_or_a_send_back(state, claims, monkeypatch):  # noqa: F811
    _told(monkeypatch)
    (a,) = _add("Dishwasher")
    ops.todo_claim(a, TODAY)
    ops.todo_send_back(a)
    assert _states() == ["open"]
    assert ops.todo_claim(a, TODAY)
    ops.todo_approve(a)
    assert not ops.todo_claim(a, TODAY)
    assert _states() == ["approved"]


@pytest.mark.parametrize(
    "extra",
    [
        {"action": "todo-approve"},
        {"action": "start", "routine": "free"},
        {"said": "approve"},
        {"by": "parent"},
    ],
)
def test_a_claim_names_no_action(state, claims, extra):  # noqa: F811
    (a,) = _add("Dishwasher")
    _put(claims, {"task": a, "day": TODAY.isoformat(), **extra})
    assert ops.apply_claims() == 0
    assert _states() == ["open"]
    assert list(claims.iterdir()) == []
    assert not (state / "routines.json").exists()


def test_a_dashboard_request_is_no_claim(state, claims):  # noqa: F811
    from familymon.policy.routines import write_request

    (a,) = _add("Dishwasher")
    write_request(claims, "todo-approve", task=a, day=TODAY.isoformat())
    write_request(claims, "start", routine="free", until=None)
    assert ops.apply_claims() == 0
    assert _states() == ["open"]
    assert not (state / "routines.json").exists()


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]",
        b"\xff\xfe",
        b"[" * 400,
        b" " * 600,
        {"task": "x"},
        {"task": 1, "day": TODAY.isoformat()},
        {"task": "", "day": TODAY.isoformat()},
        {"task": "x" * 65, "day": TODAY.isoformat()},
        {"task": "x", "day": "today"},
        {"task": "x", "day": None},
    ],
)
def test_a_bad_file_is_removed(claims, raw):
    _put(claims, raw)
    assert take_claims(claims, time.time()) == []
    assert list(claims.iterdir()) == []


def test_only_fresh_regular_files_count(claims, tmp_path):
    good = json.dumps({"task": "a", "day": TODAY.isoformat()})
    secret = tmp_path / "secret"
    secret.write_text(good)
    (claims / "link.json").symlink_to(secret)
    os.mkfifo(claims / "fifo.json")
    (claims / "dir.json" / "in").mkdir(parents=True)
    old = _put(claims, good.encode(), "old.json")
    os.utime(old, (time.time() - 120,) * 2)
    ahead = _put(claims, good.encode(), "ahead.json")
    os.utime(ahead, (time.time() + 120,) * 2)
    assert take_claims(claims, time.time()) == []
    assert list(claims.iterdir()) == []
    assert secret.read_text() == good


def test_a_run_takes_so_many_files_and_leaves_the_rest_for_the_next(claims, monkeypatch):
    from familymon.policy import claims as module

    monkeypatch.setattr(module, "MAX_FILES", 20)
    for n in range(50):
        _put(claims, {"task": f"t{n}", "day": TODAY.isoformat()}, f"{n:04}.json")
    (claims / ".x.tmp").touch()
    runs = [[task for task, _ in take_claims(claims, time.time())] for _ in range(4)]
    assert [len(r) for r in runs] == [20, 20, 10, 0]
    assert sorted(task for r in runs for task in r) == sorted(f"t{n}" for n in range(50))


def test_many_files_for_one_task_are_one_claim(claims):
    for n in range(30):
        _put(claims, {"task": "a", "day": TODAY.isoformat()}, f"{n}.json")
    assert take_claims(claims, time.time()) == [("a", TODAY)]


def test_a_pile_is_cleared_in_one_run_but_never_a_fresh_claim(state, claims, monkeypatch):  # noqa: F811
    from familymon.policy import claims as module

    monkeypatch.setattr(module, "MAX_FILES", 5)
    a, b = _add("Dishwasher", "Bananas")
    for n in range(50):
        path = _put(claims, b"", f"{n:04}.json")
        os.utime(path, (time.time() - 120,) * 2)
    write_claim(claims, a, TODAY)
    real = module.clear_old

    def meanwhile(directory, now):
        write_claim(claims, b, TODAY)  # pressed while root is at it
        real(directory, now)

    monkeypatch.setattr(module, "clear_old", meanwhile)
    ops.apply_claims()
    assert len(list(claims.glob("*.json"))) <= 2  # none of the pile
    monkeypatch.setattr(module, "clear_old", real)
    ops.apply_claims()
    assert _states() == ["claimed", "claimed"]
    assert list(claims.iterdir()) == []


def test_a_slow_claim_does_not_hold_up_the_others(state, claims, monkeypatch):  # noqa: F811
    """The page takes back what still lies there: all are taken first."""
    for task in _add("Dishwasher", "Bananas"):
        write_claim(claims, task, TODAY)
    real, left = ops.todo_claim, []

    def slow(*args, **kw):
        left.append(len(list(claims.iterdir())))
        return real(*args, **kw)

    monkeypatch.setattr(ops, "todo_claim", slow)
    assert ops.apply_claims() == 2
    assert left == [0, 0]


def test_only_a_task_of_today(state, claims):  # noqa: F811
    (a,) = _add("Dishwasher")
    write_claim(claims, a, TODAY - timedelta(days=1))
    write_claim(claims, "0" * 16, TODAY)
    assert ops.apply_claims() == 0
    assert _states() == ["open"]
    with pytest.raises(ops.OpsError, match="another day"):
        ops.todo_claim(a, TODAY + timedelta(days=1))


def test_a_file_is_never_named_after_the_id(claims):
    path = write_claim(claims, "../../etc/x", TODAY)
    assert path.parent == claims
    assert path == claim_file(claims, "../../etc/x")
    assert write_claim(claims, "../../etc/x", TODAY) == path
    assert [p.name for p in claims.iterdir()] == [path.name]


# ---- what the page may see -----------------------------------------------------


def test_the_copy_follows_every_change(state, claims, monkeypatch):  # noqa: F811
    _told(monkeypatch)
    ops.todo_add("Dishwasher")
    [task] = _today()["tasks"]
    assert set(task) == {"id", "title", "state", "counts"}
    assert (task["title"], task["state"]) == ("Dishwasher", "open")
    assert _today()["day"] == TODAY.isoformat()
    ops.todo_approve(task["id"])
    assert _today()["tasks"][0]["state"] == "approved"
    ops.todo_remove(task["id"])
    assert _today()["tasks"] == []
    assert sorted(p.name for p in child_list_dir().iterdir()) == ["claims", "today.json"]


def test_an_unchanged_copy_is_not_written_again(state, claims):  # noqa: F811
    ops.publish_child_list()
    path = child_list_dir() / "today.json"
    before = path.stat().st_ino
    ops.publish_child_list()
    assert path.stat().st_ino == before
    ops.publish_child_list(datetime.now() + timedelta(days=1))
    assert _today()["day"] == (TODAY + timedelta(days=1)).isoformat()


def test_trouble_with_the_copy_stops_nothing(state, claims, monkeypatch):  # noqa: F811
    policy = (state / "policy.yaml").read_text()
    todo_path().write_text("{")
    ops.publish_child_list()
    assert (_today()["error"], _today()["tasks"]) == (True, [])
    todo_path().unlink()
    (state / "policy.yaml").write_text("a: [")
    ops.publish_child_list()
    assert (_today()["error"], _today()["holds"]) == (False, False)
    (child_list_dir() / "today.json").unlink()
    (child_list_dir() / "today.json").mkdir()
    (state / "policy.yaml").write_text(policy)
    assert ops.todo_add("Dishwasher")["title"] == "Dishwasher"


@pytest.mark.parametrize("error", [KeyError("day"), TypeError("x"), ops.OpsError("x")])
def test_a_saved_approval_never_fails_by_the_copy(state, claims, monkeypatch, error):  # noqa: F811
    told = _told(monkeypatch)
    a, b = _add("Dishwasher", "Bananas")

    def broken(*_):
        raise error

    monkeypatch.setattr(ops, "routine_show", broken)
    assert ops.todo_approve(a)["unfinished"]
    assert told
    assert [t["state"] for t in _today()["tasks"]] == ["approved", "open"]
    monkeypatch.setattr(ops, "_write_child_list", broken)
    write_claim(claims, a, TODAY)
    write_claim(claims, b, TODAY)
    assert ops.apply_claims() == 1
    assert _states() == ["approved", "claimed"]


def test_trouble_with_one_claim_does_not_lose_the_others(state, claims, monkeypatch):  # noqa: F811
    a, b = _add("Dishwasher", "Bananas")
    real = ops.todo_claim

    def one_fails(task, *args, **kw):
        if task == a:
            raise RuntimeError("database is locked")
        return real(task, *args, **kw)

    monkeypatch.setattr(ops, "todo_claim", one_fails)
    write_claim(claims, a, TODAY)
    write_claim(claims, b, TODAY)
    assert ops.apply_claims() == 1
    assert _states() == ["open", "claimed"]


def test_an_older_list_never_replaces_a_newer_one(state, claims, monkeypatch):  # noqa: F811
    (a,) = _add("Dishwasher")
    real, seen = ops.routine_show, []

    def slow(now=None):
        got = real(now)
        if not seen:
            # While the minute tick works out what holds the day, a claim arrives.
            seen.append(1)
            assert ops.todo_claim(a, TODAY)
        return got

    monkeypatch.setattr(ops, "routine_show", slow)
    ops.publish_child_list()
    assert _today()["tasks"][0]["state"] == "claimed"


def test_nothing_holds_a_day_whose_tasks_are_all_approved(state, claims, monkeypatch):  # noqa: F811
    _told(monkeypatch)
    (a,) = _add("Dishwasher")
    monkeypatch.setattr(ops, "routine_show", lambda *_: {"todo_holds": True})
    ops.publish_child_list()
    assert _today()["holds"]
    ops.todo_approve(a)
    assert not _today()["holds"]


def test_without_the_page_nothing_is_written(state):  # noqa: F811
    ops.todo_add("Dishwasher")
    assert not child_list_dir().exists()


def test_the_minute_check_publishes_the_list_even_when_it_fails(state, claims):  # noqa: F811
    from click.testing import CliRunner

    from familymon import cli

    (state / "policy.yaml").write_text("user: kid\nweb_block: {enabled: 7}\n")
    assert CliRunner().invoke(cli.main, ["enforce", "web-block"]).exit_code != 0
    assert _today()["day"] == TODAY.isoformat()
