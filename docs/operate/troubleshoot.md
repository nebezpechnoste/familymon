# Troubleshoot

For the agent, when something is wrong on a running install. Each entry gives the symptom, read-only checks first, then the fix. All pages: [docs index](../README.md). Routine checks: [verify-and-health.md](verify-and-health.md).

The [rules that are never optional](../../AGENTS.md#rules-that-are-never-optional) apply to every fix here. Run every `familymonctl` command with `sudo`: without it the command reads a separate dev directory and tells you nothing about the kid's laptop ([why](../reference/files-and-units.md#1-state-directory-resolution)).

## Quick triage

| Symptom | Go to |
|---|---|
| The kid was locked or logged out | [The kid was locked or logged out](#the-kid-was-locked-or-logged-out) |
| `enforce apply` exited 3 | [Kid kicked off by an hours change](#kid-kicked-off-by-an-hours-change) |
| A game is not drawing down game time | [Game time is not counted](#game-time-is-not-counted) |
| The dashboard asks about a "New program" | [Name an unknown program](configure-from-intent.md#name-an-unknown-program) |
| No game time left in the morning, though nothing was played today | [Yesterday's game time counts today](#yesterdays-game-time-counts-today) |
| `timekpra --getuserinfo` shows enabled flags as False | [Booleans misreported by timekpra](#booleans-misreported-by-timekpra) |
| An extension of allowed hours disappeared | [Grant reverted](#grant-reverted) |
| Bedtime and a grant do not go together | [Bedtime and grants](#bedtime-and-grants) |
| Behaviour looks like old code after an upgrade | [Stale code after upgrade](#stale-code-after-upgrade) |
| Heartbeat `stale` / `dead` / `never`, dashboard says "Capture stale" or "Capture DOWN" | [Heartbeat stale or DOWN](#heartbeat-stale-or-down) |
| Dashboard says "Capture DOWN while the session is active" | [Capture DOWN while the session is active](#capture-down-while-the-session-is-active) |
| Dashboard shows a red "capture(s) failed ... forged window-list attempt(s)" line, or `events` lists `capture_failed` / `capture_tamper` | [capture_failed and capture_tamper events](#capture_failed-and-capture_tamper-events) |
| The red line says "faked screen lock" or "window hidden from the taskbar", or `events` lists `fake_lock` / `hidden_window` | [fake_lock and hidden_window events](#fake_lock-and-hidden_window-events) |
| Dashboard says "Heartbeat watcher not running" | [Heartbeat watcher not running](#heartbeat-watcher-not-running) |
| Rows show `unknown` | [Captures shown as unknown](#captures-shown-as-unknown) |
| Timers listed but never fire after late login | [Timers not armed](#timers-not-armed) |
| `health` prints "DB was auto-recovered" or exits 4 | [DB was auto-recovered](#db-was-auto-recovered) |
| Familymon notifications do not pop up | [Notifications not popping up](#notifications-not-popping-up) |
| A blocked site is still open in a tab | [Blocked site still open in a tab](#blocked-site-still-open-in-a-tab) |
| Chrome is running but the extension is not | [Chrome without the extension](#chrome-without-the-extension) |
| The kid used another browser in a lesson | [Another browser used in a lesson](#another-browser-used-in-a-lesson) |
| A lesson is not blocked, or the block stays up outside lessons | `sudo familymonctl routine show`: a routine may be on by hand |
| The dashboard page does not open | [The page does not open](../dashboard/troubleshoot.md#the-page-does-not-open) |
| The browser warns that the connection is not private | [The browser says the connection is not private](../dashboard/troubleshoot.md#the-browser-says-the-connection-is-not-private) |
| The dashboard refuses the password | [The password is refused](../dashboard/troubleshoot.md#the-password-is-refused) |
| The dashboard answers 429 | [Too many wrong passwords](../dashboard/troubleshoot.md#too-many-wrong-passwords) |
| The dashboard shows no routine buttons | [There are no buttons](../dashboard/troubleshoot.md#there-are-no-buttons) |
| "The laptop did not pick the request up" or "The laptop is still working on it." | [The laptop did not pick the request up](../dashboard/troubleshoot.md#the-laptop-did-not-pick-the-request-up) |
| The dashboard shows an old state | [The page shows an old state](../dashboard/troubleshoot.md#the-page-shows-an-old-state) |
| The agent's MCP server will not start, or the `mcp__familymon__*` tools are missing | [MCP server does not start / tools missing](#mcp-server-does-not-start--tools-missing) |

## The kid was locked or logged out

Parent: the usual causes are a break that you switched on, bedtime (the normal hours, or switched on by hand: the dashboard then says so under [the notes on the day](../dashboard/README.md#read-the-day)), used-up daily time, or extra time that ran out. Ask your agent "why was the laptop locked at HH:MM?", or follow the steps below.

**What happened to the programs** depends on the lockout type (`sudo familymonctl enforce show kid`, line `lockout:`). `lock`, `suspend` and `suspendwake` leave programs running. `terminate`, `kill` and `shutdown` end them, and unsaved work is lost. A bedtime or a break switched on by hand always uses `lock`.

**Not a lockout:** used-up game time closes games, not the session (timekpr-next behaviour). A lesson block closes other browsers and listed apps, not the session.

**Diagnose (read-only).**

```bash
sudo familymonctl routine show                 # bedtime or a break by hand, now or earlier today
sudo familymonctl enforce show kid             # lockout type; today's allowed hours and limit=
sudo familymonctl events --kind routine_start --kind routine_stop --kind grant_hours \
  --kind policy_changed --kind policy_applied  # add --day YYYY-MM-DD for an earlier day
sudo familymonctl events --kind heartbeat      # the minute the session went from active to locked or none
sudo timekpra --getuserinfo kid                # timekpr's own count of time spent and left
```

`enforce show` shows the settings as they are now, not as they were at the time. Compare the time of the lockout with the events.

| Cause | How to tell | What to do |
|---|---|---|
| Allowed hours are over | The time is outside today's hours in `enforce show` (`07:00-21:59` allows up to 21:59). A `policy_applied` event shortly before means they were just changed: without `--force` the current minute stays allowed, but the end can move closer | A one-off: `enforce grant kid --until HH:MM`. A rule change: edit `policy.yaml`, then plan and apply |
| Daily time is used up | Today's `limit=` is not `unlimited`, the hour is inside the allowed hours, and timekpr shows no time left. familymon writes no event for this | `sudo familymonctl enforce grant kid --total-time 1h` adds time for today ([how](today.md#more-total-time-today)); `--until` and `--playtime` do not raise this limit |
| Bedtime or a break switched on by hand | `routine show` says `by hand: Bedtime ...` or `by hand: Break ...`, or lists it under today. The `routine_start` event has `source` `dashboard`, `cli` or `mcp` | It is the parent's decision. On their word: `sudo familymonctl routine stop` |
| A grant ended | A `grant_hours` event whose `end` is just before the lockout. `enforce grants` no longer lists it | A new grant, on the parent's word |
| A change applied with `--force` | A `policy_applied` event with `"forced": true` at that time (`--force`, or MCP `force=true`). `policy_changed` shows which keys changed | Restore the values, then plan and apply ([undo](verify-and-health.md#8-undo-reference)) |
| None of these | Inside the allowed hours, time left, no routine, no events | Probably not familymon: the desktop's own idle lock, sleep or lid, a log-out or restart. timekpr writes its own log (`/var/log/timekpr.log`, timekpr's file, not named in familymon's code) |

Suspend and lock lockouts are enforced only while the session is active (timekpr-next behaviour, observed with 0.5.10): a locked session is never suspended. To grant more time late at night, wake the screen without unlocking, grant, then unlock.

To give one more hour: [today.md](today.md#one-more-hour-tonight).

## Stale code after upgrade

**Symptom.** Behaviour matches the previous version after a package upgrade. Long-running units (capture supervisor, dashboard) keep old code in memory.

**Diagnose (read-only).** Compare when the unit last started with when the package was installed.

```bash
systemctl show familymon-capture.service -p ActiveEnterTimestamp
systemctl show familymon-dashboard.service -p ActiveEnterTimestamp
# installed version and install time
dpkg-query -W -f='${Version}\n' familymon
grep familymon /var/log/dpkg.log | tail -5
```

If `ActiveEnterTimestamp` is older than the install, the unit runs old code.

**Why.** The deb's postinst runs `daemon-reload`, enables the units and restarts `familymon-capture.service` and `familymon-dashboard.service`, with errors suppressed. It always exits 0. A unit skipped by its `ConditionPathExists` (no `policy.yaml`, no `dashboard.env`) is not running, so it is not stale. Timer-driven oneshots (classify, heartbeat, notify, enforce, chargeback, webblock) pick up new code on their next run.

**Fix.** Restart the stale unit, root.

```bash
sudo systemctl restart familymon-capture.service
sudo systemctl restart familymon-dashboard.service
```

**Safety.** Restarting the capture supervisor re-scans the Steam library and leaves a short capture gap, which `health` may report as a gap over 300 s only if it lasts that long.

**Undo.** Not applicable.

## Heartbeat stale or DOWN

**Symptom.** `sudo familymonctl heartbeat-once` exits non-zero, `familymon-heartbeat.service` shows failed, or the dashboard banner says "Capture stale" or "Capture DOWN".

What each status, exit code and banner means: [Heartbeat](verify-and-health.md#3-heartbeat).

**Diagnose (read-only).**

```bash
sudo familymonctl health                       # last capture age, largest gap 24h
systemctl status familymon-capture.service
journalctl -u familymon-capture.service -n 50 --no-pager
systemctl list-timers 'familymon-*'
sudo familymonctl events --kind heartbeat      # the recorded status and session per minute
```

Check these in order:

1. Is the kid logged in at all? `idle` / "Not logged in" is normal overnight: no session, nothing to capture. The supervisor skips the tick and records nothing. (`loginctl list-sessions`.)
2. Is the capture service active? `systemctl status familymon-capture.service`. If it shows "inactive (dead)" with a failed condition, `/var/lib/familymon/policy.yaml` does not exist: create it and `sudo systemctl restart familymon-capture.service`.
3. Is the kid's graphical session active and unlocked? Locked or inactive sessions still record window metadata but skip screenshots (`session_locked` / `session_inactive`), so captures continue.
4. Did the laptop sleep? `health` then warns that a gap over 5 minutes exists in the last 24h.
5. Is capture failing every tick while the session is open? See [capture_failed and capture_tamper events](#capture_failed-and-capture_tamper-events).

**Fix.** Start or restart the capture service. If it restarts and fails, read the journal. The unit has `Restart=always`, `RestartSec=10`.

```bash
sudo systemctl restart familymon-capture.service
```

## Capture DOWN while the session is active

**Symptom.** The dashboard says "Capture DOWN while the session is active" (or "Capture stale ... session is active"). The heartbeat is `dead` or `stale` and its `session` field is `active`. The kid is logged in and capture is not landing.

**Diagnose (read-only).** The kid cannot stop the supervisor (root system unit), so either it is broken or the kid is interfering with ticks.

```bash
systemctl status familymon-capture.service
journalctl -u familymon-capture.service -n 80 --no-pager
sudo familymonctl events --kind capture_failed --kind capture_tamper
loginctl list-sessions
```

1. Service not running or restarting: read the journal for the reason (missing `policy.yaml` or monitored user, crash). Fix and restart it.
2. Service running, `capture_failed` events every minute: the probe cannot get the KWin window list from the kid's session. Read the `error` field (see the next section).
3. A text-console login or a session that has no KWin (`session` not `active`, or a Wayland socket missing): nothing to capture, and the supervisor reports the session state, not a fault.
4. Neither events nor captures: the heartbeat timer or supervisor loop is wedged. `sudo systemctl restart familymon-capture.service`.

**Parent decides** what to do about a kid who is deliberately breaking capture. Report the events (times, counts) rather than speculating; a log-out, a KWin restart or a crash of the compositor also produces them.

## capture_failed and capture_tamper events

**Symptom.** The dashboard shows a red line such as "3 capture(s) failed while the session was open; 1 forged window-list attempt(s) rejected", or `sudo familymonctl events` lists these kinds.

```bash
sudo familymonctl events --day 2026-10-19 --kind capture_failed --kind capture_tamper
```

| Event | Data | Meaning |
|---|---|---|
| `capture_failed` | `error`, `session` | A tick ran while the kid had a session, but the probe failed or the KWin window list never arrived. No capture row and no screenshot were written for that tick |
| `capture_tamper` | `sink_rejected`, `session` | A window-list push to the sink was rejected: it came from the wrong D-Bus sender or carried the wrong nonce. Something other than KWin's own script tried to deliver a window list |

Common `capture_failed` errors:

| `error` | Likely cause |
|---|---|
| `no session bus` | The session ended between the logind check and the probe: log-out, usually harmless |
| `probe timed out after 45s` | KWin or the session was hung, or the probe was killed and restarted slowly |
| `probe exited N: ...` | The probe crashed or was killed. The last lines of its stderr follow; a repeated `Killed` or exit 137 at the same cadence suggests something is killing it |
| `could not start the probe: ...` | `setpriv` failed (user removed, or `setpriv` missing: it comes with util-linux) |
| `KWin window list unavailable` | KWin did not deliver the list: KWin restarting, the sink name held by another process, or an interfered script |

**Diagnose.** Establish facts first. A few scattered `capture_failed` events around log-out, suspend/resume, a KWin crash or a Plasma restart are noise. A sustained run (every minute for a long stretch while the session is `active`), or any `capture_tamper`, is worth the parent's attention. Check the timestamps against `loginctl` session history and `journalctl -b -u familymon-capture.service`.

**Fix.** There is nothing to repair for scattered events. For a persistent run: confirm KWin is running in the kid's session, then `sudo systemctl restart familymon-capture.service`. For `capture_tamper`: nothing prevents a same-user process from trying, and the sink rejected it, so no forged data was stored. Tell the parent; **the parent decides** how to respond. Never relax monitoring or add an exception because the kid asks. See [../develop/tamper-resistance.md](../develop/tamper-resistance.md).

## fake_lock and hidden_window events

**Symptom.** The dashboard's red line says "capture(s) with a faked screen lock" or "capture(s) with a window hidden from the taskbar".

```bash
sudo familymonctl events --day 2026-10-19 --kind fake_lock --kind hidden_window
```

| Event | Data | Meaning |
|---|---|---|
| `fake_lock` | `session` | The system was told that the screen is locked, but it was not. No ordinary program does this |
| `hidden_window` | `windows` or `count`, `session` | A window of some size was on screen but kept off the taskbar and the pager. `windows` names the programs; in personal time there is only a `count` |

One event is one capture, so about one minute. Nothing was lost: these captures are recorded and classified like any other, and count towards the limits.

**Diagnose.** A `fake_lock` that repeats is deliberate. A `hidden_window` need not be: some programs, above all Windows games, hide a window of theirs from the taskbar themselves. Look at the program in `windows`. For a browser or a game that normally has a taskbar button, look in the kid's System Settings under Window Management, Window Rules.

**Fix.** Nothing to repair. Tell the parent what was seen and for how long; **the parent decides** how to respond.

## Heartbeat watcher not running

**Symptom.** The dashboard banner says "Heartbeat watcher not running": the newest `heartbeat` event is more than 5 minutes old.

**Diagnose (read-only).**

```bash
systemctl list-timers 'familymon-heartbeat.*'
systemctl status familymon-heartbeat.service
journalctl -u familymon-heartbeat.service -n 30 --no-pager
sudo familymonctl events --kind heartbeat | tail -5
```

If the machine was just off or asleep, wait a few minutes. If `list-timers` shows the timer active with an empty NEXT column and a LAST from before the last boot, the timer never armed after boot: see [Timers not armed](#timers-not-armed). Otherwise the timer is disabled or the service is failing (a non-zero exit is expected for stale/dead and does not stop the timer). The kid cannot disable it, so this means a service problem or someone with root.

**Fix.** For a timer that never armed: `sudo systemctl start familymon-heartbeat.service` once; the timer counts from that run. For a disabled timer: `sudo systemctl enable --now familymon-heartbeat.timer`. Neither touches the kid's session.

## Captures shown as unknown

**Symptom.** Timeline rows or `health` category counts show `unknown`, or `health` shows a low `classified` percentage. Conflicts never show `unknown`.

**Diagnose (read-only).** Distinguish three cases.

1. **Not yet classified.** Rows without a classification show as `unknown` on the dashboard. The classify timer runs every 5 minutes (first run 2 min after the timer starts). Check:

   ```bash
   sudo familymonctl health          # "classified 24h" percentage
   systemctl list-timers familymon-classify.timer
   systemctl status familymon-classify.service
   ```

2. **Timer never armed** after a late login. See [Timers not armed](#timers-not-armed).
3. **Classified as `unknown` on purpose.** The heuristic found no signal (evidence "no signal from any visible window", confidence 0.1), or the classifier raised an error on that row (evidence starts `classifier error:`, confidence 0.0). Apps that exist only in user space (for example under `~/.local/share/applications`) classify as `unknown` because per-user `.desktop` files are forgeable and deliberately ignored.

**Fix.**

- Case 1 and 2: run classify as root. It is idempotent and only labels rows without a classification.

  ```bash
  sudo familymonctl classify
  ```

- To relabel history after a classification rule or list change:

  ```bash
  sudo familymonctl classify --redo
  ```

  `--redo` deletes classifications whose source is `heuristic`, `domain` or `game_process` and recomputes them. Other sources are kept. `--limit` is ignored with `--redo`. Relabelling rewrites history, so tell the parent first.

- Case 3: this is policy, not a bug. **Parent decides** whether to add a domain, brand or app mapping. Do not change rules from a single ambiguous sample. Show the parent the evidence text and the candidates, then edit the relevant config file (see [../reference/config.md](../reference/config.md)) and run `classify --redo`.

**Undo.** `classify --redo` is not reversible except by restoring the DB. Back up `captures.db` first if unsure.

## Timers not armed

**Symptom.** A timer exists but never fires. Captures stay unclassified, no heartbeat events appear, no notifications.

Two causes look the same, and the checks tell them apart:

1. **The timer never armed after boot.** It is `active` with an empty NEXT and a LAST from before the last boot, and its file uses `OnBootSec=`.
2. **Disabled or skipped.** The timer was disabled or removed by hand, or its service is skipped by a `ConditionPathExists` (no `/var/lib/familymon/policy.yaml`).

**Diagnose (read-only).**

```bash
systemctl list-timers --all 'familymon-*'     # NEXT column must not be empty
systemctl show familymon-heartbeat.timer -p ActiveEnterTimestamp,LastTriggerUSec,NextElapseUSecMonotonic
systemctl cat familymon-classify.timer        # OnBootSec= means an outdated unit file; check for drop-ins
```

**Fix.** Case 1: run the services once; each timer counts from that run. This reads and writes the database only and never touches the kid's session, so it is safe during a lesson or a call.

```bash
sudo systemctl start familymon-classify.service familymon-heartbeat.service
systemctl list-timers familymon-classify.timer familymon-heartbeat.timer   # NEXT now set
```

Then upgrade familymon so it does not recur at the next boot: the current timers use `OnActiveSec=`, counted from the timer's own start. A passed `OnBootSec=` point never fires when boot waited at the disk-passphrase prompt, and capture keeps running meanwhile.

Case 2:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now familymon-classify.timer familymon-heartbeat.timer familymon-notify.timer
sudo familymonctl classify        # catch up immediately
```

The package enables these on every install and upgrade, so a disabled timer means someone with root disabled it. Reinstalling the package (or running the `enable` above) restores it.

## DB was auto-recovered

**Symptom.** `familymonctl health` prints `! DB was auto-recovered: ...`, or exits 4 with "DB INTEGRITY: ... (automatic recovery failed)".

**How it works.** Every read-write DB open (capture, classify, heartbeat, `health`, `conflicts`) runs `PRAGMA quick_check(5)` first. The dashboard and `events` open the DB read-only and check and repair nothing. An error that does not mean damage, such as "locked", counts as ok. On damage familymon:

1. Builds a fresh DB from its own table definitions and copies every row it can still read, stepping over unreadable places. When nothing can be read, the fresh DB stays empty.
2. Records in it an event of kind `db_recovered` with `method`, `finding`, `damaged_backup` and `salvaged_tables`.
3. Renames the damaged file to `captures.db.corrupt-<YYYYmmdd-HHMMSS>`, together with its `-journal`, `-wal` and `-shm` siblings, and puts the fresh one in its place. The damaged file is never deleted.

Monitoring continues in every case.

**Diagnose (read-only).**

```bash
sudo familymonctl health                      # shows method, backup path, salvaged tables
sudo ls -l /var/lib/familymon/ | grep corrupt
```

Exit codes from `health`: 2 is a privacy violation (checked first), 4 is integrity not ok.

**Fix.**

- Exit 0 with the auto-recovered note: no action needed. Keep the `.corrupt-*` file until the parent is satisfied that the salvaged data is adequate. Nothing purges it.
- Exit 4: recovery failed to produce a healthy file. Check free disk space. Inspect the journal of the unit that opened the DB. Do not delete the `.corrupt-*` file.
- Exit 2 (privacy violation): a capture with a messaging window present has an un-redacted screenshot on disk. Treat as a bug. Stop and report to the parent. Do not open the screenshots to investigate. Identify affected rows by metadata only.

**Safety.** Recovery of rows depends on the damage. Salvaged tables are listed with row counts. The fresh-DB fallback loses history from the live file, though the damaged file remains on disk.

## Notifications not popping up

**Symptom.** Block-start notices, live lesson warnings, or "closed during lesson" notices do not appear.

**Diagnose (read-only).**

1. Desktop entry present? It sets the `desktop-entry` hint that lets Plasma treat familymon as a known app.

   ```bash
   ls -l /usr/share/applications/familymon.desktop     # NoDisplay=true
   ```

2. Is the notify timer armed, and is the kid logged in? The tick runs as root and delivers into the kid's session; with no session there is nothing to deliver to (`sudo familymonctl schedule notify-tick --test` prints "no session to notify").

   ```bash
   systemctl list-timers familymon-notify.timer
   journalctl -u familymon-notify.service -n 30 --no-pager
   ```

3. Does the schedule exist? `notify-tick` exits silently if there is no schedule file. `sudo familymonctl schedule show` prints it (read-only).
4. Is the block flagged `notify`? Only `notify: true` blocks get start notifications. Each fires at most once per day (`notified.json`). Live warnings fire only during a `school` block, once per cooldown (default 5 minutes) per lesson and category (`warned.json`).
5. Is Plasma configured to show popups only for apps with a desktop entry, or is Do Not Disturb on? Did the kid turn familymon's notifications off in Plasma settings? Notifications are advisory and the kid can mute them; monitoring and enforcement are unaffected. Check the Plasma notification history rather than taking a screenshot of the session.
6. All notices (block start, warnings, lesson close) are delivered with `runuser` on the user's bus at `/run/user/<uid>/bus`. If the bus is missing the notice is not delivered. A block-start notice or warning is marked done (`notified.json`, `warned.json`) only when it was delivered. A missed block-start notice is retried only within two minutes of the block's start; after that it is never shown.

**Fix.**

- Send a sample into the kid's session (warn them first), as root. Check the result in the notification history, never with a screenshot:

  ```bash
  sudo familymonctl schedule notify-tick --test
  ```

  This sends "Schedule notifications are working." and exits.
- If the sample appears but scheduled ones do not, the cause is schedule or watermark state, not delivery. Watermarks reset daily.
- If the sample does not appear, reinstall the package (restores the `.desktop` file), then check Plasma notification settings.

<a id="playtime-not-counting-a-game"></a>

## Game time is not counted

**Symptom.** The kid plays a game and PlayTime left does not decrease, or per-user PlayTime settings seem ignored.

**Diagnose (read-only).**

```bash
sudo familymonctl enforce show kid    # playtime enabled? activity masks listed?
sudo familymonctl enforce plan        # do live settings match policy.yaml?
grep -n 'PLAYTIME' /etc/timekpr/timekpr.conf
sudo timekpra --getuserinfo kid       # ACTUAL_PLAYTIME_LEFT_DAY: game time left today, in seconds
```

Check, in order:

1. **Global switches** (timekpr-next, observed with 0.5.10). PlayTime is inert until both are on in `/etc/timekpr/timekpr.conf`, section `[PLAYTIME]`:

   ```ini
   TIMEKPR_PLAYTIME_ENABLED = True
   TIMEKPR_PLAYTIME_ENHANCED_ACTIVITY_MONITOR_ENABLED = True
   ```

   The second one matches command lines, which Wine/Proton and Flatpak games need. Until both are on, the per-user enable is silently masked. Familymon never reads or writes this file. After editing it, `sudo systemctl restart timekpr`.
2. **`games.enabled: true`** in `policy.yaml`. When games are disabled, familymon writes PlayTime limits of 0 and no activities.
3. **Masks.** timekpr PlayTime masks are effectively full-match against the process path and cmdline. Masks must look like `.*something.*`. Familymon wraps bare `games.extra_masks` entries as `.*mask.*`. Steam game masks are generated from installed `appmanifest_*.acf` entries as `.*common.<installdir>.*`, covering native and Proton games. With 300 games or more there are two masks for all of Steam instead (`enforce games` lists the names).
4. **Flatpak apps** appear as their `bwrap` wrapper, so a mask on the app name may not match. Use a mask that matches the wrapper's command line, and verify against a real process listing. The bundled `policy_example.yaml` shows this shape for a Flatpak Roblox client: `.*bwrap.*sober.*[Roblox]` (the bracketed part is the activity description).
5. **Poll delay.** timekpr applies a play-time-left change on its next poll, about 3 s (timekpr-next behaviour, observed with 0.5.10; not defined in familymon's code). Read back after a few seconds.
6. **Browser games** are invisible to timekpr. They are billed by `enforce chargeback`, which needs `games.enabled` and `games.charge_browser_games` in `policy.yaml`. Preview with:

   ```bash
   sudo familymonctl enforce chargeback --dry-run
   ```

   Chargeback only bills today's captures classified `games` where `game_running` is false and the active window looks like a browser, up to 1800 s per run (default cap). `games.charge_browser_games_when` is `visible` (default, a game visible anywhere bills the minute) or `focused` (the focused window's own title must be a game). Any other value is an error. It depends on classify having run (see [Captures shown as unknown](#captures-shown-as-unknown)).

**Fix.**

- Turn the global switches on by hand (check 1), then restart timekpr.
- Fix masks or policy in `policy.yaml`, then preview and apply:

  ```bash
  sudo familymonctl enforce plan
  sudo familymonctl enforce apply
  ```

  `apply` writes only the delta. It refuses with exit 3 if the change would cut off an active session (see [Kicked off by an hours change](#kid-kicked-off-by-an-hours-change)).

**Parent decides** which games and masks count as play time.

## Yesterday's game time counts today

**Symptom.** The kid logs in and has less game time than the daily budget, or none, although nothing was played today.

**Cause.** timekpr-next 0.5.11 (read in its code and tried on copies of its files) starts a new day when the kid logs in, by the date in `/var/lib/timekpr/work/kid.time`. Asking it about a kid who is not logged in writes today's date there and resets the total time, but not the game time. The login then goes on with yesterday's game time. Before every question and change, familymon looks at that date and resets the game time itself if it is an older one. A `timekpra --getuserinfo kid` by hand, or timekpr's own admin window, before the first login of the day does not.

A restart is needed after the laptop's time zone was changed: `sudo systemctl restart timekpr.service`. Until then timekpr changes the day at the old midnight.

timekpr's own windows can show game time as *spent today* that was played on an earlier day: it has no command to reset that figure. It limits nothing. The time *left* is right.

**Fix.** Give the day its budget back, here 1h30 (5400 seconds); use the budget of that day:

```bash
sudo timekpra --setplaytimeleft kid = 5400
```

This sets the game time left, so take off what was played today. To look at the figures before the kid's first login, use `sudo familymonctl enforce show kid` first, or the dashboard.

## Booleans misreported by timekpra

**Symptom.** `timekpra --getuserinfo kid` prints every enabled boolean as `False`.

**Cause.** A CLI display bug in timekpr 0.5.10. The setting itself is fine.

**Diagnose / fix.** Do not trust the CLI for reads. Read live state over D-Bus through familymon:

```bash
sudo familymonctl enforce show kid
sudo familymonctl enforce plan
```

Familymon reads via D-Bus and writes via `timekpra`. Do not "fix" a setting because the CLI shows False.

## Grant reverted

**Symptom.** An extension of allowed hours was set and later disappeared, or an hours change was reverted within the hour.

**Cause.** The hourly `familymon-enforce.timer` reconciles live timekpr state back to `policy.yaml`. A raw `timekpra --setallowedhours` is persistent and not recorded, so the reconciler reverts it. Date-bound grants are folded into the desired state and expire on their own.

**Diagnose (read-only).**

```bash
sudo familymonctl enforce grants   # active grants (all users)
sudo familymonctl enforce plan     # what the reconciler would change
```

Note `enforce plan` may prune expired grants from `grants.json` as a side effect. A grant is active when `day == today` and now is at or before its `end`. A grant made for yesterday, or one past its end time, is gone. Grants only widen today's allowed hours.

**Fix.** Use a grant, never a raw `timekpra` call. The options are in [enforce grant](../reference/cli.md#enforce-grant).

```bash
sudo familymonctl enforce grant kid --until 22:30 --note "reason"
```

**Undo.** `sudo familymonctl enforce revoke kid` ([enforce revoke](../reference/cli.md#enforce-revoke)).

## Kid kicked off by an hours change

**Symptom.** `enforce apply` fails with exit 3 ("refusing to apply — it would cut off an active session"). That is a refusal, not a crash. For a lockout that already happened, see [The kid was locked or logged out](#the-kid-was-locked-or-logged-out).

**Cause.** Allowed-hours changes take effect immediately. If the new window excludes the current hour, timekpr applies the lockout type. The apply guard refuses when a user session exists and either no desired window covers now, or today's desired daily limit is lower than today's live limit. The window check is skipped when the live hours already exclude now and the change does not bring in a `terminate`, `kill` or `shutdown` lockout. The limit check is a conservative approximation and does not track time already spent. The guard counts all logind sessions for the user and assumes one session if `loginctl` fails.

**Diagnose (read-only).**

```bash
sudo familymonctl enforce plan      # prints "applying NOW would be unsafe" and reasons; exit 0
sudo familymonctl enforce show kid  # live lockout type, hours, limits
```

**Fix.**

- Prefer waiting for logout. The hourly timer retries after exit 3, and the unit shows failed until then.
- To widen hours for tonight, use `enforce grant` (it runs the live-session guard: if a pending policy change would cut the session, only today's widened window is applied and the rest is reported as deferred; if even that would not cover now, it refuses with exit 3 and stores nothing).
- `sudo familymonctl enforce apply --force` overrides the guard. **Parent decides.** **Safety:** this can end the kid's session immediately. Use only with the parent's explicit approval.
- Hour windows are inclusive whole hours: `{start: 7, end: 21}` allows 07:00 to 21:59.
- Hour changes are applied last in the change list because narrowing is the riskiest change.

**Undo.** Restore the previous values in `policy.yaml` and run `enforce plan` then `enforce apply`, or add a grant for today.

## Blocked site still open in a tab

**Symptom.** During a lesson a distraction site is still showing in an already-open tab.

**Cause.** Chrome's `URLBlocklist` policy only applies on navigation. Already-open tabs are handled by the force-installed extension, which redirects matching tabs to its own `blocked.html` page (it navigates the tab and does not close it). The extension sweeps on install, startup, managed-policy change, tab URL change, and once per minute. Chrome reloads the file a few seconds after it changes, so a capture in the first seconds of a lesson that still shows the tab is this delay, not a bypass; `web_block.lead_minutes` moves the block, and that delay, into the break before the lesson.

**Diagnose (read-only).**

```bash
sudo familymonctl enforce web-block --dry-run     # desired policy, block set, 'change needed'
cat /etc/opt/chrome/policies/managed/familymon.json
sudo familymonctl schedule show                   # is there a school block now? any break today?
```

In Chrome, `chrome://policy` shows loaded policies. Do not screenshot the kid's session.

Check:

1. Should the block be up now at all? A lesson, the lead window, the morning rule, a short break or school time switched on by hand raise it; schedule breaks and free time keep it down ([web_block](../reference/config.md#36-web_block)). Outside that the file has no `URLBlocklist` and the extension is `active: false`.
2. `web_block.enabled: true` in `policy.yaml`. Without it the policy file is removed.
3. Is the domain in the block set? It comes from `categories` and `extra_domains`, minus `allow_domains`. `video` is not blocked by default: streaming is flagged by live warnings, not blocked.
4. Some conferencing hosts are never blocked (same page).
5. Is the schedule imported? If the policy user's `schedule.yaml` is missing, there is nothing to block.
6. Is `familymon-webblock.timer` active? The package enables it; it ticks every minute. `systemctl is-active familymon-webblock.timer`.
7. Is the extension present and running? See next entry. Incognito or guest windows are covered by `block_private`, not by the extension.

**Fix.** Re-enable the timer if someone with root disabled it, and run one tick (root):

```bash
sudo systemctl enable --now familymon-webblock.timer
sudo familymonctl enforce web-block        # one tick now
```

A tab on a domain missing from the list is a policy question. **Parent decides** whether to add it to `extra_domains`.

## Chrome without the extension

**Symptom.** URL blocking applies to new navigations but open tabs stay, or `chrome://extensions` lacks "familymon lesson block".

**Diagnose (read-only).**

```bash
ls -l /usr/share/familymon/chrome-extension/      # familymon.crx update.xml id version
sudo familymonctl enforce web-block --dry-run     # prints the extension description
ps -o args= -u kid | grep -i -- --disable-extensions
```

- If the directory is incomplete, the dry run says the extension is "not packaged" and no force-install entry is written.
- Chrome started with `--disable-extensions` runs without the extension. During a lesson the sweep closes such a Chrome (rule "chrome (extensions disabled)").
- Chrome fetches the extension through `file://` URLs from `update.xml`. A new build must have a higher version or Chrome keeps the old one. A lost signing key only changes the extension id.
- The extension requires Chrome 120 or later.

**Fix.** Reinstall the package so the extension files are present, then run a web-block tick (root). If a Chrome with `--disable-extensions` is open during a lesson, the next tick closes it (SIGTERM, then SIGKILL after 3 s) and notifies the kid.

**Safety.** The sweep kills processes of the policy user. It refuses uid 0 and requires root. Never run it on a dev machine against your own user.

## Another browser used in a lesson

**Symptom.** The kid opens Firefox, Brave, or similar during a lesson, or you want to confirm what would be closed.

**Behaviour.** With `web_block.forbid_other_browsers` (default true), non-Chrome browsers, matched by exe path component or Flatpak id, are closed during a lesson. Matching is by path component equal to the name, or starting with `name-`, `name.` or `name_`. It is not substring, so "zenity" is not "zen". Only Chrome is governed by policy. `forbid_apps` masks (full-match, case-insensitive, against `"<exe> <cmdline>"`) extend the list. Closing happens only while a school block is in progress.

**Diagnose (read-only).**

```bash
sudo familymonctl enforce web-block --dry-run     # "forbidden apps running now (closed only during a lesson)"
```

The dry run scans processes read-only and kills nothing.

**Check.**

- Not closed outside a lesson: expected.
- Not closed during a lesson: is `web_block.enabled` true, `forbid_other_browsers` true, and `familymon-webblock.timer` active (`systemctl status familymon-webblock.timer`)? Is the browser in the built-in list? If not, add a `forbid_apps` mask. **Parent decides.**
- Look for a `lesson_close` event (`sudo familymonctl events --kind lesson_close`). It records user, subject, apps, pids and which needed SIGKILL.
- If the kid says they received no notice, see [Notifications not popping up](#notifications-not-popping-up). A missing bus at `/run/user/<uid>/bus` makes the notice silent.

**Fix.** Tick manually with `sudo familymonctl enforce web-block`. A dry run never kills anything. A non-root real run fails with "cannot write ... run as root" when the policy file needs changing, or with "closing processes needs root" when it would close processes.

## Dashboard unreachable

See [The page does not open](../dashboard/troubleshoot.md#the-page-does-not-open).

## Routine button not picked up

See [The laptop did not pick the request up](../dashboard/troubleshoot.md#the-laptop-did-not-pick-the-request-up).

## Routine button refused or 429

See [There are no buttons](../dashboard/troubleshoot.md#there-are-no-buttons) and [Too many wrong passwords](../dashboard/troubleshoot.md#too-many-wrong-passwords).

## Bedtime and grants

A grant of hours, also from the dashboard's **Keep open**, cannot be combined with a bedtime or a break switched on by hand: `enforce grant --until` answers `bedtime was switched on by hand; stop that first (routine stop)` from the moment the bedtime is started until it ends. Stop it, then grant. A playtime grant is not affected, and grants made earlier stay: the bedtime cuts them too while it holds.

The guard does not refuse a change only because the current time is outside the allowed hours when the live hours already exclude it, so `enforce apply` and the hourly reconciler keep converging during a bedtime and the night after it. The exception: a policy `lockout` of `terminate`, `kill` or `shutdown` waits (exit 3) until the current time is allowed again, so it is restored in the morning.

## MCP server does not start / tools missing

**Symptom.** The agent reports the familymon MCP server as failed or disconnected, or the `mcp__familymon__*` tools do not appear.

**Diagnose (read-only).** From the parent's machine, start the server with stdin closed: it exits 0 at once when SSH, sudo and the command all resolve. (`sudo -n familymonctl mcp --help` is denied: the sudoers rule names the arguments, so sudo allows exactly `familymonctl mcp`.)

```bash
ssh kid-laptop sudo -n familymonctl mcp </dev/null; echo "exit=$?"
```

Check:

1. **`sudo: a password is required`.** The parent's account is not in the `familymon-admin` group yet, or the SSH session predates `usermod` (group membership applies at the next login). On the laptop: `id parent`; add with `sudo usermod -aG familymon-admin parent`, then open a new SSH session. The group and `/etc/sudoers.d/familymon-mcp` ship with the deb (see [setup on the laptop](../reference/mcp.md#2-setup-on-the-laptop)).
2. **"the MCP server needs the 'mcp' extra".** This is a dev checkout installed without the optional extra. The deb bundles it. In a checkout use `uv run --extra mcp familymonctl mcp` (see [../develop/testing-and-shipping.md](../develop/testing-and-shipping.md)).
3. **Reading the server's log.** The server logs to stderr, never stdout, because stdout carries the protocol. The client usually shows or captures stderr; do not add prints to stdout when debugging.
4. **Tools missing after registering.** Restart the agent session; tools load at session start. Registration command: `claude mcp add --scope user familymon -- ssh kid-laptop sudo -n familymonctl mcp`.

**Fix.** Correct the group membership or install the package, then start a new session. Safety: never put the monitored account in `familymon-admin`.
