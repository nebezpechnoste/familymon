"""Asking the study app: only the pinned server, only an answer exactly as agreed,
and what it means for a task. The server here is a real one, on this machine, with
a certificate made for the test."""

import json
import ssl
import threading
import time
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from familymon.dashboard.tls import _openssl
from familymon.policy import study
from familymon.policy.enforcement import PolicyError
from familymon.policy.study import (
    Answer,
    Numbers,
    StudyConfig,
    StudyError,
    choose,
    fetch,
    fetch_for_new_task,
    load_numbers,
    parse_progress,
    parse_study,
)
from familymon.policy.todo import TodoStore
from familymon.policy.todo_rules import (
    Counts,
    Goal,
    Theme,
    TodoError,
    TodoList,
    judge,
    progress,
)

TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 15, tzinfo=UTC)


def theme(id="ratio", closed=10, right=8, first=6, best=None, **more):
    d = {"id": id, "title": str(id).capitalize(), "subject": "maths", "week": 3, "total": 14}
    now = {"closed": closed, "right": right, "first": first}
    return {**d, **now, "best": best or dict(now), **more}


def answer(*themes, **more):
    return {"version": 1, "now": 1791800000000, "themes": list(themes), **more}


def parsed(*themes):
    return {t.id: t for t in parse_progress(json.dumps(answer(*themes))).themes}


DONE = {"closed": 14, "right": 12, "first": 9}
POOR = {"closed": 14, "right": 3, "first": 1}


# ---- the policy ------------------------------------------------------------------

GOOD = {"url": "https://study.example", "student": "kid", "certificate": "/etc/familymon/s.crt"}


def test_the_section():
    assert parse_study({}) is None
    cfg = parse_study({"study": GOOD})
    assert cfg == StudyConfig("study.example", 443, "kid", Path("/etc/familymon/s.crt"))
    assert cfg.theme_url("ratio") == "https://study.example/kid/t/ratio"
    other = parse_study({"study": {**GOOD, "url": "https://192.0.2.7:8443/"}})
    assert other.source == "https://192.0.2.7:8443/kid"


@pytest.mark.parametrize(
    "bad",
    [
        True,
        [],
        {},
        {"url": "https://study.example"},
        {**GOOD, "min_right": 60},
        *({**GOOD, "url": u} for u in (
            None, 7, "", "http://study.example", "study.example", "https://", "https://a b",
            "https://me:secret@study.example", "https://study.example/app", "https://x?y=1",
            "https://study.example:0", "https://study.example:70000", "https://a..b",
            "https://study.example\n", "https://studý.example",
        )),
        *({**GOOD, "student": s} for s in (None, 5, "", "a/b", "..", "a b", "x" * 65, "kid\n")),
        *({**GOOD, "certificate": c} for c in (None, 1, "", "s.crt", "~/s.crt")),
    ],
)  # fmt: skip
def test_a_section_that_is_not_right(bad):
    with pytest.raises(PolicyError, match="study"):
        parse_study({"study": bad})


# ---- the answer ------------------------------------------------------------------


def test_the_answer_as_agreed():
    text = """{"version": 1, "now": 1791800000000, "themes": [{"id": "ratio", "title": "Ratio",
      "subject": "maths", "week": 3, "total": 14, "closed": 10, "right": 8, "first": 6,
      "best": {"closed": 14, "right": 12, "first": 9} }]}"""
    (t,) = parse_progress(text).themes
    assert t == Theme("ratio", "Ratio", "maths", 3, 14, Counts(10, 8, 6), Counts(14, 12, 9))
    assert t.finished
    assert t.to_dict() == json.loads(text)["themes"][0]
    assert parse_progress(json.dumps(answer())) == Answer((), 0)


def _without(d, key):
    return {k: v for k, v in d.items() if k != key}


@pytest.mark.parametrize(
    "bad",
    [
        [],
        None,
        answer(version=2),
        answer(version=True),
        answer(version=1.0),
        answer(now="soon"),
        answer(now=True),
        answer(more=1),
        _without(answer(), "now"),
        answer(themes={}),
        answer(*[theme(f"t{n}") for n in range(study.MAX_THEMES + 1)]),
        answer(theme(), theme()),
        answer("ratio"),
        answer(theme(answer="42")),
        answer(_without(theme(), "best")),
        answer(theme(best={"closed": 1, "right": 1})),
        answer(theme(best={**DONE, "solution": 1})),
        answer(theme(best=[14, 12, 9])),
    ],
)
def test_anything_else_is_no_answer(bad):
    with pytest.raises(StudyError) as e:
        parse_progress(json.dumps(bad))
    assert e.value.kind == "answer"


@pytest.mark.parametrize(
    "bad",
    [
        # Each part is contained in the one before.
        theme(closed=15),
        theme(right=11),
        theme(first=9),
        theme(best={**DONE, "closed": 15}),
        theme(best={**DONE, "right": 15}),
        *(theme(total=n) for n in (-1, "14", 14.0, None, True, 10**9)),
        *(theme(closed=n) for n in (-1, "10", 10.0, None, True)),
        *(theme(week=n) for n in (-1, "3", None, 100, 1.5)),
        *(theme(id=i) for i in ("", "../x", "a/b", "a?b", "a b", 5, None, "x" * 65)),
        *(theme(title=t) for t in ("", " ", "\u200b", 5, None, [1], ["a"], {"a": 1}, "x" * 121)),
        *(theme(subject=t) for t in ("", None, [1], "x" * 121)),
    ],
)
def test_one_unusable_theme_does_not_stop_the_others(bad):
    got = parse_progress(json.dumps(answer(theme("algebra"), bad, theme("cells"))))
    assert [t.id for t in got.themes] == ["algebra", "cells"]
    assert got.missing == 1


@pytest.mark.parametrize("raw", [b"", b"{", b"\xff\xfe", b"<html>", b"[" * 100_000, b"9" * 5000])
def test_what_is_no_json(raw):
    with pytest.raises(StudyError):
        parse_progress(raw)


def test_a_title_is_one_line_of_visible_text():
    (t,) = parse_progress(json.dumps(answer(theme(title=" Ratio\n and \u202e more\x00")))).themes
    assert t.title == "Ratio and more"


# ---- asking ----------------------------------------------------------------------


def _certificate(directory, name, subject="DNS:localhost,IP:127.0.0.1", issuer=None, ca=False):
    cert, key = directory / f"{name}.crt", directory / f"{name}.key"
    curve = ("-pkeyopt", "ec_paramgen_curve:prime256v1")
    _openssl("genpkey", "-algorithm", "EC", *curve, "-out", str(key))
    _openssl(
        *("req", "-x509", "-key", str(key), "-days", "2", "-subj", f"/CN={name}"),
        *("-addext", f"subjectAltName={subject}"),
        *("-addext", f"basicConstraints=critical,CA:{'TRUE' if ca else 'FALSE'}"),
        *(("-CA", str(issuer[0]), "-CAkey", str(issuer[1])) if issuer else ()),
        *("-out", str(cert)),
    )
    return cert, key


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    root = _certificate(d, "root", ca=True)
    return {
        "app": _certificate(d, "app"),
        "stranger": _certificate(d, "stranger"),
        "elsewhere": _certificate(d, "elsewhere", "DNS:other.example"),
        "root": root,
        "issued": _certificate(d, "issued", issuer=root),
    }


@pytest.fixture
def serve():
    """A small study app: serve(certificate, respond) -> its port and what it was asked."""
    running = []

    def start(certificate, respond):
        asked = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                respond(self)

            def log_message(self, *_):
                pass

        class Server(HTTPServer):
            def handle_error(self, *_):
                pass  # a client that hangs up is what some tests want

        server = Server(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        running.append((server, worker))
        return server.server_port, asked

    yield start
    for server, worker in running:
        server.shutdown()
        server.server_close()
        worker.join(5)


def _send(body, status=200, **headers):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()

    def respond(handler):
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    return respond


def _config(port, certificate, host="localhost"):
    return StudyConfig(host, port, "kid", certificate[0])


def test_the_pinned_server_is_asked(certificates, serve):
    port, asked = serve(certificates["app"], _send(answer(theme())))
    for host in ("localhost", "127.0.0.1"):
        (t,) = fetch(_config(port, certificates["app"], host)).themes
        assert t.id == "ratio"
    assert asked == ["/api/kid/progress"] * 2


@pytest.mark.parametrize(
    ("shows", "pinned"),
    [
        ("stranger", "app"),
        # The right certificate, and a name that it was not made for.
        ("elsewhere", "elsewhere"),
        # Issued by the pinned one, which is not the same as being it.
        ("issued", "root"),
    ],
)
def test_no_other_server_is_asked(certificates, serve, shows, pinned):
    port, asked = serve(certificates[shows], _send(answer(theme())))
    with pytest.raises(StudyError) as e:
        fetch(_config(port, certificates[pinned]))
    assert e.value.kind == "certificate"
    assert asked == []


def test_an_issued_certificate_can_be_pinned_itself(certificates, serve):
    port, _ = serve(certificates["issued"], _send(answer(theme())))
    assert fetch(_config(port, certificates["issued"]))


@pytest.mark.parametrize("text", [None, "", "no certificate", "two", "\udcff"])
def test_a_file_that_is_no_certificate(certificates, tmp_path, text):
    path = tmp_path / "pinned.crt"
    if text == "two":
        text = certificates["app"][0].read_text() + certificates["stranger"][0].read_text()
    if text is not None:
        path.write_text(text, errors="surrogateescape")
    with pytest.raises(StudyError) as e:
        fetch(_config(1, (path,)))
    assert e.value.kind == "certificate"


def test_a_redirect_is_not_followed(certificates, serve):
    port, asked = serve(certificates["app"], _send(b"", 302, Location="/api/other/progress"))
    with pytest.raises(StudyError, match="status 302"):
        fetch(_config(port, certificates["app"]))
    assert len(asked) == 1


@pytest.mark.parametrize(
    ("respond", "kind", "says"),
    [
        (_send({}, 404), "answer", "no student 'kid'"),
        (_send(answer(), 500), "answer", "status 500"),
        (_send(b"<html>"), "answer", "no JSON"),
        (_send(b" " * (study.MAX_BYTES + 1)), "answer", "too large"),
        (lambda h: h.wfile.write(b"nonsense\r\n\r\n"), "unreachable", "BadStatusLine"),
        (lambda h: None, "unreachable", "cannot be reached"),
    ],
)
def test_what_goes_wrong(certificates, serve, respond, kind, says):
    port, _ = serve(certificates["app"], respond)
    with pytest.raises(StudyError, match=says) as e:
        fetch(_config(port, certificates["app"]))
    assert e.value.kind == kind


def _health(progress, health, status=200):
    def respond(handler):
        body = (health, status) if handler.path == "/healthz" else (progress,)
        _send(*body)(handler)

    return respond


@pytest.mark.parametrize(
    ("health", "status", "missing"),
    [
        ({"ok": True, "problems": []}, 200, 1),
        # Of this child only, and only themes. 503: something else is wrong as well.
        ({"problems": ["kid/themes/a.json has a mistake", "kid2/themes/b.json has a mistake",
                       "answers cannot be saved"]}, 503, 2),
        ({}, 404, None),
        ({"problems": [5]}, 200, None),
        ({"problems": None}, 200, None),
        ([], 200, None),
        (b"<html>", 200, None),
    ],
)  # fmt: skip
def test_what_the_study_app_leaves_out(certificates, serve, health, status, missing):
    progress = answer(theme(), theme("odd", week=100))
    port, asked = serve(certificates["app"], _health(progress, health, status))
    got = fetch_for_new_task(_config(port, certificates["app"]))
    assert ([t.id for t in got.themes], got.missing) == (["ratio"], missing)
    assert asked == ["/api/kid/progress", "/healthz"]


def test_an_answer_that_closes_the_connection(certificates, serve):
    def close(handler):
        data = json.dumps(answer(theme())).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(data)

    port, _ = serve(certificates["app"], close)
    assert [t.id for t in fetch(_config(port, certificates["app"])).themes] == ["ratio"]


def test_nobody_there(certificates, serve):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # taken, and not listening
        with pytest.raises(StudyError, match="ConnectionRefusedError") as e:
            fetch(_config(s.getsockname()[1], certificates["app"]))
    assert e.value.kind == "unreachable"


def test_a_server_that_never_ends(certificates, serve, monkeypatch):
    def drip(handler):
        handler.send_response(200)
        handler.end_headers()
        for _ in range(500):
            handler.wfile.write(b" ")
            time.sleep(0.01)

    port, _ = serve(certificates["app"], drip)
    with pytest.raises(StudyError, match="too slowly"):
        fetch(_config(port, certificates["app"]), whole_seconds=0.1)
    port, _ = serve(certificates["app"], lambda _: time.sleep(1))
    start = time.monotonic()
    with pytest.raises(StudyError, match="too slowly"):  # no step goes past the whole
        fetch(_config(port, certificates["app"]), whole_seconds=0.3)
    assert time.monotonic() - start < 0.9
    monkeypatch.setattr(study, "STEP_SECONDS", 0.1)
    port, _ = serve(certificates["app"], lambda _: time.sleep(0.5))
    with pytest.raises(StudyError, match="TimeoutError"):
        fetch(_config(port, certificates["app"]))


# ---- a goal ----------------------------------------------------------------------

GOAL = Goal(("ratio", "algebra"))


def test_how_far_a_goal_is():
    p = progress(GOAL, parsed(theme("ratio", best=DONE), theme("algebra", 0, 0, 0)))
    assert (p.total, p.best, p.left, p.next) == (28, Counts(14, 12, 9), 14, "algebra")
    assert not p.finished
    assert not p.enough  # 12 of all 28
    assert progress(GOAL, parsed(theme("ratio", best=DONE))) is None


def test_doing_a_theme_again_does_not_undo_it():
    again = theme("ratio", 1, 0, 0, best=DONE)
    assert progress(Goal(("ratio",)), parsed(again)).finished


def test_a_theme_without_questions_is_never_finished():
    empty = theme(total=0, closed=0, right=0, first=0)
    assert not progress(Goal(("ratio",)), parsed(empty)).finished


@pytest.mark.parametrize(
    ("right", "least", "enough"), [(6, 60, True), (5, 60, False), (0, 0, True)]
)
def test_the_least_share_is_exact(right, least, enough):
    d = theme(total=10, closed=10, right=right, first=0)
    assert progress(Goal(("ratio",), least), parsed(d)).enough is enough


@pytest.mark.parametrize(
    "bad",
    [((),), (("a", "a"),), (("",),), ((5,),), (("a",), 101), (("a",), -1), (("a",), True),
     (("a",), 60.0), (("a",), 60, 1), (tuple(str(n) for n in range(51)),)],
)  # fmt: skip
def test_a_goal_that_makes_no_sense(bad):
    with pytest.raises(TodoError):
        Goal(*bad)


def _task(opens, at=NOW):
    todo = TodoList().add("Finish Week 3", at.date(), study=Goal(("ratio",), 60, opens))
    return todo, todo.tasks[0]


def _state(todo, day=TODAY):
    return next((d.state for d in todo.due(day)), "gone")


@pytest.mark.parametrize(
    ("opens", "best", "state"),
    [
        (True, DONE, "approved"),
        (False, DONE, "claimed"),
        (True, POOR, "claimed"),  # too few right never opens by itself
        (False, POOR, "claimed"),
        (True, {**DONE, "closed": 13}, "open"),
    ],
)
def test_what_the_study_app_says(opens, best, state):
    todo, task = _task(opens)
    after = judge(todo, task, parsed(theme(best=best)), NOW)
    assert _state(after) == state
    assert (after is todo) == (state == "open")
    assert all(e.by == "study app" for e in after.log)
    # Said once.
    assert judge(after, task, parsed(theme(best=best)), NOW + timedelta(minutes=2)) is after


def test_more_right_later_still_opens():
    todo, task = _task(True)
    todo = judge(todo, task, parsed(theme(best=POOR)), NOW)
    assert _state(judge(todo, task, parsed(theme(best=DONE)), NOW)) == "approved"


@pytest.mark.parametrize("before", [DONE, POOR, None])
def test_after_a_parent_sent_it_back_only_a_parent_approves(before):
    todo, task = _task(True)
    if before is None:  # approved by hand and taken back, before the study app spoke
        todo = todo.say("approve", task.id, TODAY, now=NOW, by="parent")
    else:
        todo = judge(todo, task, parsed(theme(best=before)), NOW)
    todo = todo.say("send_back", task.id, TODAY, now=NOW, by="parent")
    for day in range(3):
        assert judge(todo, task, parsed(theme(best=DONE)), NOW + timedelta(days=day)) is todo
    assert _state(todo) == "open"
    todo = todo.say("approve", task.id, TODAY, now=NOW, by="parent")
    assert _state(todo) == "approved"


def test_a_parent_was_first():
    for said in ("approve", "claim"):
        todo, task = _task(False)
        todo = todo.say(said, task.id, TODAY, now=NOW, by="parent")
        assert judge(todo, task, parsed(theme(best=DONE)), NOW) is todo


def test_only_a_task_of_today_is_judged():
    todo, task = _task(True, NOW + timedelta(days=1))
    assert judge(todo, task, parsed(theme(best=DONE)), NOW) is todo
    todo, task = _task(True)
    todo = todo.remove(task.id, TODAY)
    assert judge(todo, task, parsed(theme(best=DONE)), NOW) is todo
    plain = TodoList().add("Dishwasher", TODAY)
    assert judge(plain, plain.tasks[0], parsed(theme(best=DONE)), NOW) is plain


def test_a_theme_that_is_missing_decides_nothing():
    todo, task = _task(True)
    assert judge(todo, task, parsed(theme("algebra", best=DONE)), NOW) is todo


def test_the_themes_of_a_week():
    themes = parsed(
        theme("ratio"),
        theme("algebra"),
        theme("empty", total=0, closed=0, right=0, first=0),
        theme("cells", subject="Biology"),
        theme("next", week=4),
    ).values()
    assert [t.id for t in choose(themes, 3, " MATHS ")] == ["ratio", "algebra"]
    assert [t.id for t in choose(themes, 4)] == ["next"]
    with pytest.raises(ValueError, match="several subjects, name one: Biology, maths"):
        choose(themes, 3)
    for week, subject in ((5, None), (4, "biology")):
        with pytest.raises(ValueError, match="no questions"):
            choose(themes, week, subject)


# ---- the files -------------------------------------------------------------------


def test_a_goal_in_the_file(tmp_path):
    """An older familymon refuses a field that it does not know, and a list that
    cannot be read holds every day. So there must be none."""
    store = TodoStore(tmp_path / "todo.json")
    goal = Goal(("ratio", "algebra"), 75, True)
    todo = store.change(lambda t: t.add("Week 3", TODAY, study=goal).add("Bins", TODAY), TODAY)
    task = todo.tasks[0]
    store.change(lambda t: t.say("claim", task.id, TODAY, now=NOW, by="child"), TODAY)
    raw = json.loads(store.path.read_text())
    assert (raw["version"], set(raw)) == (1, {"version", "tasks", "log"})
    for t in raw["tasks"]:
        assert set(t) == {"id", "title", "start", "holds_from", "weekdays"}
    for e in raw["log"]:
        assert set(e) == {"id", "said", "task", "day", "at", "by"}
        assert all(isinstance(v, str) for v in e.values())
        assert datetime.fromisoformat(e["at"]).tzinfo is not None
    # What the older one makes of it: "sent back" before anything was said.
    assert [e["said"] for e in raw["log"]] == ["send_back", "claim"]
    back = store.load()
    assert [t.study for t in back.tasks] == [goal, None]
    assert [e.said for e in back.log] == ["claim"]
    assert not back.due(TODAY)[0].sent_back


@pytest.mark.parametrize("by", ["{", "[]", '{"themes": []}', '{"themes": ["a"], "min_right": 60}'])
def test_a_damaged_goal_is_a_damaged_list(tmp_path, by):
    store = TodoStore(tmp_path / "todo.json")
    store.change(lambda t: t.add("Week 3", TODAY, study=Goal(("a",))), TODAY)
    raw = json.loads(store.path.read_text())
    raw["log"][0]["by"] = by
    store.path.write_text(json.dumps(raw))
    with pytest.raises(TodoError, match="cannot be read"):
        store.load()


def test_a_study_task_does_not_repeat():
    with pytest.raises(TodoError, match="cannot repeat"):
        TodoList().add("Week 3", TODAY, [0], study=Goal(("a",)))


def test_the_numbers_are_kept_by_theme(tmp_path):
    themes = parsed(theme(), theme("algebra"), theme("other"))
    n = Numbers("s").updated(themes.values(), NOW, ["ratio", "algebra"])
    later = n.updated([themes["ratio"]], NOW + timedelta(hours=1), ["ratio", "algebra"])
    assert set(n.seen) == {"ratio", "algebra"}
    assert later.seen["algebra"].at == NOW
    assert Numbers.from_dict(json.loads(json.dumps(later.to_dict()))) == later
    path = tmp_path / "study.json"
    for raw in ("{", "[]", "{}", '{"version": 1, "source": "", "seen": [{}], "fault": null}'):
        path.write_text(raw)
        assert load_numbers(path) == Numbers()
