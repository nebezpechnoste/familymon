# Concepts

How familymon works and why, for anyone who needs the mental model before touching it. All pages: [docs/README.md](README.md).

## 1. The idea: monitor and react

Familymon is local-first monitoring plus enforcement for a Linux/KDE (Wayland) laptop. It has two halves.

- **Monitor (reactive, logged).** A root supervisor follows the kid's graphical session, records which windows are open, takes a screenshot with messaging windows blacked out, and classifies each sample into one category. The parent reads the result in a local dashboard, the [Android app](../android/README.md) or the CLI. A [relay that the parent connects](reference/relay.md) can also read a small day report.
- **Enforce (preventive).** Time and per-app limits are delegated to timekpr-next. Web blocking during lessons is delegated to Chrome managed policy, a force-installed extension and a process sweep. Familymon only computes the desired state and pushes it; it does not build its own session or time enforcement.

The two halves connect through the schedule: the schedule says when a lesson is in progress, and the lesson is what turns "the kid has a game open" from a log line into a conflict, a warning or a block.

Monitoring is disclosed to the kid. It is not covert.

## 2. Actors

| Actor | Role | Authority |
|---|---|---|
| Parent | Owns policy. Chooses categories, limits, schedule, which domains are blocked. | Decides every policy question. |
| Kid (`kid`) | The monitored user. Uses `kid-laptop` normally. | Controls nothing that disables monitoring (see section 8). |
| Agent | An AI coding/ops agent (for example Claude Code) acting for the parent: installs, configures from intent, verifies health, troubleshoots. | Executes the parent's decisions. Establishes facts, fixes bugs, presents policy trade-offs. Never invents policy. |

### Agent working rules

They are in [AGENTS.md, "Rules that are never optional"](../AGENTS.md#rules-that-are-never-optional).

## 3. The pipeline

```
capture ──► classify ──► schedule ──► conflicts ──► warnings / enforcement
 (root)      (root)       (data)       (report)       (root)
```

| Stage | What it does | Runs as | Cadence |
|---|---|---|---|
| Capture | Root supervisor follows the kid's session and, per tick, runs a short-lived `capture-probe` as the kid that enumerates windows via KWin, screenshots via `spectacle` and redacts messaging windows. Root then does game detection, pHash dedup and writes a `Capture` row | root, system unit `familymon-capture.service` running `capture-supervise` | every minute by default (`FAMILYMON_INTERVAL`) |
| Classify | Give each unclassified capture exactly one category (heuristics only) | root, `familymon-classify.timer` running `classify` | every 5 minutes |
| Schedule | Weekly blocks (lessons and extras) plus date-range breaks, stored in `schedule.yaml` | data file, imported or hand-written | re-read by every consumer on every run |
| Conflicts | A `school` block overlapping a distraction capture becomes a conflict episode | CLI `conflicts` and the dashboard, same function | on demand |
| Live warnings | Notification to the kid during a lesson when a distraction is seen. Runs as root and delivers into the kid's session; a notice counts as done only if it was delivered | root, `familymon-notify.timer` running `schedule notify-tick` | every 1 min |
| Enforcement | timekpr limits, Chrome policy, extension, process sweep, play-time chargeback | root, system units `familymon-enforce`, `familymon-webblock`, `familymon-chargeback` | see section 6 |

A heartbeat unit (`familymon-heartbeat.timer`, root, every minute) records whether capture is fresh and whether the kid has a graphical session ([heartbeat](operate/verify-and-health.md#3-heartbeat)). [`familymonctl health`](operate/verify-and-health.md#2-familymonctl-health) reports on the whole pipeline.

### 3.1 Capture details that matter conceptually

- If the kid has no graphical session (logged out, text console), the tick is skipped and nothing is recorded; the heartbeat reads that as `idle`, not as a fault.
- Each tick takes window metadata first, then the screenshot. A `Capture` row is written whenever the window list arrived. The PNG is kept only if it is visually novel: a perceptual-hash ring buffer (8 hashes, Hamming threshold 4) marks near-duplicates `same_as_prev` and skips saving the file. Dedup keys on visual novelty, not on "same active window".
- The only capture backend is `kwin_wayland`. Per tick the supervisor writes a KWin script that carries a random nonce, the probe loads it into KWin, and KWin pushes window data back over the session bus. The sink accepts the push only from KWin's own bus connection with the right nonce; anything else is rejected and logged as `capture_tamper`. The script is unloaded after the tick. Screenshots use `spectacle` because KWin's own screenshot D-Bus interface rejects unauthorized callers, and because `spectacle` run by root itself cannot reach the kid's KWin; that is why the probe runs as the kid.
- If the window list does not arrive, no screenshot is taken (skip reason `window_list_unavailable`), because redaction needs the window geometry. If the probe fails while a session exists, the tick records a `capture_failed` event instead of a capture.
- If the session is locked or inactive (checked through logind, on the seated graphical session only), window metadata is still recorded and the screenshot is skipped with reason `session_locked` or `session_inactive`. A lock counts only when KWin confirms it, because the kid can set logind's flag; otherwise the tick is recorded in full and logged as `fake_lock`. Any logind error fails open: capture continues.
- Plasma's own windows (desktop, panels, popups) are left out of the window list. Another window that is kept off the taskbar and the pager stays in it and is logged as `hidden_window`.
- Messaging windows are redacted before anything is written (section 8).
- The game library is scanned at supervisor start and re-scanned every 30 minutes, so a game installed mid-session counts without a restart. Games seen installed are remembered in `known_games.json`, so hiding a game's files does not remove its PlayTime mask (`familymonctl enforce games`).
- For every window root looks up the file that its process runs, and who owns it. What belongs to root is installed; known games and the parent's answers are known; any other program is *unrecognised*, and after five minutes on screen in a day the parent is asked ([8.3](#83-trust-resistant-signals)).
- Capture does not read the schedule.

### 3.2 DB self-healing

A damaged database is moved aside (never deleted), recovery is attempted, monitoring continues and a `db_recovered` event is recorded. The steps and what to do are in [DB was auto-recovered](operate/troubleshoot.md#db-was-auto-recovered).

### 3.3 Unclassified rows

Captures that the classifier has not reached have no classification row; the dashboard shows them as `unknown`, and `familymonctl conflicts` and chargeback ignore them (both join on classification rows). If many rows are `unknown` after an outage, run `sudo familymonctl classify` and, to relabel history, `sudo familymonctl classify --redo` (it deletes the labels the heuristics made and recomputes them; see [`classify`](reference/cli.md#classify)). The classify timer is a system timer, so it runs whether or not the kid is logged in.

## 4. Categories and the multi-window priority rule

### 4.1 Categories

Twelve values: `school`, `homework`, `games`, `social`, `messaging`, `video`, `code`, `music`, `productivity`, `browsing_other`, `idle`, `unknown`.

- `idle` is assigned when the session is locked or inactive (confidence 0.9).
- `unknown` means no visible window gave any signal (confidence 0.1), or the classifier raised an error on that row (confidence 0.0).
- `homework` is a valid category and has a priority slot, but no default app mapping, brand or domain assigns it. A parent can assign it to an app in `app_categories.yaml` or to a page in `title_categories.yaml`.
- `music` is making, practising and playing music: tab and studio sites, sound editors, music players. It is never a lesson-time distraction. A music video on a video site stays `video`.

### 4.2 One category per capture

Exactly one category is chosen per capture across all visible windows, not only the focused one. A window is not visible when it is minimized, on another virtual desktop or activity, or completely covered by a window above it in KWin's stacking order (for example a maximized app behind a maximized browser). The focused window always counts. Captures from before 2026-12-16 have no stacking order, so on those rows a covered window still counts. Each window yields at most one verdict; the winner is the verdict with the lowest priority index, ties broken by higher confidence.

Priority, highest first:

1. `games`
2. `video`
3. `social`
4. `school`
5. `homework`
6. `code`
7. `productivity`
8. `messaging`
9. `music`
10. `browsing_other`
11. `idle`
12. `unknown`

Consequences:

- A visible game beats everything. A game running anywhere (installed-game process) adds a `games` verdict at confidence 0.95.
- A lesson window plus a YouTube tab classifies as `video`, not `school`.
- The record also stores `present_categories` (all distinct verdict categories in priority order, winner first). The dashboard shows non-winning ones as "also:". Overlap-aware time statistics are not built yet: time-by-category uses only the primary category.

Parent decides: the priority order is policy. The agreed future direction is a hybrid multi-label model. Do not reorder categories on one surprising row; establish whether it was a bug or the rule working as designed.

### 4.3 Per-window signals

| Window type | Signal order | Confidence |
|---|---|---|
| Browser | 1. a domain-looking token in the title found in the domain table | 0.7, source `domain` |
|  | 2. an entry of the parent's `title_categories.yaml`, then a brand in the title | 0.6, source `heuristic` |
|  | 3. otherwise `browsing_other` | 0.5, source `heuristic` |
| Non-browser | window class looked up in installed `.desktop` entries | 0.85, source `heuristic` |
| Any, with `game_running` | installed game process | 0.95, source `game_process` |

Rules of thumb:

- App lookup scans only root-owned system `.desktop` directories (plus any `XDG_DATA_DIRS` entries that are not under the kid's home). The per-user `~/.local/share/applications` is excluded because `Categories=` there is forgeable by the kid. User-space-only apps therefore classify as `unknown`; games are detected separately.
- Brand matching is a case-insensitive substring match (or a regular expression, for an entry that starts with `re:`), first match in file order wins. The `games` brands are deliberately last so a YouTube or Wikipedia page about games keeps its video or school label.
- The schedule's lesson group codes are appended as `school` brands at classify time. Subject names are not used.
- Domain matching is apex-suffix: `m.youtube.com` matches `youtube.com`.
- Only heuristics are built. `ocr_kw`, `local_vlm` and `claude_code_bootstrap` exist as reserved source names and are not implemented.
- The defaults live in `messaging_apps.yaml`, `game_apps.yaml`, `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml` and `title_categories.yaml` (the parent's categories for native apps and for page titles, empty by default). Resolution order for an override is `$FAMILYMON_CONFIG_DIR/<name>`, then `/etc/familymon/<name>`, then the bundled copy. See [reference/config.md](reference/config.md).

## 5. Schedule: blocks, categories, breaks

`schedule.yaml` holds a timezone label, weekly `blocks` and date-range `breaks`. All times are the kid's local time (the `timezone` field is stored and displayed only; no logic uses it).

A block has `day`, `start`, `end` (quote the `HH:MM` strings), `subject`, `category` (default `school`), optional `group_name`, and `notify` (default false). A block covers `start <= t < end`.

| Block category | Conflict-monitored | Web-blocked | Notifies at start |
|---|---|---|---|
| `school` | yes | yes | if `notify: true` |
| anything else (self-study, routine) | no | no | if `notify: true` |

A break suspends blocks of its listed categories (default `school`) on a date range, inclusive. The blocks stay in the file. A break turns off conflicts, live warnings, web blocking and start notifications for those blocks, and the dashboard shows a "School break" banner.

Sources of a schedule:

- **Importer.** `familymonctl schedule import FILE --format kingsinterhigh` reads the Kings InterHigh student API response from `GET /student/api/timetable/week` (fetched by the parent once a term). All lessons become `school` blocks. Break periods from the API are not imported. Import builds the schedule from the API response, merges the extras file, and overwrites `schedule.yaml`.
- **Extras.** `/etc/familymon/schedule_extras.yaml` can exclude subjects, add blocks and define breaks. It is applied only by `schedule import` and `schedule refresh`; edits do nothing until one of those runs.
- **By hand.** Nothing requires the importer. A minimal file with `timezone` and `blocks` loads.

Caveat: `schedule refresh` keeps only `school` blocks from the existing file and rebuilds all else from the extras. Every schedule command runs as root and the one schedule file is `/var/lib/familymon/schedule.yaml`, which every consumer (web-block, notify, conflicts, dashboard) reads.

### 5.1 Manual routines: the parent's override for today

The schedule and the policy say what applies when. A manual routine says something else applies now: `school`, `free`, `bedtime` or `break`, started with `familymonctl routine start`, the MCP tool `routine_start` or a button on the dashboard. What each one does is in [Switch a routine](dashboard/README.md#switch-a-routine).

Precedence:

- A manual routine goes before the timetable, breaks, the lead window, short breaks and the morning rule.
- `school` raises the lesson block. A timetable lesson that is on keeps its own name and end; otherwise the block is called "School time". Nothing seen during it is warned about or flagged as a conflict unless a timetable lesson is on as well.
- Lessons that `free` covers do not count: no block, no lead window, no morning rule, no start notice, no live warning, no conflict.
- `bedtime` cuts today's allowed hours. It is applied after grants: it cuts a grant's hours too, and no new grant of hours is accepted while it holds. It never widens anything. Its lockout is `lock` whatever the policy says, because a suspended laptop could not be told to stop.
- `break` cuts today's allowed hours in the same way, for 30 minutes unless an end is given, and never past the end of the hours that the policy and the grants allow. It keeps the laptop awake while it lasts (an inhibitor for sleep and the lid, held by root in the transient unit `familymon-awake.service`). A break inside one clock hour needs two steps, because timekpr holds one minute range per hour: until the lock today's hours end at its start, and from then on they begin again at its end. The every-minute `enforce web-block` tick makes the second step and puts the hours and the lockout back after the break, also when the laptop was off at its end. If the allowed hours shrink while it runs, the tick shortens it.
- `school` and `free` open a laptop that its normal hours (policy and grants) keep closed. With an end, the allowed hours of today reach from the start to that end, also past the normal bedtime. Without one, an open laptop keeps the closing time it has, and a closed one is open until it would open by itself, or until midnight. The daily limit and the game budget still hold. When the parent ends such a routine while nothing else keeps the laptop open, it closes after a notice of two to three minutes. Because timekpr holds one minute range per hour, an opening that ends in the same clock hour in which the normal hours begin runs on into them.
- Only one routine is on at a time, and a new one replaces it. The exception is `break`: it lies on top of `school` or `free`, which keeps deciding the lesson block and still holds when the break is over. Any other routine replaces the break and what is under it. Bedtime replaces school time, so the block comes down during the bedtime notice unless a lesson is on.

A routine ends at the given time, else at midnight, when the parent stops it, or when another replaces it. Then the schedule applies again by itself. Nothing in `policy.yaml` or `schedule.yaml` changes. Past periods stay on record (`routines.json`), so a lesson the parent lifted does not show as a conflict later. The kid gets a desktop notice, saying the parent switched it on, when a routine starts, and another when it is stopped by hand.

### 5.2 Extra time for today

A grant adds time for today and expires by itself ([`enforce grant`](reference/cli.md#enforce-grant)). The parent can also give game minutes and a later closing time [with buttons](dashboard/README.md#extra-time-today), on the dashboard and in the app.

### 5.3 No games today

The parent can also [switch games off for the day](operate/today.md#no-games-today). The day's budget in timekpr stays as it is. Root notes how much game time was really used (`games_off` in `routines.json`), sets timekpr's counter to the limit, every minute again if some time appears, and sets it back to the time used when the parent allows games again. Charges for browser games meanwhile are only added to that note, because timekpr forgets what is above the limit. If the policy stops limiting games, it ends. Each change is written down before timekpr is asked for it and settled at the next look, so a slow answer or a shutdown neither loses time nor doubles it. The web-block tick meanwhile blocks the domain table's `games` sites, without a lesson, and private windows (unless `block_private` is `off`). Of the process sweep only a Chrome started with `--disable-extensions` is left. At midnight timekpr starts the counter afresh and the entry no longer counts.

### 5.4 YouTube today

The parent can [block or allow YouTube for the day](operate/today.md#youtube-today). `youtube` in `routines.json` holds the day and the choice. The web-block tick adds the YouTube sites to the blocked ones, with or without a lesson, or takes them out of a lesson's block. A block by hand wins over `allow_domains`. The times of "allow" are kept in `youtube_allowed`: YouTube seen in them is no conflict and brings no live warning. The process sweep outside a lesson is the one of "no games today".

### 5.5 The to-do list

With `todo.enabled` in the policy, a day stays in school time until every task on the [to-do list](reference/cli.md#todo) of that day is approved, on weekends and in school breaks too. The child cannot approve anything: on a page of their own, [My to-do list](what-your-child-sees.md#the-childs-to-do-list), they see the tasks and can say that one is done, which only asks a parent to look. A task added after the day has opened counts from the next day. Free time switched on by hand is the way past the list for a day.

A parent approves a task, always, with one exception. A [study task](reference/cli.md#study-tasks) is finished in another program, the study app: "finish week 3", or a single theme. Every two minutes root asks it how many questions are answered. When all are and enough are right, the task is approved by itself, and if it was the last one the day opens. With too few right it waits for a parent, and also when the parent chose for this task to look first. The lesson rules never ask the study app.

## 6. What is enforced by whom

| Concern | Enforced by | Mechanism | Runs as | Cadence |
|---|---|---|---|---|
| Allowed hours, daily time limit, lockout type | timekpr-next | `enforce apply` converts `policy.yaml` into a minimal diff of `timekpra` writes. Reads go over D-Bus | root | `familymon-enforce.timer` (hourly) or manual |
| Game and app time (PlayTime) | timekpr-next | Process masks from the kid's Steam library plus `games.extra_masks` and the programs that the parent [called a game](dashboard/README.md#new-program) | root | same as above |
| Browser-game time | familymon chargeback | Deducts play-time-left for today's browser-focused captures classified `games` with no native game running. Needs `games.enabled` and `games.charge_browser_games` in `policy.yaml`. A program that the parent called a game and timekpr cannot see is charged the same way, also without `charge_browser_games`; `games.charge_browser_games_when` is `visible` (default) or `focused`. Depends on the classify timer having already labelled the captures: unclassified captures are not charged until a later tick | root | `familymon-chargeback.timer` (every 5 min) |
| New web navigation during a lesson (and, with `web_block.lead_minutes` and `web_block.morning`, before it) | Chrome managed policy | `URLBlocklist` in `/etc/opt/chrome/policies/managed/familymon.json`, plus DoH and ECH off, DevTools policy, private windows off per `block_private` | root writes the file | `familymon-webblock.timer` (every minute) |
| Tabs already open when a lesson starts | Chrome extension | Force-installed MV3 extension redirects matching tabs to a local "blocked" page, titled `<host> — blocked during the lesson` (classified as `browsing_other`, so a block never counts as a conflict). `web_block.lead_minutes` raises the block early so this has happened by the first second of class | inside Chrome, no root | on policy change, tab update, and a 1-minute alarm |
| Other browsers, Chrome with `--disable-extensions`, `forbid_apps`, programs that the parent called a game | Process sweep | SIGTERM, 3 s grace, then SIGKILL, only during a lesson, with a notice to the kid | root | same tick as web-block |
| Warning about distraction the web layer cannot stop (native game, streaming video, chat) | Live warnings | Desktop notification, "This is logged." | root, delivered into the kid's session | `familymon-notify.timer` (every minute) |

A manual routine ([section 5.1](#51-manual-routines-the-parents-override-for-today)) goes before these.

Ordering inside the web-block tick: the Chrome policy file is reconciled, then the sweep runs if a lesson is active.

Points to keep straight:

- timekpr is the only time and app enforcer. Familymon computes desired state and diffs it against live state; it never reimplements limits.
- `video` is not in the default web-block categories. Streaming during a lesson is flagged and warned about, not blocked. Parent decides whether to add `video` to `web_block.categories`.
- `meet.google.com`, `teams.microsoft.com` and `zoom.us` are never blocked, nor is `accounts.youtube.com`, which signing in to a Google account passes through.
- The extension does not run in private windows. That is why `block_private` exists (`lessons`, `always` or `off`).
- Only Chrome is governed as a browser. Other browsers are closed during lessons when `forbid_other_browsers` is true.
- Native apps are timekpr's domain unless listed in `forbid_apps`.
- Policy changes are not live: each takes effect on the next run of whatever reads it ([which change needs what](reference/config.md#2-which-change-needs-what)).

### Safety rules for enforcement

- **Safety:** changing allowed hours so the current hour is excluded while the kid is logged in would end the session. `enforce apply` refuses (exit 3) unless `--force`, if a session exists and either today's window excludes now or today's limit would shrink. The window check is skipped when the live hours already exclude now (unless the change brings in a `terminate`, `kill` or `shutdown` lockout). Window changes are applied last in the plan for that reason.
- One-off extensions use date-bound grants ([`enforce grant`](reference/cli.md#enforce-grant)), never raw `timekpra --setallowedhours`: the hourly reconciler reverts raw changes.
- timekpr has prerequisites and quirks that familymon cannot fix: PlayTime does nothing until its global switches are on ([PlayTime not counting a game](operate/troubleshoot.md#playtime-not-counting-a-game)), and `timekpra` [misreports booleans](operate/troubleshoot.md#booleans-misreported-by-timekpra), so familymon reads over D-Bus.
- The package enables every unit itself. A unit that needs a file that does not exist yet (`policy.yaml`, or `dashboard.env` for the dashboard) skips itself ([unit table](reference/files-and-units.md#31-unit-table)). After an upgrade, see [stale code](operate/troubleshoot.md#stale-code-after-upgrade) if behaviour looks old.

Details: [operate/configure-from-intent.md](operate/configure-from-intent.md), [reference/config.md](reference/config.md).

## 7. Conflicts and live warnings

A conflict is a capture that falls inside a `school` block and whose activity is a distraction. A lesson covered by a manual `free` routine does not count.

- Default distraction categories: `games`, `social`, `messaging`.
- `video` counts only when the window title contains a known streaming brand (for example youtube, netflix, twitch). A bare `video` category does not.
- `browsing_other` is never a distraction, because the online class itself runs in the browser.
- Contiguous conflicting captures with the same subject and category merge into one episode. Duration is estimated as `span * count / (count - 1)`, or one interval for a single capture.
- The CLI (`familymonctl conflicts`) and the dashboard share the same function.
- A planned inversion to a school-platform allowlist is not implemented.

Live warnings (`schedule notify-tick`) apply the same rules to the lesson in progress now, looking back 3 minutes, with a 5-minute cooldown per lesson and category. The warning judges the active window on its own first, so a game in the background does not trigger a "game" warning while the kid is on the class page. The text says the event is logged. A conflict that ended with the lesson is not warned about.

## 8. Privacy contract and threat model

### 8.1 What familymon records

- Window class, title, pid, geometry and state for every window, each tick, including whether it is on the virtual desktop and activity being shown. A window on another desktop, like a minimized one, is treated as not on screen: it is neither redacted nor counted by the classifier.
- A screenshot per tick when visually novel, stored as a PNG under `/var/lib/familymon/screenshots` (root-only: directories 0700, files 0600; the dashboard never serves an image, and only its `/api/captures` JSON says whether a file exists). The DB stores only the file path. The DB is root-owned and group-readable by `familymon`; the state directory itself is root:`familymon` 0750, so the kid cannot open any of it.
- Classifications and events ([event kinds](reference/files-and-units.md#5-event-kinds)).
- During the parent's personal-time window (`personal_time` in `policy.yaml`, typically from an evening hour until the bedtime lock) no screenshot is taken. Window class and title are still recorded, because they drive classification and game-time billing, but the dashboard and API show only the category and duration for that period.
- The dashboard binds to `127.0.0.1` by default, requires HTTP Basic credentials from `FAMILYMON_DASH_USER` and `FAMILYMON_DASH_PASS`, and refuses to start without them. It opens the records read-only and root validates requests from its buttons. A laptop connected to a relay sends the server a day report with totals and task titles. The report excludes screenshots, window titles, page addresses, app names and the timeline. With `relay portal on` the server can read the timeline and press the buttons too. See [dashboard setup](dashboard/setup.md) and [what the relay can read](reference/relay.md#day-report-version-1).

### 8.2 Messaging redaction

- Any visible, non-minimized messaging window (the `window_classes` list or a `title_patterns` match, for example WhatsApp Web in any browser) is filled with black in the screenshot before it is saved. Rectangles come from KWin geometry only; pixels are never analysed.
- The window list is read twice, before and after the picture. A window that is a chat in either list is blacked out, so switching to a chat while the picture is taken does not leave it under the old title. If the second list does not arrive, the picture is dropped (`window_list_unavailable`); if the screen layout changed in between while a chat was open, it is dropped too (`messaging_app`).
- Windows overlapping a messaging window are also blacked out (bounding-box over-redaction).
- If redaction cannot be done safely (scale mismatch, unreadable image, zero-size window), the screenshot is dropped entirely with reason `messaging_app`. Window metadata is still recorded, so titles of other windows are still in the DB.
- `messaging_present` is recorded per capture. `familymonctl health` fails with exit 2 if any capture has `messaging_present`, a stored screenshot, and `screenshot_redacted` false (the privacy invariant). This check covers all time, not 24 hours.
- **Gap in the privacy promise:** a chat in a browser tab is recognised only by its window title, through `title_patterns`. The shipped patterns cover WhatsApp Web, Discord, Facebook Messenger (its exact titles are not verified) and Telegram Web. They do not cover:
  - Telegram Web version A with the chat's name as the whole title, which is its default;
  - a chat opened on Facebook's own pages, whose title is only "Facebook";
  - any other web chat or webmail, and a message shown in a desktop notification.

  Such a chat is captured in full, and `health` cannot notice, because it relies on the same list. The category is separate: a Slack tab, for example, is still classified as `messaging`, but its picture is not blacked out. Add patterns in [`messaging_apps.yaml`](reference/config.md#6-messaging_appsyaml-privacy-contract), or block the site. A list the parent has edited on the laptop stays as it is on upgrade. URL-based filtering is planned, not built.
- Email clients (Thunderbird, Betterbird) are on the redaction list by default.

**Safety:** never take a diagnostic screenshot of the kid's session; it bypasses this redaction.

### 8.3 Trust-resistant signals

The kid must never control a signal that pauses or disables monitoring. GameMode was considered as a "game is running" signal and rejected, because `gamemoderun firefox` would have switched capture off. Instead:

- Game detection uses the installed Steam library (only directories with a real `appmanifest_*.acf` and an existing `steamapps/common/<installdir>`, excluding Proton and runtime tools) plus a curated, parent-extendable list of window classes and binaries.
- App categories come only from root-owned `.desktop` directories.
- An unrecognised program is found by its file and that file's owner, never by its window's name or class, which the kid's program chooses. For a script it is the script's file, for an AppImage the image. What cannot be looked up counts as unrecognised. "Installed" needs certainty: an unknown option before the script, a Java class path that is partly the kid's, or a stick that the kid mounted make it unrecognised. The limits are in [Tamper resistance](develop/tamper-resistance.md#detection-what-the-child-can-still-do-and-how-it-shows).
- Session suppression uses logind state of the seated graphical session, not an environment variable the kid could set. It fails open.
- The monitoring loop itself is root-owned. The only code that runs as the kid is the per-tick probe, started from root-owned code with a scrubbed environment (`env -i`, `python -I`); its output is parsed and checked by root.

When adding any new signal, ask: can the kid set it from their own account? If yes, it must not be able to reduce monitoring.

### 8.4 What familymon does not defend against

What the child can do to interfere (make capture ticks fail, switch notifications off, use a text console, anything with root or physical access) and how it shows is in [Detection](develop/tamper-resistance.md#detection-what-the-child-can-still-do-and-how-it-shows); the short version for parents is [What the child can get around](what-your-child-sees.md#what-the-child-can-get-around). The other limits:

- **Other devices and networks.** Phones, other computers, other accounts and non-Chrome network use outside the laptop are out of scope. There is no DNS layer yet.
- **Non-Chrome browsers.** They are closed during lessons, not filtered. Chrome DevTools are available except on policy-installed extensions.
- **Private windows** without `block_private` set to block them: the extension cannot be forced into them.
- **Already-open connections.** The URL blocklist applies on navigation; already-open tabs rely on the extension, which needs a few seconds after the policy file changes. `web_block.lead_minutes` raises the block before the lesson so that gap falls in the break. A Chrome started with `--disable-extensions` runs without it, so the sweep closes it during a lesson.
- **Content understanding.** Classification is heuristic (titles, window classes, domains). A deliberately misleading window title can mislabel a capture.
- **Disclosure.** The system assumes the kid knows it is running. It is not designed to hide itself.

Other incident-derived behaviours: Plasma may only show popups for apps with a desktop entry, so familymon ships a `NoDisplay` `.desktop` file and sends the desktop-entry hint on every notification.

## 9. State and where things live

All state is in one root-owned directory, `/var/lib/familymon`, which the kid cannot open: files, owners and modes are in [State](reference/files-and-units.md#21-state-varlibfamilymon), configuration files and their lookup order in [Resolution order and file map](reference/config.md#1-resolution-order-and-file-map).

## 10. Glossary

| Term | Meaning |
|---|---|
| Agent | The AI coding/ops agent acting for the parent. |
| Block (schedule block) | A weekly time slot with subject and category. `school` blocks are monitored and web-blocked. |
| Break | A date range that suspends blocks of listed categories. |
| Capture | One tick of the loop: window metadata plus optional screenshot, one DB row. |
| Capture supervisor | `capture-supervise`, the long-running root process (`familymon-capture.service`). It runs `capture-probe` as the kid once per tick. `capture-run` is the in-session dev loop. |
| Category | One of the eleven labels (section 4). |
| Chargeback | Deducting browser-game minutes from timekpr PlayTime left, because timekpr cannot see browser games. |
| Classification | The stored label, confidence, evidence, source and `present_categories` for a capture. |
| Conflict | A capture in a `school` block whose activity is a distraction. |
| Dedup / `same_as_prev` | Perceptual-hash match to a recent frame, so the PNG was not saved. Not "same window". |
| Desired state | What `policy.yaml` (plus active grants) says timekpr should hold. |
| Extension | The force-installed Chrome MV3 extension that redirects blocked tabs. |
| Extras | `schedule_extras.yaml`: subject exclusions, extra blocks, breaks. |
| Fail-open | On logind or similar errors, capture continues rather than stopping. |
| Grant | A date-bound, self-expiring widening of today's allowed hours (`enforce grant --until`). A play-time grant (`--playtime`) is not stored as a grant ([`enforce grant`](reference/cli.md#enforce-grant)). The dashboard's **Keep open** button makes such a grant too. |
| Heartbeat | Event row recording capture freshness and the kid's session state ([statuses and thresholds](operate/verify-and-health.md#3-heartbeat)). |
| Hybrid / multi-label | The planned upgrade to the single-category rule. |
| Lesson | A `school` block in progress now. |
| Lockout type | What timekpr does at limit: `lock`, `suspend`, `suspendwake`, `terminate`, `kill`, `shutdown`. |
| Manual routine | School time, free time, bedtime or a break switched on by hand, over the schedule, until a time today or midnight. |
| Messaging redaction | Blacking out messaging windows in a screenshot, or dropping the screenshot. |
| PlayTime | timekpr's per-process-mask game time budget. |
| Present categories | All distinct categories among visible windows, winner first. |
| Priority rule | The ordering that picks one category across visible windows. |
| Reconciler | The hourly `enforce apply` run that restores policy. |
| Sweep | Closing forbidden processes during a lesson (also the extension's tab sweep; context tells which). |
| State dir | See section 9. |
| Suppress reason | Why a screenshot was skipped: `session_locked`, `session_inactive`, `messaging_app`, `window_list_unavailable`, `personal_time`. |
| timekpr | timekpr-next, the time and app enforcement backend. |
| Trust-resistant signal | A signal the kid cannot control to reduce monitoring. |
| `unknown` | No signal, or not yet classified. |
| Web block | The lesson-time Chrome policy, extension and sweep combination. |
