import json
import os
import re
import shutil
import subprocess
from datetime import datetime, time
from pathlib import Path

import pytest
from click.testing import CliRunner

from familymon.policy.crx import ExtensionRef
from familymon.policy.enforcement import PolicyError
from familymon.policy.schedule import Schedule, ScheduleBlock
from familymon.policy.webblock import (
    BASE_POLICY,
    CHROME_BYPASS_RULE,
    DEFAULT_BLOCK_CATEGORIES,
    NEVER_BLOCK,
    PRIVATE_WINDOWS_POLICY,
    ProcessInfo,
    WebBlockConfig,
    _alive,
    build_blocklist,
    chrome_policy_document,
    close_forbidden,
    compile_masks,
    describe,
    forbidden_rule,
    load_domain_table,
    parse_web_block,
    plan_web_block,
    read_document,
    reconcile,
    scan_processes,
)

TABLE = {
    "messaging": ["web.whatsapp.com", "whatsapp.com", "discord.com", "meet.google.com", "zoom.us"],
    "social": ["tiktok.com", "reddit.com"],
    "games": ["roblox.com", "gameflare.com", "poki.com"],
    "video": ["youtube.com", "netflix.com"],
    "school": ["kingsinterhigh.co.uk"],
}

# Monday 2026-10-12: Maths 09:20-10:00 (school), Maths self-study 10:15-11:15.
SCHED = Schedule(
    blocks=[
        ScheduleBlock("Monday", time(9, 20), time(10, 0), "Maths"),
        ScheduleBlock("Monday", time(10, 15), time(11, 15), "Maths", category="study", notify=True),
    ]
)


def _mon(h, m):
    return datetime(2026, 10, 12, h, m)


# ---- config -----------------------------------------------------------------


def test_absent_section_means_disabled():
    cfg = parse_web_block({"user": "kid"})
    assert cfg.enabled is False
    assert cfg.categories == DEFAULT_BLOCK_CATEGORIES


def test_defaults_spare_video():
    assert "video" not in DEFAULT_BLOCK_CATEGORIES
    assert set(DEFAULT_BLOCK_CATEGORIES) == {"messaging", "social", "games"}


def test_parse_full_section():
    cfg = parse_web_block(
        {
            "web_block": {
                "enabled": True,
                "categories": ["messaging"],
                "extra_domains": ["Example.COM"],
                "allow_domains": ["support.discord.com"],
            }
        }
    )
    assert cfg == WebBlockConfig(
        enabled=True,
        categories=("messaging",),
        extra_domains=("example.com",),
        allow_domains=("support.discord.com",),
    )


@pytest.mark.parametrize(
    "section",
    [
        "yes",
        {"enabled": "true"},
        {"enabled": True, "categories": ["gaming"]},
        {"enabled": True, "extra_domains": ["bad host"]},
        {"enabled": True, "extra_domains": [""]},
        {"enabled": True, "allow_domains": 42},
    ],
)
def test_parse_rejects_bad_values(section):
    with pytest.raises(PolicyError):
        parse_web_block({"web_block": section})


# ---- block set ----------------------------------------------------------------


def test_blocklist_is_union_of_categories_minus_exemptions():
    cfg = WebBlockConfig(enabled=True)
    blocked, allowed = build_blocklist(cfg, TABLE)
    # Set algebra rather than `in`: `blocked` is a tuple of hosts, and a bare
    # `"x.com" in blocked` reads to CodeQL like a URL substring check.
    assert {"whatsapp.com", "tiktok.com", "gameflare.com"} <= set(blocked)
    assert {"youtube.com", "kingsinterhigh.co.uk"}.isdisjoint(blocked)
    # School conferencing is never blocked, even though the table files it as messaging.
    assert {"meet.google.com", "zoom.us"}.isdisjoint(blocked)
    assert set(NEVER_BLOCK) <= set(allowed)
    assert list(blocked) == sorted(set(blocked))  # stable, deduplicated


def test_extra_and_allow_domains():
    cfg = WebBlockConfig(
        enabled=True,
        categories=("games",),
        extra_domains=("example.com", "poki.com"),
        allow_domains=("roblox.com",),
    )
    blocked, allowed = build_blocklist(cfg, TABLE)
    assert blocked == ("example.com", "gameflare.com", "poki.com")
    assert {"roblox.com"} <= set(allowed)


def test_unknown_category_in_config_yields_nothing_from_it():
    cfg = WebBlockConfig(enabled=True, categories=("messaging", "homework"))
    blocked, _ = build_blocklist(cfg, TABLE)
    assert {"whatsapp.com"} <= set(blocked) and len(blocked) == 3


def test_load_domain_table_keeps_order_and_normalises(tmp_path):
    p = tmp_path / "domains.yaml"
    p.write_text("games:\n  - Poki.com.\n  - gameflare.com\nvideo:\n")
    table = load_domain_table(p)
    assert table == {"games": ["poki.com", "gameflare.com"], "video": []}


# ---- chrome document ------------------------------------------------------------


def test_document_outside_lesson_is_base_only():
    doc = chrome_policy_document((), ("meet.google.com",))
    assert doc == BASE_POLICY
    assert "URLBlocklist" not in doc and "URLAllowlist" not in doc


def test_document_during_lesson_has_lists():
    doc = chrome_policy_document(("whatsapp.com",), ("meet.google.com",))
    assert doc["URLBlocklist"] == ["whatsapp.com"]
    assert doc["URLAllowlist"] == ["meet.google.com"]
    assert doc["DnsOverHttpsMode"] == "off" and doc["EncryptedClientHelloEnabled"] is False


# ---- plan ---------------------------------------------------------------------


def test_plan_blocks_during_school_block_only():
    cfg = WebBlockConfig(enabled=True)
    during = plan_web_block(cfg, SCHED, _mon(9, 30), TABLE)
    assert during.block is not None and during.block.subject == "Maths"
    assert {"whatsapp.com"} <= set(during.document["URLBlocklist"])

    after = plan_web_block(cfg, SCHED, _mon(10, 5), TABLE)
    assert after.block is None and "URLBlocklist" not in after.document

    # Self-study extras are notification items, not lessons: no block.
    study = plan_web_block(cfg, SCHED, _mon(10, 30), TABLE)
    assert study.block is None and "URLBlocklist" not in study.document


def test_plan_end_boundary_is_exclusive():
    cfg = WebBlockConfig(enabled=True)
    assert plan_web_block(cfg, SCHED, _mon(9, 59), TABLE).block is not None
    assert plan_web_block(cfg, SCHED, _mon(10, 0), TABLE).block is None


def test_plan_disabled_wants_no_file():
    plan = plan_web_block(WebBlockConfig(enabled=False), SCHED, _mon(9, 30), TABLE)
    assert plan.document is None and plan.block is None
    assert "disabled" in describe(plan)


def test_plan_without_schedule_is_base_only():
    plan = plan_web_block(WebBlockConfig(enabled=True), None, _mon(9, 30), TABLE)
    assert plan.block is None and plan.document == BASE_POLICY
    assert plan.blocked  # the set is computed, just not applied


# ---- reconcile -----------------------------------------------------------------


def test_reconcile_writes_then_converges(tmp_path):
    path = tmp_path / "policies" / "managed" / "familymon.json"
    doc = chrome_policy_document(("whatsapp.com",), ("zoom.us",))
    assert reconcile(path, doc) is True
    assert json.loads(path.read_text()) == doc
    assert oct(path.stat().st_mode & 0o777) == "0o644"
    # Same content: untouched (Chrome would otherwise reload for nothing).
    before = path.stat().st_mtime_ns
    assert reconcile(path, doc) is False
    assert path.stat().st_mtime_ns == before
    # Different content: rewritten.
    assert reconcile(path, chrome_policy_document((), ())) is True
    assert "URLBlocklist" not in json.loads(path.read_text())


def test_reconcile_never_leaves_temp_files_in_the_watched_dir(tmp_path):
    """Chrome loads *every* file in the managed dir, so the temp file must
    live outside it and only the final rename lands there."""
    managed = tmp_path / "policies" / "managed"
    path = managed / "familymon.json"
    reconcile(path, chrome_policy_document(("a.com",), ()))
    assert [p.name for p in managed.iterdir()] == ["familymon.json"]
    assert not list(tmp_path.glob("policies/.*.tmp"))


def test_reconcile_removes_file_when_disabled(tmp_path):
    path = tmp_path / "managed" / "familymon.json"
    reconcile(path, chrome_policy_document((), ()))
    assert path.exists()
    assert reconcile(path, None) is True
    assert not path.exists()
    assert reconcile(path, None) is False


def test_reconcile_replaces_garbage(tmp_path):
    path = tmp_path / "managed" / "familymon.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert read_document(path) is None
    assert reconcile(path, chrome_policy_document((), ())) is True
    assert read_document(path) == BASE_POLICY


# ---- other browsers / forbidden apps -------------------------------------------

_ON = WebBlockConfig(enabled=True)


def _proc(exe, cmdline="", flatpak_id=None):
    return ProcessInfo(pid=1234, uid=1001, exe=exe, cmdline=cmdline, flatpak_id=flatpak_id)


@pytest.mark.parametrize(
    "exe, expected",
    [
        ("/snap/firefox/8995/usr/lib/firefox/firefox", "firefox"),
        ("/home/kid/Downloads/firefox/firefox-bin", "firefox"),  # tarball
        ("/home/kid/tor-browser/Browser/firefox.real", "tor-browser"),  # first component wins
        ("/tmp/.mount_FirefoXYZ/usr/lib/firefox/firefox", "firefox"),  # AppImage
        ("/snap/chromium/3000/usr/lib/chromium-browser/chrome", "chromium"),
        ("/opt/brave.com/brave/brave", "brave"),
        ("/opt/microsoft/msedge/msedge", "msedge"),
        ("/usr/lib/x86_64-linux-gnu/opera/opera", "opera"),
        ("/opt/google/chrome/chrome", None),  # Chrome: governed by the policy
        ("/usr/bin/zenity", None),  # not "zen"
        ("/home/kid/Downloads/cooperation/game", None),  # not "opera"
        ("/usr/bin/python3", None),
    ],
)
def test_known_browsers_match_by_path_component(exe, expected):
    assert forbidden_rule(_proc(exe), _ON, []) == expected


def test_flatpak_browser_matches_by_flatpak_id():
    p = _proc("/app/lib/firefox/firefox", flatpak_id="org.mozilla.firefox")
    assert forbidden_rule(p, _ON, []) == "org.mozilla.firefox"
    # A flatpak that isn't a browser (Roblox via Sober) is left alone.
    sober = _proc("/app/bin/sober", flatpak_id="org.vinegarhq.Sober")
    assert forbidden_rule(sober, _ON, []) is None


def test_parent_masks_match_exe_and_cmdline():
    cfg = parse_web_block(
        {"web_block": {"enabled": True, "forbid_apps": ["myapp [My App]", ".*--kiosk.*"]}}
    )
    assert cfg.forbid_apps == (".*myapp.*", ".*--kiosk.*")
    pats = compile_masks(cfg)
    assert forbidden_rule(_proc("/opt/MyApp/myapp"), cfg, pats) == ".*myapp.*"
    kiosk = _proc("/usr/bin/thing", "thing --kiosk")
    assert forbidden_rule(kiosk, cfg, pats) == ".*--kiosk.*"
    assert forbidden_rule(_proc("/usr/bin/thing", "thing"), cfg, pats) is None


def test_forbid_other_browsers_can_be_turned_off():
    cfg = parse_web_block({"web_block": {"enabled": True, "forbid_other_browsers": False}})
    assert forbidden_rule(_proc("/snap/firefox/1/usr/lib/firefox/firefox"), cfg, []) is None


@pytest.mark.parametrize(
    "section",
    [
        {"enabled": True, "forbid_other_browsers": "no"},
        {"enabled": True, "forbid_apps": "firefox"},
        {"enabled": True, "forbid_apps": ["a;b"]},
        {"enabled": True, "forbid_apps": ["(["]},
    ],
)
def test_forbid_config_rejects_bad_values(section):
    with pytest.raises(PolicyError):
        parse_web_block({"web_block": section})


def test_scan_and_close_a_fake_browser(tmp_path):
    """End to end on real processes: a copy of perl under a uniquely named
    directory is found by uid, terminated, and reported; an unrelated
    process of ours survives.

    SAFETY: the built-in browser list is OFF here and the mask names only
    the fake path, and the sweep is given only the two processes started here.
    It would close the developer's own programs: with the whole list, a Chrome
    started with --disable-extensions by another project's tests was closed.
    (perl, not sleep: coreutils is a multicall binary that dispatches on
    argv[0] and would exit at once.)
    """
    perl = shutil.which("perl")
    if not perl:
        pytest.skip("perl not available")
    fake_dir = tmp_path / "fm-fake-browser"
    fake_dir.mkdir()
    fake = fake_dir / "fake-bin"
    Path(perl).copy(fake)
    fake.chmod(0o755)
    cfg = WebBlockConfig(
        enabled=True, forbid_other_browsers=False, forbid_apps=(f".*{re.escape(str(fake))}.*",)
    )
    victim = subprocess.Popen([str(fake), "-e", "sleep 300"])
    bystander = subprocess.Popen([perl, "-e", "sleep 300"])
    try:
        procs = scan_processes(os.getuid())
        mine = {p.pid: p for p in procs}
        assert victim.pid in mine and mine[victim.pid].exe == str(fake)
        assert bystander.pid in mine
        ours = [mine[victim.pid], mine[bystander.pid]]
        closed = close_forbidden(ours, cfg, compile_masks(cfg), grace_seconds=3.0)
        assert [c.pid for c in closed] == [victim.pid]
        assert victim.wait(timeout=5) != 0
        assert bystander.poll() is None
    finally:
        for p in (victim, bystander):
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)


@pytest.mark.parametrize("name", [b"\xff", b"\rUid: 0", b"x\rUid: x", b"\x0bUid:", b") Z ("])
def test_no_process_name_hides_a_process_or_stops_the_scan(tmp_path, name):
    """The child names their processes; the name is in /proc/PID/status, ahead
    of the uid, with only newline and backslash escaped."""
    perl = shutil.which("perl")
    if not perl:
        pytest.skip("perl not available")
    exe = os.fsencode(tmp_path) + b"/" + name
    shutil.copy(perl, exe)
    proc = subprocess.Popen([exe, "-e", "$|=1; print 1; sleep 300"], stdout=subprocess.PIPE)
    try:
        proc.stdout.read(1)  # exec is done, the name is set
        mine = {p.pid: p for p in scan_processes(os.getuid())}
        assert proc.pid in mine
        mine[proc.pid].exe.encode()  # printable, no lone surrogate
        assert _alive(proc.pid, Path("/proc"))
    finally:
        proc.kill()
        proc.wait(timeout=5)
        proc.stdout.close()


def test_the_break_waits_until_the_block_is_up(tmp_path, monkeypatch):
    """A break waits for timekpr and a lock. The block and the sweep must not
    wait with it, and it must have its turn even when they fail."""
    from familymon import cli
    from familymon.policy import webblock

    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(state))
    monkeypatch.setenv("FAMILYMON_CONFIG_DIR", str(tmp_path))
    (state / "policy.yaml").write_text("user: kid\nweb_block: {enabled: true}\n")
    done = []
    monkeypatch.setattr(webblock, "reconcile", lambda *_: done.append("block") or False)
    monkeypatch.setattr(cli, "_sweep_forbidden", lambda *_, **__: done.append("sweep") or [])
    monkeypatch.setattr(cli, "_look_after_break", lambda: done.append("break"))
    monkeypatch.setattr(cli, "_publish_limits", lambda: done.append("limits"))
    in_lesson = plan_web_block(
        parse_web_block({"web_block": {"enabled": True}}),
        Schedule(blocks=[ScheduleBlock("Monday", time(9), time(10), "Maths")]),
        datetime(2026, 10, 12, 9, 30),
        TABLE,
    )
    assert in_lesson.block is not None
    monkeypatch.setattr(webblock, "plan_web_block", lambda *_, **__: in_lesson)
    r = CliRunner().invoke(cli.main, ["enforce", "web-block"])
    assert r.exit_code == 0, r.output
    assert done == ["block", "sweep", "break", "limits"]

    done.clear()
    (state / "policy.yaml").write_text("user: kid\nweb_block: {enabled: 7}\n")
    assert CliRunner().invoke(cli.main, ["enforce", "web-block"]).exit_code != 0
    assert done == ["break", "limits"]


def test_every_unit_that_waits_for_somebody_has_a_time_limit():
    units = Path(__file__).parent.parent / "deploy" / "deb" / "systemd-system"
    for name in ("enforce", "webblock", "routine", "claims", "study"):
        assert "\nTimeoutStartSec=120\n" in (units / f"familymon-{name}.service").read_text()


def test_close_forbidden_dry_run_reports_without_killing():
    procs = [_proc("/snap/firefox/1/usr/lib/firefox/firefox")]
    closed = close_forbidden(procs, _ON, [], kill=False)
    assert len(closed) == 1 and closed[0].name == "firefox" and not closed[0].forced


@pytest.mark.parametrize(
    ("mask", "exe", "cmdline", "name"),
    [
        ("discord", "/usr/share/discord/Discord", "", "discord"),
        ("org.vinegarhq.Sober", "/usr/bin/bwrap", "org.vinegarhq.Sober", "Sober"),
        ("game.exe", "/usr/bin/wine", "C:/game.exe", "game.exe"),
        (".*--kiosk.*", "/usr/bin/thing", "thing --kiosk", "thing"),
        ("(foo|bar)", "/opt/bar", "", "bar"),
        (r"\bdiscord\b", "/usr/share/discord/Discord", "", "Discord"),
        ("minecraft-1.20.4", "/usr/bin/java", "minecraft-1.20.4", "minecraft-1.20.4"),
        (r"game\.exe", "/usr/bin/wine", "C:/game.exe", "game.exe"),
    ],
)
def test_a_closed_app_is_named_not_quoted_as_a_pattern(mask, exe, cmdline, name):
    cfg = parse_web_block({"web_block": {"enabled": True, "forbid_apps": [mask]}})
    closed = close_forbidden([_proc(exe, cmdline)], cfg, compile_masks(cfg), kill=False)
    assert [c.name for c in closed] == [name]


# ---- open-tab closer extension + private windows ----------------------------

EXT = ExtensionRef(
    id="a" * 32,
    update_url="file:///usr/share/familymon/chrome-extension/update.xml",
    version="1.2610.13.1905",
)
PRIV_CFG = WebBlockConfig(enabled=True, forbid_other_browsers=False)


def test_document_force_installs_and_configures_the_extension():
    lesson = SCHED.blocks[0]
    doc = chrome_policy_document(
        ("roblox.com", "web.whatsapp.com"), ("meet.google.com",), extension=EXT, block=lesson
    )
    assert doc["ExtensionInstallForcelist"] == ["a" * 32 + ";" + EXT.update_url]
    assert doc["3rdparty"] == {
        "extensions": {
            "a" * 32: {
                "active": True,
                "blocked": ["roblox.com", "web.whatsapp.com"],
                "allowed": ["meet.google.com"],
                "subject": "Maths",
                "until": "10:00",
                "starts": "",
            }
        }
    }
    assert doc["DeveloperToolsAvailability"] == 0  # no DevTools on our extension
    assert "IncognitoModeAvailability" not in doc


def test_document_keeps_extension_installed_but_idle_outside_lessons():
    doc = chrome_policy_document((), (), extension=EXT)
    assert doc["ExtensionInstallForcelist"] == [EXT.forcelist_entry]
    assert doc["3rdparty"]["extensions"]["a" * 32] == {
        "active": False,
        "blocked": [],
        "allowed": [],
        "subject": "",
        "until": "",
        "starts": "",
    }
    assert "URLBlocklist" not in doc


def test_document_without_extension_has_no_extension_keys():
    doc = chrome_policy_document(("roblox.com",), ())
    assert "ExtensionInstallForcelist" not in doc and "3rdparty" not in doc


def test_plan_threads_the_extension_through_both_states():
    inside = plan_web_block(PRIV_CFG, SCHED, _mon(9, 30), TABLE, extension=EXT)
    outside = plan_web_block(PRIV_CFG, SCHED, _mon(12, 0), TABLE, extension=EXT)
    assert inside.extension is EXT and outside.extension is EXT
    assert inside.document["3rdparty"]["extensions"]["a" * 32]["active"] is True
    assert inside.document["3rdparty"]["extensions"]["a" * 32]["blocked"] == list(inside.blocked)
    assert outside.document["3rdparty"]["extensions"]["a" * 32]["active"] is False
    assert (
        outside.document["ExtensionInstallForcelist"]
        == inside.document["ExtensionInstallForcelist"]
    )


@pytest.mark.parametrize(
    "mode, inside_private, outside_private",
    [("lessons", True, False), ("always", True, True), ("off", False, False)],
)
def test_private_windows_follow_block_private(mode, inside_private, outside_private):
    cfg = WebBlockConfig(enabled=True, block_private=mode)
    inside = plan_web_block(cfg, SCHED, _mon(9, 30), TABLE).document
    outside = plan_web_block(cfg, SCHED, _mon(12, 0), TABLE).document
    for doc, expected in ((inside, inside_private), (outside, outside_private)):
        has = all(doc.get(k) == v for k, v in PRIVATE_WINDOWS_POLICY.items())
        assert has is expected
    assert PRIVATE_WINDOWS_POLICY == {
        "IncognitoModeAvailability": 1,
        "BrowserGuestModeEnabled": False,
    }


def test_block_private_parses_and_rejects():
    assert parse_web_block({"web_block": {"enabled": True}}).block_private == "lessons"
    cfg = parse_web_block({"web_block": {"enabled": True, "block_private": "always"}})
    assert cfg.block_private == "always"
    # YAML reads a bare `off` as false.
    cfg = parse_web_block({"web_block": {"enabled": True, "block_private": False}})
    assert cfg.block_private == "off"
    with pytest.raises(PolicyError, match="block_private"):
        parse_web_block({"web_block": {"enabled": True, "block_private": True}})
    with pytest.raises(PolicyError, match="block_private"):
        parse_web_block({"web_block": {"enabled": True, "block_private": "sometimes"}})


# ---- Chrome launched without extensions ------------------------------------


def _chrome(cmdline: str, exe: str = "/opt/google/chrome/chrome") -> ProcessInfo:
    return ProcessInfo(pid=4321, uid=1001, exe=exe, cmdline=cmdline, flatpak_id=None)


@pytest.mark.parametrize(
    "cmdline",
    [
        "/opt/google/chrome/chrome --disable-extensions",
        "/opt/google/chrome/chrome --disable-extensions-except=/tmp/x --user-data-dir=/tmp/p",
        "/opt/google/chrome/chrome --type=renderer --disable-extensions --lang=en",
    ],
)
def test_chrome_without_extensions_is_closed_even_when_nothing_else_is(cmdline):
    off = WebBlockConfig(enabled=True, forbid_other_browsers=False)
    assert forbidden_rule(_chrome(cmdline), off, []) == CHROME_BYPASS_RULE
    assert forbidden_rule(_chrome(cmdline), WebBlockConfig(enabled=True), []) == CHROME_BYPASS_RULE


def test_plain_chrome_and_lookalikes_are_left_alone():
    on = WebBlockConfig(enabled=True)
    plain = _chrome("/opt/google/chrome/chrome --ozone-platform=wayland")
    assert forbidden_rule(plain, on, []) is None
    # Any switch starting with --disable-extensions counts.
    variant = _chrome("/opt/google/chrome/chrome --disable-extensions-file-access-check")
    assert forbidden_rule(variant, on, []) == CHROME_BYPASS_RULE
    # Only Chrome's own binary: another program mentioning the switch is not Chrome.
    other = _chrome("python3 run.py --disable-extensions", exe="/usr/bin/python3")
    assert forbidden_rule(other, on, []) is None


def test_plan_lifts_block_during_a_school_break():
    """A break in the schedule takes the lesson out of effect: base policy only."""
    from datetime import date, datetime, time

    from familymon.policy.schedule import Schedule, ScheduleBlock, SchoolBreak

    sched = Schedule(
        blocks=[ScheduleBlock("Monday", time(9, 20), time(10, 0), "Assembly")],
        breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
    )
    cfg = WebBlockConfig(enabled=True)
    in_break = plan_web_block(cfg, sched, datetime(2026, 10, 19, 9, 30), TABLE)
    assert in_break.block is None
    assert "URLBlocklist" not in in_break.document
    after = plan_web_block(cfg, sched, datetime(2026, 11, 2, 9, 30), TABLE)
    assert after.block is not None and after.block.subject == "Assembly"
    assert "URLBlocklist" in after.document


# ---- lead window ---------------------------------------------------------------


def test_parse_lead_minutes():
    assert parse_web_block({"web_block": {"enabled": True}}).lead_minutes == 0
    assert parse_web_block({"web_block": {"enabled": True, "lead_minutes": 2}}).lead_minutes == 2
    for bad in (-1, 31, "2", True, 1.5):
        with pytest.raises(PolicyError):
            parse_web_block({"web_block": {"enabled": True, "lead_minutes": bad}})


def test_plan_lead_raises_the_block_before_the_lesson():
    """Chrome reloads the file seconds after it changes and the extension
    sweeps after that; the lead has both done by the first second of class."""
    cfg = WebBlockConfig(enabled=True, lead_minutes=2)
    before = plan_web_block(cfg, SCHED, _mon(9, 17), TABLE, extension=EXT)
    assert before.block is None and not before.upcoming
    assert "URLBlocklist" not in before.document

    lead = plan_web_block(cfg, SCHED, _mon(9, 18), TABLE, extension=EXT)
    assert lead.block is not None and lead.block.subject == "Maths" and lead.upcoming
    assert "URLBlocklist" in lead.document
    ext = lead.document["3rdparty"]["extensions"]["a" * 32]
    assert ext["active"] is True and ext["starts"] == "09:20" and ext["until"] == "10:00"
    assert describe(lead).startswith("lesson starts at 09:20: Maths")

    inside = plan_web_block(cfg, SCHED, _mon(9, 20), TABLE, extension=EXT)
    assert inside.block is not None and not inside.upcoming
    assert inside.document["3rdparty"]["extensions"]["a" * 32]["starts"] == ""
    assert describe(inside).startswith("lesson in progress: Maths")

    # The lead never stretches a lesson past its end, and without a lead
    # nothing changes.
    assert plan_web_block(cfg, SCHED, _mon(10, 0), TABLE).block is None
    assert plan_web_block(WebBlockConfig(enabled=True), SCHED, _mon(9, 18), TABLE).block is None


def test_plan_lead_skips_a_lesson_suspended_by_a_break():
    from datetime import date

    from familymon.policy.schedule import SchoolBreak

    sched = Schedule(
        blocks=[ScheduleBlock("Monday", time(9, 20), time(10, 0), "Assembly")],
        breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
    )
    cfg = WebBlockConfig(enabled=True, lead_minutes=2)
    assert plan_web_block(cfg, sched, datetime(2026, 10, 19, 9, 18), TABLE).block is None
    after = plan_web_block(cfg, sched, datetime(2026, 11, 2, 9, 18), TABLE)
    assert after.block is not None and after.upcoming


# ---- morning rule ---------------------------------------------------------------


def test_parse_morning():
    assert parse_web_block({"web_block": {"enabled": True}}).morning is False
    cfg = parse_web_block({"web_block": {"enabled": True, "morning": {"free_days_until": "10:45"}}})
    assert cfg.morning and cfg.morning_free_days_until == time(10, 45)
    # An unquoted 10:45 arrives from YAML 1.1 as the base-60 integer 645.
    cfg = parse_web_block({"web_block": {"enabled": True, "morning": {"free_days_until": 645}}})
    assert cfg.morning_free_days_until == time(10, 45)
    cfg = parse_web_block({"web_block": {"enabled": True, "morning": {}}})
    assert cfg.morning and cfg.morning_free_days_until is None
    off = parse_web_block({"web_block": {"enabled": True, "morning": {"enabled": False}}})
    assert off.morning is False
    for bad in (
        "x",
        ["10:45"],
        {"enabled": "yes"},
        {"free_days_until": "25:00"},
        {"free_days_until": "10h45"},
        {"free_days_until": True},
    ):
        with pytest.raises(PolicyError):
            parse_web_block({"web_block": {"enabled": True, "morning": bad}})


def test_plan_morning_runs_until_the_first_lesson_has_ended():
    cfg = WebBlockConfig(enabled=True, morning=True, morning_free_days_until=time(10, 45))
    early = plan_web_block(cfg, SCHED, _mon(7, 30), TABLE, extension=EXT)
    assert early.morning and early.block is not None
    assert early.block.subject == "Morning quiet time" and early.block.end == time(10, 0)
    assert "URLBlocklist" in early.document
    ext = early.document["3rdparty"]["extensions"]["a" * 32]
    assert ext["active"] is True and ext["until"] == "10:00" and ext["starts"] == ""
    assert describe(early).startswith("morning quiet time until 10:00")
    # The lesson itself is still reported as the lesson.
    lesson = plan_web_block(cfg, SCHED, _mon(9, 30), TABLE)
    assert lesson.block.subject == "Maths" and not lesson.morning
    # Over at the first lesson's end; the study extra later is not a lesson.
    assert plan_web_block(cfg, SCHED, _mon(10, 0), TABLE).block is None
    assert plan_web_block(cfg, SCHED, _mon(10, 30), TABLE).block is None


def test_plan_morning_on_free_days_and_breaks():
    from datetime import date

    from familymon.policy.schedule import SchoolBreak

    cfg = WebBlockConfig(enabled=True, morning=True, morning_free_days_until=time(10, 45))
    sun = datetime(2026, 10, 18, 9, 0)  # Sunday: no lessons
    plan = plan_web_block(cfg, SCHED, sun, TABLE)
    assert (
        plan.morning
        and plan.block.end == time(10, 45)
        and plan.block.subject == "Morning quiet time"
    )
    assert plan_web_block(cfg, SCHED, sun.replace(hour=10, minute=45), TABLE).block is None
    # A break suspends the Monday lesson, so that Monday is a free day.
    sched = Schedule(
        blocks=list(SCHED.blocks),
        breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
    )
    plan = plan_web_block(cfg, sched, datetime(2026, 10, 19, 9, 30), TABLE)
    assert plan.morning and plan.block.end == time(10, 45)
    # Without free_days_until the rule only covers days with lessons.
    cfg_none = WebBlockConfig(enabled=True, morning=True)
    assert plan_web_block(cfg_none, SCHED, sun, TABLE).block is None
    assert plan_web_block(cfg_none, SCHED, _mon(7, 30), TABLE).morning


def test_plan_morning_runs_longer_on_break_days():
    from datetime import date

    from familymon.policy.schedule import SchoolBreak

    cfg = parse_web_block(
        {
            "web_block": {
                "enabled": True,
                "morning": {"free_days_until": "10:45", "break_days_until": "11:00"},
            }
        }
    )
    assert cfg.morning_break_days_until == time(11, 0)
    sched = Schedule(
        blocks=list(SCHED.blocks),
        breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
    )
    # A break weekday (its lesson suspended) and a break Sunday: until 11:00.
    for day in (datetime(2026, 10, 19, 10, 50), datetime(2026, 10, 25, 10, 50)):
        plan = plan_web_block(cfg, sched, day, TABLE)
        assert plan.morning and plan.block.end == time(11, 0)
        assert plan_web_block(cfg, sched, day.replace(hour=11, minute=0), TABLE).block is None
    # A term Sunday keeps free_days_until; a term Monday ends with its lesson.
    term_sun = plan_web_block(cfg, sched, datetime(2026, 10, 18, 10, 0), TABLE)
    assert term_sun.block.end == time(10, 45)
    term_mon = plan_web_block(cfg, sched, datetime(2026, 11, 2, 7, 30), TABLE)
    assert term_mon.block.end == time(10, 0)
    # break_days_until alone: a morning block on break days only.
    only = WebBlockConfig(enabled=True, morning=True, morning_break_days_until=time(11, 0))
    assert plan_web_block(only, sched, datetime(2026, 10, 18, 9, 0), TABLE).block is None
    assert plan_web_block(only, sched, datetime(2026, 10, 25, 9, 0), TABLE).morning
    with pytest.raises(PolicyError, match="break_days_until"):
        parse_web_block({"web_block": {"enabled": True, "morning": {"break_days_until": "1130"}}})


def test_break_allow_domains_open_only_in_the_break_day_block():
    from datetime import date

    from familymon.policy.schedule import SchoolBreak

    cfg = parse_web_block(
        {
            "web_block": {
                "enabled": True,
                "lead_minutes": 2,
                "morning": {
                    "free_days_until": "10:45",
                    "break_days_until": "15:00",
                    "break_allow_domains": ["whatsapp.com"],
                },
            }
        }
    )
    sched = Schedule(
        blocks=list(SCHED.blocks),
        breaks=[SchoolBreak(date(2026, 10, 19), date(2026, 11, 1), name="Half term")],
    )
    whatsapp = {"whatsapp.com", "web.whatsapp.com"}
    # One unbroken block all break day, weekday and Sunday alike.
    for day in (datetime(2026, 10, 19), datetime(2026, 10, 25)):
        for h, m in ((0, 0), (9, 30), (10, 45), (14, 59)):
            plan = plan_web_block(cfg, sched, day.replace(hour=h, minute=m), TABLE, extension=EXT)
            assert plan.morning and plan.block.subject == "School time"
            urls = set(plan.document["URLBlocklist"])
            assert not whatsapp & urls and {"discord.com", "roblox.com", "tiktok.com"} <= urls
            assert "whatsapp.com" in plan.document["URLAllowlist"]
            ext = plan.document["3rdparty"]["extensions"]["a" * 32]
            assert "whatsapp.com" in ext["allowed"] and not whatsapp & set(ext["blocked"])
            assert ext["until"] == "15:00"
        assert describe(plan).startswith("school time until 15:00")
        assert plan_web_block(cfg, sched, day.replace(hour=15), TABLE).block is None
    # Term: the morning, the lesson and a weekend morning all block it.
    for when in (_mon(7, 30), _mon(9, 30), datetime(2026, 10, 18, 9, 0)):
        plan = plan_web_block(cfg, sched, when, TABLE)
        assert whatsapp <= set(plan.document["URLBlocklist"])
        assert "whatsapp.com" not in plan.document["URLAllowlist"]
    with pytest.raises(PolicyError, match="break_allow_domains"):
        parse_web_block({"web_block": {"morning": {"break_allow_domains": [1]}}})


def test_plan_morning_holds_through_the_lead_window():
    cfg = WebBlockConfig(enabled=True, morning=True, lead_minutes=2)
    plan = plan_web_block(cfg, SCHED, _mon(9, 18), TABLE)
    assert plan.morning and not plan.upcoming and plan.block.subject == "Morning quiet time"


# ---- short breaks ----------------------------------------------------------------

# Maths 09:20-10:00, Science 10:05-10:45 (5 min gap), Art 11:00-11:40 (15 min gap).
SCHED3 = Schedule(
    blocks=[
        ScheduleBlock("Monday", time(9, 20), time(10, 0), "Maths"),
        ScheduleBlock("Monday", time(10, 5), time(10, 45), "Science"),
        ScheduleBlock("Monday", time(11, 0), time(11, 40), "Art"),
    ]
)


def test_parse_min_break_minutes():
    assert parse_web_block({"web_block": {"enabled": True}}).min_break_minutes == 0
    cfg = parse_web_block({"web_block": {"enabled": True, "min_break_minutes": 10}})
    assert cfg.min_break_minutes == 10
    for bad in (-1, 61, "10", True):
        with pytest.raises(PolicyError):
            parse_web_block({"web_block": {"enabled": True, "min_break_minutes": bad}})


def test_plan_keeps_a_short_break_blocked():
    cfg = WebBlockConfig(enabled=True, min_break_minutes=10)
    gap = plan_web_block(cfg, SCHED3, _mon(10, 2), TABLE, extension=EXT)
    assert gap.block is not None and gap.block.subject == "Science"
    assert gap.upcoming and gap.short_break and not gap.morning
    assert gap.document["3rdparty"]["extensions"]["a" * 32]["starts"] == "10:05"
    assert describe(gap).startswith("short break, lesson starts at 10:05: Science")
    # The 15-minute break before Art is a real break.
    free = plan_web_block(cfg, SCHED3, _mon(10, 50), TABLE)
    assert free.block is None and not free.short_break
    # Before the first lesson there is no previous one to bridge from.
    assert plan_web_block(cfg, SCHED3, _mon(9, 15), TABLE).block is None
    # Off by default.
    assert plan_web_block(WebBlockConfig(enabled=True), SCHED3, _mon(10, 2), TABLE).block is None


def test_plan_lead_and_short_break_compose():
    cfg = WebBlockConfig(enabled=True, lead_minutes=2, min_break_minutes=10)
    lead = plan_web_block(cfg, SCHED3, _mon(10, 58), TABLE)
    assert lead.block.subject == "Art" and lead.upcoming and not lead.short_break
    assert plan_web_block(cfg, SCHED3, _mon(10, 50), TABLE).block is None
    bridged = plan_web_block(cfg, SCHED3, _mon(10, 0), TABLE)
    assert bridged.block.subject == "Science" and bridged.short_break


def test_two_runs_at_once_do_not_disturb_each_other(tmp_path, monkeypatch):
    """A button on the dashboard is pressed while the timer's run is writing."""
    path = tmp_path / "policies" / "managed" / "familymon.json"
    first, second = (chrome_policy_document((d,), ()) for d in ("a.com", "b.com"))
    chmod = Path.chmod

    def meanwhile(self: Path, mode: int) -> None:
        monkeypatch.setattr(Path, "chmod", chmod)
        assert reconcile(path, second)
        self.chmod(mode)

    monkeypatch.setattr(Path, "chmod", meanwhile)
    assert reconcile(path, first)
    assert json.loads(path.read_text()) == first
    assert [p.name for p in path.parent.parent.iterdir()] == ["managed"]
    assert path.stat().st_mode & 0o777 == 0o644
