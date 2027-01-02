# Files, units, database and events

Where each piece of familymon state lives (file, directory, systemd unit, database column, event row), its permissions, what writes it and how to inspect it safely. Other pages: [the docs index](../README.md).

**Safety.** The capture database and screenshots hold the kid's activity; [the rules for agents](../../AGENTS.md#rules-that-are-never-optional) say how to read it. Never copy the database or a screenshot into a public place, such as an issue or a chat. The chargeback job, `familymonctl events`, `familymonctl personal-time`, the MCP `events`, `timeline` and `personal_time` tools and the dashboard open the database read-only (SQLite URI `mode=ro`). Everything under `/var/lib/familymon` is root-owned and unreadable by the kid.

## 1. State directory resolution

`state_dir()` (`familymon/config.py`) resolves in this order:

1. `$FAMILYMON_STATE_DIR`, if set (the dashboard unit sets it to `/var/lib/familymon`).
2. `/var/lib/familymon`, if the effective uid is 0 (production).
3. `${XDG_STATE_HOME:-~/.local/state}/familymon` (dev runs only).

`monitored_user()` is `$FAMILYMON_USER`, else the `user:` key of `policy.yaml`.

A command run as your own login user (dev or inspection) sees your own `~/.local/state/familymon`, not `/var/lib/familymon`. Run production commands with `sudo`. `familymonctl status` prints the resolved state dir, DB path and screenshots dir (read-only).

## 2. Files and directories

### 2.1 State: `/var/lib/familymon/`

Owner root, group `familymon`, mode 0750, created by the postinst. Written only by root jobs (capture supervisor, classify, heartbeat, notify, enforce, chargeback, web-block) and root operator commands (`policy set`, `schedule import`, ..., directly or through `familymonctl mcp`). The monitored user cannot open it. `storage/perms.py` applies the modes below whenever root creates or opens the files.

Group-readable by `familymon` (the dashboard's group): dirs 0750, files 0640, owner root.

| Path | Written by | Contents |
|---|---|---|
| `captures.db` (plus `-journal`, `-wal`, `-shm`) | `capture-supervise`, `classify`, `heartbeat-once`, enforcement commands, `policy set`, `config set` (events only) | SQLite DB, see section 4. The only database; holds captures, classifications and all events (section 5) |
| `captures.db.corrupt-<YYYYmmdd-HHMMSS>` | DB self-recovery | the damaged original, kept, never deleted; `-journal`, `-wal`, `-shm` siblings are renamed with it |
| `screenshots/<YYYY-MM-DD>/<capture_id>.png` | capture supervisor | one PNG per persisted capture; the DB stores only the path. Root-only: day directories 0700, files 0600. Day directories dated older than `retention.screenshots_days` (default 90) are deleted by `familymon-retention.timer` |
| `schedule.yaml` | `schedule import`, `schedule refresh`, or by hand | keys `timezone`, `blocks`, optional `breaks`. Read by every consumer. `schedule import` and `schedule refresh` leave it root:`familymon` 0640 so the dashboard can read it; a hand-written file needs the same mode. Written through a temp file and a rename (atomic) |
| `routines.json` | `routine start`, `routine stop`, MCP `routine_start` / `routine_stop`, `familymon-routine.service` | `{"periods": [{routine, start, end, source, note, opens, closing}], "last_request": {id, action, ok, error, at}, "last_look": {id, action, ok, error, at, preview}, "extra_games": {day, minutes}, "games_off": {start, used, counter, goal, held}, "youtube": {start, to}, "youtube_allowed": [{start, end}]}`. `opens` is there only when school or free time keeps the laptop open outside its normal hours: from `start` until then. `closing` is there, and true, when that is only the notice before the laptop closes. `youtube` is the parent's switch for the day of `start`, `to` is `block` or `allow`. `youtube_allowed` keeps the times of "allow" for 400 days, so that an allowed video does not turn into a conflict later. `games_off` is "no games today": from `start` until the end of that day, with the seconds of game time really `used` (null during the notice), timekpr's `counter` when that was noted, the `goal` it was asked to go to, until it was seen there, and `held`, when the minute tick last saw that no game time was left. `extra_games` counts the game minutes that the buttons gave that day. Manual routines of the last 400 days, local time, `end` exclusive; past ones are kept so that lessons lifted by the parent do not turn into conflicts later. `last_request` is the outcome of the last dashboard request, except `study-look` and `study-try`, which change nothing: theirs is `last_look`. Written through a temp file and a rename. An unreadable file means no manual routine applies (a warning is logged) |
| `todo.json` | `todo` commands, `familymon-routine.service`, `familymon-claims.service`, `familymon-study.service` | the to-do list: `version`, `tasks`, and `log` with what was said about them, when and by whom. Read by the dashboard; the child's page gets a copy of today's tasks (`today.json`, section 2.5). A damaged file is reported, never replaced. Changed under `.todo.json.lock` (root only), through a temp file and a rename. The goal of a [study task](cli.md#study-tasks) is the log entry `study-goal-<task>`, with the goal as text in `by`; [an older familymon](#going-back-to-a-familymon-without-study-tasks) can read that |
| `study.json` | `todo add` for a study task, `familymon-study.service` | the last numbers from the study app: `version`, `source` (address and student), `seen` (each theme that a task names, with `at`), and `fault` (`kind`, `text`, `since`, or null). Only shown; a task is judged by a fresh answer. A damaged or missing file means that no numbers are shown. Changed under `.study.json.lock`, through a temp file and a rename |
| `study_list.json` | `enforce web-block` (every minute: makes it when `policy.yaml` has `study`, empties it when that names another app or student, deletes it when `study` is gone), `familymon-routine.service`, `familymon-study-list.service` | what a parent can pick on the dashboard: `version`, `source`, `asked_at` (a look that has no answer yet, or null), `at` (when the themes were fetched), `missing`, `themes` as the study app sends them, and `fault` (`kind`, `text`, `since`, or null) of the last look. While the file is there, the dashboard offers "Add study tasks". root:`familymon` 0640. Changed under `.study_list.json.lock`, through a temp file and a rename. It can be deleted: the parent then looks again |
| `limits.json` | `enforce web-block` (every minute), `familymon-routine.service` after an accepted request | today's figures as timekpr has them: `at`, `games_left_seconds`, `games_limit_seconds`, `games_limited`, `time_left_seconds`, `open_now`, `open_until`, `stays_closed`, `extended_until`. For the dashboard and the app, which ignore it when older than three minutes. Written through a temp file and a rename |

One directory is writable by the group:

| Path | Mode | Contents |
|---|---|---|
| `requests/` | root:`familymon` 0730 (write and enter, no listing) | requests left by the dashboard's buttons, `<16 hex digits>.json` with `action` and, as needed, `routine`, `until`, `games`, `task`, `day`, `list`, `picks`, `opens`, `counts_from`. Created by the postinst. Root consumes and deletes every file, valid or not. A request older than 60 s is refused |

Root only (0600, owner root):

| Path | Written by | Contents |
|---|---|---|
| `policy.yaml` | `policy set` (CLI or the `policy_set` MCP tool), or the parent by hand | enforcement policy and monitored `user:`, see [config.md](config.md). `policy set` writes it verbatim, comments kept, through a temp file and a rename. If missing, `enforce` fails and points to `policy set` and `/usr/share/familymon/policy_example.yaml`, and the capture, notify, enforce, chargeback, webblock and retention units skip themselves (`ConditionPathExists`) |
| `policy.yaml.prev` | `policy set` | the policy as it was before the last `policy set`; one level of undo (`sudo familymonctl policy set /var/lib/familymon/policy.yaml.prev`). Absent until the first `policy set` that replaced an existing file |
| `.routines.lock` | `routine` commands and tools | empty lock file, so that the CLI, the MCP server and the request unit change `routines.json` one at a time |
| `.timekpr-day` | whatever asks timekpr first on a day | lock, and the last day that familymon began for the kid: [why](../operate/troubleshoot.md#yesterdays-game-time-counts-today) |
| `schedule.yaml.prev` | `schedule import`, `schedule refresh` | the schedule as it was before the last import or refresh; one level of undo (copy it back over `schedule.yaml` as root, keeping root:`familymon` 0640) |
| `known_games.json.prev` | `enforce games --forget` | the remembered-games list before the last `--forget`; copy it back by hand as root |
| `programs.yaml.prev` | `programs mark`, `programs forget` | the answers before the last change |
| `grants.json` | `enforce grant`, `enforce revoke`, `familymon-routine.service` | `{"grants":[{user, day, start, end, created_at, note}]}`. The dashboard's **Keep open** button keeps at most one, with the note `dashboard button`. Expired or other-day grants are pruned when active grants are evaluated (`GrantStore.active`) and when one is added; `enforce revoke` rewrites the file without the user's grants for today. Written through a temp file and a rename (atomic) |
| `playtime_charges.json` | `enforce chargeback` | `{user: {day, last_capture_id, charged_seconds_today}}`. `charged_seconds_today` resets on a new day; the `last_capture_id` watermark is kept across days, but is reset for today if it is above the DB's newest capture id (DB replaced or recovered) |
| `notified.json` | `schedule notify-tick` | `{"<ISO date>": ["HH:MM\|subject", ...]}`; overwritten with only today's key; makes block-start notifications fire at most once per day. An entry is written only when the notification was delivered |
| `warned.json` | `schedule notify-tick` | `{"<key>": "<ISO timestamp>"}`; entries from other days pruned; drives the live-warning cooldown. Written only when the warning was delivered |
| `personal_time_notified.json` | `schedule notify-tick` | `{"day": "<ISO date>", "until": "<ISO timestamp>"}`; the day the personal-time notice was delivered, so it fires once a day. Written only when delivered |
| `known_games.json` | capture supervisor, `enforce games --forget` | game directories seen installed, so hiding a game's files does not remove its PlayTime mask. List with `enforce games` |

Both of these are readable for the group `familymon` (0640), because the dashboard shows the questions:

| Path | Written by | Contents |
|---|---|---|
| `programs.yaml` | `programs mark`, `programs forget` | the parent's answers about single programs: [config.md](config.md#71-programsyaml) |
| `programs_seen.json` | capture supervisor | `{file: {name, day, seconds, asked, named, run_by}}`: unrecognised programs with their time on screen on `day`. `asked`: since when the parent is asked; such an entry stays until it has an answer or is recognised, for example as a new Steam game, the others go after their day. `named` is false for one seen in personal time only. At most 200; any more share the entry `window:(many different programs)` |

Laptops upgraded from a release before 2026-10-19 may also hold `migrated/<user>-<YYYYmmdd-HHMMSS>/` (a root-only backup of the old per-user state) and the marker `.migrated-from-<user>`. Nothing uses them any more; both can be deleted.

Runtime (not in the state dir): `/run/familymon/kwin/` (root, 0711, created by the unit's `RuntimeDirectory=familymon`) holds the current tick's KWin window-list script, `winlist-<random>.js`, mode 0644, deleted after the tick.

A screenshot is saved only when image bytes exist and the capture is not `same_as_prev`. Screenshots are skipped for locked or inactive sessions, during personal time, for messaging windows that could not be redacted, and when the KWin window list did not arrive (see section 4.1).

**Retention.** Screenshot files older than `retention.screenshots_days` (default 90) are deleted once a day by `familymon-retention.timer`, which also clears the rows' `screenshot_path`. No code prunes `capture`, `classification` or `event` rows; they are about a kilobyte each. `familymonctl health` reports PNG count and size. If you delete screenshots by hand, leave the DB rows (the DB stores paths only, and the dashboard reports `screenshot_on_disk` as a boolean).

`enforce chargeback` and `familymonctl events` open the DB strictly read-only (`mode=ro`); the dashboard does the same through its group access. `enforce web-block` reads `schedule.yaml` from this directory (unless `--schedule FILE` is given).

### Going back to a familymon without study tasks

`todo.json` stays readable. The older version shows a study task as an ordinary one: the child can say "Done", and only a parent approves it. Nothing opens by itself. It keeps the goal in the file, so the task is a study task again after the next update. It ignores `study` in `policy.yaml`, `study.json` and `study_list.json`. A field of its own in the task would have been refused instead, and a list that cannot be read holds every day.

### 2.3 Configuration lookup

`config_file(name)` resolves in this order:

1. `$FAMILYMON_CONFIG_DIR/<name>`
2. `/etc/familymon/<name>`
3. The bundled default in the package (`familymon/defaults/`)

Bundled defaults: `messaging_apps.yaml`, `game_apps.yaml`, `schedule_extras.yaml`, `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml`, `title_categories.yaml`, `policy_example.yaml`. Only the first three are installed to `/etc/familymon/` by the deb; the others are used from the bundle unless you place an override in `/etc/familymon/` or `$FAMILYMON_CONFIG_DIR`.

`familymonctl config set <name>` (or the `config_set` MCP tool) writes the override for the first six names (all but `policy_example.yaml`): to `$FAMILYMON_CONFIG_DIR/<name>` when that variable is set, else `/etc/familymon/<name>`, mode 0644 (the capture probe runs as the kid and reads `messaging_apps.yaml`). Before writing it copies the previous override to `<name>.prev` in the same directory (one level of undo) and, during validation only, creates and deletes a temporary `.<name>.validate` there. `config list` shows which file is in effect for each name; `config get <name>` prints it.

### 2.4 Package payload (deb)

| Path | Contents | Mode |
|---|---|---|
| `/opt/familymon/venv` | bundled Python venv, built from `uv.lock` with the runtime extras `dashboard`, `analyze` and `mcp` (the MCP SDK, `mcp>=2.3`) | n/a |
| `/usr/bin/familymonctl` | wrapper that runs `/opt/familymon/venv/bin/python3 -I -m familymon.cli` (isolated mode; `FAMILYMON_*` variables still pass. Why: [tamper resistance](../develop/tamper-resistance.md#mcp-server-and-familymon-admin)) | 0755 |
| `/etc/familymon/messaging_apps.yaml` | conffile: window classes and title patterns that trigger redaction | 0644 |
| `/etc/familymon/game_apps.yaml` | conffile: curated game window classes and binaries | 0644 |
| `/etc/familymon/schedule_extras.yaml` | conffile: schedule exclusions, custom blocks, breaks | 0644 |
| `/etc/sudoers.d/familymon-mcp` | conffile: lets the `familymon-admin` group start `familymonctl mcp` as root without a password, nothing else ([setup](mcp.md#2-setup-on-the-laptop)). Checked with `visudo -c` when the deb is built | 0440 |
| `/usr/share/familymon/policy_example.yaml` | example policy | 0644 |
| `/usr/share/familymon/chrome-extension/{familymon.crx,update.xml,id,version}` | built lesson-block extension | 0644 |
| `/usr/share/applications/familymon.desktop` | `NoDisplay=true`; its name is passed as the `desktop-entry` hint so Plasma shows familymon notifications as popups | 0644 |
| `/usr/share/applications/familymon-list.desktop` | "My to-do list" in the start menu: opens the child's page in Chrome. Hidden where Google Chrome is not installed | 0644 |
| `/usr/lib/tmpfiles.d/familymon-line.conf` | makes the relay socket directory at boot and install | 0644 |
| `/usr/lib/systemd/system/familymon-*` | system units (section 3). The package ships no user units | 0644 |

Not shipped: `/etc/familymon/dashboard.env` (you create it; section 3.4) and `policy.yaml` (you copy it from the example).

**postinst** (runs only on `configure`):

1. Creates the `familymon` system user and group (`adduser --system --group --no-create-home`) if missing, and the system group `familymon-admin` (`addgroup --system`) if missing. `familymon-admin` is left empty: the parent adds their own account (`sudo usermod -aG familymon-admin parent`, effective at their next login). The kid's account must never be a member.
2. Forces `/etc/familymon/dashboard.env`, if present, to root:root 0600.
3. Makes `/var/lib/familymon` root:`familymon` 0750.
4. Creates `/var/lib/familymon/requests` root:`familymon` 0730. Creates the system user and group `familymon-list` if missing, `/var/lib/familymon-list` root:`familymon-list` 0750 and `claims` in it 0730.
5. Retires per-user units of earlier releases: stops them in every running user manager, kills old `familymon.cli capture-run|dashboard` processes, and deletes `familymon-*` symlinks (enable and mask links) under every home's `~/.config/systemd/user` with `find -delete`, which does not follow symlinks.
6. `systemctl daemon-reload`, enables `familymon-capture.service`, `familymon-dashboard.service`, `familymon-routine.path`, `familymon-claims.path`, `familymon-list.socket` and the eight timers (classify, heartbeat, notify, enforce, chargeback, webblock, retention, study), restarts the path units, the socket and the two services and starts the timers. A running `familymon-list.service` is stopped; the socket starts it again with the new code.

The package also creates the `familymon-relay` system user and group and runs tmpfiles for the socket directory. With `relay.json` present it enables and restarts the relay alongside the dashboard.

The dpkg conffiles are `/etc/familymon/messaging_apps.yaml`, `/etc/familymon/game_apps.yaml`, `/etc/familymon/schedule_extras.yaml` and `/etc/sudoers.d/familymon-mcp`; dpkg keeps local edits to them on upgrade.

**prerm** (on `remove` only): `systemctl disable --now` for the services, the two path units, the socket and the eight timers. On purge, **postrm** deletes the relay token file, runtime directories, account and group. `Depends` lists `python3` (the minor version the venv was built with), `kde-spectacle`, `sqlite3`, `libnotify-bin`, `adduser`, `util-linux` (for `runuser`), `procps`, `findutils`, `openssl` and `hostname` (the last two for the dashboard certificate); `Recommends: timekpr-next`.

### 2.5 Other paths

| Path | Purpose |
|---|---|
| `/etc/opt/chrome/policies/managed/familymon.json` | Chrome managed policy, written by `enforce web-block` as root (mode 0644). Written atomically via `/etc/opt/chrome/policies/.familymon.json.tmp` then rename. Deleted when `web_block` is disabled in `policy.yaml`. |
| `/etc/familymon/<name>.prev` | the previous override, kept by `config set <name>` (one level of undo), mode as the override (0644). In `$FAMILYMON_CONFIG_DIR` instead when that is set |
| group `familymon-admin` | system group created empty by the postinst and left in place on purge (Debian convention for system groups); its members (the parent only) may start the MCP server through the rule above. Check with `getent group familymon-admin` |
| `/etc/familymon/relay.json` | `url`, `token`, `name`, root 0600. Written by [relay connect](relay.md). systemd passes it through `LoadCredential` |
| `/etc/familymon/relay-portal` | empty, root 0644. There after `relay portal on`, see [the relay](relay.md#the-servers-own-page-for-parents) |
| `/run/familymon-line/dashboard.sock` | dashboard TLS socket 0660 in a directory owned by `familymon:familymon-relay` with mode 2750 |
| `/run/familymon-line/report.sock` | dashboard's day-report socket, `familymon:familymon-relay` 0660 in the same directory. Sends one JSON report on connect and closes |
| `/run/familymon-line/portal.sock` | the dashboard for the relay server's own page, same owner and mode. Only with `/etc/familymon/relay-portal` |
| `/run/familymon-relay/status.json` | last state and time, private to the relay account. Root treats it as untrusted |
| `/etc/familymon/dashboard.env` | env file with `FAMILYMON_DASH_USER` and `FAMILYMON_DASH_PASS` (and optionally bind, port and TLS); root:root 0600, read by systemd as root. The dashboard unit is skipped if it is missing |
| `/etc/familymon/dashboard-tls.crt`, `dashboard-tls.key` | the dashboard's self-signed certificate (0644) and key (root:`familymon` 0640), made by `dashboard-cert` when `FAMILYMON_DASH_TLS=on`. Not in the package; survive upgrades. A renewal keeps the key |
| `/run/familymon/kwin/winlist-<random>.js` (temp) | the supervisor's per-tick KWin enumeration script, deleted after the tick (dev `capture-run` uses `familymon_winlist_*.js` in `/tmp`) |
| `/var/lib/familymon-list/today.json` | today's to-do list for the child's page: `day`, `error`, `holds`, and per task `id`, `title`, `state`, `counts`, and `study` for a study task (`closed`, `total`, `finished`, `at`, `opens`, `min_right`, `too_few`, `link`). Written by root after every change of the list and every minute, only when it differs, under `/var/lib/familymon/.child-list.lock`; root:`familymon-list` 0640 |
| `/run/familymon-study/answer.json` | what the study app said, from the first step of `familymon-study.service` to the second; root only, gone when the unit ends |
| `/run/familymon-study-list/answer.json` | the same for `familymon-study-list.service` |
| `/var/lib/familymon-list/claims/<hash of the task>.json` | "done" from that page: `task` and `day`, nothing else. Consumed at once by `familymon-claims.service`; older than 60 seconds is refused |
| `familymon_shot_*.png` (temp) | per-tick spectacle output, in the capture unit's private `/tmp`, deleted after reading |
| `${XDG_STATE_HOME:-~/.local/state}/familymon-deps-up.log` | dev-machine nightly dependency-upgrade log, trimmed to last 1000 lines |
| `<repo>/.git/uv-upgrade.lock` | dev-machine lock for `scripts/uv-upgrade.sh` |
| `<repo>/.git/uv-upgrade.unfinished` | checksum of the changed `uv.lock` that this script has not committed yet; normally absent |
| `dist/familymon_<VERSION>_amd64.deb`, `dist/repo` | deb build output and local apt repo staging (dev machine) |
| `private/chrome-extension-key.pem`, `private/deploy.conf`, `private/publish-denylist.txt` | extension signing key (0600), deploy settings, pre-push denylist. `private/` is gitignored. |

Safety: the extension signing key is generated per deployment (`openssl genrsa 2048`). A lost key only changes the extension id. Do not publish `private/` contents.

### 2.6 Environment variables

| Variable | Effect |
|---|---|
| `FAMILYMON_STATE_DIR` | overrides the state directory (set by the dashboard unit) |
| `FAMILYMON_USER` | the monitored account; default is `user:` in `policy.yaml` |
| `FAMILYMON_CONFIG_DIR` | first location searched for config YAML |
| `FAMILYMON_INTERVAL` | capture interval in seconds, default 60 |
| `FAMILYMON_DASH_*` | dashboard credentials, bind, port and TLS: [Environment variables](config.md#14-environment-variables) |
| `FAMILYMON_APT_HOST` | dev-machine publish target for `scripts/publish-deb.sh` |
| `FAMILYMON_DENYLIST` | pre-push hook denylist path |

## 3. systemd units

All production units are system units, installed to `/usr/lib/systemd/system/` and enabled by the postinst. The deb ships no user units (`deploy/systemd/user/` is for development only).

### 3.1 Unit table

The dashboard, relay and child's list each have a separate account. "Preview first" is the command that shows what a unit would do (run it with `sudo`).

| Unit | Schedule / trigger | Runs | Preview first |
|---|---|---|---|
| `familymon-capture.service` | `WantedBy=multi-user.target`, `After=systemd-logind.service`, `ConditionPathExists=/var/lib/familymon/policy.yaml`; `Restart=always`, `RestartSec=10`, `Nice=10`, `PrivateTmp=yes`, `RuntimeDirectory=familymon` (mode 0755) | `/usr/bin/familymonctl capture-supervise` | |
| `familymon-classify.timer` | `OnActiveSec=2min`, `OnUnitActiveSec=5min`, `Persistent=true` | triggers `familymon-classify.service` | |
| `familymon-classify.service` | oneshot, `Nice=15` | `familymonctl classify` | |
| `familymon-heartbeat.timer` | `OnActiveSec=1min`, `OnUnitActiveSec=1min`, `Persistent=true` | triggers `familymon-heartbeat.service` | |
| `familymon-heartbeat.service` | oneshot; non-zero exit marks the unit failed | `familymonctl heartbeat-once` | |
| `familymon-notify.timer` | `OnCalendar=*-*-* *:*:05` (every minute, 5 s past), `AccuracySec=5s`, `Persistent=false` | triggers `familymon-notify.service` | `familymonctl schedule notify-tick --test` sends a sample notification into the kid's session (never confirm it with a screenshot) |
| `familymon-notify.service` | oneshot, `ConditionPathExists` policy; delivers into the kid's session through `runuser` | `familymonctl schedule notify-tick` | |
| `familymon-relay.service` | `User=familymon-relay`, requires `relay.json`, no capabilities or access to `/var/lib/familymon`, `SystemCallFilter=@system-service`, 128 MiB, 16 tasks, private runtime directory | `python3 -I -m familymon.relay.client` | `familymonctl relay status` |
| `familymon-dashboard.service` | `User=familymon`, `Group=familymon`, `EnvironmentFile=/etc/familymon/dashboard.env`, `Environment=FAMILYMON_STATE_DIR=/var/lib/familymon`, `Environment=FAMILYMON_DASH_LINE=on`, `ConditionPathExists=/etc/familymon/dashboard.env`, `Restart=on-failure`, `RestartSec=10`, sandboxed (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectControlGroups`, `RestrictSUIDSGID`), `ReadWritePaths=-/var/lib/familymon/requests /run/familymon-line`, `AmbientCapabilities=CAP_NET_BIND_SERVICE`, `CapabilityBoundingSet=CAP_NET_BIND_SERVICE`, `ExecStartPre=+familymonctl dashboard-cert --if-enabled` (as root), `WantedBy=multi-user.target` | `familymonctl dashboard` | |
| `familymon-enforce.timer` | `OnActiveSec=5min`, `OnUnitActiveSec=1h`, `RandomizedDelaySec=5min`, `Persistent=true` | triggers `familymon-enforce.service` | `familymonctl enforce plan` |
| `familymon-enforce.service` | oneshot, `TimeoutStartSec=120`, `After=timekpr.service`, `ConditionPathExists` policy; exit 3 means the apply guard refused (unit shows failed) | `familymonctl enforce apply` | |
| `familymon-chargeback.timer` | `OnActiveSec=3min`, `OnUnitActiveSec=5min`, `Persistent=true` | triggers `familymon-chargeback.service` | `familymonctl enforce chargeback --dry-run` |
| `familymon-chargeback.service` | oneshot, `After=timekpr.service`, `ConditionPathExists` policy | `familymonctl enforce chargeback` | |
| `familymon-webblock.timer` | `OnCalendar=*-*-* *:*:00` (every minute), `AccuracySec=5s`, `Persistent=false` | triggers `familymon-webblock.service` | `familymonctl enforce web-block --dry-run` (scans processes, kills nothing) |
| `familymon-webblock.service` | oneshot, `TimeoutStartSec=120`, `StartLimitIntervalSec=0`, `ConditionPathExists` policy | `familymonctl enforce web-block`; also looks after a manual break, writes `limits.json`, and keeps `study_list.json` in step with the policy | |
| `familymon-routine.path` | `PathExistsGlob=/var/lib/familymon/requests/*.json`, `WantedBy=multi-user.target` | triggers `familymon-routine.service` | |
| `familymon-routine.service` | oneshot, `TimeoutStartSec=120`, `StartLimitIntervalSec=0` | `familymonctl routine apply-requests` | |
| `familymon-list.socket` | `ListenStream=127.0.0.1:8770`, `WantedBy=sockets.target` | starts `familymon-list.service` when somebody opens the page | |
| `familymon-list.service` | `User=familymon-list`, `PrivateNetwork=yes`, `ProtectSystem=strict`, `ReadWritePaths=/var/lib/familymon-list/claims`, no access to `/var/lib/familymon` and `/etc/familymon`, `Restart=on-failure` | `familymonctl child-list` | |
| `familymon-claims.path` | `PathExistsGlob=/var/lib/familymon-list/claims/*.json`, `WantedBy=multi-user.target` | triggers `familymon-claims.service` | |
| `familymon-claims.service` | oneshot, `MemoryMax=300M`, `TimeoutStartSec=120`, `StartLimitIntervalSec=0` | `familymonctl todo apply-claims` | |
| `familymon-study.timer` | `OnCalendar=*-*-* *:0/2:30` (every two minutes), `AccuracySec=10s`, `Persistent=false` | triggers `familymon-study.service` | `familymonctl todo show` has the last numbers |
| `familymon-study.service` | oneshot, `TimeoutStartSec=120`, `ConditionPathExists` policy and `todo.json`, `MemoryMax=200M`, `RuntimeDirectory=familymon-study`. The first step is sandboxed: no capabilities, `ProtectSystem=strict`, `ProtectHome=yes`, may write only its runtime directory. The second runs outside the sandbox (`+`) | `familymonctl todo study-fetch`, then `todo study-apply`; asks nobody unless an unfinished study task is on today's list | |
| `familymon-study-list.service` | oneshot, `TimeoutStartSec=60`, `StartLimitIntervalSec=0`, `ConditionPathExists` policy, `RuntimeDirectory=familymon-study-list`, the same sandbox. No timer and not enabled: a parent's look on the dashboard or in the app starts it | `familymonctl todo study-list-fetch`, then `todo study-list-apply`; writes `study_list.json` and judges no task | |
| `familymon-awake.service` | transient (`systemd-run`), only while a manual break is on; no file on disk | `systemd-inhibit --what=sleep:handle-lid-switch --mode=block ... sleep <seconds>` | |
| `familymon-retention.timer` | `OnCalendar=*-*-* 03:00:00`, `RandomizedDelaySec=1h`, `Persistent=true` | triggers `familymon-retention.service` | `familymonctl retention --dry-run` |
| `familymon-retention.service` | oneshot, `ConditionPathExists` policy, `Nice=15`, `IOSchedulingClass=idle` | `familymonctl retention` | |

A service skipped by `ConditionPathExists` shows as inactive, not failed. A skipped service is not retried: after creating `policy.yaml`, run `sudo systemctl restart familymon-capture.service` (the timer-driven ones pick it up on their next tick). The capture unit is the only long-running supervisor; the kid cannot stop or mask any of these.

`PrivateTmp=yes` on the capture unit means the probe's temporary screenshot file (written by `spectacle` as the kid) sits in a `/tmp` the kid cannot see.

### 3.2 Inspect and undo

```
systemctl status familymon-capture.service
systemctl list-timers 'familymon-*'
journalctl -u familymon-capture.service --since '-30min'
```

Undo: `sudo systemctl disable --now <unit>` (the next package upgrade re-enables it). Safety: disabling the capture, heartbeat or enforce units stops monitoring or enforcement for the kid. Parent decides; tell the parent first. `familymon-enforce.timer` applies the policy hourly and will revert manual changes to allowed hours (use [`enforce grant`](cli.md#enforce-grant)). Disabling it does not undo what timekpr already has: use `enforce plan` and `enforce apply` to converge, or change timekpr by hand. Disabling `familymon-webblock.timer` leaves the last-written Chrome policy file in place until `enforce web-block` runs again.

### 3.3 Stale code after upgrade

If behaviour looks old after a package upgrade, see [Stale code after upgrade](../operate/troubleshoot.md#stale-code-after-upgrade).

### 3.4 Dashboard notes

`familymon-dashboard.service` runs as the unprivileged `familymon` user with `FAMILYMON_STATE_DIR=/var/lib/familymon`, sandboxed as listed in 3.1. It opens the DB read-only and reads the schedule, `routines.json`, `limits.json`, `todo.json`, `study.json` and `study_list.json` through group access. It never reads screenshot files and serves metadata only, never image bytes. It cannot read `policy.yaml` or anything else root-only. It reads the world-readable Chrome policy file to show whether the school block is up. It can write to `requests/` and the relay socket directory.

`FAMILYMON_DASH_USER` and `FAMILYMON_DASH_PASS` come from `/etc/familymon/dashboard.env` (root:root 0600, read by systemd before privileges drop). Login is HTTP Basic, over HTTPS when `FAMILYMON_DASH_TLS=on` and in clear text otherwise. What limits exposure: the bind address (default `127.0.0.1`), a throttle on wrong passwords, and, for the buttons over TCP, a port below 1024 and a client that is not the laptop itself ([why](../develop/tamper-resistance.md#the-dashboards-routine-buttons)).

Setup: [Set up the dashboard](../dashboard/setup.md). Routes and options: [`dashboard`](cli.md#dashboard). What the page shows: [Use the dashboard](../dashboard/README.md). Banner states: [Heartbeat](../operate/verify-and-health.md#3-heartbeat).

## 4. Database schema

Engine: SQLAlchemy over SQLite (`familymon/storage/models.py`), tables created with `create_all` on open. Timestamps are declared timezone-aware, but some code writes and compares local-naive values, and handling differs between tables. Three tables exist: `capture`, `classification`, `event`.

### 4.1 Table `capture`

| Column | Type | Notes |
|---|---|---|
| `id` | int | primary key |
| `captured_at` | datetime (tz) | indexed |
| `active_wm_class` | str(256) | nullable |
| `active_title` | str(512) | nullable |
| `active_pid` | int | nullable |
| `active_exe` | str(512) | nullable |
| `active_frame` | JSON | nullable; the active window's frame and stacking position `{x, y, width, height, stack, unlisted}` (`unlisted` since December 2026: kept off the taskbar and the pager; `run_in` since January 2027: the child's own program that runs the file in `active_exe`; `no_game`: the parent called the program fine, so a game's name does not make it one). NULL on rows from before it was recorded |
| `windows` | JSON | list of window dicts, default `[]`; at most 64 KB, the windows on screen first |
| `screenshot_path` | str(512) | nullable; path only |
| `screenshot_phash` | str(32) | nullable, indexed |
| `screenshot_skipped_reason` | str(64) | nullable, see below |
| `messaging_present` | bool | a non-minimized messaging window was visible |
| `screenshot_redacted` | bool | the saved PNG had messaging windows blacked out |
| `game_running` | bool | a game was open: one of the Steam library, the curated list or a game mask of the policy, or a program that the parent called a game |
| `game_by` | str, nullable | set when it is a game only by the parent's answer, or when timekpr cannot see it: `answer` (timekpr counted a game at that moment, so it charges it), `recorder` (timekpr cannot see it, so chargeback does), `mask` (the same for a game that a mask of the policy finds) or `later` (sorted anew after an answer, as a game or not; never charged) |
| `personal_time` | bool | captured inside the policy's `personal_time` window: no screenshot was taken, and the dashboard and API hide the app, title, evidence and skip reason (the category is kept) |
| `same_as_prev` | bool | the screenshot is a perceptual-hash duplicate of a recent one and was not saved |

`screenshot_skipped_reason` values: `session_inactive`, `session_locked` (logind says the graphical session is not active, or is locked and KWin confirms it), `personal_time` (inside the policy's `personal_time` window), `messaging_app` (redaction could not be done safely, so no screenshot was kept), `window_list_unavailable` (the KWin window list did not arrive, so no screenshot was taken; redaction needs the geometry), or NULL. Window metadata is still recorded on skipped ticks. Session detection is fail-open: if logind cannot be queried, capture continues.

Privacy invariant: a capture with `messaging_present` true must not have a saved screenshot unless `screenshot_redacted` is true. `familymonctl health` counts violations over all time.

### 4.2 Table `classification`

| Column | Type | Notes |
|---|---|---|
| `id` | int | primary key |
| `capture_id` | FK `capture.id` | `ON DELETE CASCADE`, unique (one classification per capture) |
| `category` | str(32) | indexed; the single winning category |
| `confidence` | float | |
| `evidence_text` | str(1024) | nullable |
| `source` | str(32) | indexed |
| `schema_version` | int | default 1 |
| `present_categories` | JSON | distinct categories among visible windows in priority order; `[0]` is the winner |
| `raw_response` | JSON | nullable |
| `created_at` | datetime (tz) | |

Composite index `ix_classification_category_created` on (`category`, `created_at`).

Categories: `school`, `homework`, `games`, `social`, `messaging`, `video`, `code`, `music`, `productivity`, `browsing_other`, `idle`, `unknown`. Priority when several windows are visible (lowest wins): games, video, social, school, homework, code, productivity, messaging, music, browsing_other, idle, unknown. Nothing in the defaults assigns `homework`. An error while classifying one row writes `unknown` with confidence 0.0 and evidence `classifier error: ...`.

`source` values: `phash`, `heuristic`, `domain`, `game_process`, `ocr_kw`, `local_vlm`, `claude_code_bootstrap`. Only `heuristic`, `domain` and `game_process` are produced today; the others are reserved. `classify --redo` deletes only rows whose source is `heuristic`, `domain` or `game_process` and recomputes them.

Parent decides: the priority rule is policy. Do not reorder it on the strength of one ambiguous example; see [../concepts.md](../concepts.md).

### 4.3 Table `event`

| Column | Type | Notes |
|---|---|---|
| `id` | int | primary key |
| `at` | datetime (tz) | indexed |
| `kind` | str(32) | indexed |
| `data` | JSON | nullable |

### 4.4 Migration

At open, missing columns are added with `ALTER TABLE` (idempotent): `capture.messaging_present`, `capture.screenshot_redacted`, `capture.game_running`, `capture.personal_time`, `capture.active_frame`, `capture.game_by`, `classification.present_categories`. No other migration mechanism exists.

### 4.5 Permissions, integrity and self-recovery

Every open goes through `make_engine`, which:

1. Creates the DB parent directory and secures the DB, `-journal`, `-wal`, `-shm` and the directory (`storage/perms.py`): as root in production they become root-owned and group-readable by `familymon` (files 0640, directory 0750); in a dev run they are 0600 and 0700.
2. Runs an integrity check first: `PRAGMA quick_check(5)` on a read-only connection. Damage is what the check reports, or an error that says the file is corrupt or no database at all. Any other error (locked, a journal left by a power cut that the next write rolls back) is logged and is not damage.
3. On damage, builds a fresh DB beside it from familymon's own table definitions, copies every row of `capture`, `classification` and `event` that can still be read, and records a `db_recovered` event in it. No SQL text stored in the damaged file is run. One process does this at a time (`.captures.db.recover-lock`).
4. Keeps the damaged file as `captures.db.corrupt-<YYYYmmdd-HHMMSS>` (siblings too) and puts the fresh one in its place. The damaged file is never deleted.

Consequence: a command that opens the DB read-write, including `health` and `conflicts`, is not free of side effects (see [`familymonctl health`](../operate/verify-and-health.md#2-familymonctl-health)). The dashboard, `events` and chargeback use `make_readonly_engine`, which does none of that.

Inspect safely (read-only, as root):

```
sudo sqlite3 'file:/var/lib/familymon/captures.db?mode=ro' 'select kind, count(*) from event group by kind;'
```

Safety: the DB contains window titles. Query aggregates where possible; do not paste rows into public places.

## 5. Event kinds

The only code paths that insert `event` rows are the ones below. The operator functions in `familymon/ops.py` (grants, `policy set`, `config set`, `enforce apply`, shared by the CLI and the MCP tools) write through its `_audit` helper, which appends only when the DB already exists; `enforce web-block` uses the `_audit` helper in `familymon/cli.py`. They all land in the one DB. Read them with `sudo familymonctl events [--day D] [--kind K]...` (heartbeats are left out unless `--kind heartbeat` is given). `db_recovered` is read back by `health`; `heartbeat` by the dashboard banner; `capture_failed`, `capture_tamper`, `fake_lock` and `hidden_window` by the dashboard's red line.

| kind | Written by | `data` keys | Meaning |
|---|---|---|---|
| `heartbeat` | `heartbeat-once` (root timer, every minute) | `status`, `session`, `age_seconds`, `last_capture_at` | Freshness of the newest capture and the kid's session. Statuses, thresholds and exit codes: [Heartbeat](../operate/verify-and-health.md#3-heartbeat). |
| `capture_failed` | capture supervisor | `error`, `session` | A tick ran while the kid had a session, but the probe failed (timeout, crash, could not start) or the KWin window list did not arrive. No capture was written for that tick. See [../operate/troubleshoot.md](../operate/troubleshoot.md). |
| `capture_tamper` | capture supervisor | `sink_rejected`, `session` | The window-list sink rejected a push: wrong D-Bus sender or wrong nonce. Something other than KWin's own script tried to deliver a window list. |
| `fake_lock` | capture supervisor | `session` | logind said the screen was locked and KWin said twice that it was not. The tick was recorded in full. |
| `hidden_window` | capture supervisor | `windows` (classes, at most 10) or, in personal time, `count`; `session` | A window of at least 400×300 that is not Plasma's own (nor the login splash or an on-screen keyboard) was on screen but kept off the taskbar and the pager. It was recorded like any other, and of the windows below it, it counts as covering only work. |
| `unrecognised_program` | capture supervisor | `name` (window class), `file` or, in personal time, `count` | A program that is not installed, no known game and not in `programs.yaml` was on screen for five minutes that day. Once per program, until it has an answer. |
| `program_marked`, `program_forgotten` | `programs mark`, `programs forget`, MCP `program_mark`, `program_forget` | `file`, `is`, `name` | The parent's answer about a program was saved or taken back. |
| `db_recovered` | DB open (`make_engine`) | `method`, `finding`, `damaged_backup`, `salvaged_tables` | A damaged DB was set aside and rebuilt. `method` is `rows` (readable rows copied) or `fresh` (nothing could be read); before December 2026 also `sqlite3-recover` or `iterdump`. `health` prints it. |
| `playtime_chargeback` | `enforce chargeback` | `user`, `captures`, `seconds`, `last_capture_id`, `capped` | Browser-game time was charged against PlayTime. `capped` is true when the per-run cap (1800 s) applied. |
| `screenshots_pruned` | `retention` | `keep_days`, `cutoff`, `files`, `bytes`, `dirs`, `rows`, `first_day`, `last_day` | Screenshot files older than the retention age were deleted and the affected rows' `screenshot_path` cleared. Written only when something was deleted. |
| `grant_hours` | `enforce grant` (`--until`), MCP `grant` (`until`), a dashboard request | `user`, `day`, `start`, `end`, `note`; from the dashboard `user`, `day`, `end`, `source` | A date-bound extension of allowed hours was granted. From the dashboard, `end` is the closing time and `source` is `dashboard`; it is also written when the press ends an extension. |
| `grant_playtime` | `enforce grant` (`--playtime`), MCP `grant` (`playtime`), a dashboard request | `user`, `seconds`, `note`; from the dashboard `source` instead of `note` | Extra PlayTime was granted. |
| `grant_total_time` | `enforce grant` (`--total-time`), MCP `grant` (`total_time`) | `user`, `seconds`, `note` | Extra total time for today |
| `games_off` | `enforce games-off`, MCP `games_switch`, a dashboard request | `user`, `source` | Games were switched off for the rest of the day. |
| `games_on` | `enforce games-on`, MCP `games_switch`, a dashboard request, or the tick when the policy limits games no more (`source` is then `no limit on games`) | `user`, `source`, `seconds` | Games were allowed again; `seconds` of game time came back. |
| `youtube` | `enforce youtube`, MCP `youtube_switch`, a dashboard request | `user`, `to`, `source` | YouTube was switched for the rest of the day: `block`, `allow` or `usual`. |
| `routine_start` | `routine start`, MCP `routine_start`, a dashboard request | `user`, `routine`, `label`, `start`, `end`, `until`, `source`, `note` | A routine was switched on by hand. `source` is `cli`, `mcp` or `dashboard`; `until` is null for the rest of the day. `unconfirmed` is true, and otherwise missing, when timekpr stopped answering, so that nobody knows whether the laptop opened. |
| `routine_stop` | `routine stop`, MCP `routine_stop`, a dashboard request | `user`, `source`, `routine` | The routine that was on was ended by hand. Not written when nothing was on, or when a routine simply ran out or was replaced. |
| `todo_add`, `todo_remove` | `todo add`, `todo remove`, a dashboard request (study tasks only) | the task (`id`, `title`, `every`, `start`, `holds_from`, `study`), or `id` and `title`; `source` is `dashboard` for a request | A task was put on the to-do list or taken off it. |
| `todo_claim` | the child's page (`familymon-claims.service`), `familymon-study.service` | `id`, `title`, `day`, `by`; from the study app also `total`, `closed`, `right` | The child, or somebody at the laptop, marked a task as done, or all its questions are answered (`by` is `study app`). It waits for a parent. |
| `todo_approve`, `todo_send_back` | `todo approve`, `todo send-back`, a dashboard request, `familymon-study.service` (approve only) | `id`, `title`, `day`, `by`; from the study app also `total`, `closed`, `right` | A parent approved a task for a day, or took that back. `by` is `study app` when a [study task](cli.md#study-tasks) was finished with enough right. |
| `study_fault` | `familymon-study.service` | `fault` (`unreachable`, `certificate`, `answer` or `theme`), `detail` | The study app gave no usable answer, or a theme of a task is gone. Once until it works again or something else is wrong. |
| `policy_changed` | `policy set`, MCP `policy_set` | `changed`, `previous` | `policy.yaml` was replaced. `changed` lists the top-level keys that differ from the old file; `previous` is the path of the kept copy (`policy.yaml.prev`), or null when there was no policy before. Nothing was applied. |
| `config_changed` | `config set`, MCP `config_set` | `name`, `previous` | A config override was written. `previous` is the path of `<name>.prev`, or null when there was no override before. |
| `policy_applied` | `enforce apply` (hourly `familymon-enforce.timer`, by hand, or MCP `enforce_apply`) | `user`, `changes`, `forced` | The policy was applied to timekpr and something changed. `changes` lists the setting names; `forced` is true when `--force` (or `force=true`) was given. Not written when nothing changed or when apply refused. Grants and revokes do not write it. |
| `web_block` | `enforce web-block` | `user`, `active`, `upcoming`, `morning`, `short_break`, `manual`, `subject`, `domains`, `todo`, `todo_error` | The Chrome policy file was changed on disk by this run (for example a lesson started or ended, or the config changed). `active` is true while the block is up; `upcoming` is true when it went up ahead of the lesson (`web_block.lead_minutes`); `morning` is true when the `web_block.morning` rule holds it (`subject` is then "Morning quiet time", or "School time" on a school-break day); `short_break` is true when a break shorter than `web_block.min_break_minutes` holds it (`subject` is then the next lesson); `manual` is `school` or `free` when a routine switched on by hand decided the state, else null; `domains` is the blocklist size (0 when inactive). `todo` is true when only the unfinished to-do list holds the block; `todo_error` is there when the list could not be used. |
| `lesson_close` | `enforce web-block` sweep | `user`, `subject`, `apps`, `pids`, `forced` | During a lesson, or a Chrome without extensions on a day without games or YouTube (`subject` is then `No games today` or `No YouTube today`), forbidden processes were closed (SIGTERM, then SIGKILL after a 3 s grace). `apps` are rule names, `pids` all closed pids, `forced` the subset of pids that survived SIGTERM and got SIGKILL. Forbidden means other browsers, Chrome started with `--disable-extensions`, or `web_block.forbid_apps` matches. |

## 6. Other state sources worth knowing

- **timekpr-next** holds the real time and app enforcement state (the global PlayTime switches in `/etc/timekpr/timekpr.conf`, and per-user settings). Familymon reads it over the system D-Bus (`enforce show`), writes it through `timekpra`, and never reads or writes `timekpr.conf`. Gotchas: [Game time is not counted](../operate/troubleshoot.md#game-time-is-not-counted).
- **KWin and logind** are the live sources for window lists and session state. Each capture probe registers the session-bus name `org.familymon.WindowSink` (path `/sink`) to receive the window list from that tick's KWin script. The sink accepts a push only from KWin's own bus connection carrying the tick's nonce; anything else is rejected and recorded as `capture_tamper`. The script is unloaded after each tick. A same-uid process can still squat the bus name or kill the probe, which makes the tick fail (`capture_failed`); that is detected, not prevented. See [../develop/tamper-resistance.md](../develop/tamper-resistance.md).
- **Chrome policy** is a derived artifact: delete or regenerate it with `enforce web-block`, never hand-edit it (the minute timer overwrites it). The document always carries a base policy (`DnsOverHttpsMode`, `EncryptedClientHelloEnabled`, `DeveloperToolsAvailability`); `URLBlocklist` and `URLAllowlist` are present only while the block is up (a lesson, lead window, short break, morning rule or school time by hand; [keys](config.md#91-chrome-managed-policy)). When the extension is packaged, the force-install entry and its `3rdparty` settings are present whenever `web_block` is enabled (with `active` false outside lessons). Incognito and Guest are disabled per `web_block.block_private`.
- **Extension files** under `/usr/share/familymon/chrome-extension/` must carry a higher `version` on each rebuild or Chrome keeps the old one. Chrome fetches `update.xml` and the `.crx` through `file://` URLs.

## 7. Where-is-it quick index

| Question | Look at |
|---|---|
| What was the kid doing at time T? | `capture` + `classification` in `/var/lib/familymon/captures.db` |
| Is capture alive? | newest `heartbeat` event; `sudo familymonctl health`; `systemctl status familymon-capture.service` |
| Did capture fail or get tampered with? | `sudo familymonctl events --kind capture_failed --kind capture_tamper` |
| Why is a row `unknown`? | `classification.evidence_text` and `source`; unclassified rows have no classification row yet (classify timer lag) |
| Was a screenshot redacted or skipped? | `capture.screenshot_redacted`, `screenshot_skipped_reason`, `messaging_present` |
| Current lessons and breaks | `/var/lib/familymon/schedule.yaml`; extras in `/etc/familymon/schedule_extras.yaml` |
| Enforcement policy | `/var/lib/familymon/policy.yaml` (`sudo familymonctl policy get`) |
| Who changed the policy, and when it went live | `policy_changed` and `policy_applied` events; the previous file is `/var/lib/familymon/policy.yaml.prev` |
| Which config override is in effect | `familymonctl config list`; `/etc/familymon/<name>` and `<name>.prev`; `config_changed` events |
| Who may start the MCP server | `/etc/sudoers.d/familymon-mcp`; `getent group familymon-admin` |
| One-off extensions | `/var/lib/familymon/grants.json`; audit in the `grant_hours` / `grant_playtime` / `grant_total_time` events |
| Manual routines | `/var/lib/familymon/routines.json`; `sudo familymonctl routine show`; `routine_start` / `routine_stop` events |
| PlayTime charged today | `/var/lib/familymon/playtime_charges.json` |
| Did a notification fire today? | `notified.json`, `warned.json` (and the desktop's notification history; never a raw screenshot) |
| Web-block state | `/etc/opt/chrome/policies/managed/familymon.json`; `web_block` and `lesson_close` events |
| DB was repaired? | `captures.db.corrupt-*` beside the DB; `db_recovered` event |
