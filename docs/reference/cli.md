# familymonctl CLI reference

Exact synopsis, options, root requirement, side effects and exit codes of every `familymonctl` command, and whether it is safe to run against a live system. All pages: [the docs index](../README.md).

Side-effect classes used below:

| Class | Meaning |
|---|---|
| READ-ONLY | Reads files, DB or D-Bus state. Changes nothing (see caveats per command). |
| WRITES-STATE | Writes familymon files, DB rows or events. |
| TOUCHES-PROCESSES | Changes timekpr, Chrome policy, notifications, kills processes, or runs a long-lived process or server. |

"Root?" says whether you need `sudo` on the kid's laptop. All state is in `/var/lib/familymon`, which the monitored user cannot read, so run commands as `sudo familymonctl ...`. `yes in practice` means the code does not check the uid, but without `sudo` the command reads a separate dev state directory, or is refused access, and so does not act on the real one. `capture-supervise` does check.

## Entry point

- Console script: `familymonctl = "familymon.cli:main"`. `python -m familymon.cli` is equivalent.
- The deb installs `/usr/bin/familymonctl`, a `/bin/sh` wrapper that runs `exec /opt/familymon/venv/bin/python3 -I -m familymon.cli "$@"`. `-I` is Python's isolated mode, which keeps code in the caller's directory from running as root ([why](../develop/tamper-resistance.md#mcp-server-and-familymon-admin)). The wrapper does no root check, sets no environment and passes arguments and exit code through. In a dev checkout use `uv run familymonctl ...`.
- Every command and group also accepts click's `--help`.

Global option (before the subcommand):

| Option | Type | Default | Meaning |
|---|---|---|---|
| `-v`, `--verbose` | flag | off | DEBUG-level logging. Default is INFO. |

```bash
sudo familymonctl -v health
```

## Paths and environment that affect every command

The state directory holds the DB, the schedule, the policy and the other state files. It is `$FAMILYMON_STATE_DIR` if set, else `/var/lib/familymon` for root, else `~/.local/state/familymon` (dev runs only). See [State directory resolution](files-and-units.md#1-state-directory-resolution) and [the list of files](files-and-units.md#21-state-varlibfamilymon).

The monitored account is `$FAMILYMON_USER`, else the `user:` key of `policy.yaml`.

Config files (`schedule_extras.yaml`, `domains_starter.yaml`, ...) resolve in order: `$FAMILYMON_CONFIG_DIR/<name>`, `/etc/familymon/<name>`, bundled defaults. [`config set`](#config-set) writes its override to `$FAMILYMON_CONFIG_DIR` when that is set, else to `/etc/familymon`.

| Variable | Default | Used by |
|---|---|---|
| `FAMILYMON_STATE_DIR` | see above | all |
| `FAMILYMON_CONFIG_DIR` | unset | config lookup; `config set` target; the dashboard certificate |
| `FAMILYMON_USER` | `user:` in `policy.yaml` | `capture-supervise`, `heartbeat-once`, `schedule notify-tick` (the monitored account) |
| `FAMILYMON_INTERVAL` | `60` (seconds) | `capture-run`, `capture-supervise`, `conflicts` (duration estimate) |
| `FAMILYMON_DASH_USER`, `_PASS`, `_BIND`, `_PORT`, `_TLS` | see [Environment variables](config.md#14-environment-variables) | `dashboard`; `_TLS` also `dashboard-cert --if-enabled` |

Safety: run production commands with `sudo`. A non-root run silently reports on a separate dev directory.

## JSON output

`--json` is accepted by `status`, `health`, `events`, `personal-time`, `schedule show`, `enforce show`, `enforce plan`, `enforce grants`, `enforce games` (the listing; ignored with `--forget`), `routine show`, `policy get` and `policy validate`. It prints the return value of the function in `familymon/ops.py` that the command calls, verbatim, through `familymon.ops.to_json` (indent 1, sorted keys). The matching MCP tool returns the same object ([mcp.md](mcp.md)). Exit codes are the same as without `--json`: `health --json` still exits 2 or 4, `policy validate --json` exits 1 when the document is invalid. Errors are not JSON: they are click errors on stderr, exit 1.

## Index

| Command | Class | Root? | Safe preview |
|---|---|---|---|
| [`status`](#status) | READ-ONLY | yes in practice | itself |
| [`capture-once`](#capture-once) | WRITES-STATE, TOUCHES-PROCESSES | no (dev) | none |
| [`capture-run`](#capture-run) | WRITES-STATE, TOUCHES-PROCESSES | no (dev loop) | none |
| [`capture-supervise`](#capture-supervise) | WRITES-STATE, TOUCHES-PROCESSES | yes (refuses otherwise) | none |
| `capture-probe` (hidden, internal) | TOUCHES-PROCESSES | no | none |
| [`events`](#events) | READ-ONLY | yes in practice | itself |
| [`retention`](#retention) | WRITES-STATE (deletes files) | yes in practice | `--dry-run` |
| [`personal-time`](#personal-time) | READ-ONLY | yes in practice | itself |
| [`classify`](#classify) | WRITES-STATE | yes in practice | none |
| [`health`](#health) | READ-ONLY (see caveat) | yes in practice | itself |
| [`heartbeat-once`](#heartbeat-once) | WRITES-STATE | yes in practice | `health` |
| [`conflicts`](#conflicts) | READ-ONLY (see caveat) | yes in practice | itself |
| [`dashboard`](#dashboard) | TOUCHES-PROCESSES (network server) | no | none |
| [`relay`](#relay) | TOUCHES-PROCESSES for connect and disconnect, READ-ONLY for status | yes | none |
| [`dashboard-cert`](#dashboard-cert) | WRITES-STATE | yes in production | none |
| [`schedule import`](#schedule-import) | WRITES-STATE | yes in practice | none |
| [`schedule refresh`](#schedule-refresh) | WRITES-STATE | yes in practice | none |
| [`schedule show`](#schedule-show) | READ-ONLY | yes in practice | itself |
| [`schedule notify-tick`](#schedule-notify-tick) | TOUCHES-PROCESSES, WRITES-STATE | yes (delivers into the kid's session) | `--test` |
| [`enforce show`](#enforce-show) | READ-ONLY | yes in practice | itself |
| [`enforce plan`](#enforce-plan) | READ-ONLY (see caveat) | yes in practice | itself |
| [`enforce apply`](#enforce-apply) | TOUCHES-PROCESSES | yes in practice | `enforce plan` |
| [`enforce chargeback`](#enforce-chargeback) | TOUCHES-PROCESSES, WRITES-STATE | yes for a real run | `--dry-run` |
| [`enforce grant`](#enforce-grant) | TOUCHES-PROCESSES, WRITES-STATE | effectively yes | none |
| [`enforce grants`](#enforce-grants) | READ-ONLY | yes in practice | itself |
| [`enforce games`](#enforce-games) | READ-ONLY, or WRITES-STATE with `--forget` | yes in practice | itself |
| [`enforce games-off`, `enforce games-on`](#enforce-games-off-and-games-on) | TOUCHES-PROCESSES, WRITES-STATE | effectively yes | none |
| [`enforce youtube`](#enforce-youtube) | WRITES-STATE | effectively yes | none |
| [`enforce revoke`](#enforce-revoke) | TOUCHES-PROCESSES, WRITES-STATE | effectively yes | none |
| [`enforce web-block`](#enforce-web-block) | TOUCHES-PROCESSES, WRITES-STATE | yes for a real run | `--dry-run` |
| [`routine show`](#routine-show) | READ-ONLY | yes in practice | itself |
| [`routine start`](#routine-start) | TOUCHES-PROCESSES, WRITES-STATE | effectively yes | none (`routine show` for what applies now) |
| [`routine stop`](#routine-stop) | TOUCHES-PROCESSES, WRITES-STATE | effectively yes | none |
| `routine apply-requests` (hidden, internal) | TOUCHES-PROCESSES, WRITES-STATE | yes (run by `familymon-routine.service`) | none |
| [`programs`](#programs) | READ-ONLY (`list`), WRITES-STATE (`mark`, `forget`) | yes in practice | `mark --dry-run` |
| [`policy get`](#policy-get) | READ-ONLY | yes in practice | itself |
| [`policy validate`](#policy-validate) | READ-ONLY | yes in practice for the live policy | itself |
| [`policy set`](#policy-set) | WRITES-STATE | yes in practice | `policy validate` |
| [`config list`](#config-list) | READ-ONLY | no | itself |
| [`config get`](#config-get) | READ-ONLY | no | itself |
| [`config set`](#config-set) | WRITES-STATE | yes in practice (`/etc/familymon`) | `config get`; validates before writing |
| [`mcp`](#mcp) | TOUCHES-PROCESSES (long-running stdio server); its tools span all three classes | yes in production (`sudo`, `familymon-admin` group) | none |
| [`extension build`](#extension-build) | WRITES-STATE (files only) | no | none |

Command tree:

```
familymonctl [-v]
  status | capture-once | capture-run | capture-supervise | capture-probe (hidden) | classify | health
         | heartbeat-once | events | retention | personal-time | conflicts | dashboard
         | dashboard-cert | relay (connect | status | disconnect)
  mcp
  schedule  {import, refresh, show, notify-tick}
  enforce   {show, plan, apply, chargeback, grant, grants, games, games-off, games-on, revoke, web-block, youtube}
  routine   {show, start, stop, apply-requests (hidden)}
  programs  {list, mark, forget}
  policy    {get, validate, set}
  config    {list, get, set}
  extension {build}

--json on: status, health, events, personal-time, schedule show,
           enforce {show, plan, grants, games}, routine show, programs list,
           policy {get, validate}
```

## Exit codes

| Command | Code | Meaning |
|---|---|---|
| any | 0 | success |
| any | 1 | runtime error raised as a click exception (standard click behaviour) |
| any | 2 | click usage error: bad option or missing argument (standard click behaviour) |
| `heartbeat-once` | 0 / 0 / 1 / 2 / 3 | ok / idle (kid not logged in) / stale / dead / never |
| `health` | 2 | privacy violation (stderr message) |
| `health` | 4 | DB integrity not `ok` (stderr message) |
| `enforce apply` | 3 | refused: would cut off an active session, no `--force` |
| `enforce grant` | 3 | refused: would cut off an active session; the grant is not stored |
| `routine start` | 3 | bedtime or break refused: the current minute would be excluded while a session is active; nothing switched |
| `policy validate` | 1 | the document is invalid (one `! <error>` line per failing section on stderr; with `--json` the result on stdout) |
| `policy set`, `config set` | 1 | rejected by validation; nothing written |
| `mcp` | 0 | the client closed stdin (the server runs until then) |
| `mcp` | 1 | the `mcp` Python extra is not installed |

Note that `health` exit 2 and click's usage-error exit 2 share a number; a usage error prints click's usage text instead of the privacy message. `health --json` uses the same codes.

---

## status

Print runtime status: versions, state dir, what exists there.

```
familymonctl status [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | Print the result of `familymon.ops.status_summary` (the `status` MCP tool) as JSON. |

- Root: yes in practice. READ-ONLY. It does not open the DB. It asks `dpkg-query` for the installed package version and reads `policy.yaml` for the monitored user.
- Text output, one line each: `version: <package version>` (with ` (deb <version>)` when installed from the deb), `state_dir`, `db_path` with `exists=`, `screenshots_dir` with `exists=`, `policy: <path> (exists=...)`, `schedule: <path> (exists=...)`, `monitored user: <user>` or `(none: no policy user)`.
- JSON keys: `version`, `package_version`, `uid`, `state_dir`, `config_dir`, `monitored_user`, and `{path, exists}` objects `db`, `screenshots_dir`, `policy`, `schedule`.
- Use it to confirm which state directory a shell resolves to before running anything else.

```bash
sudo familymonctl status
```

## capture-once

Run a single capture tick and exit, in your own session. For local sanity checks (dev).

```
familymonctl capture-once
```

- No options. Root: not enforced in code. Class: WRITES-STATE and TOUCHES-PROCESSES.
- Opens the DB, runs one tick with the KWin Wayland backend (needs a KDE/Wayland session; the tick takes a screenshot through `spectacle`), and writes a capture row and possibly a screenshot.
- Output: `id=... active=... shot=... skipped=...`.
- Safety: capture reads the kid's windows and screen. Run it only in the session you mean to capture, and never as a way to peek at the kid's session (messaging windows are redacted by the capture pipeline, not by ad-hoc screenshots).
- Safe preview: none. Use a throwaway `FAMILYMON_STATE_DIR` for experiments.

```bash
FAMILYMON_STATE_DIR=/tmp/fm-test familymonctl capture-once
```

## capture-run

Run the capture loop inside your own graphical session until SIGINT. This is the dev loop; production uses [`capture-supervise`](#capture-supervise).

```
familymonctl capture-run
```

- No options. Root: not enforced in code (run it as yourself, not root: root cannot reach a KWin session). Class: WRITES-STATE and TOUCHES-PROCESSES (long-running). It writes your own dev state dir.
- Interval is `$FAMILYMON_INTERVAL` seconds (default 60).
- The packaged units do not run it. The dev-only user units under `deploy/systemd/user/` do; see [files-and-units.md](files-and-units.md).
- Undo: stop the process.

## capture-supervise

The production capture loop (`familymon-capture.service`).

```
familymonctl capture-supervise
```

- No options. Root: required; refuses otherwise ("capture-supervise runs as root"). Class: WRITES-STATE and TOUCHES-PROCESSES (long-running).
- Needs the monitored user: `$FAMILYMON_USER`, else `user:` in `policy.yaml`; otherwise it exits with an error.
- Every `$FAMILYMON_INTERVAL` seconds (default 60): asks logind about the user's session. No session: the tick is skipped and nothing is recorded. Otherwise it writes a one-time KWin window-list script (nonce, random name, mode 0644) into `/run/familymon/kwin` (dir 0711), runs `capture-probe` as the user through `setpriv --reuid=<uid> --regid=<gid> --init-groups --no-new-privs -- env -i ... python -I -m familymon.cli capture-probe`, deletes the script, then does game detection, pHash dedup and persistence as root.
- If the window list does not arrive no screenshot is taken (skip reason `window_list_unavailable`). A probe failure while a session exists writes a `capture_failed` event; a window-list push rejected by the sink (wrong D-Bus sender or wrong nonce) writes `capture_tamper`. A lock that logind reports and KWin denies writes `fake_lock`, and a program's window kept off the taskbar writes `hidden_window`; both ticks are recorded in full.
- Re-scans the Steam library every 30 minutes and remembers games seen installed (`known_games.json`).
- Personal time (`personal_time` in `policy.yaml`, re-read every tick together with the active grants): the probe is asked to skip the screenshot (reason `personal_time`, unless the session is locked or inactive, whose reason wins) and the row is flagged `personal_time` for the dashboard to hide its app and title. See [config.md](config.md) section 3.10. An unusable section is logged once (`personal time: policy unusable`) and monitoring continues in full.
- Safety: the supervisor, not the kid, owns the loop. Stopping it stops monitoring, so tell the parent first. Do not run a second copy by hand next to the unit.
- Undo: `sudo systemctl stop familymon-capture.service` (it restarts on boot while enabled).

## capture-probe

Hidden, internal. Not for operators. The root supervisor starts it as the monitored user once per tick: it reads a request (script path, nonce, suppress reason) as JSON on stdin, takes one in-session capture (window list through KWin, screenshot through `spectacle`, messaging redaction) and prints the already-redacted `CaptureResult` JSON on stdout. It sets itself non-dumpable (`PR_SET_DUMPABLE=0`). It writes no state. Running it by hand only makes sense when debugging the supervisor, inside the kid's session.

## classify

Classify captures that have no classification row yet. Heuristic only: app lookup via `.desktop` scan, domain lookup via bundled YAML, fallback `unknown`. Idempotent.

```
familymonctl classify [--limit INTEGER] [--redo]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--limit` | int | none | Cap the number of rows processed. Ignored with `--redo`. |
| `--redo` | flag | off | Discard all heuristic-sourced classifications and re-run the heuristics over the whole history (after a classification-policy change). VLM and bootstrap labels are kept. |

- Root: no check in code. Operates on `db_path()` of the running user. Class: WRITES-STATE.
- The schedule's group codes are added as `school` brand keywords (reads `schedule.yaml` if present).
- `--redo` deletes only rows whose source is `heuristic`, `domain` or `game_process`, then recomputes. Use it to relabel rows shown as `unknown` after a timer gap or after a policy change.
- Output: `classified N capture(s) (apps=... keys, domains=..., brands=...)` or `re-classified N ...` with `--redo`.
- Parent decides: `--redo` applies the current classification rules to all history. Change rules only after the parent has chosen the policy, not on one ambiguous data point.
- Verify: `sudo familymonctl health` (classified 24h and category lines).
- Undo: none for `--redo` beyond re-running it after reverting the rules.

```bash
sudo familymonctl classify
sudo familymonctl classify --redo
```

## health

Print a data-health report. Exits non-zero on a privacy violation. Run at the start of each iteration, before shipping changes.

```
familymonctl health [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | Print the result of `familymon.ops.health_summary` as JSON (`ok`, `exit_code`, `report`, `warnings`, `failures`, `heartbeat`, `capture_problems_today`, `unrecognised_programs`) and exit with `exit_code`. |

- Root: yes in practice (the DB is root-owned). READ-ONLY on data, but opening the DB can repair a damaged one.
- Exit 0: no privacy violation and the DB is intact (soft warnings may still be printed). Exit 2: privacy violation, message on stderr. Exit 4: DB integrity is not `ok`.
- A configured relay offline for five minutes adds a warning. Monitoring and the exit code are unchanged.
- What the report lines, warnings and exit codes mean and what to do: [verify, `familymonctl health`](../operate/verify-and-health.md#2-familymonctl-health).

```bash
sudo familymonctl health; echo "exit=$?"
```

## heartbeat-once

Run one capture-freshness check, log a heartbeat event, print status. Driven by a root timer so liveness is observed independently of the capture loop.

```
familymonctl heartbeat-once
```

- No options. Root: needed in practice (as root it asks logind about the monitored user's session; as anyone else it asks about your own, dev only). Class: WRITES-STATE (inserts a `heartbeat` event).
- Output: `heartbeat: <status> (last capture <N>s ago|n/a ago; session <label>)`.
- Exit code: `ok`=0, `idle`=0, `stale`=1, `dead`=2, `never`=3. A non-zero exit is deliberate: it marks the systemd unit failed. What each status means and its thresholds: [verify, Heartbeat](../operate/verify-and-health.md#3-heartbeat).
- Safe preview: `sudo familymonctl health` shows the same freshness without writing an event.
- Normally run by `familymon-heartbeat.timer` (root, every minute).

## retention

Delete screenshots older than the retention age. The daily `familymon-retention.timer` runs it.

```
familymonctl retention [--dry-run] [--days N]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--dry-run` | flag | off | Report what would be deleted; change nothing. |
| `--days` | int | `retention.screenshots_days` from `policy.yaml`, else 90 | Override the age; `0` deletes nothing. |

- Class: WRITES-STATE (deletes files). Root in practice: the state dir is root-owned.
- Prunes whole day directories under `<state>/screenshots/` whose date is older than the age (the directory name decides, not file timestamps), clears `screenshot_path` on the affected `capture` rows, removes emptied directories, and records one `screenshots_pruned` event when anything was deleted. Capture rows and classifications are never deleted. Symlinks, non-date directories and anything that is not a regular file are left alone.
- Output: `deleted N screenshot(s), X MB, from D day(s) (first to last); keeping 90 days (days before YYYY-MM-DD)`, and `cleared the screenshot path on N capture row(s)` when rows changed. With `--dry-run` the verbs are `would delete` and `would clear`.
- Exit: 0. A policy value that is not a whole number of days is a usage error (exit 1).
- Verify: `sudo familymonctl retention --dry-run` (reports 0 afterwards), `sudo familymonctl health` (screenshot count and size), `sudo familymonctl events --kind screenshots_pruned`.

## personal-time

Show today's personal-time window (`personal_time` in `policy.yaml`, with active grants folded in) and what it covered.

```
familymonctl personal-time [--day YYYY-MM-DD] [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--day` | date | today | Day to count hidden captures for. The window shown is always today's. An invalid value is an error, exit 1 (`day must be YYYY-MM-DD, ...`). |
| `--json` | flag | off | JSON keys `now`, `window` (`start`, `end`, `ends_at_bedtime`, `label`, or null), `active_now`, `day`, `hidden_captures`, `hidden_game_captures`, `hidden_game_minutes` (the counts are 0 when there is no DB). |

- Root: yes in practice (reads `policy.yaml`, `grants.json` and the DB, read-only). Class: READ-ONLY.
- Output: `personal time today: 20:00–22:00 (ends at the bedtime lock)` or `personal time today: none`; then `now HH:MM: in personal time (...)` or `now HH:MM: outside personal time (full capture)`; then, when a DB exists, `hidden captures on <day>: N (games: G, about M min)`. The minutes are `G` times `$FAMILYMON_INTERVAL`.
- An unusable section exits 1 with `personal_time in policy.yaml is unusable: ...`. The capture supervisor then monitors in full and logs the same.

## events

List the day's operational events from the capture DB.

```
familymonctl events [--day YYYY-MM-DD] [--kind TEXT]... [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--day` | text | today | Day to list. An invalid value is an error, exit 1 (`day must be YYYY-MM-DD, ...`). |
| `--kind` | text, repeatable | all kinds except `heartbeat` | Only these kinds, e.g. `--kind capture_failed --kind capture_tamper`. Give `--kind heartbeat` to see heartbeats. |
| `--json` | flag | off | JSON keys `day`, `count`, `events` (each `at`, `kind`, `data`). |

- Root: needed in practice (the DB is not readable by the kid). READ-ONLY: opens the DB with the read-only engine, so it never triggers recovery.
- Output: one line per event, `HH:MM:SS  <kind>  <data as JSON>`, then `N event(s) on <date>`. A missing DB is an error.
- The kinds and their `data` keys: [Event kinds](files-and-units.md#5-event-kinds).

```bash
sudo familymonctl events --day 2026-10-19
sudo familymonctl events --kind capture_failed --kind capture_tamper
```

## conflicts

List leisure-during-lesson conflicts for a day.

```
familymonctl conflicts [--day TEXT]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--day` | text `YYYY-MM-DD` | today | Day to evaluate. An invalid value is a usage error, exit 2. |

- Root: yes in practice. READ-ONLY (same DB-open caveat as `health`). Reads `schedule.yaml` and the DB in `/var/lib/familymon`.
- No schedule: prints `no schedule imported — run 'familymonctl schedule import' first` and exits 0.
- Joins captures with classifications for the day and estimates duration from `FAMILYMON_INTERVAL`.
- Output: `<date>: no conflicts` or `<date>: N conflict(s)` followed by one line per episode.

```bash
sudo familymonctl conflicts --day 2026-01-15
```

## dashboard

Start the FastAPI dashboard. Requires `FAMILYMON_DASH_USER` and `FAMILYMON_DASH_PASS`. What the page shows: [Use the dashboard](../dashboard/README.md). To turn it on: [Set up the dashboard](../dashboard/setup.md).

```
familymonctl dashboard [--bind TEXT] [--port INTEGER]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--bind` | text | `$FAMILYMON_DASH_BIND`, else `127.0.0.1` | Interface to bind. Use `0.0.0.0` for LAN exposure. |
| `--port` | int | `$FAMILYMON_DASH_PORT`, else `8765` | Port. `--port 0` is treated as unset. The buttons need a port below 1024 (443 recommended). |

- Root: no, and in production it deliberately does not run as root: the unit runs it as the `familymon` user with `FAMILYMON_STATE_DIR=/var/lib/familymon`. Class: TOUCHES-PROCESSES (long-running network server). It serves the state dir's DB (opened read-only) and `schedule.yaml`. The banner reads the newest heartbeat event and a red line summarises the day's `capture_failed` and `capture_tamper` events.
- Auth: HTTP Basic (realm `familymon`), one shared user and password from the two env vars. The app raises `RuntimeError` at startup if either is unset or empty. After 10 wrong passwords from one address within 15 minutes that address gets 429, even with the right password.
- `FAMILYMON_DASH_TLS=on` (also `1`, `true`, `yes`, any letter case) serves HTTPS with the certificate of [`dashboard-cert`](#dashboard-cert). `off`, `0`, `false`, `no`, empty or unset serves HTTP. Without a certificate, or with any other value, the command exits 1; it never falls back to HTTP.
- Routes (all authenticated): `GET /`, `GET /d/{YYYY-MM-DD}`, `GET /api/captures?day=`, `GET /api/stats?day=`, `GET /api/state`, `GET /api/day?day=`, `GET /study`, `GET /api/study`, `POST /routine`, `POST /extra`, `POST /games`, `POST /youtube`, `POST /todo`, `POST /study`. Metadata only; no screenshot bytes are served. There is no `/openapi.json`. The routes of the phone app are described in [Dashboard API](dashboard-api.md). With HTTPS, the foot of the page shows the phone code of [`dashboard-cert`](#dashboard-cert).
- Buttons (today's page: [routines](../dashboard/README.md#switch-a-routine) and [extra time](../dashboard/README.md#extra-time-today) and [no games](../dashboard/README.md#no-games-today)): the `POST` routes only leave a request file in `requests/`; root validates and applies it (`familymon-routine.path`). On TCP they need a port below 1024 (`FAMILYMON_DASH_PORT=443`; on a higher one, the default included, the page is view-only and says why) and a LAN or VPN bind: the buttons are not shown to a client on the laptop itself, loopback and SSH tunnels included, and its POST gets 403. A POST whose `Origin` does not match `Host` is refused too.
- uvicorn runs with `proxy_headers=False`: `X-Forwarded-For` is ignored.
- With TLS the installed service (`FAMILYMON_DASH_LINE=on`) also listens at `/run/familymon-line/dashboard.sock` with the same certificate. One started by hand does not. This private socket counts as another device and has its own password throttle.
- Safety: binding beyond `127.0.0.1` exposes the kid's activity timeline to the network, in clear unless `FAMILYMON_DASH_TLS=on`. Parent decides.
- Normally run by the system unit `familymon-dashboard.service`, which reads `/etc/familymon/dashboard.env` (root:root 0600) and is skipped if that file is missing.

```bash
FAMILYMON_DASH_USER=parent FAMILYMON_DASH_PASS='change-me' familymonctl dashboard --port 8765
```

## relay

```
sudo familymonctl relay connect https://guard.example.org
sudo familymonctl relay status [--json]
sudo familymonctl relay portal on|off
sudo familymonctl relay disconnect [--yes]
```

All of them require root. See [the relay](relay.md) for the code and checks.

- `connect` needs the running dashboard with TLS. It asks for the code, or reads it as a line from standard input. It pairs over HTTPS, replaces `/etc/familymon/relay.json` atomically, enables the service and restarts it with the new token. It never prints the token.
- `status` shows when the laptop connected or why it is offline. JSON has `state` (off, unknown, connected, lost, replaced, refused, dashboard or protocol), `message` and `since` (local time with offset, null when off). For an outage this is its start, or the time of pairing if there is no report. Setting the clock does not change how long an outage has lasted.
- `connect` and human-readable `status` for a paired laptop say that the server can read its [day report](relay.md#day-report-version-1).
- `portal on` lets [the server's own page](relay.md#the-servers-own-page-for-parents) show the recorded days with window titles and press the dashboard's buttons. `off` ends that at once. Both restart the dashboard. `connect` and `disconnect` switch it off. `status` says it when it is on (JSON: `portal`).
- `disconnect` asks first unless given `--yes`. It stops and disables the service and removes the file. To reconnect, get another code.

## dashboard-cert

Make the dashboard's self-signed certificate if there is none, or if it expires within 30 days, and print its SHA-256 fingerprint and phone code.

```
familymonctl dashboard-cert [--renew] [--new-key] [--if-enabled]
```

| Option | Meaning |
|---|---|
| `--renew` | Make a new one even if the current one is good. The key stays, and with it the phone code, so the app goes on as before. Restart `familymon-dashboard.service` afterwards: the running server still has the old one. Every browser warns again, and computers that trusted the old one need [the trust steps](../dashboard/certificate.md#renew-the-certificate) again. |
| `--new-key` | Renew with a new key. The phone code changes, and every phone with the app must be paired again. Restart the dashboard as after `--renew`. |
| `--if-enabled` | Do nothing unless `FAMILYMON_DASH_TLS` is on. Used by the unit's `ExecStartPre`. |

- Root: yes in production. Writes `dashboard-tls.crt` (0644) and `dashboard-tls.key` (root:`familymon` 0640) in `$FAMILYMON_CONFIG_DIR`, else `/etc/familymon`. Needs `openssl`.
- Valid for 825 days. The unit's `ExecStartPre` makes a new one when the service starts within 30 days of expiry, so the same trust steps are needed then.
- Output: the certificate path, its `SHA-256 fingerprint`, the `phone code` and `valid until`, plus a note when the key or the certificate is new.
- The phone code is the first 20 hex digits of the SHA-256 of the public key, for [pairing the app](../dashboard/certificate.md#phones-and-tablets). Every renewal keeps the key, also the automatic one. A key that cannot be read is replaced.
- The certificate names the host name, `<host>.local`, `localhost` and the addresses the laptop has at that moment. After an address change the host names still match, but opening the laptop by its new address brings the warning back; `--renew` and a restart include it.
- Making the browser accept it: [Stop the browser's certificate warning](../dashboard/certificate.md).

---

## schedule

View and import the school timetable. See also [config.md](config.md) for `schedule_extras.yaml`.

### schedule import

Import a timetable export into the schedule (overwrites the current one). For Kings InterHigh: save the JSON from `GET /student/api/timetable/week` and pass the file.

```
familymonctl schedule import [--format [kingsinterhigh]] SOURCE
```

| Argument / option | Type | Default | Meaning |
|---|---|---|---|
| `SOURCE` | existing file | required | The saved JSON export. |
| `--format` | choice `kingsinterhigh` | `kingsinterhigh` | Timetable export format. It is the only format. |

- Root: yes in practice. Class: WRITES-STATE: overwrites `/var/lib/familymon/schedule.yaml`.
- Reads `schedule_extras.yaml` (excluded subjects, extra blocks, breaks) and applies it over the parsed lessons. An unusable extras file is an error (`schedule_extras.yaml is unusable: ...`).
- Refuses, exit 1, and keeps the current schedule when the file is not JSON (`<SOURCE> is not JSON: ...`), when it is not understood as the format (`timetable export not understood as kingsinterhigh: ...`), or when it yields no lessons (`... no lessons found in it (the current schedule is kept)`).
- Before writing, copies the current `schedule.yaml` to `schedule.yaml.prev` (one level of undo; copy it back by hand as root).
- Output: `imported N block(s) -> path (timezone: ...; X school, Y extra, excluded subjects: ...|none; Z break(s))`, then one `  break: LABEL (cats blocks suspended)` line per break, with `[in progress — no lessons today]` when a break covers today.
- Safety: the import overwrites the schedule, and every consumer reads this one file.
- Undo: `sudo cp /var/lib/familymon/schedule.yaml.prev /var/lib/familymon/schedule.yaml` (one step back; further back, re-import an older export). There is no dry-run.

```bash
sudo familymonctl schedule import ~/Downloads/week.json
```

### schedule refresh

Re-apply the parent extras to the current schedule without an export. Imported lessons are kept as they are; exclusions, custom blocks and breaks are rebuilt from the extras file.

```
familymonctl schedule refresh
```

- No options. Root: yes in practice. Class: WRITES-STATE (rewrites `/var/lib/familymon/schedule.yaml`).
- Keeps only blocks with category `school` and the timezone, then reapplies extras.
- No schedule: ClickException, exit 1 (`no schedule at ... — run 'familymonctl schedule import' first`). An unusable extras file: exit 1 (`schedule_extras.yaml is unusable: ...`), schedule unchanged.
- Output: `refreshed N block(s) -> path (...)` plus break lines.
- Use after changing `schedule_extras.yaml` (with [`config set`](#config-set) or by hand). Keeps the previous file as `schedule.yaml.prev`, like `schedule import`.

### schedule show

Print the current weekly schedule.

```
familymonctl schedule show [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | JSON keys `path`, `exists`, `timezone`, `blocks`, `breaks` (each with `label` and `in_progress`), `count`, `by_category`. Before the first import: `exists: false` and empty lists. |

- Root: yes in practice (the file is in `/var/lib/familymon`). READ-ONLY.
- No schedule: prints a hint and exits 0 (not an error).
- Output: blocks grouped by day as `HH:MM-HH:MM  category subject [notify]`, then `N block(s) total` and breaks.

### schedule notify-tick

Pop a desktop notification for notify-flagged blocks starting now, and a warning when a distraction is seen during the lesson in progress. Runs every minute from `familymon-notify.timer` as root and delivers into the monitored user's session (through `runuser` and their session bus). Per-day watermark files prevent repeats.

```
familymonctl schedule notify-tick [--test] [--no-warn] [--warn-cooldown INTEGER]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--test` | flag | off | Send a sample notification now and exit. Reads no schedule. |
| `--no-warn` | flag | off | Skip the live lesson-conflict warning. |
| `--warn-cooldown` | int (minutes) | 5 | Minutes between repeated warnings for the same lesson and category. |

- Root: yes in production (it reads root state and delivers into the kid's session). A non-root dev run notifies into your own session. Class: TOUCHES-PROCESSES (notifications) and WRITES-STATE (`notified.json`, `warned.json` in the state directory; each is updated only when the notification or warning was actually delivered, so one that could not be delivered is retried on the next tick; a block-start notice only within two minutes of the block's start, after that it is never shown).
- Personal time: while the policy's `personal_time` window is in effect, one notice per day ("Personal time", with the end time, that no screenshots are taken, that app names and titles are hidden, and that game time still counts). Marked in `personal_time_notified.json` only when delivered, so a kid who logs in later in the window still gets it. Prints `notified: personal time`. Runs before the schedule is read, so it works without a schedule.
- No schedule: returns silently, exit 0.
- Block-start notifications: one per due block per day; prints `notified: N`. With no session to notify, nothing is marked done.
- Live warning: only while a `school` block is in progress and a DB exists; looks at the last 3 minutes of captures; prints `warned: <category> during <subject>`.
- Safe preview: `--test` sends one harmless notification. Verify delivery through the desktop's notification history or D-Bus state, never a raw screenshot of the kid's session.

With `--test` the command prints `test notification sent`, or `no session to notify` when the monitored user is not logged in.

```bash
sudo familymonctl schedule notify-tick --test
```

---

## enforce

Drive timekpr-next from the enforcement policy (`policy.yaml`). Runs on the machine timekpr enforces. Use `sudo`: the policy and grants are root-only (the help text says root or the `timekpr` group; the code does not check the uid except for process closing in `web-block`). Live state is read over D-Bus because [timekpr 0.5.10's CLI misprints booleans](../operate/troubleshoot.md#booleans-misreported-by-timekpra); changes are written by running the `timekpra` command-line tool (so it must be installed and on `PATH`).

All commands that compute a desired state first:

1. Read `policy.yaml` from the state directory. Missing: `no policy at <path> — write one first (familymonctl policy set, or copy /usr/share/familymon/policy_example.yaml there)`. Unparsable: `policy.yaml is unusable: ...`. Both exit 1.
2. Resolve the policy `user` with the system user database. Unknown user: ClickException (`user '<name>' does not exist`).
3. Scan that user's Steam library and build the timekpr settings.
4. Fold in today's active grants from `grants.json`.

Config keys are documented in [config.md](config.md). Gotchas for the timekpr backend are in [../operate/troubleshoot.md](../operate/troubleshoot.md).

Parent decides: every value in `policy.yaml` is policy. Agents apply what the parent chose and present trade-offs; they do not change limits on inference.

### enforce show

Print the live timekpr state for USER (default: the policy's user), read over D-Bus.

```
familymonctl enforce show [--json] [USER]
```

| Argument / option | Type | Default | Meaning |
|---|---|---|---|
| `USER` | text | the policy `user` | Account to show. Without it `policy.yaml` is read for `user:`; no policy is an error (`no policy at <path>; give a user name explicitly`), as is a policy without `user` (`policy.yaml has no 'user'`). |
| `--json` | flag | off | JSON keys `user`, `active_sessions`, `lockout`, `allowed_weekdays`, `allowed_hours` and `daily_limits` (per full day name), `playtime` (`enabled`, `daily_limits`, `activities` with `mask` and `description`). |

- Root: yes in practice. READ-ONLY.
- Output: user, active sessions, lockout, allowed weekdays; per day mon to sun the allowed-hours span (`HH:00-HH:59` for a contiguous run of whole hours, else timekpr's spelling, `(none)` when empty) and `limit=unlimited` or `limit=<n>s` (`unlimited` means 86400 s or more); whether playtime is enabled and, if so, the playtime limits (same labels, `;`-separated) and `activity: mask [description]` lines.

```bash
sudo familymonctl enforce show
sudo familymonctl enforce show --json kid
```

### enforce plan

Dry run: show what `apply` would change. Applies nothing.

```
familymonctl enforce plan [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | JSON keys `user`, `changes` (each `setting`, `live`, `desired`), `count`, `up_to_date`, `safe_now`, `reasons`. |

- Root: yes in practice. Reads `policy.yaml`, the Steam library, `grants.json` and live D-Bus state. Changes nothing in timekpr or the policy, but it does record newly seen Steam games in `known_games.json` and drop expired grants from `grants.json`.
- Nothing to change: `<user>: live state matches policy — nothing to do`.
- Otherwise: `<user>: N change(s) needed` and per change `<setting>: live: ... desired: ...`.
- If applying now would be unsafe it prints `!! applying NOW would be unsafe:` with reasons and a note that `apply` refuses without `--force`. Exit code stays 0.
- Always run this before `apply`.

```bash
sudo familymonctl enforce plan
```

### enforce apply

Apply the policy to the live timekpr daemon (minimal diff).

```
familymonctl enforce apply [--force]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--force` | flag | off | Apply even if it would cut off an active session right now. |

- Root: yes in practice. Class: TOUCHES-PROCESSES (changes are made by running `timekpra`, one call per change, aborting on the first failure). When it applied something and the DB exists it writes a `policy_applied` event (`user`, `changes` as setting names, `forced`); nothing when up to date or refused.
- No changes: prints `nothing to do`, exit 0.
- A window that excludes the current time is not unsafe when the live hours already exclude it, unless the change brings in a `terminate`, `kill` or `shutdown` lockout. This lets the hourly run converge at night, after a manual bedtime or an expired grant.
- Unsafe without `--force`: prints reasons to stderr and exits 3 (`refusing to apply — it would cut off an active session`).
- Otherwise prints the changes, applies them and prints `applied N change(s) to <user>`.
- Safety: narrowing allowed hours to exclude the current hour while the kid is logged in ends the session. Do not pass `--force` unless the parent said so; otherwise wait for logout. `familymon-enforce.service` runs this hourly and will show failed on exit 3.
- Preview: `enforce plan`. Verify: `enforce show` after a few seconds (timekpr picks some changes up on its own poll). Undo: restore the policy (for example [`policy set`](#policy-set) with `policy.yaml.prev`) and apply again.
- For a one-off exception use [`enforce grant`](#enforce-grant), never a raw `timekpra --setallowedhours` (persistent, and the reconciler reverts it).

```bash
sudo familymonctl enforce plan
```

Read the plan output first. Then, as a separate step:

```bash
sudo familymonctl enforce apply
```

### enforce chargeback

Charge game minutes that timekpr does not see to the user's PlayTime budget: browser games, and programs that the parent [called a game](#programs) and timekpr cannot find. One reconcile tick (run from `familymon-chargeback.timer` every 5 minutes).

```
familymonctl enforce chargeback [--dry-run]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--dry-run` | flag | off | Report what would be charged; change nothing. |

- Root for a real run (`timekpra` needs root or the `timekpr` group; the watermark is in the root state directory). Class: TOUCHES-PROCESSES and WRITES-STATE: subtracts from the timekpr PlayTime counter (`timekpra --setplaytimeleft`), writes `playtime_charges.json`, writes a `playtime_chargeback` event to the DB. `--dry-run` is READ-ONLY.
- Reads `/var/lib/familymon/captures.db` strictly read-only. If the stored watermark is above the DB's newest capture id (the DB was replaced or recovered), the watermark is reset for today instead of silently never charging again.
- Policy keys: without `games.enabled` it prints `chargeback disabled (needs games.enabled)` and exits 0. Browser games are charged only with `games.charge_browser_games`. `games.charge_browser_games_when` is `visible` (default) or `focused`; any other value is an error. The per-run cap is 1800 s.
- No capture DB yet: prints `<user>: no capture DB at ... yet — nothing to charge`, exit 0.
- Output (dry run): `<user>: [when] N uncharged capture(s) of games (~Ns); charged today so far Ns`. Real run: `<user>: charged Ns for N browser-game capture(s)` (suffix ` (capped; more next tick)`), or `<user>: nothing new to charge`.
- Parent decides: whether browser games count against play time, and whether `visible` or `focused` windows count.

```bash
sudo familymonctl enforce chargeback --dry-run
```

### enforce grant

One-off grant for today, applied immediately and honored by the reconciler. `--until` widens today's allowed-hours window (expires on its own, never reverted by `familymon-enforce.timer`); `--playtime` adds game minutes; `--total-time` adds minutes to today's total limit.

```
familymonctl enforce grant [--until HH:MM] [--from HH:MM] [--playtime DURATION] [--total-time DURATION] [--note TEXT] USER
```

| Argument / option | Type | Default | Meaning |
|---|---|---|---|
| `USER` | text | required | Account to grant to. Must equal the policy `user` (for `--playtime` as well). Otherwise: `policy user is 'kid', not '<user>'`, exit 1. |
| `--until` | `HH:MM` | none | Extend today's allowed hours until this time (inclusive). Must not be earlier than `--from` (default now), otherwise `--until HH:MM is already past (now HH:MM)`, exit 1. |
| `--from` | `HH:MM` | now | Grant start. |
| `--playtime` | duration | none | Extra game minutes today, e.g. `20m` or `1h` (counter adjust). |
| `--total-time` | duration | none | Extra time today on top of `daily_limits`, inside the allowed hours (counter adjust). |
| `--note` | text | empty | Why; kept with the grant. |

- Root: effectively yes (writes `grants.json` and the DB, and calls timekpr). Class: TOUCHES-PROCESSES and WRITES-STATE. No dry-run and no `--force`.
- At least one of `--until`, `--playtime` or `--total-time` is required, otherwise ClickException. They may be combined; durations are checked before anything is applied, then `--until` is processed first.
- While a bedtime or a break switched on by hand is on or about to start, `--until` is refused (for example `bedtime was switched on by hand; stop that first (routine stop)`, exit 1). `--playtime` and `--total-time` alone are not affected.
- Durations: `2h30m`, `45m`, `90s`, or an integer or digits (seconds). An invalid duration is an error, exit 1. `--until` and `--from` must be `HH:MM` (`until must be HH:MM (00:00-23:59), got ...`).
- `--until` path: stores the grant, recomputes the desired state (policy plus grants) and runs the live-session guard that `enforce apply` runs, because applying the grant would also apply any policy change still pending on disk. If the whole plan is safe, it applies the timekpr changes and writes a `grant_hours` event. If the whole plan would cut the active session, only today's widened `allowed_hours[<today>]` change is applied and the rest is deferred. If the policy is missing or unusable, it errors. On any failure it removes only the grant it was adding; earlier grants of the day stay. Output: `<user>: allowed until END today (START-END); N timekpr change(s) applied`, plus, when something was deferred, `pending policy changes NOT applied (would cut the active session): <settings> — enforce plan, then enforce apply`.
- Refusal, exit 3: when even today's window would not cover the current time (for example `--from` later today while a pending policy change excludes now), nothing is stored. The CLI prints the reasons and a hint to apply the pending policy first (`enforce plan`, then `enforce apply`) or wait for logout. The MCP error text starts `refusing to apply the grant — it would cut off an active session:`.
- `--playtime` path: adds seconds to the timekpr counter (`timekpra --setplaytimeleft`) and writes a `grant_playtime` event. It is not stored in `grants.json`, so `enforce grants` does not list it. The hourly reconciler never touches that counter, so the minutes are not reverted. Output: `<user>: +Ns game time today`.
- `--total-time` path: the same with timekpr's counter for the whole day (`timekpra --settimeleft`) and a `grant_total_time` event. Output: `<user>: +Ns total time today`. A weekly or monthly limit set in timekpr itself still holds.
- Parent decides: every grant. Do not grant on the kid's request alone.
- Verify: [`enforce grants`](#enforce-grants), then `enforce show`. Undo: [`enforce revoke`](#enforce-revoke) (hours only; playtime and total time are counter adjustments and have no revoke).

```bash
sudo familymonctl enforce grant kid --until 21:30 --note "family event"
sudo familymonctl enforce grant kid --playtime 30m --note "weekend"
```

### enforce grants

List today's active one-off grants.

```
familymonctl enforce grants [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | JSON keys `grants` (each `user`, `day`, `start`, `end`, `note`) and `count`. |

- READ-ONLY. Reads `grants.json` from the resolved state directory (use the same user, usually root, that created the grants).
- Output: `no active grants`, or one line per grant: `  user: day start-end  note`.

### enforce revoke

Drop today's hour grants for USER and converge back to policy (guarded).

```
familymonctl enforce revoke USER
```

- Also drops the grant of the dashboard's **Keep open** button (note `dashboard button`). Game minutes are not taken back.
- `USER`: required. No `--force`. Root: effectively yes. Class: TOUCHES-PROCESSES and WRITES-STATE (`grants.json`, timekpr). No event is written.
- If narrowing would cut off an active session it removes the grants but leaves timekpr unchanged and prints `revoked N grant(s); timekpr NOT narrowed now (would cut the active session) — the reconciler converges once safe`; exit 0.
- Otherwise prints `revoked N grant(s); M timekpr change(s) applied`.
- `USER` must be the policy `user`; otherwise `policy user is 'kid', not '<user>'`, exit 1, and nothing is changed.

```bash
sudo familymonctl enforce revoke kid
```

### enforce games

List the game directories familymon budgets: the ones remembered in `known_games.json` plus whatever is installed now.

```
familymonctl enforce games [--forget DIR]... [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--forget` | directory, repeatable | none | Stop treating this remembered game dir as a game. |
| `--json` | flag | off | JSON keys `games` (each `dir`, `installed`) and `count`. Ignored with `--forget`. |

- Root: needed in practice (`known_games.json` is root-only). Without `--forget` it is READ-ONLY and prints one line per dir, adding `(not installed now)` for dirs that no longer exist.
- A game seen installed stays on the list after it disappears from the Steam library, so hiding a game's files does not remove its PlayTime mask. Only the parent removes one, with `--forget`. A dir that is still installed is re-added on the next scan. A dir that is not remembered is an error.
- The next `enforce apply` (hourly) updates timekpr's masks.
- The list takes at most 300 games. When it is full, everything under a Steam library counts as a game, and timekpr shows `Steam games` instead of the single names. If the names look made up, forget them.
- `--forget` copies `known_games.json` to `known_games.json.prev` before rewriting it (one level of undo, by hand as root).
- Parent decides which games stay on the budget.

```bash
sudo familymonctl enforce games
sudo familymonctl enforce games --forget /home/kid/.local/share/Steam/steamapps/common/OldGame
```

### enforce games-off and games-on

No games for the rest of today, and back: what it does and what it leaves alone is in [No games today](../operate/today.md#no-games-today).

```
familymonctl enforce games-off
familymonctl enforce games-on
```

- `games-off` stores the wish in `routines.json` and tells the kid. The game time left is taken away two to three minutes later by the tick of [`enforce web-block`](#enforce-web-block), which also blocks the game sites. Refused without a game budget, when timekpr does not answer, when games are off already, and in the last minutes before midnight.
- `games-on` adds the seconds that were put aside to timekpr's counter and lifts the site block at once.
- While games are off, `enforce grant --playtime` is refused.
- They write the events `games_off` and `games_on`.

### enforce youtube

YouTube in Chrome for the rest of today: what it does and what it leaves alone is in [YouTube today](../operate/today.md#youtube-today).

```
familymonctl enforce youtube {block|allow|usual}
```

It stores the choice in `routines.json`, tells the kid, writes the event `youtube` and starts the tick of [`enforce web-block`](#enforce-web-block) at once. `usual` ends it. `block` and `allow` are refused when `web_block` is off, and all three when it is so already.

### enforce web-block

Reconcile Chrome's managed policy to lesson-time web blocking. One tick (`familymon-webblock.timer`, every minute): while a school block is in progress, `URLBlocklist` is the configured distraction domains; otherwise the key is dropped. A routine switched on by hand goes first: `school` raises the block, `free` keeps it down ([`routine`](#routine)). When the sweep closes apps during school time switched on by hand with no lesson on, the kid's notice says "School time — switched on by your parent". Idempotent; writes only on change.

```
familymonctl enforce web-block [--dry-run] [--schedule FILE]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--dry-run` | flag | off | Show the desired Chrome policy; write nothing and kill nothing. |
| `--schedule` | existing file | `/var/lib/familymon/schedule.yaml` | Schedule YAML to evaluate. |

- Needs `web_block.enabled: true` and a string `user` in `policy.yaml`. A bad `web_block` config is an error.
- A real run without `--schedule` also writes today's limits from timekpr to `limits.json`, for [the dashboard's figures](../dashboard/README.md#game-time-left). It does so last, however the block went, and also when web blocking is off. A failure is only logged (`today's limits not published`).
- Root for a real run. Class: TOUCHES-PROCESSES and WRITES-STATE. Writes `/etc/opt/chrome/policies/managed/familymon.json` (a write failure for lack of permission says to run as root), writes `web_block` and `lesson_close` events to the DB, may send the user a notification, and may close forbidden processes.
- The process sweep scans whenever web-block is enabled, but closes processes only while a lesson is in progress and only as root. It refuses uid 0. Matching processes of the policy user get SIGTERM, then SIGKILL after a 3 s grace.
- No schedule file and web-block enabled: prints a warning that nothing will be blocked until one is imported.
- While `web_block.enabled` is true the file always holds the base keys `DnsOverHttpsMode: "off"`, `EncryptedClientHelloEnabled: false`, `DeveloperToolsAvailability: 0`, plus `ExtensionInstallForcelist` and a `3rdparty` entry for the extension (from [`extension build`](#extension-build)) when the build ships one. `web_block.block_private` is `lessons` (default), `always` or `off`; when private windows are blocked (`always`, or `lessons` during a lesson) the keys `IncognitoModeAvailability: 1` and `BrowserGuestModeEnabled: false` are added. During a lesson the document also gets `URLBlocklist` and, if there are allowed domains, `URLAllowlist`. Default blocked categories: `messaging`, `social`, `games`. Never blocked: `meet.google.com`, `teams.microsoft.com`, `zoom.us`.
- Dry-run output: the plan description, a school-break line if any, and when a document exists the extension, private-window setting, policy file path (exists or absent), block set, the desired JSON and `change needed: yes|no`; then, when enabled, `forbidden apps running now (closed only during a lesson): ...`.
- A real run without `--schedule` then looks after a manual [`break`](#routine-start), once the block and the sweep are done or have failed: it gives timekpr the hours after the break once it has begun, keeps the laptop awake, and after the end puts the hours and the lockout back. A `terminate`, `kill` or `shutdown` lockout waits until the current time is allowed again. It prints `break: <setting>: <old> -> <new>` for each change. An error there is printed and does not stop the web block. This part does not need `web_block.enabled`.
- Real output: `converged: ...`, `updated: ...`, or `closed during <subject>: names (N process(es))`.
- Safety: this can kill the kid's browser mid-lesson. Chrome's URLBlocklist only applies on navigation; already-open tabs are sent to a "blocked" page by the extension. Chrome started with `--disable-extensions` runs without it, so the sweep closes it. Dry-run still scans processes (read-only).
- Verify: `--dry-run`, then check the policy file. Undo: set `web_block.enabled: false` in `policy.yaml`; the next real run as root deletes `/etc/opt/chrome/policies/managed/familymon.json` entirely (base keys included) and records a `web_block` event. Disabled mode also skips the process sweep.

```bash
sudo familymonctl enforce web-block --dry-run
```

---

## routine

Switch a routine on by hand, over the schedule: `school` puts the lesson block up (needs `web_block.enabled: true`), `free` keeps it down, `bedtime` locks the session after a notice of two to three minutes, `break` does the same for a while and keeps the laptop awake. What each one does: [Switch a routine](../dashboard/README.md#switch-a-routine). What it overrides: [concepts, manual routines](../concepts.md#51-manual-routines-the-parents-override-for-today).

One routine at a time: a new one replaces the one that is on, except that a `break` lies on top of `school` or `free`. It ends at `--until` (today, exclusive), else at midnight (a break after 30 minutes), or at `routine stop`.

### routine show

```
familymonctl routine show [--json]
```

- Prints what is on by hand (or that the schedule applies), the web-block decision for this moment, and today's manual routines with their source (`cli`, `mcp`, `dashboard`).
- `--json` keys: `now`, `manual` (`routine`, `label`, `start`, `end`, `until`, `source`, `note`, or null; `until` is null for the rest of the day), `continues` (the routine under a break that still holds after it, or null), `school_block` (bool), `web_block` (the same sentence as the `web-block` dry run, null without `policy.yaml`), `today` (list of periods), `todo_holds` (the [to-do list](#todo) alone keeps school time on), `todo_error` (why the list cannot be used, or null).
- `school_block` is computed from the policy, schedule and clock. It does not say that Chrome already has the file; for that see `enforce web-block --dry-run`.

### routine start

```
familymonctl routine start {school|free|bedtime|break} [--until HH:MM] [--note TEXT]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--until` | `HH:MM` | end of the day; a break: 30 minutes after the lock | End, today, exclusive. Must be later than the start. `00:00` is midnight, not for a break. |
| `--note` | text | empty | Kept with the routine. |

- Needs `policy.yaml` with a `user`. Writes `routines.json` and a `routine_start` event, starts a web-block tick at once, and sends the kid a desktop notice.
- `bedtime` and `break` also write today's allowed hours and the lockout to timekpr, and nothing else. Other pending policy changes stay pending.
- `school` and `free` also write today's allowed hours when the laptop is closed by its normal hours (policy and grants), or when `--until` lies outside them: it is then open from now until `--until`; without `--until` until the normal hours begin again, or midnight. An open laptop without `--until` keeps the closing time it has. An end that would close the laptop within the notice of two to three minutes is refused. The command prints when the laptop closes: `the laptop is open until 22:41, also outside its normal hours`. In the early morning that is the bedtime, if `--until` reaches into the normal hours. The daily limit still holds, and the command says when it is used up.
- Bedtime and break are refused when the day ends before the notice does, and `bedtime` also when `--until` falls in the same clock hour as the start of a bedtime that has not begun (timekpr holds one minute range per hour).
- Starting `bedtime` while a bedtime is on only changes its end. There is no second notice. Once it has begun, any later time than now is accepted, the same clock hour as the start included.
- `break` ends with today's allowed hours (policy and grants) at the latest, whatever `--until` says. When they shrink while it runs, it ends earlier. It is refused when they end before the lock, and while a manual `bedtime` is on. Started again during a break it moves the end, without `--until` to 30 minutes from now.
- `break` starts the transient unit `familymon-awake.service`, which holds off sleep, also by the lid, until the end. If that fails, the break still holds and the journal says that the laptop may fall asleep.
- When timekpr does not take a bedtime or a break, nothing is recorded (the same for `routine stop` ending one).
- Safety: `school` closes other browsers and `forbid_apps` matches at the next tick. `bedtime` and `break` lock the session. Parent decides.

```bash
sudo familymonctl routine start school --until 15:00
sudo familymonctl routine start free
sudo familymonctl routine start bedtime
sudo familymonctl routine start break
sudo familymonctl routine show
```

### routine stop

```
familymonctl routine stop
```

- Ends the routine that is on; the schedule applies again. During a break it ends the break only, and school or free time underneath goes on (`stopped Break; Free time goes on`). With nothing on it prints `nothing was switched on by hand`, exit 0. It does not stop a lesson from the timetable or a bedtime from `allowed_hours`; use `start free` or a grant for those.
- When the laptop would close within that time without the `school` or `free` that was on, it closes two to three minutes later (`stopped Free time; the laptop closes at 22:23`), and the kid is told to save their work.
- Ending a bedtime or a break puts today's allowed hours and the lockout back. If that would cut the active session (stopped during the notice while the policy itself excludes the current time), timekpr is left alone and the hourly reconciler converges.
- Writes a `routine_stop` event.

---

## todo

The child's to-do list. A parent puts tasks on it and approves them when they are done. Approving also works on the [dashboard](../dashboard/README.md#the-to-do-list) and in the app. There are no MCP tools for it yet.

With `todo: {enabled: true}` in the policy (it needs `web_block.enabled`), the day **stays in school time** until every task of the day is approved, on weekends and in school breaks too:

- The same sites are blocked as in a lesson, and other browsers and `forbid_apps` are closed. YouTube stays as it is without a lesson; [`enforce youtube`](#enforce-youtube) works as always. Game time and the laptop's hours do not change.
- A lesson, the morning rule and school time by hand go first, and say so on the blocked page. The list holds what is left of the day.
- `routine start free` lifts it, until that ends. It works also when the list is damaged.
- A list that cannot be read holds the day, and never stops the lesson rules. `enforce web-block` prints a warning, `routine show --json` has it in `todo_error`.
- The last approval opens the day at once.

The child sees today's tasks on a page of their own, [My to-do list](../what-your-child-sees.md#the-childs-to-do-list), and can say there that one is done (`claimed`). Some commands exist only for the [units](files-and-units.md) and are not in `--help`: `child-list` serves the page, `todo apply-claims` takes what the child marked, `todo study-fetch` and `todo study-apply` look after [study tasks](#study-tasks), `todo study-list-fetch` and `todo study-list-apply` get what a parent can pick on the dashboard. A parent approves the tasks; only a study task can be approved without one.

### todo show

```
familymonctl todo show [--day YYYY-MM-DD] [--json]
```

- Prints the tasks of a day (default today) with their id and state: `open`, `claimed` (the child says it is done) or `approved`. Tasks for other days follow.
- `--json` keys: `day`, `tasks` (`id`, `title`, `every` (day names, or null for a one-off task), `start`, `holds_from`, `state`, `counts`, and for a [study task](#study-tasks) `study`), `other_tasks`, `unfinished` (a task that counts on that day is not approved), `enabled` (`todo.enabled` in the policy), `enforced` (`enabled`, and `web_block` is on).

### todo add

On the dashboard or in the app, [**Add a task**](../operate/today.md#a-task-in-your-own-words) uses the same rules as this command.

```
familymonctl todo add TITLE [--every DAYS] [--start YYYY-MM-DD] [--dry-run]
familymonctl todo add --study-week N [--study-subject S] [--min-right P] [--ask-parent]
                      [--start YYYY-MM-DD] [--dry-run] [TITLE]
familymonctl todo add --study-theme ID [--study-theme ID ...] [--min-right P] [--ask-parent]
                      [--start YYYY-MM-DD] [--dry-run] [TITLE]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--every` | `daily`, `weekdays`, `weekends`, or days such as `mon,thu` | once | The days on which the task comes back. A one-off task stays on the list until it is approved. |
| `--start` | date | today | First day, today or later. |
| `--study-week` | 0 to 99 | | A [study task](#study-tasks): finish the questions of this school week. TITLE is then "Finish Week N" unless you give one. Not with `--every`: a week is finished once. |
| `--study-theme` | id, repeatable | | A [study task](#study-tasks) for one theme; `todo study` has the ids. Several give a task for each, "Finish: " and the theme's title, all of them or none. A TITLE of your own goes with one theme only. Not with `--study-week` or `--every`. |
| `--study-subject` | text | | Which subject of `--study-week`. Needed only when the week has several. |
| `--min-right` | 0 to 100 | 60 | How many percent of the questions must be right. |
| `--ask-parent` | flag | off | A parent looks first, also when enough is right. Without it the task is then **approved by itself**. |
| `--dry-run` | flag | off | Shows what would be added and saves nothing. |

A task for today counts today when it is school time at that moment or the list is still unfinished. Otherwise the day has opened already: the task is shown at once and counts from the next day (`holds_from`).

### todo study

```
familymonctl todo study [--json]
```

- Asks the study app what there is and prints each week of a subject with its themes: the id, the title, how many questions are answered ("10 of 14 questions"), how many were right, "finished", and which unfinished tasks have it already ("on the list", or "partly on the list" for a week). READ-ONLY.
- `--json` keys: `weeks`, and `missing` (how many themes cannot be used now, null when that is not known). A week has `week`, `subject`, `total`, `closed`, `right`, `finished`, `covered` (unfinished tasks have all of it, so it cannot be added), `tasks` (`id` and `title` of the unfinished tasks that have a part of it) and `themes`. A theme has `id`, `title` and the same keys from `total` to `tasks`.
- The numbers count all rounds together, as for the tasks. A theme without questions is left out.
- Without [`study`](config.md#311-study) in the policy, or when the study app cannot be reached: exit 1.

### todo approve and todo send-back

```
familymonctl todo approve TASK_ID [--day YYYY-MM-DD]
familymonctl todo send-back TASK_ID [--day YYYY-MM-DD]
```

`approve` says, as a parent, that the task is done on that day (default today). `send-back` takes back the child's "done" or an approval. The kid gets a desktop notice when it is about today.

### todo remove

Use **Take off** on the dashboard or in the app for unfinished tasks.

```
familymonctl todo remove TASK_ID
```

Takes the task off the list from today on. Earlier days keep it.

### Study tasks

A study task is finished in the study app: a separate program on the home network, where the child answers questions by theme and school week. Where it is stands in the policy, in [`study`](config.md#311-study).

```bash
sudo familymonctl todo study
sudo familymonctl todo add --study-week 3 --dry-run
sudo familymonctl todo add --study-week 3 --min-right 70
sudo familymonctl todo add --study-theme ratio --study-theme next --ask-parent
```

A whole week is one task. Themes are one task each, and the list can have both. `todo add` asks the study app at once, lists the themes with the questions that are left, and keeps these themes. A theme that is put into the week later is not added to the task.

A parent can also pick them [on the dashboard](../dashboard/README.md#the-to-do-list), always with 60%. The dashboard is stricter: it refuses everything that is finished, and a week with a theme that is on the list already.

`todo add` refuses, and then adds nothing at all:

- a week without questions, and a week with several subjects when you name none,
- a theme that the study app does not have, or that has no questions. The message lists the ids there are,
- a week or a theme that is finished with enough right already,
- a week or a theme that is on the list already: every theme of it is in an unfinished task, one or several, also in one that begins later. To change such a task, remove it and add it again.

When unfinished tasks have only a part of a week, it is added, with a note for each such theme. The answers count for both tasks.

It warns, also with `--dry-run`, when:

- all questions are answered already, with too few right: the task then goes straight to a parent,
- the study app has a theme that cannot be used now, or it is not known whether it has. This only with `--study-week`: if the theme belongs to this week, the task goes without it, also after the repair. The study app's `/healthz` names the files. Repair them first, or remove the task and add it again,
- the lesson block closes the study app.

While such a task is on today's list and not approved, `familymon-study.timer` asks again every two minutes:

| In the study app | The task | With `--ask-parent` |
|---|---|---|
| Not all questions are answered | nothing | nothing |
| All answered, enough right | approved by "study app" | waits for a parent (`claimed`) |
| All answered, too few right | waits for a parent | waits for a parent |

- A question is answered when it was right, was wrong twice, or the child asked for the solution. The share of right ones counts over all questions of the task together.
- All rounds of a theme count together, so doing it again cannot undo it. It cannot bring the share up either: as right counts only what was right in the first two tries, whatever round they were in, and nothing after the child asked for the solution. The study app shows the solutions, so later answers can be copied. A finished week with too few right therefore always waits for a parent.
- After **Send back**, also before the task is finished, only a parent approves it. The study app does not claim or approve it again.
- When the study app cannot be reached, shows another certificate or sends something unexpected, nothing opens and nothing closes. The last numbers stay, with their time. There is one `study_fault` event until it works again.
- Approve, Send back, `todo remove` and Free time work as for any task.

`study` in the JSON: `themes` (their ids), `min_right`, `opens` (approved by itself with enough right; false with `--ask-parent`, and once a parent has sent the task back), `total`, `closed`, `right`, `first` (right at the first try), `finished`, `enough`, `next` (the first unfinished theme), `at` (when the study app said so) and `fault`. The numbers and `at` are null while there are none.

All of them: a list that cannot be read is reported and left as it is, never replaced by an empty one. Each change writes an event (`todo_add`, `todo_approve`, `todo_send_back`, `todo_remove`).

```bash
sudo familymonctl todo add "Empty the dishwasher" --every daily
sudo familymonctl todo show
sudo familymonctl todo approve 3f9c2a1b5d7e8064
```

---

## programs

Programs that familymon did not know, and what the parent said about them. What it is for: [Name an unknown program](../operate/configure-from-intent.md#name-an-unknown-program).

```
familymonctl programs list [--json]
familymonctl programs mark FILE game|fine [--name TEXT] [--open-in-school] [--dry-run]
familymonctl programs forget FILE
```

- Root: needed in practice, like all state.
- `list` prints the open questions, the newest first, then the answers. JSON keys: `open` (each `name`, `file`, `seconds_today`, `asked_at`) and `answers` (each `file`, `is`, `name`, `since`, `close_in_school`). A program that was seen in personal time only has no name, and `hidden:` with eight characters for its file. `mark` and `forget` take that too, and do not tell the file or the name. But the mask in `enforce plan` and `enforce show` contains the file's path.
- `mark` saves an answer, or replaces the one for the same FILE. FILE need not be in the list. An existing folder, or a path with a slash at the end, stands for everything in it. `--dry-run` prints what the answer would do and saves nothing.
- `mark` and `forget` also label today's captures with that program anew, as a game or no longer as one. Captures from before the answer are never charged. Time that was charged stays charged. A game from Steam or `games.extra_masks` stays a game after `fine`: timekpr goes on charging what its masks find, and the timeline agrees with it. To end that, take the mask or the game out of the configuration. A program that only has the name of a known game (`game_apps.yaml`) is none from `fine` on; what was recorded under that name before stays as it is.
- It refuses a whole home, a hidden folder directly in it, folders of the system, and any program of the system that is not listed there as a game and was not asked about (for a game use `games.extra_masks`; the others need no answer).
- `forget` takes an answer back. The program is asked about again when it is used.
- Game time follows with the next `enforce apply` (hourly). School time follows within a minute.


## policy

Read, validate and replace `policy.yaml` in place, without copying files around. Keys are in [config.md](config.md) section 3. These commands only read or write the file; nothing here talks to timekpr.

### policy get

Print `policy.yaml` as it is, comments included.

```
familymonctl policy get [--json]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--json` | flag | off | JSON keys `path`, `exists`, `text` (the file), and the [`policy validate`](#policy-validate) result (`ok`, `errors`, `summary`). |

- Root: yes in practice (`policy.yaml` is root-only). READ-ONLY.
- No policy: exit 1, `no policy at <path>`.

```bash
sudo familymonctl policy get > policy.yaml
```

### policy validate

Check a policy document against every parser that reads `policy.yaml`, without writing anything.

```
familymonctl policy validate [--json] [SOURCE]
```

| Argument / option | Type | Default | Meaning |
|---|---|---|---|
| `SOURCE` | path, or `-` for stdin | the live `policy.yaml` | Document to check. An unreadable file: exit 1, `cannot read <source>: ...`. |
| `--json` | flag | off | JSON keys `ok`, `errors`, `summary`. |

- Root: yes in practice when checking the live policy; not for a file of your own. READ-ONLY.
- Runs the enforcement parser (`user`, `lockout`, `allowed_hours`, `daily_limits`, `games`), the `games.charge_browser_games_when` check (`visible` or `focused`), the `personal_time`, `web_block` and `retention.screenshots_days` parsers. Each failing section gives one error, so a document with two mistakes reports both. A document that is not YAML, or not a mapping, gives one error.
- Valid: prints `policy OK: user <user>, lockout <lockout>`, then per day `  mon: <hours>  limit=<limit>` (same labels as [`enforce show`](#enforce-show)), `  games: on|off; browser games charged: <bool> (<when>)`, `  web_block: on|off`, `  personal_time: <day from-until, ...>|none`, `  retention: N day(s) of screenshots`. Exit 0.
- Invalid: one `  ! <error>` line per error on stderr, exit 1. With `--json` the result is printed on stdout and the exit is still 1.
- Unknown top-level keys are not errors (they are ignored, as everywhere).

```bash
sudo familymonctl policy validate
sudo familymonctl policy validate - < policy.yaml
```

### policy set

Replace `policy.yaml` with a complete document after validating it.

```
familymonctl policy set SOURCE
```

| Argument | Type | Default | Meaning |
|---|---|---|---|
| `SOURCE` | path, or `-` for stdin | required | The whole new document, not a fragment. |

- Root: yes in practice. Class: WRITES-STATE.
- Validates exactly as [`policy validate`](#policy-validate). Invalid: exit 1, `policy rejected: <errors joined by "; ">`; nothing is written.
- Copies the current file to `policy.yaml.prev` (one level of undo, root-only 0600), unless the new text is identical to the current file: then the existing `.prev` is kept, so a retry cannot overwrite the undo copy (the `previous` path in the result is the existing `.prev`, or null). Then writes the document verbatim (comments kept) through a temp file and a rename, mode 0600, owner root. Writes a `policy_changed` event (`changed` top-level keys, `previous` path) when the DB exists.
- Applies nothing to timekpr. The output says, per changed key, what makes it take effect ([Which change needs what](config.md#2-which-change-needs-what)): `wrote <path> (previous kept at <path>.prev)`, then one `  <key>: <...>` line per changed top-level key, or `  no top-level key changed`. A key familymon does not know is reported as `unknown key` (usually a typo). `retention` acts within minutes and irreversibly (it deletes screenshots).
- Next steps for `user`, `lockout`, `allowed_hours`, `daily_limits`, `games`: `enforce plan`, then `enforce apply` (or wait for the hourly reconciler).
- Parent decides: every value in the policy. Undo: `sudo familymonctl policy set /var/lib/familymon/policy.yaml.prev` (this makes the current file the new `.prev`), then plan and apply again if enforced keys changed.

```bash
sudo familymonctl policy validate - < policy.yaml
sudo familymonctl policy set - < policy.yaml
sudo familymonctl enforce plan
```

(Separate steps: read each output before running the next.)

---

## config

Read and replace the parent-editable config files: `schedule_extras.yaml`, `messaging_apps.yaml`, `game_apps.yaml`, `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml`, `title_categories.yaml`. Keys are in [config.md](config.md) sections 5 to 8. Any other name is an error, exit 1 (`unknown config file '<name>'; one of [...]`).

### config list

The config files these commands manage, and whether an override exists.

```
familymonctl config list
```

- No options. Root: no. READ-ONLY.
- Output: one line per file, `  <name> override|bundled  <path in effect>`.

### config get

Print a config file as resolved now: the override if present, else the bundled default.

```
familymonctl config get NAME
```

- Root: no (the files are world-readable). READ-ONLY. No `--json` (the `config_get` MCP tool adds `path`, `overridden`, `override_path` and `takes_effect`).

```bash
familymonctl config get schedule_extras.yaml > schedule_extras.yaml
```

### config set

Write a config override after validating it with the loader that will read it.

```
familymonctl config set NAME SOURCE
```

| Argument | Type | Default | Meaning |
|---|---|---|---|
| `NAME` | one of the six names | required | File to replace. |
| `SOURCE` | path, or `-` for stdin | required | The whole new file. An override replaces the bundled file entirely, so start from `config get`. |

- Root: yes in practice. Class: WRITES-STATE.
- Validation, before anything is written: the text must be a YAML mapping; then `schedule_extras.yaml` goes through the schedule extras loader, `messaging_apps.yaml` through the capture redaction loader (an empty document, unknown keys, and a document with no window classes and no title patterns are rejected: the last would capture messaging windows to image), `game_apps.yaml` may only have `window_classes` and `binaries` as lists of strings, and `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml` and `title_categories.yaml` may only have known category names as keys, each a list of strings. This is stricter than the loaders on purpose: they skip unknown keys and categories silently, so a typo would drop a whole section unnoticed. The real loader runs as well. A rejection: exit 1 with the loader's message; nothing is written.
- Writes to `$FAMILYMON_CONFIG_DIR/<name>` when that variable is set, else `/etc/familymon/<name>`, through a temp file and a rename, mode 0644 (world-readable on purpose: the capture probe runs as the monitored user and reads `messaging_apps.yaml`). The previous override is copied to `<name>.prev` first, unless the new text is identical to the current override: then the existing `.prev` is kept. Writes a `config_changed` event (`name`, `previous` path) when the DB exists.
- Output: `wrote <path> (previous kept at <path>.prev)` and `  takes effect: <text>`. For `schedule_extras.yaml` the text says to run [`schedule refresh`](#schedule-refresh).
- The three files the deb ships to `/etc/familymon` are dpkg conffiles; an override written here is a local edit that dpkg keeps on upgrade.
- Safety: `messaging_apps.yaml` is the privacy contract. Removing entries exposes chats to screenshots; parent decides. Undo: `sudo familymonctl config set <name> /etc/familymon/<name>.prev`.

```bash
sudo familymonctl config set schedule_extras.yaml - < schedule_extras.yaml
sudo familymonctl schedule refresh
```

---

## mcp

Serve the operator surface as MCP tools on stdin and stdout, for the parent's AI agent. Full reference: [mcp.md](mcp.md).

```
familymonctl mcp
```

- No options. Root: required in production (launched as `ssh kid-laptop sudo -n familymonctl mcp`; who may do that: [Setup on the laptop](mcp.md#2-setup-on-the-laptop)). The code does not check the uid; a non-root run works on the dev state dir. Class: TOUCHES-PROCESSES (long-running server); its tools are read-only, write or enforcing, each calling the same `familymon/ops.py` function as the matching command here.
- Stdio only; nothing listens on the network. Runs until the client closes stdin, then exits 0.
- Needs the `mcp` Python extra (bundled in the deb). Without it: exit 1, `the MCP server needs the 'mcp' extra (uv sync --extra mcp): ...`. In a dev checkout use `uv run --extra mcp familymonctl mcp`.
- `--help` is answered without starting the server.

---

## extension

### extension build

Sign and package the Chrome lesson-block extension as a CRX3 plus its update manifest. Normally run by `scripts/build-deb.sh` on the dev machine; the web-block tick force-installs the result through Chrome policy.

```
familymonctl extension build --key FILE --out DIRECTORY [--version TEXT] [--src DIRECTORY] [--deployed-dir TEXT]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--key` | file | required | RSA private key (PEM) that signs the CRX. Created if missing. |
| `--out` | directory | required | Output directory for `familymon.crx`, `update.xml`, `id`, `version`. |
| `--version` | text | `1.<yymm>.<d>.<hmm>` from now | Extension version. Must increase between builds or Chrome keeps the old one. |
| `--src` | existing directory | bundled `familymon/chrome_extension` | Extension source. |
| `--deployed-dir` | text | `/usr/share/familymon/chrome-extension` | Where the deb installs the output; baked into `update.xml` as `file://` URLs. |

- Root: no. Class: WRITES-STATE (files only; never the DB or timekpr). Needs the `openssl` CLI.
- A missing key is generated (RSA 2048, mode 0600) with a message. The key determines the extension id; a lost key only changes the id.
- Output: `extension <id> v<version> -> <out_dir> (update url ...)`.
- Safety: keep the signing key private and out of version control.

```bash
familymonctl extension build --key private/chrome-extension-key.pem --out /tmp/fm-ext
```

---

## Related

All pages: [the docs index](../README.md).
