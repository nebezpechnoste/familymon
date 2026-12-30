"""The child's own page: what it shows, whom it answers, and that "done" is all
it can say."""

import json
import re
import threading
import time
from configparser import ConfigParser
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from familymon import ops
from familymon.child_list import create_app, serve
from familymon.config import CHILD_LIST_PORT
from tests.test_claims import _states, _today, claims  # noqa: F401
from tests.test_routines import state  # noqa: F401
from tests.test_todo_dashboard import _add

HERE = f"http://127.0.0.1:{CHILD_LIST_PORT}"
TODAY = date.today().isoformat()
ROOT = Path(__file__).parent.parent
UNITS = ROOT / "deploy" / "deb" / "systemd-system"


def _client(directory, base=HERE, wait=0.3):
    app = create_app(directory, wait_seconds=wait, poll_seconds=0.02)
    return TestClient(app, base_url=base, follow_redirects=False)


@pytest.fixture
def page(claims):  # noqa: F811
    ops.publish_child_list()
    return _client(claims.parent)


def _done(page, task, day=TODAY, **headers):
    return page.post("/done", data={"task": task, "day": day}, headers={"Origin": HERE, **headers})


def _write(directory, tasks, **more):
    got = {"day": TODAY, "error": False, "holds": False, "tasks": tasks, **more}
    (directory / "today.json").write_text(json.dumps(got))


def _t(title="Dishwasher", state="open", counts=True, id="a1"):  # noqa: F811
    return {"id": id, "title": title, "state": state, "counts": counts}


def test_the_three_states(page, claims):  # noqa: F811
    _write(
        claims.parent,
        [_t(), _t("Bananas", "claimed"), _t("Maths", "approved"), _t("Late", counts=False)],
        holds=True,
    )
    html = page.get("/").text
    assert html.count("<button") == 2
    assert "Waiting for a parent" in html
    assert 'class="approved">Approved<' in html
    assert "Does not count today" in html
    assert "Free time starts when a parent has approved everything." in html
    _write(claims.parent, [_t()])
    assert "Free time starts" not in page.get("/").text


def test_a_list_that_is_empty_damaged_or_of_another_day(page, claims):  # noqa: F811
    assert "Nothing on your list today." in page.get("/").text
    _write(claims.parent, [], error=True)
    assert "cannot be read" in page.get("/").text
    _write(claims.parent, [_t()], day="2020-01-01")
    html = page.get("/").text
    assert "not ready yet" in html and "Dishwasher" not in html
    for raw in ("{", "[]", "7"):
        (claims.parent / "today.json").write_text(raw)
        assert "not ready yet" in page.get("/").text
    (claims.parent / "today.json").unlink()
    assert "not ready yet" in page.get("/").text


def test_done_waits_until_root_has_it(state, page, claims):  # noqa: F811
    (a,) = _add("Dishwasher")
    ops.publish_child_list()
    page = _client(claims.parent, wait=10)

    def root():
        while not list(claims.glob("*.json")):
            time.sleep(0.01)
        ops.apply_claims()

    worker = threading.Thread(target=root)
    worker.start()
    r = _done(page, a)
    worker.join()
    assert (r.status_code, r.headers["location"]) == (303, "/")
    assert _states() == ["claimed"]
    assert "Waiting for a parent" in page.get("/").text


def test_an_answer_that_does_not_come_takes_the_claim_back(state, page, claims):  # noqa: F811
    (a,) = _add("Dishwasher")
    ops.publish_child_list()
    r = _done(page, a)
    assert r.status_code == 503
    assert "did not get through" in r.text and "<button" in r.text
    assert list(claims.iterdir()) == []


def test_a_claim_that_root_has_taken_is_not_called_lost(state, page, claims):  # noqa: F811
    from familymon.policy.claims import take_claims

    (a,) = _add("Dishwasher")
    ops.publish_child_list()

    def slow_root():
        while not take_claims(claims, time.time()):
            time.sleep(0.01)

    worker = threading.Thread(target=slow_root)
    worker.start()
    r = _done(page, a)
    worker.join()
    assert r.status_code == 202
    assert (
        "Sent, but not on the list yet." in r.text
        and "<button" in r.text
        and "did not get through" not in r.text
    )


def test_two_clicks_get_the_same_answer(page, claims):  # noqa: F811
    """The first one takes the file back; to the second that is not "root has it"."""
    import asyncio

    import httpx

    _write(claims.parent, [_t()])

    async def twice():
        transport = httpx.ASGITransport(app=page.app)
        async with httpx.AsyncClient(transport=transport, base_url=HERE) as c:

            async def click(after):
                await asyncio.sleep(after)
                form = {"task": "a1", "day": TODAY}
                return (await c.post("/done", data=form, headers={"Origin": HERE})).status_code

            first = await asyncio.gather(click(0), click(0.1))
            return first, await click(0)

    assert asyncio.run(twice()) == ([503, 503], 503)
    assert list(claims.iterdir()) == []


def test_a_directory_that_cannot_be_written(state, page, claims):  # noqa: F811
    (a,) = _add("Dishwasher")
    ops.publish_child_list()
    claims.rmdir()
    assert _done(page, a).status_code == 503


@pytest.mark.parametrize("what", ["claimed", "approved", "unknown"])
def test_nothing_is_left_for_a_task_that_is_not_open(page, claims, what):  # noqa: F811
    _write(claims.parent, [_t(state=what if what != "unknown" else "open")])
    assert _done(page, "a1" if what != "unknown" else "zz").status_code == 303
    assert list(claims.iterdir()) == []


def test_a_page_left_open_over_midnight(page, claims):  # noqa: F811
    _write(claims.parent, [_t()])
    r = _done(page, "a1", day=(date.today() - timedelta(days=1)).isoformat())
    assert r.status_code == 409 and "another day" in r.text
    assert _done(page, "a1", day="").status_code == 409
    assert list(claims.iterdir()) == []


@pytest.mark.parametrize(
    "host",
    ["evil.example", f"evil.example:{CHILD_LIST_PORT}", "127.0.0.1", "127.0.0.1:80", "", "[::1]"],
)
def test_another_name_gets_nothing(page, claims, host):  # noqa: F811
    _write(claims.parent, [_t()])
    r = page.get("/", headers={"Host": host})
    assert r.status_code == 403 and "Dishwasher" not in r.text
    r = _done(page, "a1", Host=host, Origin=f"http://{host}")
    assert r.status_code == 403
    assert list(claims.iterdir()) == []


@pytest.mark.parametrize(
    "origin",
    [None, "null", "https://evil.example", HERE.replace("http", "https"), "http://127.0.0.1",
     f"http://localhost:{CHILD_LIST_PORT}"],
)  # fmt: skip
def test_a_form_on_another_page_gets_nothing(page, claims, origin):  # noqa: F811
    _write(claims.parent, [_t()])
    headers = {"Origin": origin} if origin else {}
    r = page.post("/done", data={"task": "a1", "day": TODAY}, headers=headers)
    assert r.status_code == 403
    assert list(claims.iterdir()) == []


def test_by_the_name_localhost_too(claims):  # noqa: F811
    _write(claims.parent, [_t(state="claimed")])
    base = f"http://localhost:{CHILD_LIST_PORT}"
    page = _client(claims.parent, base)
    assert page.get("/").status_code == 200
    assert _done(page, "a1", Origin=base).status_code == 303


def test_it_can_do_nothing_else(page):
    routes = {(r.path, *sorted(r.methods)) for r in page.app.routes}
    assert routes == {("/", "GET"), ("/done", "POST")}
    big = page.post("/done", content=b"task=" + b"x" * 5000, headers={"Origin": HERE})
    assert big.status_code == 413
    many = page.post("/done", content=b"a=1&" * 100, headers={"Origin": HERE})
    assert many.status_code == 413


def test_a_request_that_breaks_off_is_no_crash(page):
    import asyncio

    sent, headers = [], [(b"host", HERE[7:].encode()), (b"origin", HERE.encode())]
    parts = [
        {"type": "http.request", "body": b"task", "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive():
        return parts.pop(0) if parts else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/done",
        "raw_path": b"/done",
        "query_string": b"",
        "headers": headers,
        "http_version": "1.1",
        "scheme": "http",
    }
    asyncio.run(page.app(scope, receive, send))


def test_a_title_is_text_and_never_the_page_title(page, claims):  # noqa: F811
    _write(claims.parent, [_t('YouTube <script>alert(1)</script> "x" {y}')])
    r = page.get("/")
    assert "<script" not in r.text and "&lt;script&gt;" in r.text and "{y}" in r.text
    assert re.search("<title>(.*)</title>", r.text)[1] == "My to-do list"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    assert "referrer-policy" not in r.headers  # it would make the form's Origin "null"


def test_the_page_is_neither_a_distraction_nor_a_chat():
    from familymon.analyze.categories import Category
    from familymon.capture.messaging_skip import MessagingSkipList
    from tests.test_heuristics import _classifier, _win

    for title in ("My to-do list - Google Chrome", f"127.0.0.1:{CHILD_LIST_PORT} - Google Chrome"):
        assert not MessagingSkipList.from_file().should_skip("google-chrome", title)
        got = _classifier().classify(1, [_win("google-chrome", title, active=True)])
        assert got.category is Category.BROWSING_OTHER


def test_the_port_is_the_same_everywhere():
    at = f"127.0.0.1:{CHILD_LIST_PORT}"
    assert f"\nListenStream={at}\n" in (UNITS / "familymon-list.socket").read_text()
    desktop = ConfigParser(interpolation=None)
    desktop.read(ROOT / "deploy" / "deb" / "familymon-list.desktop")
    assert desktop["Desktop Entry"]["Exec"].endswith(f" http://{at}/")
    blocked = ROOT / "familymon" / "chrome_extension" / "blocked.html"
    assert f'href="http://{at}/"' in blocked.read_text()


def test_the_account_of_the_page_gets_nothing_worth_having():
    unit = (UNITS / "familymon-list.service").read_text()
    for line in (
        "User=familymon-list",
        "Group=familymon-list",
        "PrivateNetwork=yes",
        "ReadWritePaths=/var/lib/familymon-list/claims",
        "InaccessiblePaths=-/etc/familymon -/var/lib/familymon",
        "CapabilityBoundingSet=",
    ):
        assert f"\n{line}\n" in unit
    assert "SupplementaryGroups" not in unit
    build = (ROOT / "scripts" / "build-deb.sh").read_text()
    for name in ("familymon-list.socket", "familymon-claims.path"):
        postinst, prerm = build.split("DEBIAN/prerm", 1)
        assert f'{name}"' in postinst and name in prerm
    assert "systemd-system/*.socket" in build


def test_it_starts_only_with_the_port_from_systemd(monkeypatch):
    monkeypatch.delenv("LISTEN_FDS", raising=False)
    with pytest.raises(RuntimeError, match=r"familymon-list\.socket"):
        serve()
