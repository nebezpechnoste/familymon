"""Unit tests for KWinWaylandBackend's pure-Python logic.

We mock the two I/O seams — `_enumerate_windows()` (KWin Scripting D-Bus) and
`_spectacle()` (subprocess) — and exercise `snapshot()`'s redaction/skip
branching. Redaction math itself is covered by test_redact.py; the full D-Bus
integration by the smoke script.
"""

import io
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from dbus_next import Message, MessageType
from PIL import Image

from familymon.capture.backend import WindowSnapshot
from familymon.capture.kwin_wayland import KWinWaylandBackend, _WindowList, _WindowSink
from familymon.capture.messaging_skip import MessagingSkipList


def _skip(*classes: str) -> MessagingSkipList:
    return MessagingSkipList(window_classes=frozenset(classes), title_patterns=())


def _png(w: int = 100, h: int = 100, color=(40, 40, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_backend(skip: MessagingSkipList) -> KWinWaylandBackend:
    """Construct a backend bypassing __aenter__ (no real D-Bus connection)."""
    backend = KWinWaylandBackend(skip_list=skip)
    backend._enumerate_windows = AsyncMock()  # type: ignore[assignment]
    backend._spectacle = AsyncMock()  # type: ignore[assignment]
    return backend


def _winlist(windows, *, logical=(100.0, 100.0), screens=1) -> _WindowList:
    return _WindowList(windows=windows, logical_size=logical, screen_count=screens)


async def test_messaging_window_is_redacted_not_dropped_single_screen():
    """Single screen: a visible messaging window -> the screenshot is captured
    and the messaging rectangle redacted (not the whole frame dropped)."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="telegram-desktop_telegram-desktop",
                title="news",
                active=False,
                x=0,
                y=0,
                width=50,
                height=100,
            ),
            WindowSnapshot(
                wm_class="firefox_firefox", title="x", active=True, x=50, y=0, width=50, height=100
            ),
        ],
        logical=(100.0, 100.0),
        screens=1,
    )
    backend._spectacle.return_value = _png(100, 100)

    result = await backend.snapshot()

    backend._spectacle.assert_awaited_once()
    assert result.screenshot_bytes is not None
    assert result.screenshot_redacted is True
    assert result.messaging_present is True
    assert result.screenshot_skipped_reason is None
    # The left half (Telegram) should be black; the right half preserved.
    img = Image.open(io.BytesIO(result.screenshot_bytes)).convert("RGB")
    assert img.getpixel((10, 50)) == (0, 0, 0)
    assert img.getpixel((75, 50)) != (0, 0, 0)


async def test_messaging_redacts_on_uniform_multi_monitor():
    """Multi-monitor with a uniform image scale (spectacle composites the whole
    logical desktop at one factor) still redacts — screen count alone no longer
    forces a skip."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="telegram-desktop_telegram-desktop",
                title="news",
                active=False,
                x=0,
                y=0,
                width=50,
                height=100,
            ),
            WindowSnapshot(
                wm_class="firefox_firefox", title="x", active=True, x=50, y=0, width=50, height=100
            ),
        ],
        logical=(100.0, 100.0),
        screens=2,
    )
    backend._spectacle.return_value = _png(100, 100)  # uniform 1x

    result = await backend.snapshot()

    assert result.screenshot_bytes is not None
    assert result.screenshot_redacted is True
    assert result.messaging_present is True


async def test_messaging_non_uniform_scale_falls_back_to_full_skip():
    """If the image isn't a uniform scaling of the logical layout, we can't map
    rectangles — never leak, drop the whole screenshot."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="telegram-desktop_telegram-desktop",
                title="news",
                active=True,
                x=0,
                y=0,
                width=50,
                height=50,
            ),
        ],
        logical=(100.0, 50.0),  # vs a 100x100 image -> sx=1, sy=2, non-uniform
    )
    backend._spectacle.return_value = _png(100, 100)

    result = await backend.snapshot()

    assert result.screenshot_bytes is None
    assert result.screenshot_skipped_reason == "messaging_app"
    assert result.messaging_present is True
    assert result.screenshot_redacted is False


async def test_no_messaging_keeps_full_screenshot():
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="firefox_firefox", title="x", active=True, x=0, y=0, width=100, height=100
            )
        ]
    )
    shot = _png()
    backend._spectacle.return_value = shot

    result = await backend.snapshot()

    assert result.screenshot_bytes == shot
    assert result.screenshot_redacted is False
    assert result.messaging_present is False
    assert result.screenshot_skipped_reason is None


async def test_minimized_messaging_window_is_not_present():
    """A minimized chat isn't on screen, so it's neither redacted nor counted
    as 'present' — the screenshot is kept whole."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="firefox_firefox", title="x", active=True, x=0, y=0, width=100, height=100
            ),
            WindowSnapshot(
                wm_class="telegram-desktop_telegram-desktop",
                title="news",
                active=False,
                minimized=True,
                x=0,
                y=0,
                width=50,
                height=100,
            ),
        ]
    )
    shot = _png()
    backend._spectacle.return_value = shot

    result = await backend.snapshot()
    assert result.screenshot_bytes == shot
    assert result.messaging_present is False


async def test_suppress_reason_skips_screenshot_entirely():
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [WindowSnapshot(wm_class="firefox_firefox", title="x", active=True)]
    )
    backend._spectacle.return_value = _png()

    result = await backend.snapshot(suppress_screenshot_reason="session_locked")

    backend._spectacle.assert_not_called()
    assert result.screenshot_bytes is None
    assert result.screenshot_skipped_reason == "session_locked"


async def test_empty_spectacle_output_means_no_screenshot():
    backend = _make_backend(_skip())
    backend._enumerate_windows.return_value = _winlist(
        [WindowSnapshot(wm_class="firefox_firefox", title="x", active=True)]
    )
    backend._spectacle.return_value = b""

    result = await backend.snapshot()
    assert result.screenshot_bytes is None
    assert result.screenshot_skipped_reason is None


async def test_window_sink_returns_none_on_timeout():
    sink = _WindowSink()
    result = await sink.wait(timeout=0.05)
    assert result is None


KWIN = ":1.42"


def _payload(nonce: str, **extra) -> str:
    return json.dumps({"nonce": nonce, "windows": [], **extra})


async def test_window_sink_accepts_kwin_push_with_the_nonce():
    sink = _WindowSink()
    sink.arm("abc123", KWIN)
    assert sink.offer(KWIN, _payload("abc123", vw=10))
    result = await sink.wait(timeout=0.5)
    assert result["vw"] == 10
    assert sink.rejected == 0


async def test_window_sink_rejects_a_push_from_another_connection():
    """Any session process can call Push; only KWin's connection counts."""
    sink = _WindowSink()
    sink.arm("abc123", KWIN)
    assert not sink.offer(":1.99", _payload("abc123"))
    assert await sink.wait(timeout=0.05) is None
    assert sink.rejected == 1


async def test_window_sink_rejects_kwin_push_with_a_wrong_nonce():
    """A script the user loaded into KWin themselves passes the sender check
    but doesn't know this tick's nonce."""
    sink = _WindowSink()
    sink.arm("abc123", KWIN)
    assert not sink.offer(KWIN, _payload("guess"))
    assert not sink.offer(KWIN, "not json")
    assert await sink.wait(timeout=0.05) is None
    assert sink.rejected == 2


async def test_window_sink_counts_a_second_push_as_rejected():
    """The first accepted payload wins; a racing duplicate is tamper evidence."""
    sink = _WindowSink()
    sink.arm("abc123", KWIN)
    assert sink.offer(KWIN, _payload("abc123", vw=1))
    assert not sink.offer(KWIN, _payload("abc123", vw=2))
    assert (await sink.wait(timeout=0.5))["vw"] == 1
    assert sink.rejected == 1


async def test_window_sink_rejects_everything_before_arm():
    sink = _WindowSink()
    assert not sink.offer(KWIN, _payload("abc123"))
    assert sink.rejected == 1


async def test_window_sink_arm_drops_a_stale_payload():
    sink = _WindowSink()
    sink.arm("one", KWIN)
    sink.offer(KWIN, _payload("one"))
    sink.arm("two", KWIN)
    assert await sink.wait(timeout=0.05) is None


def test_window_sink_handler_replies_identically_and_ignores_other_calls():
    from dbus_next import Message, MessageType

    sink = _WindowSink()
    sink.arm("abc123", KWIN)
    forged = Message(
        destination="org.familymon.WindowSink",
        path="/sink",
        interface="org.familymon.WindowSink",
        member="Push",
        signature="s",
        body=[_payload("abc123")],
        serial=7,
    )
    forged.sender = ":1.99"
    reply = sink.handle(forged)
    assert reply is not None and reply.message_type == MessageType.METHOD_RETURN
    assert sink.rejected == 1
    other = Message(
        destination="org.familymon.WindowSink",
        path="/elsewhere",
        interface="org.familymon.WindowSink",
        member="Push",
        signature="s",
        body=["x"],
        serial=8,
    )
    assert sink.handle(other) is None


def test_rendered_script_carries_the_nonce_and_refuses_odd_ones():
    from familymon.capture.kwin_wayland import render_window_list_script

    assert 'nonce: "abc123"' in render_window_list_script("abc123")
    with pytest.raises(ValueError):
        render_window_list_script('x"; callDBus(')


async def test_no_screenshot_when_the_window_list_failed():
    """Without KWin's window list a messaging window can't be found, so a
    frame could leak a chat: skip it (this used to save it unredacted)."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _WindowList(
        windows=[], logical_size=(0.0, 0.0), screen_count=0, ok=False
    )
    backend._spectacle.return_value = _png()

    result = await backend.snapshot()
    assert result.screenshot_bytes is None
    assert result.window_list_ok is False
    assert result.screenshot_skipped_reason == "window_list_unavailable"
    backend._spectacle.assert_not_called()


def test_parse_marks_windows_on_other_desktops_and_activities_hidden():
    from familymon.capture.kwin_wayland import _parse_window_list

    raw = {
        "currentDesktop": "d2",
        "currentActivity": "a1",
        "vw": 1,
        "vh": 1,
        "screens": 1,
        "windows": [
            {
                "caption": "chat",
                "resourceClass": "telegram-desktop",
                "desktops": ["d1"],
                "onAllDesktops": False,
                "activities": ["a1"],
            },
            {
                "caption": "here",
                "resourceClass": "firefox",
                "desktops": ["d2"],
                "onAllDesktops": False,
                "activities": ["a1"],
            },
            {
                "caption": "everywhere",
                "resourceClass": "konsole",
                "desktops": [],
                "onAllDesktops": True,
                "activities": [],
            },
            {
                "caption": "other activity",
                "resourceClass": "slack",
                "desktops": ["d2"],
                "onAllDesktops": False,
                "activities": ["a2"],
            },
            {"caption": "old kwin", "resourceClass": "x"},
        ],
    }
    by = {w.title: w.on_current_desktop for w in _parse_window_list(raw).windows}
    assert by == {
        "chat": False,
        "here": True,
        "everywhere": True,
        "other activity": False,
        "old kwin": True,
    }


async def test_messaging_window_on_another_virtual_desktop_is_not_redacted():
    """A chat parked on another desktop is not on screen: its rectangle shows
    something else there, so blacking it out would hide unrelated content and
    tag the capture messaging_present for nothing."""
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(
        [
            WindowSnapshot(
                wm_class="telegram-desktop_telegram-desktop",
                title="news",
                on_current_desktop=False,
                x=0,
                y=0,
                width=50,
                height=100,
            ),
            WindowSnapshot(
                wm_class="firefox_firefox", title="x", active=True, x=50, y=0, width=50, height=100
            ),
        ]
    )
    png = _png()
    backend._spectacle.return_value = png

    result = await backend.snapshot()
    assert result.screenshot_bytes == png
    assert result.messaging_present is False
    assert result.screenshot_redacted is False


def test_parse_reads_the_stacking_position():
    from familymon.capture.kwin_wayland import _parse_window_list, render_window_list_script

    assert "workspace.stackingOrder" in render_window_list_script("abc123")
    raw = {
        "windows": [
            {"resourceClass": "a", "stack": 4},
            {"resourceClass": "b", "stack": None},
            {"resourceClass": "c", "stack": -1},
            {"resourceClass": "d", "stack": True},
            {"resourceClass": "e"},
        ]
    }
    stacks = [w.stack for w in _parse_window_list(raw).windows]
    assert stacks == [4, None, None, None, None]


def _browser(title: str, **at) -> WindowSnapshot:
    geometry = {"x": 0, "y": 0, "width": 50, "height": 100, **at}
    return WindowSnapshot(wm_class="google-chrome", title=title, active=True, **geometry)


@pytest.mark.parametrize("titles", [("Sign out", "WhatsApp"), ("WhatsApp", "Sign out")])
async def test_a_switch_to_or_from_a_chat_during_the_picture_is_blacked_out(titles):
    skip = MessagingSkipList(frozenset(), (re.compile("^WhatsApp"),))
    backend = _make_backend(skip)
    backend._enumerate_windows.side_effect = [_winlist([_browser(t)]) for t in titles]
    backend._spectacle.return_value = _png(100, 100)
    result = await backend.snapshot()
    assert result.messaging_present and result.screenshot_redacted
    img = Image.open(io.BytesIO(result.screenshot_bytes)).convert("RGB")
    assert img.getpixel((10, 50)) == (0, 0, 0) and img.getpixel((75, 50)) != (0, 0, 0)


async def test_no_picture_when_the_second_look_fails_or_the_screens_changed():
    skip = MessagingSkipList(frozenset(), (re.compile("^WhatsApp"),))
    failed = _WindowList(windows=[], logical_size=(0.0, 0.0), screen_count=0, ok=False)
    moved = _winlist([_browser("WhatsApp")], logical=(200.0, 200.0))
    for second, reason in ((failed, "window_list_unavailable"), (moved, "messaging_app")):
        backend = _make_backend(skip)
        backend._enumerate_windows.side_effect = [_winlist([_browser("Maths")]), second]
        backend._spectacle.return_value = _png(100, 100)
        result = await backend.snapshot()
        assert result.screenshot_bytes is None and result.screenshot_skipped_reason == reason


# ---- the lock is checked with KWin ------------------------------------------


@pytest.mark.parametrize(
    ("answers", "personal", "reason", "locked"),
    [
        ([True], None, "session_locked", True),
        ([True], "personal_time", "session_locked", True),
        ([False, True], None, "session_locked", True),  # the lock screen was coming up
        ([False, False], None, None, False),
        ([False, False], "personal_time", "personal_time", False),
        ([None], None, None, None),
    ],
)
async def test_only_a_lock_kwin_confirms_skips_the_picture(
    monkeypatch, answers, personal, reason, locked
):
    monkeypatch.setattr("familymon.capture.kwin_wayland.LOCK_RECHECK_SECONDS", 0)
    backend = _make_backend(_skip())
    backend._enumerate_windows.return_value = _winlist([_browser("Maths")])
    backend._spectacle.return_value = _png()
    backend._ask_kwin_locked = AsyncMock(side_effect=answers)
    result = await backend.snapshot(suppress_screenshot_reason=personal, locked_hint=True)
    assert result.screenshot_skipped_reason == reason and result.screen_locked is locked
    assert (result.screenshot_bytes is not None) == (reason is None)
    assert backend._ask_kwin_locked.await_count == len(answers)


async def test_kwin_is_not_asked_without_the_hint():
    backend = _make_backend(_skip())
    backend._enumerate_windows.return_value = _winlist([])
    backend._spectacle.return_value = b""
    backend._ask_kwin_locked = AsyncMock()
    assert (await backend.snapshot()).screen_locked is None
    backend._ask_kwin_locked.assert_not_awaited()


@pytest.mark.parametrize(
    ("reply", "locked"),
    [
        ({"message_type": MessageType.METHOD_RETURN, "signature": "b", "body": [True]}, True),
        ({"message_type": MessageType.METHOD_RETURN, "signature": "b", "body": [False]}, False),
        ({"error_name": "org.freedesktop.DBus.Error.UnknownObject"}, False),
        ({"error_name": "org.freedesktop.DBus.Error.NoReply"}, None),
        (TimeoutError(), None),
    ],
)
async def test_the_lock_question_goes_to_kwins_own_connection(reply, locked):
    backend = _make_backend(_skip())
    asked = []

    async def call(msg):
        asked.append((msg.destination, msg.member))
        if msg.member == "GetNameOwner":
            return Message(
                message_type=MessageType.METHOD_RETURN, reply_serial=1, signature="s", body=[":1.7"]
            )
        if isinstance(reply, Exception):
            raise reply
        return Message(**{"message_type": MessageType.ERROR, "reply_serial": 1} | reply)

    backend._bus = Mock(call=call)
    assert await backend._ask_kwin_locked() is locked
    assert asked[-1] == (":1.7", "GetActive")


# ---- windows kept off the taskbar -------------------------------------------

_FLAGS = {"skipPager": True, "skipTaskbar": True}
_KWIN_PID, _SHELL_PID, _SPLASH_PID = 77, 9, 8
_LAYER = "KWin::LayerShellV1Window(0x5)"


def _parse(monkeypatch, *windows, locked=False):
    from familymon.capture import kwin_wayland, shell_windows

    def runs(programs, exe, _usr):
        pid = _SPLASH_PID if programs is shell_windows._SPLASH else _SHELL_PID
        return exe == Path(f"/proc/{pid}/exe")

    monkeypatch.setattr(shell_windows, "_runs", runs)
    raw = {"windows": [{"pid": 5, "kind": "KWin::XdgToplevelWindow(0x1)"} | w for w in windows]}
    return kwin_wayland._parse_window_list(raw, _KWIN_PID, screen_locked=locked).windows


def test_flags_alone_do_not_drop_a_window(monkeypatch):
    x11 = "KWin::X11Window(0x2)"
    kept = _parse(
        monkeypatch,
        {"resourceClass": "google-chrome", **_FLAGS},
        {"resourceClass": "plasmashell", **_FLAGS},  # any program may call itself that
        {"resourceClass": "x11 game", "kind": x11, "pid": _SHELL_PID, **_FLAGS},
        {"resourceClass": "x11 kwin", "kind": x11, "pid": _KWIN_PID, **_FLAGS},
        {"resourceClass": "input method", "pid": _KWIN_PID, **_FLAGS},  # an ordinary window
        {"resourceClass": "no pid", "pid": None, **_FLAGS},
        {"resourceClass": "konsole"},
        {"resourceClass": "half", "skipTaskbar": True},
    )
    assert [(w.wm_class, w.unlisted, w.suspicious) for w in kept] == [
        ("google-chrome", True, True),
        ("plasmashell", True, True),
        ("x11 game", True, True),
        ("x11 kwin", True, True),
        ("input method", True, True),
        ("no pid", True, True),
        ("konsole", False, False),
        ("half", False, False),
    ]


def test_plasmas_own_windows_are_left_out(monkeypatch):
    kept = _parse(
        monkeypatch,
        {"resourceClass": "plasmashell", "pid": _SHELL_PID, **_FLAGS},
        {"resourceClass": "kwin_wayland", "pid": _KWIN_PID, "kind": _LAYER, **_FLAGS},
        {"resourceClass": None, "pid": None, "kind": "KWin::InternalWindow(0x4)", **_FLAGS},
        locked=True,
    )
    assert kept == []


def test_what_kwin_starts_is_recorded_but_not_reported(monkeypatch):
    """The user picks the input method, so its windows stay in the record. An
    on-screen keyboard or the login splash is no reason for a red line."""
    kept = _parse(
        monkeypatch,
        {"resourceClass": "keyboard", "pid": _KWIN_PID, "kind": "KWin::InputPanelV1Window(0x6)"}
        | _FLAGS,
        {"resourceClass": "viewer", "pid": _KWIN_PID, "kind": _LAYER, **_FLAGS},
        {"resourceClass": "ksplashqml", "pid": _SPLASH_PID, "kind": _LAYER, **_FLAGS},
    )
    assert [(w.wm_class, w.unlisted, w.suspicious) for w in kept] == [
        ("keyboard", True, False),
        ("viewer", True, False),
        ("ksplashqml", True, False),
    ]


async def test_the_lock_answer_reaches_the_window_list(monkeypatch):
    backend = _make_backend(_skip())
    seen = []

    async def windows():
        seen.append(backend._locked)
        return _winlist([])

    backend._enumerate_windows = windows
    backend._spectacle.return_value = b""
    backend._ask_kwin_locked = AsyncMock(return_value=True)
    await backend.snapshot(locked_hint=True)
    await backend.snapshot()
    assert seen == [True, False]


async def test_a_chat_hidden_from_the_taskbar_is_still_blacked_out(monkeypatch):
    chat = {"resourceClass": "telegram-desktop", "width": 50, "height": 100, **_FLAGS}
    backend = _make_backend(_skip("telegram-desktop"))
    backend._enumerate_windows.return_value = _winlist(_parse(monkeypatch, chat))
    backend._spectacle.return_value = _png()
    result = await backend.snapshot()
    assert result.messaging_present and result.screenshot_redacted


def _judge(tmp_path, pid: int, program: Path | None = None):
    from familymon.capture.shell_windows import judge

    if program is not None:
        (tmp_path / f"proc/{pid}").mkdir(parents=True)
        (tmp_path / f"proc/{pid}/exe").symlink_to(program)
    return judge({"pid": pid, "kind": _LAYER}, usr=tmp_path, proc=tmp_path / "proc")


def test_a_shell_program_is_known_by_its_file_not_its_path(tmp_path):
    from familymon.capture.shell_windows import Unlisted

    for name in ("bin/plasmashell", "bin/ksplashqml", "home/bin/plasmashell"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    assert _judge(tmp_path, 1, tmp_path / "bin/plasmashell") is Unlisted.SHELL
    assert _judge(tmp_path, 2, tmp_path / "home/bin/plasmashell") is Unlisted.REPORT
    assert _judge(tmp_path, 3, tmp_path / "bin/ksplashqml") is Unlisted.QUIET
    assert _judge(tmp_path, 4) is Unlisted.REPORT  # no such process


@pytest.mark.parametrize(
    ("path", "nlink", "uid", "verdict"),
    [
        ("{usr}/bin/plasmashell (deleted)", 0, 0, "QUIET"),  # updated while it runs
        ("{usr}/bin/plasmashell (deleted)", 0, 1001, "REPORT"),  # the child's own file
        ("{usr}/bin/plasmashell (deleted)", 1, 0, "REPORT"),  # another file of that name
        ("/opt/browser/browser (deleted)", 0, 0, "REPORT"),
    ],
)
def test_an_updated_desktop_is_recorded_without_an_alarm(
    tmp_path, monkeypatch, path, nlink, uid, verdict
):
    """The old path can be faked, so it never leaves a window out."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/plasmashell").write_text("the new version")
    link = tmp_path / "proc/2/exe"
    real = type(link).stat
    old = Mock(st_nlink=nlink, st_uid=uid, st_ino=-1, st_dev=-1)
    monkeypatch.setattr(type(link), "stat", lambda p, **kw: old if p == link else real(p, **kw))
    monkeypatch.setattr(type(link), "readlink", lambda p: Path(path.format(usr=tmp_path)))
    assert _judge(tmp_path, 2).name == verdict
