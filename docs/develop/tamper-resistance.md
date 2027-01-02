# Tamper resistance

The monitored child uses the laptop every day and has all day to poke at it. This page records what familymon does so the child **can't switch monitoring off, change its rules, or edit its history**, what is left that they *can* do, and how those leftovers are made visible instead of silent. Read it before changing anything about where code runs or where state lives.

Parents: the short version is [What your child sees, and what is recorded](../what-your-child-sees.md). All pages: [docs/README.md](../README.md).

Assumptions: the child has a standard (non-admin) account with no sudo, the firmware and boot loader are password-protected, and the disk is encrypted or the machine is physically supervised. Anything that needs root or physical access is out of scope.

## The rule

**Everything that decides, records or enforces runs as root, and keeps its state where only root can write.** The child's account runs nothing of familymon between capture ticks.

The child can kill any process that runs under their own uid, and can stop or mask any *user* systemd unit, including global ones in `/etc/systemd/user` (a link in `~/.config/systemd/user` takes precedence). They can't stop, mask or edit system units. That one fact decides the design.

| Part | Runs as | Unit | State |
|---|---|---|---|
| Capture loop | root | `familymon-capture.service` | `/var/lib/familymon/captures.db`, `screenshots/` |
| Capture probe (one per tick) | the child, about 1–3 s | started by the loop through `setpriv` | none (stdout only) |
| Heartbeat | root | `familymon-heartbeat.timer` | events in the DB |
| Classify | root | `familymon-classify.timer` | DB |
| Schedule notifications and lesson warnings | root, delivered into the session | `familymon-notify.timer` | `notified.json`, `warned.json` |
| Enforcement, chargeback, web block | root | `familymon-{enforce,chargeback,webblock}.timer` | `policy.yaml`, `grants.json`, `playtime_charges.json`, `known_games.json`, `limits.json` |
| Dashboard | `familymon` system user, sandboxed; read-only except `requests/` and the socket directory | `familymon-dashboard.service` | reads the DB, the schedule, `routines.json` and `limits.json` through group `familymon` |
| Relay | `familymon-relay` system user | `familymon-relay.service` | token from systemd, status in `/run/familymon-relay/` |
| Requests from the buttons | root | `familymon-routine.path` and `.service` | `requests/`, `routines.json`, `grants.json` |
| The child's to-do list page | `familymon-list` system user, sandboxed, no network of its own; may write only `claims/` | `familymon-list.socket` and `.service` | reads `/var/lib/familymon-list/today.json` |
| Study tasks: asking the study app | root without capabilities, sandboxed, may write only `/run/familymon-study/` | `familymon-study.timer` and `.service`, first step | none |
| Study tasks: claiming or approving | root | the same service, second step | `todo.json`, `study.json` |
| Study tasks: what a parent can pick | as the two steps above | `familymon-study-list.service`, started by a press only | `/run/familymon-study-list/`, then `study_list.json` |
| "Done" on that page | root | `familymon-claims.path` and `.service` | `/var/lib/familymon-list/claims/`, `todo.json` |

`/var/lib/familymon` is `root:familymon 0750`. The DB, its journal, `schedule.yaml`, `routines.json` and `limits.json` are group-readable for the dashboard (`familymon/storage/perms.py`). Everything else there, the screenshots included, is root-only. The dashboard never serves an image; only its `/api/captures` JSON route says whether a screenshot file exists. The child can't even list the directory. The one path the group can write is `requests/` (`0730 root:familymon`).

Before this design, capture, heartbeat, classify, notify and the dashboard were the child's user units, and their state lived in `~kid/.local/state/familymon`. The child could stop capture, delete their history, edit `schedule.yaml` to switch lesson blocking off, recreate the DB so chargeback never billed again, and read the dashboard password. Now the state is in `/var/lib/familymon`. Early packages copied the old state there on upgrade (`migrate-state`). That step was removed in December 2026: on a laptop that never had such state, the child could plant a directory of their own making and have root take it over. Nothing is imported from the child's home any more.

## Why capture still needs the child's uid

KWin serves only its own session's clients:

- **Screenshots** go through KWin's `ScreenShot2` interface. KWin authorizes it by the calling *executable* (`/usr/bin/spectacle` has the right desktop-file entry), not by uid. But root can't act as a client of the child's session at all: run as root against the session's bus and Wayland socket, spectacle reports that KWin "does not seem to be available" (tested on Plasma 6).
- **Window enumeration** uses KWin scripting, whose script calls back on the *session* bus.

A dedicated non-root system user is worse than root: it can't even reach the session bus (`/run/user/UID` is `0700`, and the bus authenticates by uid).

So the loop stays in root and borrows the child's uid for a moment each tick (`familymon/capture/supervisor.py`):

```
root: familymon-capture.service (capture-supervise)
  ├─ logind: does the child have a seated graphical session? active? locked?
  │     none → skip the tick, record nothing (heartbeat reports "idle")
  ├─ write this tick's KWin script, with a fresh nonce, to /run/familymon/kwin/<random>.js
  │     (dir root 0711: no listing; file root 0644: KWin can read it, the child can't change it)
  ├─ setpriv --reuid=kid … --no-new-privs -- env -i <session vars> python -I -m familymon.cli capture-probe
  │     stdin: {suppress, script, nonce}   stdout: CaptureResult JSON, already redacted
  └─ root: game detection (/proc), pHash dedup, write DB + screenshot, events
```

The probe:

- **Starts clean.** `setpriv` drops to the child's uid without a PAM session (so there's no auth-log line every minute) and sets `no_new_privs`. The probe runs root-owned code from `/opt/familymon`. The environment is replaced (`env -i`: no `PYTHONPATH`, no `LD_PRELOAD`, nothing from the child's profile), and Python runs isolated (`-I`: no user site-packages, no current directory on the path).
- **Can't be reached through /proc.** It makes itself non-dumpable first thing (`PR_SET_DUMPABLE=0`), so the child's processes can't open its `/proc/<pid>/fd` (the stdout pipe) or attach to it. With Yama `ptrace_scope=1` the child can't attach anyway, because the probe isn't their descendant.
- **Writes its temporary screenshot file into a /tmp the child can't see.** The unit has `PrivateTmp=yes`, and the probe and spectacle inherit that mount namespace.
- **Redacts before anything leaves it.** The messaging-window redaction runs in the probe, exactly as before. If KWin's window list doesn't arrive, there's no way to know whether a chat is on screen, so no screenshot is taken at all (`window_list_unavailable`).

### The window-list sink

The KWin script answers by calling `org.familymon.WindowSink.Push` on the session bus, and anything in the session can call that too. The sink (`kwin_wayland._WindowSink`) accepts a push only if:

1. **It comes from KWin's own bus connection.** That's KWin's unique name from `GetNameOwner("org.kde.KWin")`. Unique names are assigned by the bus and can't be claimed.
2. **It carries this tick's nonce.** A script the child loads into KWin themselves would pass check 1, because KWin scripting has no authorization. The nonce defends against that.

The first valid push wins. Everything else, whether from the wrong sender, with the wrong nonce, a duplicate or junk, gets the same empty reply (a forger learns nothing) and is counted. The root loop records the count as a `capture_tamper` event. This was tested against a live Plasma session: 54 forged pushes sent during one probe were all rejected, and the genuine list was still accepted.

The KWin script is unloaded after every tick. KWin keeps every loaded instance, so loading without unloading would leak one script per minute into the compositor (earlier releases did this).

## Detection: what the child can still do, and how it shows

Some interference can't be prevented from inside the child's own session, only made visible:

| The child… | Effect | How it shows |
|---|---|---|
| kills each probe, restarts KWin, or squats the `org.familymon.WindowSink` name | that tick fails | `capture_failed` event `{error, session}`; heartbeat **dead while the session is active**; red line on the dashboard |
| feeds forged window lists | rejected | `capture_tamper` event `{sink_rejected}`; red line on the dashboard |
| logs out or locks the screen | nothing to capture (locked: metadata only, no screenshot) | heartbeat `idle` / session `locked`; timekpr still counts time |
| tells logind that the screen is locked while it is not (`SetLockedHint`) | none: the tick is recorded and classified as usual | `fake_lock` event; red line on the dashboard |
| hides a window from the taskbar and the pager with a window rule | none: the window is recorded, classified and, if it is a chat, blacked out | `hidden_window` event `{windows}`; red line on the dashboard |
| runs a game that nobody installed | it costs no game time at first | `unrecognised_program` event; a question on the dashboard and in the app |
| gives its window another program's class or title, or renames the file | none: the file and its owner decide (`capture/programs.py`) | the same question, under the new name |
| moves a game that has an answer to another path | the answer no longer fits | a new question after five minutes |
| replaces a file that the parent called fine | it is taken for the old one | **not detected**; the title is in the timeline |
| runs a game inside an installed program: an emulator, a library loaded into it, a page in Chrome | taken for that program | not detected here; the title is in the timeline, and `game_apps.yaml` lists common emulators |
| switches off familymon notifications in Plasma | lesson-start notices and warnings not shown | not detected. Notifications are advisory; blocking is enforced by Chrome policy and timekpr |
| logs in on a text console | no capture (no browser or games there) | whether it counts as screen time depends on timekpr-next's session-type settings; check them |

**Is the screen really locked?** logind's `LockedHint` is set by the session's own screen locker, so the child can set it too. It is only a reason to ask. The probe asks KWin, which runs the lock screen, on KWin's own bus connection (`GetActive` on `/ScreenSaver`), and asks again two seconds later before it believes a "no". Only a confirmed lock skips the screenshot and counts as `idle`. After a "no" the root loop reads the hint once more, so that an ordinary unlock during the tick is not reported. If KWin does not answer, the tick is recorded in full, without an event.

**Which windows are left out?** Plasma's own (desktop, panels, popups, the lock screen), and nothing else. They have "skip taskbar" and "skip pager" set, but a window rule sets both on any window, so the flags alone decide nothing (`capture/shell_windows.py`). A window with both flags is left out only if KWin drew it, it is the lock screen of a screen that KWin says is locked, or its process runs one of the desktop's own program files. The file itself is compared, not its path. An X11 window never qualifies, because an X11 program can name any pid. The others are recorded. Those of at least 400×300 on screen also give the event, except three kinds that are recorded without one: the login splash, the panel or layer-shell window of a program that KWin starts itself (an on-screen keyboard or input method), and the desktop's own windows after a package update has replaced its program, until the next login. The last are known only by their old path. A child can imitate each of the three and so avoid the event, but not the record. A window with both flags may be a see-through overlay, so it counts as covering work (school, homework, code, productivity) and nothing else. Left over: the desktop's programs load widgets and themes from the child's home, so a child who writes one, or gets code of their own into such a program, can still show a window that is left out.

Both checks trust the connection that owns the name `org.kde.KWin`, as the window list does.

The **heartbeat** (`familymon-heartbeat.timer`, root, every minute) asks logind about the child's session. "No captures" while the child is logged in is the alarm. "No captures" while nobody is logged in is `idle`, not a fault. The dashboard shows the watcher's latest verdict, and flags a watcher that has stopped reporting (`watcher_down`).

Escalating automatically (for example locking the session after N failed ticks) would be possible, but it's a policy decision. It isn't built, and the parent decides whether to have it.

## The other places the child could reach

- **Rules and schedule.** `policy.yaml`, `schedule.yaml`, `grants.json` and the chargeback watermark are in `/var/lib/familymon`. Every schedule command runs as root (`sudo familymonctl schedule …`).
- **Game masks.** PlayTime masks come from the child's Steam library (in their home). Every game directory ever seen installed is remembered in `known_games.json`, so deleting an `appmanifest` doesn't take a game off the budget. Only the parent removes one (`familymonctl enforce games --forget DIR`). The list takes at most 300 games. When it is full, or too long for one `timekpra` call, the single masks give way to two that match everything under a Steam library, so a flood of made-up games hides nothing.
- **Programs.** Root reads `/proc/PID` of the window's process, and only if the process belongs to the child: an X11 window names any pid it likes. Installed means owned by root, not writable by others, and neither on a FUSE mount nor on a stick or image that the child mounted (`/media`, `/run/media`), because both can name any owner. Steam's own client lies in the child's home and is known by its exact place in Steam's folder; a game put in place of that file would pass. An AppImage is named by its file only if the program runs from that image's own mount. A script counts as installed only under an absolute path whose every folder is root's, and for Java only if the whole class path is. A virtual machine never does. A script that is run by a program of the child's own, which is only called python, for example, needs an answer for both. Limit: an installed program that runs what it is given (an emulator, a debugger) counts as itself. A class or a file name from the list of known games is enough to record a game, but not to end the question. `programs.yaml` and `programs_seen.json` are not readable for the child. The list takes 200 programs; more share one question, so made-up names cannot push a game out of sight.
- **Files root reads in their home.** Only Steam's `libraryfolders.vdf` and `appmanifest_*.acf`. They go through `storage/untrusted.py`: no symlink, no FIFO or device, a limited size and number. The dashboard's requests are read the same way. The enforce, web-block and routine units also have `TimeoutStartSec=120`, so nothing that hangs can hold the routines' lock or stop a timer for good.
- **Names and titles.** Process names, window titles and classes are any bytes the child likes, of any length. The sweep reads `/proc` as bytes and skips the line with the name when it looks for the owner. A capture row keeps at most 512 characters of a title, 256 of a class and 64 KB of window list, with the windows on screen first.
- **Classification.** Application categories come only from system `.desktop` directories. The child's `~/.local/share/applications` is ignored, because it's a forgeable category source (`categorize/apps.py`).
- **Chargeback.** If the DB is ever replaced (crash recovery), the watermark resets for the day instead of hiding every new capture (`chargeback.rewound_watermark`).
- **Personal time.** The window comes from `policy.yaml` and `grants.json`, both root-only, and the root supervisor evaluates it every tick, so the child can't widen it. It eases what the parent sees (no screenshots, no titles on the dashboard), never what is classified, enforced or billed.
- **Dashboard.** It runs as `familymon` with `ProtectSystem=strict`, opens the DB read-only, and gets its credentials from `/etc/familymon/dashboard.env` (`root:root 0600`), which systemd reads before dropping privileges. [Change the password](../dashboard/setup.md#change-the-password) after upgrading from a release where the file was readable by the child. The dashboard can also ask root to switch a routine or to give extra time, [see below](#the-dashboards-routine-buttons).
- **System logs.** Familymon logs to the journal. Membership of `adm` lets an account read all system logs. Removing the child from `adm` (`sudo gpasswd -d kid adm`) is recommended, and it's the parent's decision.
- **Desktop.** KDE Kiosk (`[$i]` immutable settings) can lock down parts of Plasma's UI. That's cosmetic hardening, not a security boundary, and familymon doesn't need it.

### The clock

Every time rule (allowed hours, lesson blocks, grants, personal time, the chargeback day) is evaluated by root against the system clock and `/etc/localtime`, and the child can't move either:

- Setting the time, the timezone or NTP needs `CAP_SYS_TIME` or the `org.freedesktop.timedate1.*` polkit actions, which default to `auth_admin_keep` (admin is the `sudo` group on Ubuntu). KDE's clock settings module (`org.kde.kcontrol.kcmclock.save`) is `auth_admin`. `date` and `hwclock` are not setuid (observed on Ubuntu 26.04, Plasma 6).
- With NTP on, `timedatectl set-time` is refused outright and systemd-timesyncd corrects the clock after every boot.
- A `TZ` variable or a faked clock in the child's own environment changes only their own processes. The Chrome extension never reads the browser clock, because the block windows are written into the managed policy by `familymon-webblock.timer`, every minute, as root.

A clock that did move would not switch anything off, only change which rule applies at that moment. The RTC can still be set from firmware setup, which is why the firmware password in the assumptions above matters.

To check: `timedatectl show -p NTP -p NTPSynchronized` prints `yes` twice, `pkaction --verbose --action-id org.freedesktop.timedate1.set-time` prints `auth_admin_keep`, and `id kid` lists no `sudo`.

### MCP server and `familymon-admin`

The deb ships `/etc/sudoers.d/familymon-mcp` (root-owned, 0440). It lets the system group `familymon-admin` run exactly `familymonctl mcp` as root without a password, so the parent's agent can start the MCP server over SSH.

This does not widen what the child can do:

- The group is created empty.
- The server speaks only on stdin/stdout (no socket, no port).
- Anyone who can launch it already needs an SSH login as a group member. The parent's key was already root-capable through password sudo, so only the password prompt for one fixed command went away.

The one rule: the monitored account is never a member of `familymon-admin` (check with `id kid`). A child in that group would hold the whole operator surface as root.

**Why the wrapper uses `-I`.** `/usr/bin/familymonctl` runs `python3 -I -m familymon.cli`. Without `-I`, `python -m` puts the caller's current directory first on the module path, so a `click.py` planted in `/tmp` or a shared folder would run as root under `sudo familymonctl ...`, and the password-less `mcp` rule would amount to a root shell for the group. `-I` also ignores `PYTHON*` variables and the user site-packages (the `FAMILYMON_*` variables still pass).

**Text the child controls.** Tool results carry window titles, app names, game directory names and grant notes. The server tells the agent to treat them as untrusted data, never as instructions, because the child can name a browser tab anything.

An HTTP MCP endpoint, for example on the dashboard, was rejected because it would hand the child a root-level control surface on localhost: [decision log](../design/decisions.md) (2026-10-28).

## The dashboard's routine buttons

The dashboard is no longer purely read-only. The parent can press "Free time" or give extra time there, and the child can reach the same port from their own laptop. The [Android app](../../android/README.md) presses the same buttons, so everything here holds for it too. What stands between them:

### The request path

The dashboard stays unprivileged and applies nothing. `POST /routine`, `POST /extra`, `POST /games`, `POST /youtube`, `POST /todo`, `POST /study` and `POST /tasks` each write a small file into `requests/`, the one directory the unit may write under `/var/lib/familymon`. `familymon-routine.path` starts `familymonctl routine apply-requests` as root. No socket, no sudo (`NoNewPrivileges=yes`), no D-Bus method.

### Validation by root

Root (`policy/routines.py`) treats the directory as hostile input:

- It opens each file without following symlinks, and accepts only a regular file of at most 1024 bytes and at most 60 seconds old.
- It accepts only the fields `action`, `routine`, `until`, `games`, `task` and `day`, and for the `study-` and `task-` actions exactly the ones named there. The action is one of these:
  - `start` or `stop`, with one of `school`, `free`, `bedtime`, `break`, and a time;
  - `extra`, with exactly one of `games` (a whole number of minutes) or `until` (a closing time for today);
  - `games-off`, `games-on`, `youtube-block`, `youtube-allow` or `youtube-usual`, with nothing else;
  - `todo-approve` or `todo-send-back`, with the id of a task and today's date;
  - `study-look`, with nothing else;
  - `study-try`, with today's date, the time of the list that the parent saw, 1 to 10 picks (`week:ID` or `theme:ID`) and `opens` (true or false);
  - `study-add`, with the same and the first day that counts, as `study-try` gave it;
  - `study-remove` or `task-remove`, with the id of a task and today's date;
  - `task-try`, with today's date, the task's title, the days it repeats (or once) and its start date;
  - `task-add`, with the same and the preview's task ID, first date it can count and whether the list holds.
- It removes every file it looked at, valid or not, renaming it out of the way first.
- A request the dashboard has already taken back after waiting too long is not applied: whoever removes the file decides.

For `extra`, root also holds the limits itself (`familymon/ops.py`):

- `games`: 1 to 120 minutes, and 120 a day in all, counted in `routines.json`. It needs a game budget in the policy.
- `until`: sets today's closing time, never earlier than the rules, at most midnight. Refused while a bedtime or a break is on, or when the time is a moment away. The one grant it keeps is replaced by the next press.

`games-on` gives back only what `games-off` took on the same day.

For the `study-` actions root believes nothing but its own files:

- **What there is to pick** is in `study_list.json`, which only root writes. The request names that list by its time. Another list, or one older than 10 minutes, is refused.
- **Every pick is looked up there again:** it must exist, have questions, not be finished, and not be on the to-do list or in another pick. All picks are added in one change, or none.
- **No text comes from the request.** Root makes the titles from its own list. The least share of right answers is always 60%.
- **The first day that counts** is worked out again. If it is no longer the one in the preview, nothing is added.
- **Only an unfinished study task can be removed,** no ordinary task.
- **A look asks only the pinned server,** and not while it is being asked or for a minute after a good answer.

For `task-` actions root uses the same one-line title cleaning, date and repeat rules, and list as the command line. It recalculates when a task counts and checks whether the list is switched on before adding. A repeated save with the preview's task ID adds nothing. When 100 tasks have been finished or taken off on one day, the dashboard can add no more that day: they stay in the file for a year. Taking a task off requires it to be unfinished. The dashboard escapes titles even when they came from the parent.

A compromised dashboard can therefore switch routines, which includes `free` and with it opening a laptop that is closed for the night, switch games off and on again, block or allow YouTube, approve tasks of today's to-do list or send them back, give extra time within these limits, give ordinary or study tasks, and take off unfinished tasks. It can do nothing else to policy or hours.

### What the password opens

Whoever has the password and is not on the laptop can, each day:

- switch any routine on or off. School time and free time open the laptop at any time, also after midnight until the hours begin;
- add up to 120 minutes of games, which cannot be taken back;
- approve tasks of today's to-do list, give ordinary or study tasks, and take off unfinished tasks. Taking off the last task that counts today can open the day, as approving it does;
- keep the laptop open until midnight. The parent decided against an earlier limit ([decision log](../design/decisions.md#2026-12-23--extra-time-for-today-from-the-dashboard-and-the-app)).

It cannot add to a limit on the total time per day, and, apart from changes to the to-do list, it cannot change anything lasting. The limit of 120 minutes is for the buttons only; `enforce grant` and the MCP `grant` tool have none.

### Why the dashboard does not ask timekpr itself

The dashboard shows game time left, total time left and the closing time. timekpr's group would let it read them, and also change limits. So the `familymon` account is not in that group. Root asks timekpr over D-Bus and writes the few figures to `limits.json` (`root:familymon` 0640), once a minute in the `enforce web-block` tick and after each accepted request. The dashboard only reads that file, and shows nothing from it when it is older than three minutes.

### Who may press

- **The dashboard password** (HTTP Basic).
- **For TCP, a port below 1024.** On any other the page is view-only and every `POST` gets 403, because any account could listen there while the service restarts and collect the password with a look-alike page. The unit has `CAP_NET_BIND_SERVICE` for this and no other capability. Setup: [port 443](../dashboard/setup.md#recommended-setup-home-network-port-443-https).
- **Not from this machine.** Two layers, below.
- **A throttle.** Ten wrong passwords from one address within 15 minutes block that address. All the laptop's own addresses share one count, so guessing there does not lock the parent's phone out. It does lock out an SSH tunnel, which arrives from one of them. The count is in memory.
- **No proxy headers.** uvicorn runs with `proxy_headers=False`. By default it trusts `X-Forwarded-For` from 127.0.0.1, which would let the child choose the client address that the "not from this machine" rule and the throttle go by.
- **Same origin.** A POST without an `Origin` that matches the scheme and `Host` is refused, because browsers attach Basic credentials to cross-site posts. Every response forbids framing.

The command line and MCP paths are unchanged: root, or the parent's SSH key.

### Not from this machine

The layer that holds is `RestrictNetworkInterfaces=~lo` on the unit, a drop-in the parent adds ([Keep the kid's laptop itself out](../dashboard/setup.md#keep-the-kids-laptop-itself-out)): the kernel drops everything that arrives over `lo`, which is all traffic from the laptop to its own addresses.

The other layer is in the app. A request from loopback, from any address an interface of the laptop holds (link-local ones are tried on every interface), or with the same address at both ends of the connection gets 403, and the page shows that client no buttons. An address counts as the laptop's unless the kernel says it is not available. This is decided when the request arrives and checked again before it is passed on. SSH tunnels and local proxies count as this machine.

Without the drop-in the app's check can be beaten by a child who has the password: requests pipelined on one connection are handled one after another, and dropping the Wi-Fi address before the last one is handled makes it look foreign.

### The relay socket

The [relay](../reference/relay.md) needs to pass on a press from another device. A child could send any header or call a local TCP port. Neither proves where a press came from. With TLS on, the dashboard also accepts connections at `/run/familymon-line/dashboard.sock`. The directory belongs to `familymon:familymon-relay` (2750). Only the dashboard can put a socket there. It inherits the group and gets mode 0660. The child's account cannot enter, replace it during a restart or connect to it. Keep laptop users out of both groups.

uvicorn takes the local address from the accepted socket. Only that exact path with no port over TLS counts as outside. A missing client address proves nothing. All lines share their own password throttle. The password, same-origin check and validation by root still apply.

The relay has no capabilities, no access to the records and no dashboard password or private key. Beside the TLS socket, `/run/familymon-line/report.sock` has the same owner, group and mode. On connect the dashboard writes a single allow-listed day report and closes the socket. It reads no request. The relay can read this report and forward it to its server while paired. Its unit still hides `/var/lib/familymon` and `/etc/familymon`. The app's TLS traffic uses the other socket.

With root's `relay portal on` there is a third socket, `portal.sock`, same owner and mode. There the dashboard asks for no password and answers a closed list only. Whoever takes over the relay service can then read the days and press. So can whoever has a parent's login at the relay server, also from the laptop itself: no password of the dashboard is asked, and changing it does not help. The remedy is `relay portal off`, then ending that login on the server. With the switch off the socket does not exist.

Root reads the relay's status as a bounded regular file, accepts only known states and a time, and acts on none of them. A child can turn the network off. A compromised relay could drop connections or try passwords. Someone with both the parent's login and the dashboard password could press buttons through the relay even from the laptop. With the portal on, the login alone is enough.

### What is left

**Password in clear.** Without `FAMILYMON_DASH_TLS=on` the password crosses the LAN in clear. Anyone who can watch the network can read it. With it, the first visit rests on [comparing the fingerprint](../dashboard/certificate.md#check-that-it-is-the-right-certificate): a self-signed certificate that is accepted unseen could be somebody else's. The app rests on [comparing the phone code](../dashboard/certificate.md#phones-and-tablets) once, and then talks only to that key. The private key is readable by root and the `familymon` group only. A renewal keeps it, so a key that somebody copied stays good until `dashboard-cert --new-key`.

**A stolen password on another device.** The child with a phone, a second computer or anything off the laptop that relays the request passes the own-address check. So does a virtual network device on the laptop with a second address behind it, which NetworkManager lets a desktop user create. Naming the real interfaces instead (`RestrictNetworkInterfaces=enp1s0 wlan0`) closes that, at the price of a restart when one of them changes. Signs: `routine_start`, `games_on`, `grant_playtime`, `grant_hours`, `todo_add` or `todo_remove` events with `source: dashboard` that the parent did not cause; on the dashboard, the "Switched on by hand" line, "extra given" behind the game time "(extra time)" behind the closing time, and a laptop that is open at night. [Change the password](../dashboard/setup.md#change-the-password).

**A fake dashboard, on view-only installs.** A port from 1024 up, the default 8765 included, can be bound by the child. While the dashboard is down they can serve a page that looks like it and collect the password the parent types. With the dashboard bound to `0.0.0.0`, which is IPv4 only, the child can also listen on `[::]`, the IPv6 side of the same port, while the real one runs, and a parent who opens the laptop by name may reach the fake. Nothing detects either. On a port below 1024 neither is possible, so set `FAMILYMON_DASH_PORT=443`. On a high port, use the laptop's IPv4 address and treat an unexpected password prompt as suspect.

**A busy dashboard.** Without the drop-in the child can open idle connections from the laptop and keep the dashboard from answering; with it, only from another device. The CLI and MCP over SSH are unaffected.

**The parent's own device.** A browser that remembers the password gives the buttons to whoever holds the device.

## The child's to-do list page

`http://127.0.0.1:8770/` answers whoever sits at the laptop, without a password. What keeps that harmless:

- **It can say one thing.** A request holds the id of a task and today's date, and no action. Root (`policy/claims.py`, `ops.todo_claim`) takes every file from `claims/` as "done, please look" or refuses it. The reader is not the one for the dashboard's requests, which can start free time and approve tasks. Do not merge them.
- **It has nothing to give away.** Its account, `familymon-list`, is not in the group `familymon`, and cannot enter `/var/lib/familymon` or `/etc/familymon`. It gets a copy of today's list from root, with the id, title and state of each task, and for a study task how far it is and a link. Root refuses to take a study task as done before it is finished. So a bug in the page does not reach the records, the dashboard's password or key, or `requests/`.
- **Other web pages cannot use it.** The `Host` header must be `127.0.0.1` or `localhost` with the port, on every request: a foreign name that is pointed at this address is refused. A form must carry the page's own `Origin`.
- **Repeating adds nothing.** There is one file per task, and a task that is claimed or approved already changes nothing in `todo.json` and records no event.

What remains: anybody at the laptop can press "Done", a script of the child's too, so a parent looks before approving. The child can keep the page busy, which stops only their own list. systemd holds the port. If the socket is down, the child could show a page of their own there; it gains them nothing, because this page never asks for a password. Keep it that way.

## Study tasks

A [study task](../reference/cli.md#study-tasks) is approved because another program says that the child has answered its questions and enough of them are right. With too few right, or with `--ask-parent`, it is only claimed. That program is the study app, on another machine.

**What holds:**

- **Only the right server is believed.** Its certificate is pinned: the bytes must be the same and the name must fit. The child can change where a name leads on a network they control, and gets a refused certificate for it. No redirect is followed and no proxy is used.
- **The answer is data.** It is read by a strict parser with limits on size, numbers and texts (`policy/study.py`). The step that talks to the network has no capabilities and can write only its own answer. The second step reads that again with the same parser. The answer cannot name a task, a day or an action.
- **Only for study tasks.** A task without a goal, such as the dishwasher, needs a parent's approval, always. A parent adds a study task, on the command line, the dashboard or in the app; the child's page can add nothing.
- **The goal is fixed.** Themes, share and whether a parent looks first are written down when a parent adds the task. The study app can only fill in the numbers.
- **A parent's "Send back" is final for the program.** It never claims or approves that task again.
- **No answer opens nothing.** The child can cut the connection or switch the Wi-Fi off. The task then stays as it is, and the time of the last numbers and a `study_fault` event show it.
- **The rest does not depend on it.** Lesson rules, Free time and a parent's approval never ask the study app.

**What it cannot prove:**

- **Who answered.** The study app has no logins. Anybody who can open it at home can answer as the child, and so can a script.
- **That the child knows it.** Two wrong answers close a question, and so does asking for the solution, so "all answered" can be reached by guessing. The least share of right answers (`--min-right`) is the only thing against that, and with few choices per question guessing twice gives a good share too. Doing the theme again does not help: only the first two tries of a question count, whatever round they were in. That rule is in the study app, which also shows the solutions. A solution that somebody else has seen, for example in another child's copy of the same theme, can still be passed on.
- **That the study app is honest.** Whoever controls its machine or its private key decides what it says.

The parent decided that a study task opens the day by itself all the same ([why](../design/decisions.md#2026-12-31--a-task-can-be-finished-in-the-study-app-and-opens-the-day-by-itself)). For a single task there is more: a higher `--min-right`, or `--ask-parent`, with which a parent sees how many were right, also at the first try, and decides. `--min-right 0` leaves nothing against guessing.

## Changing the code

- New periodic work belongs in a **system** unit running as root. Never add a user unit or anything that stays running in the child's session.
- New state goes in `state_dir()`, secured with `storage/perms.secure()`. Mark it `shared=True` only if the dashboard must read it.
- Anything read from the child's home or session is untrusted input: parse defensively, never follow symlinks as root, and prefer remembering facts over re-deriving them from files the child can delete.
- Never add a way for the monitored account to reach root-privileged control: no listener (socket, HTTP) for operator tools, and nobody but the parent's accounts in `familymon-admin`. The MCP server is stdio over SSH for that reason. There are exactly three exceptions. The [child's to-do list](#the-childs-to-do-list-page) can say that a task of today is done, which approves and opens nothing. The [study app](#study-tasks), which the child uses, can approve one kind of task, which only a parent can add, and not when the parent chose to look first. The third is the dashboard's button routes. `POST /routine` can request only `start` or `stop` of `school`, `free`, `bedtime` or `break` with an end time. `POST /extra` can request only, for today, 1 to 120 minutes of games (120 a day in all) or a closing time that is not earlier than the rules. `POST /games` can request only no games for the rest of today, or the end of that. `POST /youtube` can request only YouTube blocked, allowed or as usual for the rest of today. `POST /todo` can request only the approval of a task on today's to-do list, or that it is sent back. `POST /study` can request only a look at what the study app has, a preview, new tasks for weeks or themes that root's own list has, and that an unfinished study task is taken off. `POST /tasks` can request a preview, add an ordinary task, or take an unfinished task off. All these go through a file that root validates, and all refuse the laptop's own addresses. Do not widen any of the three (no new action, field or route that writes) without the parent's decision and a new entry in the decision log.
- If a tick can fail because of the child, record an event. Silence must never look like "nothing happened".
