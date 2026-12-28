"""KDE Plasma 6 Wayland capture backend.

Two D-Bus surfaces are involved:

- Window enumeration: `org.kde.KWin` service, path `/Scripting`, interface
  `org.kde.kwin.Scripting`. A small JS script enumerates `workspace.windowList()`
  and calls back into our `org.familymon.WindowSink` service with the JSON.

- Screenshot: spawned as a `spectacle --background --nonotify --fullscreen`
  subprocess. KWin's `org.kde.KWin.ScreenShot2` D-Bus interface enforces caller
  authorization in Plasma 6, so arbitrary processes get
  `DBusError: The process is not authorized to take a screenshot`. Spectacle is
  internally authorized; the subprocess sidesteps the permission system without
  requiring an xdg-desktop-portal consent dialog.
"""

import asyncio
import contextlib
import json
import logging
import os
import secrets
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus
from dbus_next.constants import BusType, RequestNameReply

from .backend import CaptureResult, WindowSnapshot
from .messaging_skip import MessagingSkipList
from .redact import redact_messaging_regions
from .shell_windows import Unlisted, judge

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _WindowList:
    windows: list[WindowSnapshot]
    logical_size: tuple[float, float]
    screen_count: int
    # False when KWin's answer never arrived (as opposed to an empty desktop).
    ok: bool = True


_KWIN_WINDOW_LIST_SCRIPT = r"""
function stackIndex(order, w) {
    if (!order) return null;
    for (var k = 0; k < order.length; k++) if (order[k] === w) return k;
    return null;
}
function desktopIds(w) {
    var ids = [];
    try { for (var j = 0; j < w.desktops.length; j++) ids.push(w.desktops[j].id); } catch (e) {}
    return ids;
}
var out = {nonce: "@NONCE@", windows: [], vw: 0, vh: 0, screens: 0, err: null,
           currentDesktop: null, currentActivity: null};
try {
    var cur = workspace.currentDesktop;
    out.currentDesktop = cur ? cur.id : null;
    out.currentActivity = workspace.currentActivity || null;
    var wins = workspace.windowList();
    var order = null;
    try { order = workspace.stackingOrder; } catch (e) {}
    for (var i = 0; i < wins.length; i++) {
        var w = wins[i];
        var g = w.frameGeometry;
        out.windows.push({
            caption: w.caption || null,
            resourceClass: w.resourceClass || null,
            resourceName: w.resourceName || null,
            pid: w.pid || null,
            active: w === workspace.activeWindow,
            internalId: w.internalId ? w.internalId.toString() : null,
            minimized: w.minimized,
            onAllDesktops: w.onAllDesktops,
            desktops: desktopIds(w),
            activities: w.activities || [],
            skipPager: w.skipPager,
            skipTaskbar: w.skipTaskbar,
            windowType: w.windowType,
            kind: "" + w,
            stack: stackIndex(order, w),
            x: g.x, y: g.y, width: g.width, height: g.height
        });
    }
    out.screens = workspace.screens.length;
    var vs = workspace.virtualScreenSize;
    out.vw = vs.width; out.vh = vs.height;
} catch (e) {
    out.err = "" + e;
}
callDBus(
    "org.familymon.WindowSink", "/sink",
    "org.familymon.WindowSink", "Push",
    JSON.stringify(out)
);
"""

LOCK_RECHECK_SECONDS = 2.0
_NO_LOCK_SCREEN = frozenset(
    f"org.freedesktop.DBus.Error.Unknown{what}" for what in ("Object", "Interface", "Method")
)

SINK_NAME = "org.familymon.WindowSink"
_SINK_PATH = "/sink"


def new_nonce() -> str:
    return secrets.token_hex(16)


def render_window_list_script(nonce: str) -> str:
    """The KWin script for one tick. The nonce is echoed back in the payload,
    so the sink can tell this tick's answer from a replayed or forged one."""
    if not nonce.isalnum():
        raise ValueError("nonce must be alphanumeric")
    return _KWIN_WINDOW_LIST_SCRIPT.replace("@NONCE@", nonce)


class _WindowSink:
    """Receives the KWin script's callback on the session bus.

    Trust model: the session bus is shared with everything the monitored user
    runs, so anyone can call Push. A push is accepted only when it comes from
    KWin's own bus connection (its unique name, which the bus assigns and
    nobody can claim) AND carries this tick's nonce. Everything else is
    counted in `rejected`, which the capture supervisor records as tamper
    evidence. A script the user loads into KWin themselves would pass the
    sender check, which is what the nonce is for: it lives in a file only the
    script KWin was told to load contains.
    """

    def __init__(self) -> None:
        self._payload: dict | None = None
        self._event = asyncio.Event()
        self._nonce: str | None = None
        self._sender: str | None = None
        self.rejected = 0

    def arm(self, nonce: str, kwin_sender: str | None) -> None:
        """Clear any pending payload and accept only this nonce from this
        sender. Call before loading the KWin script, so a Push that arrives
        between arm() and wait() is kept."""
        self._event.clear()
        self._payload = None
        self._nonce = nonce
        self._sender = kwin_sender

    def offer(self, sender: str | None, json_str: str) -> bool:
        """One Push call. Returns whether it was accepted."""
        try:
            raw = json.loads(json_str)
        except TypeError, ValueError:
            raw = None
        ok = (
            self._nonce is not None
            and self._sender is not None
            and sender == self._sender
            and isinstance(raw, dict)
            and raw.get("nonce") == self._nonce
            and self._payload is None
        )
        if not ok:
            self.rejected += 1
            return False
        self._payload = raw
        self._event.set()
        return True

    def handle(self, msg: Message) -> Message | None:
        """dbus-next message handler: answers Push calls on /sink."""
        if (
            msg.message_type != MessageType.METHOD_CALL
            or msg.path != _SINK_PATH
            or msg.interface != SINK_NAME
            or msg.member != "Push"
        ):
            return None
        body = msg.body[0] if msg.body and isinstance(msg.body[0], str) else None
        self.offer(msg.sender, body)
        # Same empty reply either way: a forger learns nothing.
        return Message.new_method_return(msg)

    async def wait(self, timeout: float = 3.0) -> dict | None:
        try:
            await asyncio.wait_for(self._event.wait(), timeout=timeout)
        except TimeoutError:
            return None
        return self._payload


def _user_session_env() -> dict[str, str]:
    """Env vars Spectacle needs when invoked from a non-graphical context."""
    uid = os.getuid()
    return {
        "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", "wayland-0"),
        "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}"),
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus"
        ),
        "QT_QPA_PLATFORM": "wayland",
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/"),
    }


def _on_current_desktop(w: dict, desktop: str | None, activity: str | None) -> bool:
    """Is this window on the virtual desktop and activity shown right now?

    Missing information (an older KWin, a window without a desktop list)
    counts as "yes": over-redacting is the safe failure."""
    if desktop and not w.get("onAllDesktops"):
        desktops = w.get("desktops")
        if isinstance(desktops, list) and desktops and desktop not in desktops:
            return False
    if activity:
        activities = w.get("activities")
        if isinstance(activities, list) and activities and activity not in activities:
            return False
    return True


def _stack_index(value: object) -> int | None:
    """KWin's stacking position (0 = bottom), or None when it did not say."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def _parse_window_list(
    raw: dict,
    compositor_pid: int | None = None,
    *,
    screen_locked: bool = False,
) -> _WindowList:
    desktop = raw.get("currentDesktop") or None
    activity = raw.get("currentActivity") or None
    windows: list[WindowSnapshot] = []
    for w in raw.get("windows", []):
        # Plasma's own windows (desktop, panels, popups) have both flags set
        # and add only noise. Any other window with them stays, marked.
        unlisted = bool(w.get("skipPager") and w.get("skipTaskbar"))
        whose = None
        if unlisted:
            whose = judge(w, compositor_pid=compositor_pid, screen_locked=screen_locked)
            if whose is Unlisted.SHELL:
                continue
        windows.append(
            WindowSnapshot(
                wm_class=w.get("resourceClass"),
                title=w.get("caption"),
                pid=w.get("pid"),
                active=bool(w.get("active")),
                minimized=bool(w.get("minimized")),
                on_current_desktop=_on_current_desktop(w, desktop, activity),
                uuid=w.get("internalId"),
                x=float(w.get("x") or 0.0),
                y=float(w.get("y") or 0.0),
                width=float(w.get("width") or 0.0),
                height=float(w.get("height") or 0.0),
                stack=_stack_index(w.get("stack")),
                unlisted=unlisted,
                suspicious=whose is Unlisted.REPORT,
            )
        )
    return _WindowList(
        windows=windows,
        logical_size=(float(raw.get("vw") or 0.0), float(raw.get("vh") or 0.0)),
        screen_count=int(raw.get("screens") or 0),
    )


class KWinWaylandBackend:
    name = "kwin_wayland"

    def __init__(
        self,
        skip_list: MessagingSkipList | None = None,
        *,
        script_path: Path | None = None,
        nonce: str | None = None,
    ) -> None:
        """`script_path` + `nonce`: a window-list script someone else wrote
        (the root supervisor puts it where the session user can't modify
        it). Without them the backend writes its own temp script per run."""
        if (script_path is None) != (nonce is None):
            raise ValueError("script_path and nonce go together")
        self._skip_list = skip_list or MessagingSkipList.from_file()
        self._bus: MessageBus | None = None
        self._sink: _WindowSink | None = None
        self._scripting: Any = None
        self._script_path: Path | None = script_path
        self._nonce: str | None = nonce
        self._owns_script = script_path is None
        self._locked = False  # this tick's answer from KWin
        self._spectacle_env = _user_session_env()

    async def __aenter__(self) -> Self:
        self._bus = await MessageBus(bus_type=BusType.SESSION).connect()

        self._sink = _WindowSink()
        self._bus.add_message_handler(self._sink.handle)
        reply = await self._bus.request_name(SINK_NAME)
        if reply not in (
            RequestNameReply.PRIMARY_OWNER,
            RequestNameReply.ALREADY_OWNER,
        ):
            # Someone is squatting the sink name; KWin's callback would go to
            # them. Refuse to start rather than run blind.
            raise RuntimeError(
                "familymon could not take sole ownership of the "
                f"{SINK_NAME} D-Bus name (reply={reply.name}); "
                "another process may be squatting it"
            )

        intro = await self._bus.introspect("org.kde.KWin", "/Scripting")
        obj = self._bus.get_proxy_object("org.kde.KWin", "/Scripting", intro)
        self._scripting = obj.get_interface("org.kde.kwin.Scripting")

        if self._owns_script:
            self._nonce = new_nonce()
            fd, path = tempfile.mkstemp(suffix=".js", prefix="familymon_winlist_")
            os.write(fd, render_window_list_script(self._nonce).encode())
            os.close(fd)
            self._script_path = Path(path)

        return self

    async def _ask_bus(self, member: str, name: str) -> Any:
        """One question about a bus name to the bus itself; None on an error."""
        assert self._bus is not None
        reply = await self._bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member=member,
                signature="s",
                body=[name],
            )
        )
        if reply is None or reply.message_type != MessageType.METHOD_RETURN:
            return None
        return reply.body[0]

    async def _kwin_sender(self) -> str | None:
        """KWin's unique bus name: the only sender the sink trusts."""
        return await self._ask_bus("GetNameOwner", "org.kde.KWin")

    async def _ask_kwin_locked(self) -> bool | None:
        """KWin runs the lock screen, so it knows. Asked on its own bus
        connection, not under the name org.freedesktop.ScreenSaver, which any
        program may take. None: no answer."""
        assert self._bus is not None
        try:
            kwin = await self._kwin_sender()
            if kwin is None:
                return None
            reply = await asyncio.wait_for(
                self._bus.call(
                    Message(
                        destination=kwin,
                        path="/ScreenSaver",
                        interface="org.freedesktop.ScreenSaver",
                        member="GetActive",
                    )
                ),
                timeout=3.0,
            )
        except Exception as e:
            logger.warning("could not ask KWin for the lock state: %s", e)
            return None
        if reply is None:
            return None
        if reply.message_type == MessageType.ERROR:
            # A KWin started without a lock screen cannot be locked.
            return False if reply.error_name in _NO_LOCK_SCREEN else None
        return bool(reply.body[0]) if reply.body else None

    async def _screen_locked(self) -> bool | None:
        locked = await self._ask_kwin_locked()
        if locked is False:
            # The lock screen may be just coming up, or going away.
            await asyncio.sleep(LOCK_RECHECK_SECONDS)
            locked = await self._ask_kwin_locked()
        return locked

    async def _unload_script(self) -> None:
        try:
            await self._scripting.call_unload_script(str(self._script_path))
        except Exception as e:  # best effort
            logger.debug("KWin unloadScript failed: %s", e)

    def take_sink_rejected(self) -> int:
        """Rejected pushes since the last call (then reset)."""
        if self._sink is None:
            return 0
        n, self._sink.rejected = self._sink.rejected, 0
        return n

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_script and self._script_path and self._script_path.exists():
            with contextlib.suppress(OSError):
                self._script_path.unlink()
        if self._bus:
            with contextlib.suppress(Exception):
                self._bus.disconnect()
            self._bus = None

    async def _enumerate_windows(self) -> _WindowList:
        assert self._scripting is not None
        assert self._sink is not None
        assert self._script_path is not None

        assert self._nonce is not None

        empty = _WindowList(windows=[], logical_size=(0.0, 0.0), screen_count=0, ok=False)

        try:
            kwin = await self._kwin_sender()
            kwin_pid = await self._ask_bus("GetConnectionUnixProcessID", kwin) if kwin else None
        except Exception as e:
            logger.warning("could not resolve KWin's bus name: %s", e)
            return empty
        self._sink.arm(self._nonce, kwin)
        try:
            await self._scripting.call_load_script(str(self._script_path))
            await self._scripting.call_start()
        except Exception as e:
            logger.warning("KWin scripting load/start failed: %s", e)
            await self._unload_script()
            return empty

        raw = await self._sink.wait(timeout=3.0)
        # KWin keeps every loaded instance (re-loading the same path adds
        # another), so unload each tick's or they pile up in the compositor.
        await self._unload_script()
        if raw is None:
            logger.warning(
                "KWin scripting timed out without an accepted payload (rejected pushes so far: %d)",
                self._sink.rejected,
            )
            return empty

        if raw.get("err"):
            logger.warning("KWin script error: %s", raw["err"])

        return _parse_window_list(raw, kwin_pid, screen_locked=self._locked)

    async def _spectacle(self) -> bytes:
        with tempfile.NamedTemporaryFile(
            prefix="familymon_shot_", suffix=".png", delete=False
        ) as tmp:
            out_path = Path(tmp.name)

        try:
            proc = await asyncio.create_subprocess_exec(
                "spectacle",
                "--background",
                "--nonotify",
                "--fullscreen",
                "--output",
                str(out_path),
                env=self._spectacle_env,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            if proc.returncode != 0:
                logger.warning(
                    "spectacle failed (rc=%s): %s",
                    proc.returncode,
                    stderr.decode(errors="replace").strip(),
                )
                return b""
            return out_path.read_bytes()
        finally:
            with contextlib.suppress(OSError):
                out_path.unlink(missing_ok=True)

    async def snapshot(
        self, *, suppress_screenshot_reason: str | None = None, locked_hint: bool = False
    ) -> CaptureResult:
        locked = await self._screen_locked() if locked_hint else None
        self._locked = bool(locked)
        if locked:
            suppress_screenshot_reason = "session_locked"
        result = await self._snapshot(suppress_screenshot_reason)
        if locked is not None:
            result = result.model_copy(update={"screen_locked": locked})
        # Counted last, so pushes that arrive while spectacle runs are included.
        rejected = self.take_sink_rejected()
        return result.model_copy(update={"sink_rejected": rejected}) if rejected else result

    def _shows_chat(self, windows: list[WindowSnapshot]) -> bool:
        return any(
            not w.hidden and self._skip_list.should_skip(w.wm_class, w.title) for w in windows
        )

    async def _snapshot(self, suppress_screenshot_reason: str | None) -> CaptureResult:
        wl = await self._enumerate_windows()
        windows = wl.windows
        active = next((w for w in windows if w.active), None)
        others = tuple(w for w in windows if not w.active)
        captured_at = datetime.now().astimezone()

        messaging_present = self._shows_chat(windows)

        common = {
            "captured_at": captured_at,
            "active_window": active,
            "other_windows": others,
            "messaging_present": messaging_present,
        }

        # Without a window list there is no way to know whether a messaging
        # window is on screen, so no screenshot: the redaction contract
        # outranks a frame.
        if not wl.ok:
            return CaptureResult(
                **common,
                window_list_ok=False,
                screenshot_bytes=None,
                screenshot_skipped_reason=suppress_screenshot_reason or "window_list_unavailable",
            )

        # Caller-driven suppression (session backgrounded / locked) takes
        # precedence — no point grabbing a frame at all.
        if suppress_screenshot_reason is not None:
            return CaptureResult(
                **common,
                screenshot_bytes=None,
                screenshot_skipped_reason=suppress_screenshot_reason,
            )

        screenshot = await self._spectacle()
        if not screenshot:
            return CaptureResult(**common, screenshot_bytes=None)

        # The picture is taken a moment after the list, and a switch to a chat
        # in between would show it under the old title (seen on a real laptop).
        # So look again: what is a chat before OR after is blacked out, where
        # it was and where it is.
        after = await self._enumerate_windows()
        if not after.ok:
            return CaptureResult(
                **common,
                screenshot_bytes=None,
                screenshot_skipped_reason="window_list_unavailable",
            )
        common["messaging_present"] = messaging_present or self._shows_chat(after.windows)

        if common["messaging_present"]:
            redacted = None
            if after.logical_size == wl.logical_size:  # else: which one fits the picture?
                redacted = redact_messaging_regions(
                    screenshot,
                    [*windows, *after.windows],
                    wl.logical_size,
                    self._skip_list,
                )
            if redacted is None:
                # Non-uniform image scale (can't map safely). Never leak:
                # fall back to a full skip.
                return CaptureResult(
                    **common,
                    screenshot_bytes=None,
                    screenshot_skipped_reason="messaging_app",
                )
            png, any_redacted = redacted
            return CaptureResult(**common, screenshot_bytes=png, screenshot_redacted=any_redacted)

        return CaptureResult(**common, screenshot_bytes=screenshot)
