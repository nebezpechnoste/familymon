"""YouTube blocked or allowed by the parent for the rest of the day, in school
time and outside it, and nothing else changes."""

import json
from datetime import datetime, timedelta

import pytest
from click.testing import CliRunner

from familymon import ops
from familymon.policy.routines import new_period, take_requests, write_request
from familymon.policy.webblock import (
    YOUTUBE_DOMAINS,
    WebBlockConfig,
    describe,
    plan_web_block,
)
from tests.test_dashboard import sessions  # noqa: F401
from tests.test_dashboard_control import AUTH, ORIGIN
from tests.test_extra_time import JSON, kpr, web  # noqa: F401
from tests.test_routines import _mon, _store, state  # noqa: F401
from tests.test_webblock import EXT

TABLE = {"games": ["poki.com"], "messaging": ["discord.com"], "social": ["tiktok.com"]}
SCHOOL = new_period("school", until=None, now=_mon(15))
FREE = new_period("free", until=None, now=_mon(15))
YT = set(YOUTUBE_DOMAINS)


def _doc(cfg=None, **how):
    return plan_web_block(
        cfg or WebBlockConfig(enabled=True), None, _mon(16), TABLE, **how
    ).document


# ---- the sites -------------------------------------------------------------------


@pytest.mark.parametrize("routine", [None, FREE])
def test_blocked_without_a_lesson_is_only_youtube(routine):
    cfg = WebBlockConfig(enabled=True, extra_domains=("bandlab.com",), block_private="lessons")
    plan = plan_web_block(cfg, None, _mon(16), TABLE, youtube="block", routine=routine)
    assert plan.block is None and set(plan.document["URLBlocklist"]) == YT
    assert plan.document["IncognitoModeAvailability"] == 1
    assert describe(plan) == "no YouTube today, by hand — 4 site(s) blocked in Chrome"


def test_blocked_in_school_time_is_added_to_the_rest():
    got = _doc(youtube="block", routine=SCHOOL)["URLBlocklist"]
    assert set(got) == YT | {"poki.com", "discord.com", "tiktok.com"}
    assert "youtube.com" not in _doc(routine=SCHOOL)["URLBlocklist"]


def test_blocked_with_no_games_today():
    plan = plan_web_block(
        WebBlockConfig(enabled=True), None, _mon(16), TABLE, youtube="block", no_games=True
    )
    assert set(plan.document["URLBlocklist"]) == YT | {"poki.com"}
    assert describe(plan).startswith("no games and no YouTube today, by hand")


def test_blocked_by_hand_wins_over_a_site_the_rules_always_open():
    cfg = WebBlockConfig(enabled=True, allow_domains=("music.youtube.com", "youtu.be", "a.com"))
    doc = _doc(cfg, youtube="block", routine=SCHOOL)
    assert set(doc["URLBlocklist"]) >= YT
    assert doc["URLAllowlist"] == ["a.com", "meet.google.com", "teams.microsoft.com", "zoom.us"]


@pytest.mark.parametrize("listed", ["youtube.com", "music.youtube.com"])
def test_allowed_by_hand_opens_it_in_school_time_and_nothing_else(listed):
    cfg = WebBlockConfig(enabled=True, extra_domains=(listed, "bandlab.com"))
    assert listed in _doc(cfg, routine=SCHOOL)["URLBlocklist"]
    doc = _doc(cfg, youtube="allow", routine=SCHOOL)
    assert doc["URLBlocklist"] == ["bandlab.com", "discord.com", "poki.com", "tiktok.com"]
    assert set(doc["URLAllowlist"]) >= YT


def test_allowed_without_a_lesson_changes_nothing():
    assert _doc(youtube="allow") == _doc()


def test_the_page_of_the_extension_gets_the_reason():
    for how, reason in (
        ({"youtube": "block"}, "youtube"),
        ({"no_games": True}, "games"),
        ({"youtube": "block", "no_games": True}, "games youtube"),
        ({"youtube": "block", "routine": SCHOOL}, None),
        ({"youtube": "allow"}, None),
    ):
        doc = _doc(extension=EXT, **how)
        assert doc["3rdparty"]["extensions"][EXT.id].get("reason") == reason


def test_the_title_of_our_page_is_no_youtube():
    from familymon.analyze.heuristics import LESSON_BLOCK_TITLE_RE as OURS

    assert OURS.match("www.youtube.com — blocked, no YouTube today - Google Chrome")
    assert OURS.match("poki.com — blocked, no games today - Google Chrome")
    assert not OURS.match("youtube.com — blocked, no idea today")


# ---- the switch ------------------------------------------------------------------


def test_until_midnight_or_as_usual(state):  # noqa: F811
    told = []
    assert _store(state).youtube(_mon(15)) is None
    ops.youtube_switch("block", now=_mon(15), tell=lambda *a: told.append(a))
    assert _store(state).youtube(_mon(23, 59)) == "block"
    assert _store(state).youtube(_mon(0) + timedelta(days=1)) is None
    assert ops.routine_show(_mon(16))["youtube"] == "block"
    with pytest.raises(ops.OpsError, match="blocked today already"):
        ops.youtube_switch("block", now=_mon(16))
    ops.youtube_switch("allow", now=_mon(16), tell=lambda *a: told.append(a))
    assert _store(state).youtube(_mon(17)) == "allow"
    ops.youtube_switch("usual", now=_mon(17), tell=lambda *a: told.append(a))
    assert ops.routine_show(_mon(17))["youtube"] == "usual"
    with pytest.raises(ops.OpsError, match="as usual today already"):
        ops.youtube_switch("usual", now=_mon(17))
    assert [t[1] for t in told] == ["No YouTube today", "YouTube is allowed", "YouTube"]


def test_yesterdays_switch_does_not_stand_in_the_way(state):  # noqa: F811
    ops.youtube_switch("block", now=_mon(15))
    ops.youtube_switch("block", now=_mon(15) + timedelta(days=1))
    assert _store(state).youtube(_mon(16) + timedelta(days=1)) == "block"


def test_other_changes_keep_it(state):  # noqa: F811
    ops.youtube_switch("block", now=_mon(15))
    store = _store(state)
    store.save([SCHOOL], last_request={"id": "x"}, extra_games=(_mon(15).date(), 15))
    assert store.youtube(_mon(16)) == "block"
    ops.youtube_switch("usual", now=_mon(16))
    assert store.extra_games(_mon(15).date()) == 15 and len(store.periods()) == 1


@pytest.mark.parametrize("bad", [1, "block", [], {}, {"day": "2027-01-11"}, {"to": "block"}])
def test_a_damaged_entry_is_none(state, bad):  # noqa: F811
    (state / "routines.json").write_text(json.dumps({"periods": [], "youtube": bad}))
    assert _store(state).youtube(_mon(15)) is None


def test_refused_when_nothing_would_be_blocked(state):  # noqa: F811
    (state / "policy.yaml").write_text("user: kid\nweb_block: {enabled: false}\n")
    with pytest.raises(ops.OpsError, match="web_block is off"):
        ops.youtube_switch("block", now=_mon(15))
    with pytest.raises(ops.OpsError, match="block, allow or usual"):
        ops.youtube_switch("off", now=_mon(15))
    assert _store(state).youtube(_mon(15)) is None


def test_the_command(state):  # noqa: F811
    from familymon import cli

    r = CliRunner().invoke(cli.main, ["enforce", "youtube", "block"])
    assert r.exit_code == 0 and "YouTube is blocked today" in r.output, r.output
    assert CliRunner().invoke(cli.main, ["enforce", "youtube", "maybe"]).exit_code == 2


def test_the_tick_blocks_it(state, monkeypatch, tmp_path):  # noqa: F811
    from familymon import cli
    from familymon.policy import webblock

    monkeypatch.setattr(webblock, "CHROME_POLICY_DIR", tmp_path / "managed")
    monkeypatch.setattr(cli, "_sweep_forbidden", lambda *_, **__: [])  # never a real process
    for tail in ("_look_after_break", "_hold_games_off", "_publish_limits"):
        monkeypatch.setattr(cli, tail, lambda: None)
    (state / "policy.yaml").write_text("user: kid\nweb_block: {enabled: true}\n")
    ops.youtube_switch("block")
    r = CliRunner().invoke(cli.main, ["enforce", "web-block"])
    assert r.exit_code == 0 and "YouTube" in r.output, r.output
    doc = json.loads((tmp_path / "managed" / webblock.POLICY_FILE_NAME).read_text())
    assert set(doc["URLBlocklist"]) >= YT


def test_requests(tmp_path):
    now = datetime.now().timestamp()
    for action in ("youtube-block", "youtube-allow", "youtube-usual"):
        write_request(tmp_path, action)
        [(_, req)] = take_requests(tmp_path, now)
        assert (req.action, req.games, req.until, req.routine) == (action, None, None, None)
    write_request(tmp_path, "youtube-off")
    assert take_requests(tmp_path, now)[0][1] == "unknown action"


# ---- through the dashboard ---------------------------------------------------------


def _press(web, to):  # noqa: F811
    return web.post("/youtube", data={"youtube": to}, auth=AUTH, headers=JSON)


def test_through_the_api(web, state):  # noqa: F811
    def shown():
        return web.get("/api/state", auth=AUTH).json()["youtube"]

    assert shown() == {"by_hand": None, "blocked": False}
    assert _press(web, "block").json()["outcome"] == "ok"
    assert shown()["by_hand"] == "block"
    again = _press(web, "block").json()
    assert again["outcome"] == "refused" and "already" in again["error"]
    assert _press(web, "allow").json()["outcome"] == "ok"
    assert _press(web, "usual").json()["outcome"] == "ok"
    assert shown()["by_hand"] is None
    assert _press(web, "off").status_code == 400
    assert web.post("/youtube", data={"youtube": "allow"}, headers=JSON).status_code == 401
    assert web.post("/youtube", data={"youtube": "allow"}, auth=AUTH).status_code == 403


def test_through_the_page(web, state):  # noqa: F811
    page = web.get("/", auth=AUTH).text
    assert ">Block YouTube</button>" in page and "YouTube as usual" not in page
    r = web.post("/youtube", data={"youtube": "block"}, auth=AUTH, headers=ORIGIN)
    assert r.headers["location"] == "/?notice=youtube-block"
    page = web.get(r.headers["location"], auth=AUTH).text
    assert "<strong>No YouTube today</strong>" in page and "YouTube as usual" in page
    web.post("/youtube", data={"youtube": "allow"}, auth=AUTH, headers=ORIGIN)
    assert "<strong>YouTube is allowed today</strong>" in web.get("/", auth=AUTH).text


@pytest.mark.parametrize("extension", [False, True])
def test_it_is_no_school_block(web, state, extension):  # noqa: F811
    from familymon.policy.webblock import POLICY_FILE_NAME

    (state / "chrome").mkdir()
    path = state / "chrome" / POLICY_FILE_NAME

    def put(sites, reason):
        ext = {"3rdparty": {"extensions": {"x": {"reason": reason, "subject": ""}}}}
        path.write_text(json.dumps({"URLBlocklist": sites, **(ext if extension else {})}))
        return web.get("/api/state", auth=AUTH).json()

    now = datetime.now()
    _store(state).save([], youtube=(now.date(), "block"))
    got = put(sorted(YT), "youtube")
    assert got["block"]["up"] is False and got["youtube"] == {"by_hand": "block", "blocked": True}
    assert put([*sorted(YT), "discord.com"], "")["block"]["up"] is True
