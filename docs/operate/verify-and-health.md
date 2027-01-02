# Verify changes and read health

For the agent: prove that a change took effect, and read health, heartbeat and events. All pages: [docs index](../README.md). When something is wrong: [troubleshoot.md](troubleshoot.md).

Preview, apply and read back as separate steps. The other [rules that are never optional](../../AGENTS.md#rules-that-are-never-optional) apply too.

## 1. Which DB am I looking at

There is one, `/var/lib/familymon/captures.db`, with captures, classifications and all events. Run every command with `sudo`:

```bash
sudo familymonctl health
```

Without `sudo` the command reads a separate dev directory: do not take that as the kid's capture health ([state directory](../reference/files-and-units.md#1-state-directory-resolution)).

## 2. `familymonctl health`

Run it before and after every change. `--json` gives the same facts as data.

It is not strictly read-only: `health`, `conflicts` and every other command that opens the DB read-write can create files, fix their permissions and repair a damaged DB ([DB was auto-recovered](troubleshoot.md#db-was-auto-recovered)). `events` and the dashboard open it read-only.

Output lines: as of, total captures, last 1h and 24h, last capture age, largest gap 24h, classified 24h, dedup 24h (`n/a` when no captures were eligible, for example locked or idle), messaging full-skips 24h, screenshots (files and MB), categories 24h, heartbeat (status and session).

Exit codes:

| Exit | Meaning | Action |
|---|---|---|
| 0 | No privacy violation, DB integrity ok | Read soft warnings anyway |
| 2 | PRIVACY VIOLATION: a capture with a messaging window present has an un-redacted screenshot on disk (counted over all time) | Stop. Do not ship. Investigate redaction; see [troubleshoot.md](troubleshoot.md) |
| 4 | DB integrity not ok even after automatic recovery | Stop. See [DB was auto-recovered](troubleshoot.md#db-was-auto-recovered) |

Exit 1 and 3 are not set by `health`. The privacy check comes first: with exit 2 a damaged DB is not reported, so run `health` again after you have fixed the violation.

Soft warnings (printed, exit stays 0):

| Warning | Trigger | Likely meaning |
|---|---|---|
| capture is stale | last capture older than 180 s | Capture supervisor stopped or failing, laptop asleep until just now, or user logged out |
| gap over 5 min in 24h | largest gap over 300 s | Crash or laptop sleep; check the journal |
| messaging full-skips high | over 10% of 24h captures | Either chats are often foregrounded, or a messaging window has unmappable geometry, so the whole screenshot was skipped. Capture rows and classification are unaffected |
| DB was auto-recovered | a `db_recovered` event exists | [DB was auto-recovered](troubleshoot.md#db-was-auto-recovered) |

Note: a locked or inactive session still records window metadata but skips the screenshot (`session_locked`, `session_inactive`), and classifies as `idle`. A stale warning at night is expected.

## 3. Heartbeat

```bash
sudo familymonctl heartbeat-once      # writes one event
```

It also asks logind whether the monitored user has a graphical session, and records that as `session` (`active`, `locked`, `inactive`, `none`, `unknown`) in the event.

| Status | Meaning | Exit | Dashboard banner |
|---|---|---|---|
| `ok` | last capture under 180 s ago | 0 | "Capture: OK" |
| `idle` | the user has no graphical session (`none`) and no fresh capture: nobody to capture, not a fault | 0 | "Not logged in" |
| `stale` | last capture 180 s to under 600 s ago | 1 | "Capture stale" |
| `dead` | 600 s or more | 2 | "Capture DOWN", followed by "while the session is active" (or locked, and so on) when the session is known |
| `never` | no captures | 3 | "No captures yet" |
| `watcher_down` | newest heartbeat event older than 5 min: the watcher timer is not running | `heartbeat-once` never prints it | "Heartbeat watcher not running" |

The banner and `health` read the newest heartbeat event. If there is none at all (a dev run, or the timer has never run), they use the age of the last capture instead, so "Capture: OK" does not prove that the watcher runs.

The 1-minute root timer runs it. A non-zero exit marks the unit failed on purpose. Stale or dead while the session is `active` is the signal that capture is broken or being interfered with ([Heartbeat stale or DOWN](troubleshoot.md#heartbeat-stale-or-down)). The kid cannot stop the watcher; a gap in `heartbeat` events means the timer was disabled, the machine was off, or something is wrong with the service.

## 4. Service and timer status

Every unit is a system unit:

```bash
systemctl status familymon-capture.service
systemctl list-timers 'familymon-*'
systemctl show familymon-capture.service -p ActiveEnterTimestamp -p ActiveState
journalctl -u familymon-capture.service --since '-30min'
systemctl status familymon-enforce.service familymon-webblock.service familymon-chargeback.service
journalctl -u familymon-enforce.service --since '-2h'
```

Stale code after an upgrade: [troubleshoot.md](troubleshoot.md#stale-code-after-upgrade).

Interpreting units:
- `familymon-enforce.service` exit 3 and "failed" means the apply guard refused, not that it crashed ([why](troubleshoot.md#kid-kicked-off-by-an-hours-change)).
- With no `policy.yaml`, the capture, notify, enforce, chargeback, webblock and retention units are skipped by their `ConditionPathExists` (shown as inactive, not failed). With no `/etc/familymon/dashboard.env` the dashboard is skipped the same way.
- The capture supervisor records nothing while the kid has no graphical session. A capture gap after an unclean shutdown self-heals on the next login. Rows classified late appear as `unknown` until the classify timer (every 5 min) or `sudo familymonctl classify` runs. After a classification policy change use [`classify --redo`](../reference/cli.md#classify).

## 5. Events in the DB

Every event kind and its data: [event kinds](../reference/files-and-units.md#5-event-kinds).

Read them with the CLI (read-only; heartbeats are left out unless you ask):

```bash
sudo familymonctl events                                     # today
sudo familymonctl events --day 2026-10-19
sudo familymonctl events --kind capture_failed --kind capture_tamper
sudo familymonctl events --kind heartbeat --day 2026-10-19
```

Or query the DB directly, read-only (SQLite `mode=ro`):

```bash
sudo sqlite3 -readonly /var/lib/familymon/captures.db \
  "select at, kind, data from event order by id desc limit 20;"
```

Do not write to the DB by hand. Reading it exposes the kid's activity: do it only when needed.

A damaged DB repairs itself on the next read-write open: [DB was auto-recovered](troubleshoot.md#db-was-auto-recovered).

## 6. Verify each kind of change

### Policy (`/var/lib/familymon/policy.yaml`: hours, limits, lockout, games)

```bash
sudo familymonctl enforce plan                 # preview: live vs desired, no writes
sudo familymonctl enforce apply                # root; minimal diff
sleep 5
sudo familymonctl enforce show kid             # read back live state over D-Bus
sudo familymonctl enforce plan                 # must print "live state matches policy"
```

- The same facts as data: `sudo familymonctl enforce plan --json` (MCP tool `enforce_plan`). Prefer it when the agent must compare values rather than read text.
- `plan` exits 0 even when applying would be unsafe. It prints "!! applying NOW would be unsafe". `apply` then exits 3 unless `--force`.
- Safety: the guard refuses a change that could cut off a live session ([enforce apply](../reference/cli.md#enforce-apply)). Do not use `--force` to get around it without the parent's decision. Prefer waiting for logout.
- Read back after a few seconds, not immediately: timekpr applies a play-time-left change on its next poll, about 3 s (timekpr-next behaviour, observed with 0.5.10).
- Use `enforce show` for booleans ([why](troubleshoot.md#booleans-misreported-by-timekpra)). If game limits are set but nothing happens, see [Game time is not counted](troubleshoot.md#game-time-is-not-counted).

### Personal time (`personal_time` in `policy.yaml`)

```bash
sudo familymonctl personal-time                # today's window, in effect now or not, hidden counts
sudo journalctl -u familymon-capture.service --since "1 hour ago" | grep "personal time"
```

- The command must print the window you intended (`20:00–22:00 (ends at the bedtime lock)`); `none` or an "unusable" error means a typo, and monitoring continues in full.
- Inside the window, new capture rows have `personal_time` set and no screenshot: `hidden captures on <day>` grows by about one per minute while the kid is logged in, and `health` shows no new screenshot files for the period.
- The dashboard shows a "Personal time HH:MM–HH:MM" note, category pills with a grey "personal time" tag and no titles for the span. Categories still add up in "Time by category".
- The kid saw one "Personal time" notification (Plasma's notification history, never a raw screenshot). `sudo cat /var/lib/familymon/personal_time_notified.json` holds today's date once it was delivered.
- The journal line `personal time until 22:00: no screenshots` appears at the first tick inside the window and `personal time over: screenshots resume` at the first tick after it.

### One-off extensions (grants)

```bash
sudo familymonctl enforce grant kid --until 21:30 --note "reason"
sudo familymonctl enforce grants
sudo familymonctl enforce show kid
```

Verify that a `grant_hours` event exists and the window shows in `enforce show`. Always use `enforce grant`, never raw `timekpra --setallowedhours`: the raw change is persistent and the hourly reconciler reverts it. `enforce revoke kid` drops today's hour grants and will not narrow timekpr while it would cut an active session (it says so; exit 0).

### Manual routines

```bash
sudo familymonctl routine show                                  # what applies now, and why
sudo familymonctl events --kind routine_start --kind routine_stop --kind web_block
```

- `school` and `free`: `enforce web-block --dry-run` says "school time switched on by hand" or "free time switched on by hand", and `change needed: no` once the tick has run. A switch starts a tick at once.
- `bedtime`: `sudo familymonctl enforce show kid` lacks the cut span in today's allowed hours and shows lockout `lock`. After `routine stop` both are back. After a bedtime that ran out, the lockout returns to the policy's value at the next hourly reconcile, also during the night; a `terminate`, `kill` or `shutdown` lockout waits until the current time is allowed again.
- `break`: the same. Before the lock today's hours end at its start; from the next minute tick on they begin again at its end. While it lasts, `systemctl is-active familymon-awake.service` says `active` and `systemd-inhibit --list` names `familymon` with `sleep:handle-lid-switch`. Within a minute or so after the end the hours and the lockout are back (a `terminate`, `kill` or `shutdown` lockout waits as above), and the unit is gone. When the break ran into the end of the allowed hours, the laptop stays locked and on until the morning.
- The kid gets a desktop notice at start and at stop. Confirm through Plasma's notification history, never a screenshot.
- Dashboard buttons that do nothing: [The laptop did not pick the request up](../dashboard/troubleshoot.md#the-laptop-did-not-pick-the-request-up).

### Web blocking

```bash
sudo familymonctl enforce web-block --dry-run     # prints desired Chrome policy and "change needed: yes|no"
```

The dry run writes nothing and kills nothing, but it scans processes read-only. What to look for in it:
- `open-tab closer:` says whether this build ships the extension.
- In a break shorter than `min_break_minutes` the text is `short break, lesson starts at HH:MM`.
- To see the lesson state outside a lesson, add `--schedule FILE` with a copy of the timetable that has a lesson now. Keep `--dry-run`: a real run would apply that copy.

After the timer or a real run:
- `cat /etc/opt/chrome/policies/managed/familymon.json` shows the base keys. `URLBlocklist` appears only while a school block is in progress, within `web_block.lead_minutes` before one, while the `web_block.morning` rule holds, or while school time is switched on by hand. Free time switched on by hand removes it in all these cases. It is the file Chrome reads. Chrome's `chrome://policy` page shows what Chrome actually loaded.
- A `web_block` event is written when the file changes. A `lesson_close` event is written when processes are closed.
- Incognito and guest follow `web_block.block_private`.
- URLBlocklist only bites on navigation. Open tabs depend on the extension. If the extension seems inactive, check `familymon.crx`, `update.xml`, `id` and `version` exist under `/usr/share/familymon/chrome-extension/`.
- Prerequisite: `web_block.enabled: true` and a schedule (`sudo familymonctl schedule show`). A typo in a top-level key of `policy.yaml` is silently ignored and leaves web blocking disabled, so confirm the dry run shows the config you expect.

### Chargeback

```bash
sudo familymonctl enforce chargeback --dry-run
```

It reports uncharged browser-game captures and today's charged total. The real run is capped at 1800 s per tick and writes a `playtime_chargeback` event.

### Schedule and conflicts

```bash
sudo familymonctl schedule show
sudo familymonctl conflicts            # optionally --day YYYY-MM-DD
```

`schedule show` and `conflicts` print a "no schedule" message with exit 0 when none exists. That is not a success signal. `schedule import` and `refresh` keep the previous file as `schedule.yaml.prev`. After editing `/etc/familymon/schedule_extras.yaml`, run `sudo familymonctl schedule refresh`, since edits alone are not picked up. Quote every `HH:MM`.

### Classification and capture YAML (apps, games, messaging, domains, brands)

- `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml`, `title_categories.yaml`: the package does not install these under `/etc/familymon/`; the bundled copies are used unless you place an override there. Overrides are read on each `classify` run (both files) and each web-block tick (`domains_starter.yaml` only). Run `classify --redo` for history, then compare `health` category counts.
- `messaging_apps.yaml`, `game_apps.yaml`: the messaging list is built when each capture probe starts its backend (so it applies on the next tick); the game library is scanned when the supervisor starts and every 30 minutes. Restart `familymon-capture.service` (`sudo systemctl restart ...`) to apply a game list change at once.
- Policy change versus bug: before changing a category rule, list the affected captures, show the parent examples, and state which rule matched (the `evidence_text` column). Do not edit rules from one data point.

### Notifications

`sudo familymonctl schedule notify-tick --test` sends one real popup into the kid's session (warn the kid); it prints "no session to notify" when nobody is logged in. A block-start popup or warning is marked done only when delivery succeeded. A missed block-start popup is retried only within two minutes of the block's start; after that it is never shown. Confirm through Plasma's notification history or D-Bus state, never a screenshot. Block-start popups fire once per day per block (`notified.json`). Warnings repeat at most every 5 minutes per lesson and category (`warned.json`).

### Dashboard

The checks, with `curl`: [Check that it works](../dashboard/setup.md#check-that-it-works). What the banner and the red line say: [Read the day](../dashboard/README.md#read-the-day). Problems: [Dashboard problems](../dashboard/troubleshoot.md).

### Package upgrade

Check `dpkg -s familymon`, then [that no unit runs old code](troubleshoot.md#stale-code-after-upgrade), then `sudo familymonctl health`.

## 7. Checklist for every change

When the MCP server is connected, its tools count as the same steps: `health`, `enforce_plan`, `enforce_apply`, `enforce_show`, `events` and the rest run the same operations as the commands named here. See [../reference/mcp.md](../reference/mcp.md).

Before:
1. `sudo familymonctl health`: exit 0, no unexplained warnings. Record the numbers. Do not apply updates onto an unhealthy capture pipeline.
2. Status of capture and timers (section 4). Capture must be running continuously.
3. Is the kid logged in? (`loginctl list-sessions`.) If yes, expect the apply guard to matter and avoid anything that narrows today's window.
4. State the change as BUG fix or POLICY choice. For policy, get the parent's decision first.
5. Preview: `enforce plan`, `enforce web-block --dry-run`, `enforce chargeback --dry-run`. Commands without a preview (`schedule import`, `schedule refresh`, `enforce grant`, `enforce revoke`): note the current state first (`schedule show`, `enforce show kid`). The two schedule commands keep one previous file, `schedule.yaml.prev`.
6. If code or tests are involved: see [testing and shipping](../develop/testing-and-shipping.md).

After:
1. Read back (section 6) after waiting about 5 s for timekpr.
2. Confirm the matching event exists, if the command writes one (section 5).
3. `sudo familymonctl health` again: still exit 0, capture not stale, no new `db_recovered`, classification percentage not dropped.
4. Check `systemctl list-timers 'familymon-*'` and failed units: `systemctl --failed`. Check `sudo familymonctl events` for new `capture_failed` or `capture_tamper` rows.
5. Record what changed and how to undo it for the parent.

## 8. Undo reference

Parent: undo a change for today as described in [Change something for today](today.md), and a change of the rules with the undo step in [Change the rules](configure-from-intent.md#change-the-rules).

Every `.prev` copy is one level deep.

| Change | MCP tool | Undo |
|---|---|---|
| `enforce apply` | `enforce_apply` | Restore `policy.yaml`, then `enforce plan` and `enforce apply` |
| `policy set` | `policy_set` | `/var/lib/familymon/policy.yaml.prev` holds the previous file: `sudo familymonctl policy set /var/lib/familymon/policy.yaml.prev`, then `enforce plan` and `enforce apply` if enforced keys changed. Over MCP, read the `.prev` file (`sudo cat` over SSH) and send it with `policy_set` |
| `config set` | `config_set` | `/etc/familymon/<name>.prev` holds the previous override: `sudo familymonctl config set <name> /etc/familymon/<name>.prev`. Over MCP, read the `.prev` file (`cat` over SSH) and send it with `config_set`. No `.prev` means there was no override before: delete the override by hand to fall back to the bundled file |
| `enforce grant` (hours) | `grant` | `sudo familymonctl enforce revoke kid` (`grant_revoke`). It drops all of today's hour grants. Grants also expire on their own |
| `enforce grant --playtime` or `--total-time` | `grant` | No revoke command: it is a one-off adjustment of timekpr's time-left counter |
| `routine start` | `routine_start` | `sudo familymonctl routine stop` goes back to the schedule. It does not bring back the routine that was replaced: start that again. Routines also end by themselves |
| `schedule import` or `refresh` | `schedule_import`, `schedule_refresh` | Copy `/var/lib/familymon/schedule.yaml.prev` back over `schedule.yaml` by hand (root), or re-import the previous export |
| `enforce games --forget` | `games_forget` | Copy `/var/lib/familymon/known_games.json.prev` back by hand (root). A game still installed is remembered again at the next scan anyway (within 30 minutes) |
| `programs mark`, `programs forget` | `program_mark`, `program_forget` | `programs forget FILE`, or `programs mark` again with the other answer; for a game then `enforce plan` and `enforce apply`. `/var/lib/familymon/programs.yaml.prev` holds the answers before the last change |
| Web block | - | Set `web_block.enabled: false`. The next tick deletes `/etc/opt/chrome/policies/managed/familymon.json` |
| `classify --redo` | - | Not reversible except by changing rules and running `--redo` again. VLM and bootstrap labels are kept |
| Starting a timer | - | `sudo systemctl disable --now <timer>` (the package re-enables it on the next upgrade) |
