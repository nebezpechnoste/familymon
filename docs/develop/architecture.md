# Architecture

For changing familymon's code: the modules, who runs as which user, where data flows and what must not be broken. All pages: [docs/README.md](../README.md).

Familymon is local-first. The records are stored on the monitored laptop (`kid-laptop`). A relay connected by the parent can read a small day report. Monitoring is disclosed. The parent decides policy.

## Package map

CLI entry point: `familymonctl = "familymon.cli:main"` (`pyproject.toml`). Everything is under `familymon/`.

| Module | Role |
|---|---|
| `cli.py` | All `familymonctl` commands (status, capture-once, capture-run, capture-supervise, capture-probe, classify, health, heartbeat-once, retention, events, personal-time, schedule, conflicts, enforce, policy, config, routine, extension, dashboard, dashboard-cert, relay, mcp), with `--json` output on several read commands. See [cli.md](../reference/cli.md). |
| `config.py` | `state_dir()`, `monitored_user()` (`FAMILYMON_USER`, else `user:` in `policy.yaml`), DB/screenshot/schedule/policy paths, `config_file(name)` override order, `capture_interval_seconds()`. |
| `ops.py` | The operations layer: one function per operator operation (status, health, events, timeline, schedule, policy get/validate/set, config get/set, enforce plan/apply/show, grants, games, manual routines, extra time from the dashboard's buttons, today's limits), returning plain data. The CLI commands and the MCP tools both call these, so the two surfaces cannot drift. |
| `mcp_server.py` | The MCP server (`familymonctl mcp`): stdio transport, 24 typed tools over `ops.py`, each with read-only / destructive annotations. Needs the optional `mcp` extra (bundled in the deb). Tool list: [../reference/mcp.md](../reference/mcp.md). |
| `timeline.py` | Pure day-building helpers (timeline segments with personal-time masking), shared by the dashboard (page and `/api/*`) and `ops.py` (the MCP `timeline` tool, and the day bounds in `health`). |
| `notify.py` | `notify-send` wrapper (`send`) and root-side `send_as(user, ...)` via `runuser` and the kid's session bus. |
| `heartbeat.py` | Capture freshness check (`ok`/`stale`/`dead`/`never`, plus `idle` when the kid has no session), `heartbeat` Event writer, `latest_heartbeat` (adds the dashboard-only `watcher_down`) and `capture_problems` (counts of `capture_failed` / `capture_tamper`). |
| `health.py` | Metrics behind `familymonctl health`. |
| `capture/backend.py` | `CaptureBackend` protocol and snapshot dataclass. |
| `capture/kwin_wayland.py` | The only backend (`kwin_wayland`): window list via a KWin script plus D-Bus sink (accepts a push only from KWin's own bus connection with the tick's nonce; counts rejects as `sink_rejected`), screenshot via `spectacle`. Skips the screenshot when the window list did not arrive; unloads the script after each tick. |
| `capture/supervisor.py` | The production capture loop (`capture-supervise`, root): follows the kid's session via logind, writes a nonce-bearing KWin script per tick, runs `capture-probe` as the kid, then does game detection, dedup, persistence and `capture_failed` / `capture_tamper` events as root. |
| `capture/loop.py` | The in-session dev loop (`capture-run`, `capture-once`): snapshot, pHash dedup, persist. |
| `capture/persist.py` | Writes `Capture` rows and PNGs (screenshot directories 0700, files 0600, root only). |
| `capture/session_state.py` | logind lock/active detection; yields the `session_inactive` suppress reason and `locked_hint`, which the backend checks with KWin before it skips a picture as `session_locked`. |
| `capture/shell_windows.py` | Tells Plasma's own windows from others that are kept off the taskbar. |
| `capture/messaging_skip.py` | Messaging-window matcher (`messaging_apps.yaml`). |
| `capture/redact.py` | Black-box redaction of messaging windows from KWin geometry. |
| `capture/games.py` | Trust-resistant game detection (installed Steam library + curated list) plus the remembered `known_games.json`. |
| `capture/programs.py` | Which file is behind a window, whether it is installed, and when the parent is asked about it. |
| `policy/programs.py` | The parent's answers (`programs.yaml`), the open questions (`programs_seen.json`), and the timekpr mask of a program. |
| `analyze/categories.py` | The 11 `Category` values. |
| `analyze/heuristics.py` | Multi-window classifier with a single-category priority rule. |
| `analyze/classifier_runner.py` | Classifies unclassified captures; `reclassify_heuristic` for `--redo`. |
| `analyze/dedup.py` | pHash ring buffer. |
| `analyze/schema.py` | Classification record and `source` literals. |
| `categorize/apps.py`, `freedesktop.py` | App lookup from root-owned system `.desktop` files only. |
| `categorize/brands.py`, `domains.py` | Title-brand and domain lookups from YAML. |
| `storage/models.py` | SQLAlchemy tables `capture`, `classification`, `event`. |
| `storage/session.py` | `make_engine` (integrity check, `create_all`, additive migration, permissions via `perms.py`) and `make_readonly_engine` (used by the dashboard, `events` and chargeback). |
| `storage/perms.py` | `secure`: root-owned state, group-readable by `familymon` (0640/0750) for what the dashboard reads (DB, schedule, `routines.json`); 0600/0700 otherwise and in dev runs. |
| `storage/retention.py` | `prune_screenshots` / `screenshot_days`: daily deletion of screenshot files older than `retention.screenshots_days`, clearing the rows' paths (behind `retention`). |
| `storage/recovery.py` | Damaged-DB recovery (`ensure_intact`): copies readable rows into a fresh DB, runs no stored SQL. |
| `storage/untrusted.py` | `read_untrusted`: the only way root reads files that the kid or the dashboard's account can put there. |
| `policy/schedule.py` | `Schedule`, `ScheduleBlock`, `SchoolBreak`, extras file. |
| `child_list.py` | The child's own page: today's list from `today.json`, and "Done", which leaves a claim. Imports neither the dashboard nor the database. |
| `policy/claims.py` | A claim that a task is done: written by the page, read by root as a hostile file. It names no action. |
| `policy/todo_rules.py` | The rules of the to-do list: `Task`, `Entry`, `TodoList` (tasks plus an append-only log of what was said), which days it holds, and `judge`, which turns fresh numbers of a study task into an approval, a claim or nothing. It imports nothing of familymon, opens no files, and takes the time with its zone from the caller, so another program can use the file as it is. [Shared examples](testing-and-shipping.md#shared-examples-of-the-to-do-list) check it. |
| `policy/todo.py` | The to-do list as familymon keeps it: the `todo` switch and `TodoStore` (`todo.json`, one change at a time). `list_holds` tells the web-block tick whether the day stays in school time, and never raises. |
| `policy/study.py` | Study tasks: the `study` section, asking the study app (`fetch`, pinned certificate), the strict reader of its answer, the last numbers (`study.json`), what can be chosen for a task (`choose`, `pick`, `on_list`), the list for the dashboard (`StudyList`, `study_list.json`) and what a parent can tick in it (`picker`, `why_not`, `picked`). |
| `policy/routines.py` | Manual routines: `Period`, `RoutineStore` (`routines.json`), `EffectiveSchedule` (the timetable minus free-time periods), the day's count of extra game minutes, and validation of the dashboard's request files. |
| `policy/today.py` | Today's hours, limits and time left as timekpr has them: the `limits.json` document that root writes and the dashboard reads. |
| `policy/importers.py` | Kings InterHigh timetable JSON importer (`--format kingsinterhigh`). |
| `policy/conflicts.py` | Lesson-time distraction episodes. |
| `policy/livewarn.py` | Live in-lesson warnings (state in `warned.json`). |
| `policy/enforcement.py` | `policy.yaml` to timekpr plan/diff and the apply safety guard. |
| `policy/timekpr_admin.py` | timekpr transport: reads over D-Bus, writes via `timekpra`. |
| `policy/grants.py` | Date-bound one-off exceptions (`grants.json`). |
| `policy/chargeback.py` | Browser-game minutes charged to PlayTime. |
| `policy/personal_time.py` | The parent's evening window: parses `personal_time`, computes today's window from `allowed_hours` and the active grants (`current_window`). The supervisor flags captures taken inside it; the dashboard masks them. |
| `policy/webblock.py` | Chrome managed policy, forbidden-process sweep. |
| `policy/crx.py` | Chrome extension CRX3 build, signing, update manifest. |
| `dashboard/app.py`, `templates/timeline.html`, `templates/study.html`, `templates/tasks.html` | FastAPI timeline behind HTTP Basic auth, plus `GET /api/state`, `/api/day` and `/api/study` for the app ([contract](../reference/dashboard-api.md)); read-only except for the button routes (`POST /routine`, `/extra`, `/games`, `/youtube`, `/todo`, `/study` and `/tasks`), which leave a request for root. |
| `dashboard/tls.py` | The self-signed certificate for `FAMILYMON_DASH_TLS=on`: makes it with `openssl`, renews it when it is about to expire, keeping the key, and derives the phone code (behind `dashboard-cert`, which the dashboard unit also runs before start). |
| `relay/` | [Pairing, status and the line protocol](../reference/relay.md). App traffic uses the dashboard's private TLS socket. The client gets the day report from a separate private socket. |
| `dashboard/control.py` | Who may press the buttons (throttle, own-address and same-origin checks) and how a press reaches root. |
| `chrome_extension/` | MV3 extension (`background.js`, `rules.js`, `blocked.html/js`, `schema.json`, `manifest.json`). |
| `defaults/*.yaml` | Bundled defaults (messaging apps, games, brands, domains, extras, example policy). |

Outside `familymon/`: `android/` is the parent's Android app, a client of the dashboard's API with a build of its own. It has three modules: `laptops` (everything about the laptops), `update` and a thin `app`. Another app can use the first two ([android/README.md](../../android/README.md#use-the-modules-in-another-app)).

Not implemented: an X11 backend (a docstring in `backend.py` mentions one; no class exists), the OCR/VLM classifiers (`ocr_kw`, `local_vlm`, `claude_code_bootstrap` are reserved source names; still planned, and their dependencies are not declared until the code lands), and any purge of `capture`, `classification` or `event` rows (screenshot files are pruned by `storage/retention.py`).

## Data flow

```
root (system units, everything)
  capture-supervise (60 s) : logind session? -> KWin script (nonce) in /run/familymon/kwin
        -> setpriv to kid: capture-probe -> windows (D-Bus sink) + spectacle PNG + redaction
        -> redacted CaptureResult JSON on stdout
        -> root: game detection, pHash dedup -> captures.db + screenshots/<day>/<id>.png
        failures -> Event capture_failed / capture_tamper
  classify (5 min) -> classification rows
  heartbeat (1 min) -> event rows (status + logind session)
  notify-tick (1 min) -> notify.send_as -> kid's session; notified.json / warned.json
  enforce apply (hourly) : policy.yaml + grants.json -> timekpra
  enforce chargeback (5 min) : captures.db (read-only) -> timekpra --setplaytimeleft
  enforce web-block (1 min) : schedule.yaml + routines.json -> Chrome policy file -> extension; process sweep
                              a manual break: hours after it -> timekpra, sleep inhibitor (ops.routine_tick)
                              no games today: game time left -> 0 (ops.games_tick)
                              timekpr (read) -> limits.json
  routine apply-requests (on a file in requests/) : validate -> routines.json -> timekpr (bedtime, break), web-block tick
                              extra time: grants.json + timekpr hours, or timekpra game time; then limits.json

familymon user (dashboard unit, sandboxed)
  dashboard -> reads captures.db (read-only) + schedule.yaml + routines.json + limits.json, group access only (metadata only)
            -> writes one request file into requests/
```

Capture to dashboard:

1. `capture-supervise` ticks every `FAMILYMON_INTERVAL` seconds (default 60). Per tick it asks logind whether the kid has a graphical session (none: the tick is skipped and nothing is recorded), then runs the probe as the kid. The probe enumerates windows, drops Plasma's own windows (`capture/shell_windows.py`), takes a screenshot with `spectacle`, redacts messaging windows, and returns the result. Root then computes pHash, drops duplicates of the last 8 hashes (Hamming distance under 4), checks for a running game, and persists.
2. A `Capture` row is written whenever the window list arrived. If it did not, no screenshot is taken (`window_list_unavailable`) and a `capture_failed` event is written instead. The PNG is written only if bytes exist and the frame is not a duplicate. The DB stores the path, never image bytes.
3. If the session is locked (logind says so and KWin confirms it) or inactive, window metadata is recorded and the screenshot is skipped (`screenshot_skipped_reason`: `session_locked` or `session_inactive`).
4. `classify` writes one `Classification` per capture. Exactly one category is chosen across the windows on screen: minimized windows, windows on another desktop or activity, and windows completely covered by one above them are left out (the focused window always counts). Priority, highest first: games, video, social, school, homework, code, productivity, messaging, music, browsing_other, idle, unknown. Ties break on confidence. `present_categories` records the others. Overlap-aware time stats are not built.
5. The dashboard and `conflicts` read captures and classifications. Both use `find_conflicts` (a school-category block plus games/social/messaging, or video with a streaming brand in the title).

Capture to enforcement:

- The reconcilers do not consume classifications directly, except `chargeback`. It reads the capture DB (read-only) and joins `capture` to `classification`, so it only sees captures that `classify` has already labelled `games`, where `game_running` is false and the active window is a browser. It runs only if `policy.yaml` has `games.enabled` and `games.charge_browser_games` set, and it records an audit `Event`. If its stored watermark is above the DB's newest capture id (DB replaced or recovered), it resets for today instead of never charging again.
- `enforce apply` converts `policy.yaml` (plus active grants, then a manual bedtime or break) into a minimal ordered list of `timekpra` calls. Allowed-hours changes go last.
- `enforce web-block` (needs `web_block.enabled: true` in `policy.yaml`) takes the schedule's current `school` block (`/var/lib/familymon/schedule.yaml`) and writes `/etc/opt/chrome/policies/managed/familymon.json`. During a lesson the document carries `URLBlocklist`; outside lessons the file is kept with the always-on base keys and the extension entry but no `URLBlocklist`. The force-installed extension reads that policy via managed storage and redirects matching tabs. During a lesson the same tick also closes forbidden processes of the kid, writes `web_block` and `lesson_close` events, and notifies the kid.

## Process and privilege boundaries

| Runs as | Components |
|---|---|
| Root (systemd system units) | `capture-supervise`, `classify`, `heartbeat-once`, `schedule notify-tick`, `enforce apply`, `enforce chargeback`, `enforce web-block`, plus every manual operator command (`schedule import/refresh`, `enforce grant/revoke`, `routine start/stop`, `health`, `events`), and `routine apply-requests` (`familymon-routine.service`). State is `/var/lib/familymon` (root:`familymon` 0750). |
| The kid, one tick at a time | `capture-probe`, started by the supervisor through `setpriv --reuid=<uid> --regid=<gid> --init-groups --no-new-privs -- env -i ... python -I -m familymon.cli capture-probe`. It is the only familymon code that runs in the kid's session. It writes no state and is non-dumpable. |
| Root, per SSH session | `familymonctl mcp`: the MCP server, started by the parent's agent as `ssh kid-laptop sudo -n familymonctl mcp` (allowed without a password for the `familymon-admin` group by `/etc/sudoers.d/familymon-mcp`). Speaks the protocol on stdin/stdout, listens on nothing, lives only as long as the SSH session, and runs the same `ops.py` functions as the operator commands. |
| `familymon` system user | `dashboard`: group read access to the DB, the schedule, `routines.json` and `limits.json`, write access to `requests/` and the relay socket directory, with systemd sandboxing. |
| `familymon-relay` system user | Optional outbound WebSockets, private credential and runtime directory, no access to the records. |
| Inside Chrome | The extension; no root. |

Boundary rules:

- `state_dir()` resolution is in [State directory resolution](../reference/files-and-units.md#1-state-directory-resolution). The one thing root reads in the kid's home is the Steam library, for game detection and the PlayTime masks, and only through `storage/untrusted.py`.
- Why a probe at all: KWin authorizes window enumeration and screenshots by being a client of the user's own Plasma session; root cannot be one (tested: `spectacle` as root reports that KWin "does not seem to be available"). So root supervises and a short-lived helper observes. The helper's request (script path, nonce, suppress reason) arrives on stdin and its redacted `CaptureResult` JSON leaves on stdout; root re-stamps the capture time and does everything else.
- The KWin script for each tick lives in `/run/familymon/kwin` (0711 dir, root-owned 0644 file with a random name, deleted after the tick), so the kid can neither list nor change it. The sink rejects pushes whose D-Bus sender is not KWin or whose nonce is wrong.
- The capture unit has `PrivateTmp=yes`, so the probe's temporary screenshot file is in a `/tmp` the kid cannot see.
- Root notifies the kid with `notify.send_as`: `runuser -u <user> -- env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus ... notify-send`. It returns whether the notice was delivered; `notify-tick` marks a block start or warning done only on delivery.
- timekpr reads go over the system D-Bus (`com.timekpr.server`); writes go through the `timekpra` CLI. Requires root or `timekpr` group.
- A read is not free of effects in timekpr 0.5.11: for a kid who is not logged in it begins the new day without resetting the game time. `_begin_day` in `policy/timekpr_admin.py` goes first in every read and every adjustment and does the reset. Never call `getUserInformation` around it ([details](../operate/troubleshoot.md#yesterdays-game-time-counts-today)).
- Safety: the process sweep refuses uid 0 and requires euid 0 to kill, so a dev run never kills its own browser.
- What the kid can still do (make ticks fail) is detected, not prevented: [Detection](tamper-resistance.md#detection-what-the-child-can-still-do-and-how-it-shows).

## Design invariants

Preserve these when changing code. Policy is the parent's, not the code author's: the rules are in [AGENTS.md](../../AGENTS.md#rules-that-are-never-optional).

- **Privacy.** Messaging windows are blacked out by KWin geometry (pixels are never analyzed). If redaction cannot be done safely (scale mismatch over 1%, bad geometry, unreadable image), the screenshot is dropped (`messaging_app`) rather than stored. A missing KWin window list means no screenshot at all, because redaction needs the geometry. `messaging_present` is recorded per capture so `health` can detect `privacy_violations` (exit 2). The kid has no access to the state directory, screenshots are root-only, and the dashboard never serves an image and opens the DB read-only. What the redaction misses: [Messaging redaction](../concepts.md#82-messaging-redaction).
- **Trust-resistant signals.** The monitored user must never control a signal that pauses or disables monitoring ([why and how](../concepts.md#83-trust-resistant-signals)).
- **Fail-open capture.** logind errors never stop capture. Tick exceptions are logged and the loop continues. No graphical session skips the tick (nothing to capture); a probe failure while a session exists is recorded as `capture_failed`, never swallowed.
- **Read-only where only reading is needed.** `chargeback`, `events` and the dashboard open the DB with `mode=ro` (`make_readonly_engine`), so they cannot create files or run recovery.
- **Never trust the probe's output blindly.** Root parses and validates the probe's JSON, stamps its own capture time, and does game detection and persistence itself. New fields the probe returns must not be able to widen what root writes.
- **Idempotent reconcilers.** `enforce apply` writes only deltas. `web-block` is stateless: it rewrites the Chrome policy only if the JSON differs, and deletes the file only when `web_block` is disabled. A missed tick self-corrects. `schedule refresh` and `apply_extras` re-apply as no-ops. Chargeback advances its watermark only after timekpr accepts the change.
- **Never disrupt silently.** The apply guard refuses (exit 3) a change that would cut an active session unless `--force`. One-off extensions use grants, which only add hours; a grant runs the same guard, because applying it would also apply any pending policy change (when the whole plan would cut the session, only today's widened window is applied). Never use raw `timekpra --setallowedhours`.
- **Self-healing DB.** `make_engine` checks integrity first and never deletes a damaged file ([what it does](../operate/troubleshoot.md#db-was-auto-recovered)). Additive column migration is idempotent.
- **Units.** Every production unit is a system unit. Do not add user units to the deb: the kid owns their user manager and could stop or mask them.

## Add a category

Which categories exist, and which one wins when several are on screen, is policy. Get the parent's decision first and record it in the [decision log](../design/decisions.md).

Required:

1. `familymon/analyze/categories.py`: add the value to `Category`.
2. `familymon/analyze/heuristics.py`: give it a place in `_PRIORITY`. Without one, a capture with such a window fails to classify and is stored as `unknown` (`classifier error`).
3. Give something a way to assign it, in any of:
   - `familymon/defaults/domains_starter.yaml` (domains in browser titles);
   - `familymon/defaults/title_brands.yaml` (words in browser titles);
   - `familymon/categorize/freedesktop.py`, `_PRIORITY` (the `Categories=` of native apps);
   - `app_categories.yaml` on the laptop (one app, by window class; no code) or `title_categories.yaml` (page titles). Add the name to the list in the comment of both files in `familymon/defaults/`.
4. `familymon/dashboard/templates/timeline.html`: add a `.cat-<name>` colour, or the label on the dashboard has none.

Only if the parent wants it:

| The category should… | Change |
|---|---|
| count as a distraction in a lesson (conflicts) | `DEFAULT_CONFLICT_CATEGORIES` in `familymon/policy/conflicts.py` |
| also warn the kid live | `_LABELS` in `familymon/policy/livewarn.py` (needs the line above too) |
| be web-blocked by default | `DEFAULT_BLOCK_CATEGORIES` in `familymon/policy/webblock.py`, and `web_block.categories` in `familymon/defaults/policy_example.yaml` |

Nothing to change: `web_block.categories` and `config set` validate against `Category` itself. Game budgets and chargeback look only at `games`.

Then:

- Update the category lists in [concepts.md](../concepts.md#4-categories-and-the-multi-window-priority-rule) (also the count "eleven" there and in its glossary), [config.md](../reference/config.md#36-web_block) and [files-and-units.md](../reference/files-and-units.md#42-table-classification).
- Add tests next to `tests/test_heuristics.py` and run them.
- On the laptop: an override in `/etc/familymon` replaces the bundled YAML as a whole, so new entries must be added there too. An existing `policy.yaml` keeps its own `web_block.categories`. Old rows keep their labels until `classify --redo`.
