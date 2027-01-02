# Configuration reference

Every configuration file, key, type and default, and what makes a change take effect. Other pages: [the docs index](../README.md).

Conventions:

- "Parent decides" marks a policy choice ([the rules for agents](../../AGENTS.md#rules-that-are-never-optional)).
- "Safety" marks anything that can disrupt the kid's session or privacy.
- Most files have no unknown-key detection. A typo (for example `web_blocks:`) is silently ignored and the feature stays at its default. Re-read the file against the tables below after every edit.

## 1. Resolution order and file map

### 1.1 Bundled YAML files (`config_file(name)`)

Resolved on every call, no caching. First hit wins:

1. `$FAMILYMON_CONFIG_DIR/<name>`, if the variable is set and the file exists.
2. `/etc/familymon/<name>`, if it exists.
3. The bundled default `familymon/defaults/<name>` inside the package.

Files that use this order:

| File | Consumer |
|---|---|
| `messaging_apps.yaml` | capture (privacy redaction list) |
| `game_apps.yaml` | capture (`game_running` flag). `enforce` loads it too but uses only the Steam scan from `GameLibrary` (section 7) |
| `domains_starter.yaml` | classifier, live warnings, `enforce web-block`, `focused` chargeback |
| `title_brands.yaml` | classifier, live warnings, `focused` chargeback |
| `app_categories.yaml` | classifier, live warnings |
| `title_categories.yaml` | classifier, live warnings, `focused` chargeback |
| `schedule_extras.yaml` | `schedule import`, `schedule refresh` |

Read one with `familymonctl config get <name>`. Replace it with `sudo familymonctl config set <name> FILE` (or `-` for stdin): it checks the text before writing and keeps the previous override as `<name>.prev` (see [config set](cli.md#config-set)). An override replaces the bundled file entirely, so start from `config get`. The override is written with mode 0644, because the capture probe runs as the kid and reads `messaging_apps.yaml`.

### 1.2 Files that do NOT use this order

| File | Location | Notes |
|---|---|---|
| `policy.yaml` | `state_dir()/policy.yaml` | Not read from `/etc/familymon` or `$FAMILYMON_CONFIG_DIR`. |
| `programs.yaml` | `state_dir()/programs.yaml` | The parent's answers about single programs ([section 7.1](#71-programsyaml)). |
| `schedule.yaml` | `state_dir()/schedule.yaml` (`/var/lib/familymon/schedule.yaml` in production) | One file, read by every consumer. `enforce web-block --schedule FILE` can evaluate a different one. |
| `dashboard.env` | `/etc/familymon/dashboard.env` | Read by systemd (`EnvironmentFile=`) as root, not by Python. The dashboard unit is skipped (`ConditionPathExists`) when the file is missing. |

### 1.3 `state_dir()`

Root reads and writes `/var/lib/familymon`. A run without `sudo` uses a separate, dev-only directory, so it sees a different `policy.yaml`: run production commands with `sudo`. Resolution order: [State directory resolution](files-and-units.md#1-state-directory-resolution). Files, owners and modes: [State: `/var/lib/familymon/`](files-and-units.md#21-state-varlibfamilymon).

### 1.4 Environment variables

| Variable | Default | Effect |
|---|---|---|
| `FAMILYMON_CONFIG_DIR` | unset | First lookup directory for bundled YAMLs (1.1). Also where `config set` writes, and where the dashboard certificate and key are kept (default `/etc/familymon`). |
| `FAMILYMON_STATE_DIR` | unset | Overrides `state_dir()`. The dashboard unit sets it to `/var/lib/familymon` because the dashboard runs as the non-root `familymon` user; root jobs use `/var/lib/familymon` by default. |
| `FAMILYMON_USER` | unset | The monitored account. Overrides the `user:` key of `policy.yaml` for `capture-supervise`, `heartbeat-once` and `schedule notify-tick`. Normally leave it unset. |
| `XDG_STATE_HOME` | `~/.local/state` | Non-root state dir base. |
| `FAMILYMON_INTERVAL` | `60` (parsed with `float()`) | Capture interval in seconds. Also used by `conflicts` and chargeback arithmetic. The deb's capture unit does not set it, so the default 60 applies. |
| `FAMILYMON_DASH_USER` | none, required | Dashboard basic-auth user. The dashboard raises `RuntimeError` if user or password is empty. |
| `FAMILYMON_DASH_PASS` | none, required | Dashboard password. |
| `FAMILYMON_DASH_BIND` | `127.0.0.1` | Dashboard bind address. `--bind` overrides. |
| `FAMILYMON_DASH_PORT` | `8765` | Dashboard port. `--port` overrides. The buttons need a port below 1024 (443 recommended). From 1024 up the page is view-only. |
| `FAMILYMON_DASH_TLS` | off | `on` (or `1`, `true`, `yes`) serves HTTPS with a self-signed certificate made on the laptop (`dashboard-tls.crt` and `.key` in the config dir). `off` (or `0`, `false`, `no`, empty) serves plain HTTP. Any letter case. Anything else is an error; it never falls back to HTTP. |
| `FAMILYMON_DASH_LINE` | off | `on` opens the [relay's](relay.md) private TLS and day-report sockets, if TLS is on. The installed unit sets it. Leave it out when you start a second dashboard by hand, or that one takes the sockets from the service. |
| `FAMILYMON_APT_HOST` | none | Developer-side only (`scripts/publish-deb.sh`). Irrelevant to operators. |

The lines to type for the dashboard variables are in [Set up the dashboard](../dashboard/setup.md#recommended-setup-home-network-port-443-https).

### 1.5 dpkg conffiles

The deb marks exactly these as conffiles. The three YAMLs are installed from `familymon/defaults/`; the sudoers file is the rule behind `familymonctl mcp` ([mcp.md](mcp.md)):

```
/etc/familymon/messaging_apps.yaml
/etc/familymon/game_apps.yaml
/etc/familymon/schedule_extras.yaml
/etc/sudoers.d/familymon-mcp
```

dpkg keeps local edits to conffiles on upgrade.

Not conffiles:

- `/usr/share/familymon/policy_example.yaml` is a template. Copy it to `state_dir()/policy.yaml` yourself.
- `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml` and `title_categories.yaml` are not installed to `/etc`. To override, write `/etc/familymon/<name>` with `familymonctl config set <name>` (or by hand).
- `dashboard.env` is not shipped. Create it.
- `policy.yaml` and `schedule.yaml` live in the state dir.

## 2. Which change needs what

| Change | How it takes effect |
|---|---|
| `policy.yaml`: `user`, `lockout`, `allowed_hours`, `daily_limits`, `games.enabled`, `games.daily_limits`, `games.extra_masks` | Not live. Needs `familymonctl enforce apply` (root), or the next run of `familymon-enforce.timer` (hourly). The package enables the timer; it acts once `policy.yaml` exists. |
| `policy.yaml`: `games.charge_browser_games`, `games.charge_browser_games_when` | Next chargeback tick (`familymon-chargeback.timer`, every few minutes). No `enforce apply`. |
| `policy.yaml`: `web_block.*` | Next `familymon-webblock.timer` tick (every minute). No `enforce apply`. |
| `policy.yaml`: `retention.screenshots_days` | Next run of `familymon-retention.timer` (daily; catches up after boot). Preview: `sudo familymonctl retention --dry-run`. No `enforce apply`. |
| `policy.yaml`: `personal_time` | Live: the capture supervisor and the notify tick re-read it every minute, with the active grants. Preview: `sudo familymonctl personal-time`. No `enforce apply`. |
| `policy.yaml`: `todo` | Next `familymon-webblock.timer` tick (every minute). No `enforce apply`. |
| `policy.yaml`: `study` | Next `familymon-study.timer` run (every two minutes, while a study task is unfinished). "Add study tasks" appears on the dashboard within a minute. No `enforce apply`. |
| `schedule.yaml` | Live. Every consumer re-reads it each run (notify-tick every minute, web-block every minute, `classify` every 5 minutes, dashboard per request). The capture loop does not read it. |
| `schedule_extras.yaml` | Not live. Run `sudo familymonctl schedule refresh` (or `schedule import`). |
| `messaging_apps.yaml` | Next tick: every capture probe is a new process and loads the list when it starts. |
| `game_apps.yaml` | Capture: picked up at the supervisor's next game-library scan (at start and every 30 minutes); `sudo systemctl restart familymon-capture.service` applies it at once. `enforce apply` re-scans the Steam library on each run, but the curated lists never become PlayTime masks (use `games.extra_masks`). |
| `programs.yaml` | Capture and the web-block tick read it every minute. Game time needs `enforce apply`, or the hourly run. |
| `domains_starter.yaml` | Next web-block tick, next notify-tick and next `classify` run. The capture loop and the dashboard do not read it (no `config_file` use in either). |
| `title_brands.yaml` | Next process start of each consumer (per tick for the timers). |
| `app_categories.yaml`, `title_categories.yaml` | Next `classify` run and next notify-tick. Captures already classified keep their label. |
| `dashboard.env` | `sudo systemctl restart familymon-dashboard.service` (the app reads the variables once in `create_app`). |

Policy files are re-read by every command on every run. No process caches `policy.yaml`.

`familymonctl policy set` (and the `policy_set` MCP tool) applies nothing to timekpr. Hours, limits, lockout and game budgets need `enforce plan` then `enforce apply`. `user`, `personal_time`, `web_block`, `todo`, `study` and `retention` are read by their own timers and act within minutes (`retention` irreversibly: it deletes screenshots). The result says, for each changed top-level key, what makes it take effect (`takes_effect`); `unknown key` means familymon ignores it, usually a typo. `familymonctl config set` (and `config_set`) reports the same kind of `takes effect` text for the file it wrote.

## 3. `policy.yaml`

Location: `state_dir()/policy.yaml` (production: `/var/lib/familymon/policy.yaml`). Template: `/usr/share/familymon/policy_example.yaml`.

Loading:

- Must be a YAML mapping. An empty file or non-mapping raises `PolicyError("policy file is not a mapping: ...")`.
- A missing file gives `no policy at ...` from `enforce apply|plan`, `chargeback` and `web-block`.
- Unknown top-level keys are silently ignored. `policy validate` does not flag them either; `policy set` reports a changed unknown key as `unknown key`.
- `familymonctl policy validate` runs every parser that reads the file (enforcement, `games.charge_browser_games_when`, `personal_time`, `web_block`, `todo`, `study`, `retention`) and reports one error per failing section.

### 3.1 Top-level keys

| Key | Type | Allowed / default | Effect | Applied by |
|---|---|---|---|---|
| `user` | str | Required. Missing, empty or non-str raises `policy needs a 'user'`. | Account to govern. The account must exist or `enforce` fails with `policy user ... does not exist`. | all `enforce` commands |
| `lockout` | str | `lock`, `suspend`, `suspendwake`, `terminate`, `kill`, `shutdown`. Default `lock`. Case-insensitive. | timekpr lockout type when time or hours run out. While a bedtime or a break switched on by hand holds, `lock` is used instead. | `enforce apply` |
| `allowed_hours` | per-day map of `{start, end}` | Required. See 3.3. | timekpr allowed hours. Widened by today's grants, then cut by a bedtime or a break switched on by hand. | `enforce apply` |
| `daily_limits` | per-day map of durations | Required. See 3.2, 3.4. | timekpr daily time budget. | `enforce apply` |
| `games` | mapping | Optional (`null` becomes `{}`). Non-mapping raises. See 3.5. | PlayTime (game time) enforcement and browser-game chargeback. | `enforce apply`, `enforce chargeback` |
| `web_block` | mapping | Optional. Absent means disabled. See 3.6. | Lesson-time web blocking. | `enforce web-block` |
| `retention` | mapping | Optional. `screenshots_days`: whole number, absent = 90, `0` = keep forever. See 3.9. | Screenshot retention. | `retention` |
| `personal_time` | per-day map of `{from, until}` | Optional. Absent or `off` = none. See 3.10. | Evening window with no screenshots and no titles on the dashboard; game time still counts. | capture supervisor, dashboard, `schedule notify-tick` |
| `todo` | mapping | Optional. `enabled`: `true` or `false`, absent = `false`. No other keys. `true` needs `web_block.enabled: true`. | The day stays in school time until the [to-do list](cli.md#todo) is approved. | `enforce web-block` |
| `study` | mapping | Optional, absent = off. `url`, `student`, `certificate`, all three. See 3.11. | Tasks that are finished in the study app. | `todo study`, `todo add` with `--study-week` or `--study-theme`, `familymon-study.service`, "Add study tasks" on the dashboard |

Parent decides: `lockout`, hours, limits, which categories to block. Safety: `terminate`, `kill` and `shutdown` end the session abruptly.

### 3.2 Per-day maps

Used by `allowed_hours`, `daily_limits` and `games.daily_limits`.

- A non-dict scalar applies to all 7 days. Valid for durations (`daily_limits: 2h`). Rejected for `allowed_hours` (it requires a `{start, end}` mapping).
- A dict may use only the keys `default` and the lowercase English names `monday` through `sunday`. Other keys, including capitalised names, raise `unknown day name(s)`.
- The dict needs `default`, or all 7 days. Unlisted days fall back to `default`.
- All 7 days are always allowed. To ban a day, set its limit to `0s`.

### 3.3 `allowed_hours.<day>`

Exactly `{start, end}`, both integers, `0 <= start <= end <= 23`. Whole hours, inclusive: `{start: 7, end: 21}` allows 07:00 to 21:59.

### 3.4 Durations

| Form | Meaning |
|---|---|
| non-negative integer | seconds |
| digit string, e.g. `"5400"` | seconds |
| `XhYmZs`, e.g. `2h`, `1h30m`, `45m`, `90s` | each part optional, at least one required, case-insensitive |
| `unlimited`, `none`, `""` | 86400 seconds |

All values are capped at 86400. Booleans, negatives, floats and unparseable values raise `PolicyError`.

### 3.5 `games`

| Key | Type | Default | Effect | Applied by |
|---|---|---|---|---|
| `enabled` | bool (read via `bool()`) | `false` | Gates PlayTime. When false, PlayTime limits are 0 and there are no activity masks. | `enforce apply` |
| `daily_limits` | per-day map of durations | none | Required only when `enabled` is truthy, else `missing games.daily_limits`. | `enforce apply` |
| `break_daily_limits` | per-day map of durations (or one duration for every day) | absent | Game budget on school-break days: the dates covered by any break in `schedule.yaml`. Replaces `daily_limits` on those dates only; ignored when `enabled` is false or the schedule is missing or unreadable (the term budgets then apply). timekpr keeps one budget per weekday, so each plan sets every weekday's slot for that weekday's next date (today through today+6); the hourly reconciler keeps them current, so the switch at the start and end of a break needs no action. | `enforce apply` |
| `extra_masks` | list of str | `[]` | Extra PlayTime process masks, form `mask` or `mask[Description]`. A window whose program matches one is recorded as a game too. `;` and nested `[]` are rejected. A mask not starting with `.*` is wrapped as `.*mask.*`. Non-list raises. | `enforce apply` |
| `charge_browser_games` | truthy | falsy | Enables chargeback: browser-game minutes are deducted from PlayTime left. Needs `games.enabled` too. When off, `enforce chargeback` prints "chargeback disabled" and exits normally. | `enforce chargeback` |
| `charge_browser_games_when` | str | `visible` | `visible`: bill a capture whose primary category is `games`. `focused`: also require the focused window's title to classify as games. Other values raise `ClickException`. | `enforce chargeback` |

Notes:

- Steam masks are generated at apply time from the kid's scanned Steam library as `.*common.<installdir>.*`. They are not configured in `policy.yaml`.
- Chargeback bills only captures with `game_running` false and a browser-like window class, up to 1800 seconds per run. It reads the kid's capture DB strictly read-only.
- timekpr prerequisite: PlayTime has no effect until the global PlayTime switches are on in `/etc/timekpr/timekpr.conf`. Familymon does not edit that file. See [Game time is not counted](../operate/troubleshoot.md#game-time-is-not-counted).

### 3.6 `web_block`

Applies during a lesson, which is a `school` block in `schedule.yaml` (breaks suspend blocks), in the `lead_minutes` before one, and under the `morning` rule from the start of the day until the first lesson has ended. Outside that there is no `URLBlocklist`; the base policy, the extension entries and (with `block_private: always`) the private-window policies remain. A routine switched on by hand goes first ([Switch a routine](../dashboard/README.md#switch-a-routine), [`routine`](cli.md#routine)): `school` raises the block now, lesson or not (refused while `enabled` is false; on a school-break day without lessons `morning.break_allow_domains` stay open), and `free` keeps it down, lead window and morning rule included.

| Key | Type | Default | Validation and effect |
|---|---|---|---|
| `enabled` | bool | `false` | Must be a real bool. Master switch. When false the managed Chrome policy file is deleted. |
| `categories` | list of str (a bare str is wrapped) | `[messaging, social, games]` | Entries are lowercased; whitespace inside an entry is rejected. Each must be one of `school, homework, games, social, messaging, video, code, music, productivity, browsing_other, idle, unknown`. Their domains from `domains_starter.yaml` form the block set. `video` is deliberately not default. Parent decides. |
| `extra_domains` | list of str | `[]` | Added to the block set. A bare host covers its subdomains. |
| `allow_domains` | list of str | `[]` | Added to the allow set and removed from the block set. |
| `forbid_other_browsers` | bool | `true` | Closes other browsers (hard-coded lists of executables and Flatpak ids) during a lesson. An executable matches by a whole path component, optionally followed by `-`, `.` or `_`, not by substring (`zenity` is not `zen`). |
| `forbid_apps` | list of mask str | `[]` | Extra apps to close during a lesson. Masks are wrapped as `.*mask.*`, must compile as a Python regex, and are fully matched (case-insensitive) against `"<exe> <cmdline>"`. `;` and nested `[]` are rejected. |
| `block_private` | str | `lessons` | `lessons`: block incognito and guest during lessons, and while the parent has [switched games off](../operate/today.md#no-games-today). `always`: always. `off`: never. Anything else raises. |
| `lead_minutes` | int | `0` | Raise the block this many minutes (0 to 30) before each lesson. Chrome reloads the policy file a few seconds after it changes and the extension moves open tabs after that, so with `0` a chat tab can stay live for the first seconds of class. Bools, floats and strings are rejected. The sweep of other browsers and `forbid_apps` starts early too; the extension's page then says when the lesson starts. |
| `morning` | mapping | absent | The day starts with school: the block set, the sweep and `forbid_apps` apply from midnight until the first `school` block of the day has ended. Keys: `enabled` (bool, default `true` when the mapping is present), `free_days_until` and `break_days_until` (both `"HH:MM"`, quoted; an unquoted `10:45` is read by YAML as the number 645 and accepted too). On a day without lessons (weekend, or a break suspending them) the rule ends at `free_days_until`; without that key such days have no morning block. On such a day inside a break from `schedule.yaml`, `break_days_until` takes its place when set, so holiday mornings can differ from term weekends; it may be an afternoon time. `break_allow_domains` (list of str, default `[]`) keeps those hosts and their subdomains open while the rule holds the block on such a break day, and at no other time: lessons and term weekends still block them. The extension's page and the sweep notice call the window "Morning quiet time", or "School time" on a break day. The morning window is not a lesson: nothing in it is flagged as a conflict or warned about. |
| `min_break_minutes` | int | `0` | A break between two lessons shorter than this (0 to 60) stays blocked: the block, the sweep and `forbid_apps` carry over to the next lesson and the extension's page says when it starts. Measured from the end of the previous `school` block to the start of the next on the same day. `0` unblocks every break. |

Fixed behaviour, not configurable:

- Never blocked: `meet.google.com`, `teams.microsoft.com`, `zoom.us`, and `accounts.youtube.com`, which signing in to a Google account passes through.
- Chrome started with `--disable-extensions` is closed during a lesson whenever `web_block.enabled` is true, because it would run without the tab-redirect extension.
- Safety: the sweep closes processes of `kid` (SIGTERM, then SIGKILL after 3 s) and requires root. It refuses uid 0. Preview with `familymonctl enforce web-block --dry-run`, which lists what would be closed and writes nothing.
- Chrome URLBlocklist bites on navigation only. Already-open tabs are handled by the force-installed extension (section 9). Its page is titled `<host> — blocked during the lesson`; the classifier files that title as `browsing_other`, so a successful block is never a lesson conflict.

### 3.7 Minimal valid example

```yaml
user: kid
lockout: lock
allowed_hours:
  default: {start: 7, end: 21}
  saturday: {start: 8, end: 22}
  sunday: {start: 8, end: 22}
daily_limits:
  default: 2h
  saturday: 4h
  sunday: 4h
games:
  enabled: true
  daily_limits:
    default: 1h
    saturday: 2h
    sunday: 2h
web_block:
  enabled: true
  categories: [messaging, social, games]
```

### 3.8 Apply, preview, verify, undo

| Step | Command | Root | Notes |
|---|---|---|---|
| Read | `familymonctl policy get` | root | The file as it is, comments included. `--json` adds the parsed meaning. |
| Check | `familymonctl policy validate FILE` (or `-` for stdin) | no for your own file | Every parser that reads the file; one error per failing section; exit 1 when invalid. Shows the resolved per-day windows and limits. Show the parent that summary. |
| Write | `familymonctl policy set FILE` (or `-`) | root | Validates again, keeps the old file as `policy.yaml.prev`, writes the whole document verbatim (mode 0600), writes a `policy_changed` event. Applies nothing to timekpr; prints what makes each changed key take effect (section 2). |
| Preview | `familymonctl enforce plan` | root | Prints the timekpr changes and any safety refusal. Never refuses, and changes nothing in timekpr. It may prune expired grants from `grants.json` and record newly seen Steam games in `known_games.json`. |
| Apply | `familymonctl enforce apply` | root | Idempotent, writes only deltas, allowed hours last. Writes a `policy_applied` event when something changed. |
| Verify | `familymonctl enforce show` | root | Reads live timekpr state over D-Bus for the policy user (or a USER given). |
| Undo | `familymonctl policy set /var/lib/familymon/policy.yaml.prev`, then `plan` and `apply` | root | One level only. Editing the file by hand also works but keeps no copy. All undo steps: [Undo reference](../operate/verify-and-health.md#8-undo-reference). |

The same steps exist as MCP tools (`policy_get`, `policy_validate`, `policy_set`, `enforce_plan`, `enforce_apply`, `enforce_show`); see [mcp.md](mcp.md). Run each step separately and read its output before the next.

Root: run these with `sudo`, also `enforce grant`, `grants` and `revoke`. A non-root run uses its own `state_dir()` (1.3), so it reads a different `policy.yaml` and `grants.json` unless `FAMILYMON_STATE_DIR` is set.

Safety guard: while `kid` has a logind session, `apply` refuses (exit code 3) if today's new window excludes the current time, or if today's daily limit would be lower than the live one. The window check is skipped when the live hours already exclude the current time and the change does not bring in a `terminate`, `kill` or `shutdown` lockout. `--force` overrides. The limit check is conservative and ignores time already spent. If loginctl fails, a session is assumed. Apply during hours that stay allowed, or when `kid` is logged out. Do not use `--force` without the parent's decision.

One-off extensions: use grants ([`enforce grant`](cli.md#enforce-grant)), never raw `timekpra --setallowedhours`, which the hourly reconciler reverts.

### 3.9 `retention`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `screenshots_days` | whole number | 90 | Screenshot files in day directories dated older than this are deleted once a day by `familymon-retention.timer`; `0` keeps them forever. Capture rows and classifications are not affected; their `screenshot_path` is cleared. |

Preview with `sudo familymonctl retention --dry-run`. The job reads the key on every run; no `enforce apply`.

### 3.10 `personal_time`

Per-day map (3.2) of `{from: "HH:MM"}` or `{from: "HH:MM", until: "HH:MM"}`; a day set to `off` has none. A bare `{from: "20:00"}` applies to every day. Absent or `off` disables it. Times must be quoted strings.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `from` | `"HH:MM"` | required | Start of personal time on that day. |
| `until` | `"HH:MM"` | the bedtime lock | End, exclusive. Default: the minute after the day's last allowed hour (`allowed_hours`, widened by any active grant from `enforce grant --until` and by school or free time that keeps the laptop open), so allowed through 21:59 means 22:00. Must be after `from`. A `from` at or after the end means no personal time that day. |

While the window is in effect, every tick: the probe takes no screenshot (skip reason `personal_time`; a locked or inactive session keeps its own reason and still classifies as `idle`), window class and title are recorded as usual, and the capture row is flagged `personal_time`. The classifier and `enforce chargeback` treat the row like any other, so browser-game minutes keep counting. The dashboard and `/api/captures` return the category and the time span but `null` for app, title, evidence and skip reason, and tag the span "personal time"; `/api/stats` counts the categories normally. `familymonctl personal-time` shows the day's window and the hidden counts. The kid gets one desktop notice per day while the window is in effect (`schedule notify-tick`).

Live: the capture supervisor and the notify tick re-read the key every minute. No `enforce apply`. An unusable section is logged by the supervisor (`personal time: policy unusable`), reported by `personal-time`, and monitoring continues in full. Not masked: `familymonctl conflicts` and the live lesson warning, and lessons inside the window are still blocked. The window is meant for the evening, after lessons.

### 3.11 `study`

Where the study app is, for [study tasks](cli.md#study-tasks). Without this section there are none.

```yaml
study:
  url: https://study.example
  student: kid
  certificate: /etc/familymon/study-app.crt
```

| Key | Type | Meaning |
|---|---|---|
| `url` | text | `https://name` or `https://name:port`, in small letters. No `http`, path, user or password. |
| `student` | text | The child's name in the study app's addresses. Letters, digits, `.`, `_`, `-`. |
| `certificate` | whole path | A file with exactly one certificate (PEM), the study app's own. |

All three are required and no other key is allowed.

**The certificate is pinned.** Only a server that shows exactly this certificate is asked, and its name must fit `url`. Certificates of the system do not count, and one that the pinned certificate has issued does not either. After the study app gets a new certificate, put the new one in the file. Until then the tasks show `the study app's certificate is refused` or `shows another certificate`.

Copy the file from the study app's machine. If you fetch it over the network instead, compare the fingerprint with the one there:

```bash
openssl s_client -connect study.example:443 -servername study.example </dev/null | sudo openssl x509 -out /etc/familymon/study-app.crt
openssl x509 -in /etc/familymon/study-app.crt -noout -fingerprint -sha256
```

Keep it in `/etc/familymon`, owned by root. The service cannot read home directories.

**The study app must stay open in school time,** or the child cannot do the task that holds the day. The lesson block closes only the sites on its lists, and an address in the home network is on none of them. `todo add` prints a warning when the block would close it; then add its name to `web_block.allow_domains`. The child's Chrome must also accept the study app's certificate: that is set up in Chrome or on the laptop, not here.

familymon reads `<url>/api/<student>/progress`. The answer is version 1 of this:

```json
{"version": 1, "now": 1791800000000, "themes": [
  {"id": "ratio", "title": "Ratio", "subject": "maths", "week": 3, "total": 14,
   "closed": 10, "right": 8, "first": 6, "best": {"closed": 14, "right": 12, "first": 9}}]}
```

`total` is the number of questions in the theme now, `closed` those answered in this round, `right` those answered right in either try, `first` those right at the first try. `best` has the same numbers for all rounds together: a question is closed if it was closed in any round, and `right` and `first` go by its first two tries, whatever round they were in, up to the moment the solution was asked for. Tasks are judged by `best`.

Missing or other fields, or more than 256 KB, and the whole answer is refused. A single theme with a value that cannot be used is left out: a `week` that is not 0 to 99, a `title` of more than 120 characters, a wrong type, or numbers that do not fit together. A task that needs this theme is not judged until it is right again.

`todo study` and `todo add` for a study task also read `<url>/healthz`. Each text in its `problems` that begins with `<student>/themes/` is a theme that the study app leaves out.

## 4. `schedule.yaml`

Location: `state_dir()/schedule.yaml`, which in production is `/var/lib/familymon/schedule.yaml`. Normally written by `schedule import` / `schedule refresh`, but it can be written by hand. No importer is required. A hand-written file must be root:`familymon` 0640, or the dashboard cannot read it. All times are the kid's local time. If a mapping repeats a key, the last one silently wins.

Loading: an empty file loads as an empty schedule. A non-mapping top level raises a raw `AttributeError`.

### 4.1 Top-level keys

| Key | Type | Notes |
|---|---|---|
| `timezone` | str or null | Stored and displayed only. No logic uses it. |
| `blocks` | list of blocks | Optional. |
| `breaks` | list of breaks | Optional. |

### 4.2 Block keys

| Key | Type | Default | Notes |
|---|---|---|---|
| `day` | str | required | Full English day name, case-insensitive. An invalid name raises `KeyError` when first used. |
| `start` | `"HH:MM"` str | required | Always quote. PyYAML parses an unquoted `10:15` as the integer 615 and loading then fails (`09:00` happens to stay a string, but do not rely on that). |
| `end` | `"HH:MM"` str | required | Exclusive (`start <= t < end`). `Schedule.load` does not check `end > start`. |
| `subject` | str | `""` | Label for display, notifications and web-block. |
| `category` | str | `school` | Not validated. Only `school` blocks are conflict-monitored and trigger web blocking. |
| `group_name` | str or null | none | Added as a `school` title brand for classification. |
| `notify` | bool | `false` | Desktop notification at block start, for any category. |

The first matching block wins.

### 4.3 Break keys

| Key | Type | Default | Notes |
|---|---|---|---|
| `start` | date | required | ISO date (`2026-10-19`). |
| `end` | date | required | Inclusive. `end < start` raises `ValueError`. |
| `name` | str | `""` | Label. |
| `categories` | str or list | `["school"]` | Blocks of these categories are suspended on those dates. An empty list raises. Not validated against the category list. |

A break suspends matching blocks without deleting them. It affects web-block, live warnings, reminders and the dashboard.

### 4.4 Hand-written example

```yaml
timezone: Europe/Berlin
blocks:
  - {day: Monday, start: "09:00", end: "10:00", subject: Maths, category: school, notify: true}
  - {day: Monday, start: "10:15", end: "11:15", subject: English, category: school}
breaks:
  - {name: Autumn break, start: 2026-10-26, end: 2026-10-30}
```

Caveats:

- `schedule import` overwrites the whole file. Both `import` and `refresh` replace `breaks` with the ones from `schedule_extras.yaml`, so hand-written breaks in `schedule.yaml` are lost.
- `schedule refresh` rebuilds the file from the existing `school` blocks plus `schedule_extras.yaml`. A hand-written `school` block survives. A hand-written non-`school` block is dropped unless it is also in `schedule_extras.yaml`.
- Preview with `familymonctl schedule show` (read-only).

## 5. `schedule_extras.yaml`

Resolved via section 1.1 (normally `/etc/familymon/schedule_extras.yaml`, a conffile). Consumed only by `schedule import` and `schedule refresh`. Edits are not live: run `sudo familymonctl schedule refresh`. A missing file is treated as empty. A non-mapping top level raises `ValueError`. Unknown keys are ignored.

| Key | Type | Default | Effect |
|---|---|---|---|
| `exclude_subjects` | list of str | `[]` | Drops imported lessons whose `subject` matches (stripped, case-insensitive). Removing a name and running `refresh` does not bring the lessons back, because `refresh` rebuilds from the schedule that no longer has them: run `schedule import` again. |
| `blocks` | list of blocks | `[]` | Extra blocks, same shape as 4.2. `end` must be after `start`, else `ValueError`. Duplicates are not added. The result is sorted by day and start. |
| `breaks` | list of breaks | `[]` | Same shape as 4.3. They replace the schedule's breaks (not merged). |

Timetable importer (public feature): `familymonctl schedule import FILE --format kingsinterhigh` (the only format). Input is the JSON from the school student API `.../timetable/week`. It uses `timetableLessons[].lessonDay`, `observedStartTime`, `observedEndTime`, `subjectName`, `groupName` and the top-level `timezone`. Imported lessons get `category: school`. Breaks are not imported from the API. The import is manual, per term.

```yaml
exclude_subjects: [Tutor Time]
blocks:
  - {day: Friday, start: "14:00", end: "15:00", subject: Study hall, category: school}
breaks:
  - {name: Autumn break, start: 2026-10-26, end: 2026-10-30}
```

## 6. `messaging_apps.yaml` (privacy contract)

Conffile `/etc/familymon/messaging_apps.yaml`. Every visible window that matches this list is blacked out in the screenshot, or the whole screenshot is skipped; window metadata is always recorded. Only windows on the list are protected. In a browser the list goes by the tab's title: the shipped patterns cover WhatsApp Web, Discord, Messenger and Telegram Web, with gaps. A web chat they miss is captured in full, and `health` cannot notice. The gaps: [Messaging redaction](../concepts.md#82-messaging-redaction).

To add a chat, edit a copy of the whole list:

```bash
sudo familymonctl config get messaging_apps.yaml > chats.yaml
nano chats.yaml
sudo familymonctl config set messaging_apps.yaml chats.yaml
```

- For an app, add a line under `window_classes`: the grey app name on the dashboard.
- For a web chat, add a line under `title_patterns`: words from the tab's title in single quotes, for example `- 'Example Chat'`. Every browser window with these words in its title is then blacked out.

It works from the next capture, within a minute. Undo: `sudo familymonctl config set messaging_apps.yaml /etc/familymon/messaging_apps.yaml.prev`.

| Key | Type | Effect |
|---|---|---|
| `window_classes` | list of str | Lowercased. A window is skipped if its lowercased class, or any underscore-separated segment of it, matches. |
| `title_patterns` | list of regex | Compiled case-insensitive, matched with `.search` on the window title. An invalid regex raises `re.error` at load. |

Both keys are optional. An empty file raises `AttributeError` (no `or {}` guard), so keep at least `window_classes: []`; `config set messaging_apps.yaml` rejects an empty file, unknown keys, an invalid regex, and a file with no window classes and no title patterns (it would capture messaging windows to image) before writing. Apply: next capture tick, or `sudo systemctl restart familymon-capture.service`.

Safety: weakening this list exposes private messages to screenshots. Do not remove entries without the parent's decision.

The example shows the shape only: used as an override it would drop the other bundled entries.

```yaml
window_classes: [whatsapp, signal]
title_patterns:
  - '^(?:\(\d+\)\s*)?WhatsApp(?:\s+Web)?\s*(?:\s[—–-]\s|$)'
```

## 7. `game_apps.yaml`

Conffile `/etc/familymon/game_apps.yaml`. A curated list that supplements the installed Steam library scan for game detection. Signals come from installed or system state, never from anything the kid controls.

| Key | Type | Effect |
|---|---|---|
| `window_classes` | list of str | Lowercased. Matched against the whole window class or any underscore segment. |
| `binaries` | list of str | Lowercased. Matched against the basename of the window process's executable path or of any of its command-line arguments. |

An empty file gives empty lists (an unreadable file also does; the resolver always finds at least the bundled copy). Parse errors are not caught at load; `config set game_apps.yaml` checks first that only `window_classes` and `binaries` are present, each a list of strings. The bundled file already lists common launchers and emulators. This example uses placeholder names. Apply: `sudo systemctl restart familymon-capture.service` (or wait for the 30-minute rescan). `enforce apply` re-scans on every run.

```yaml
window_classes: [example-launcher]
binaries: [example-game-bin]
```

### 7.1 `programs.yaml`

`/var/lib/familymon/programs.yaml`, written by [`programs mark` and `programs forget`](cli.md#programs). A list; no file means no answers. It is not in `/etc/familymon`, so that the child cannot read what passes.

| Key | Type | Meaning |
|---|---|---|
| `file` | str | The full path of the program's own file: the script for one that Python, Java, Wine and the like run, the image for an AppImage. With a slash at the end a folder, for everything in it. `window:CLASS` when no file could be found. A program on a Windows drive other than `Z:` is written `/C:\Games\x.exe` |
| `is` | `game` or `fine` | `game`: recorded as a game, costs game time, closed while the school block is up. `fine`: known, nothing else. It does not take a Steam game or one from `game_apps.yaml` off the budget |
| `name` | str | What parent and child read |
| `since` | str | The day of the answer |
| `run_by` | str | The kind of program that runs the file, such as `python`. Missing for a program of its own |
| `close_in_school` | bool, default true | False: a game that the school block leaves open |
| `hidden` | bool, default false | Answered while the program was known from personal time only. The commands then show `hidden:…` instead of the file |

The nearest answer counts, in everything: that of a file beats that of its folder. So a tool that is `fine` in a folder that is a `game` is neither charged nor closed. If the tool is a script, and the program that runs it lies in that folder too (a python of its own, for example), that program needs to be `fine` as well, because timekpr counts it.

**Who charges it.** timekpr finds a program by its path and by the first 512 characters of its command line. A game that it cannot see is charged by [chargeback](cli.md#enforce-chargeback) from what was recorded, a minute for each capture in which it was open. The recorder asks timekpr each time whether it counts a game right now. Examples: a window without a file, a script started by its bare name (`python3 main.py` can be any `main.py`), a program that may be run but not read. Such a game is not closed when the game time is used up. What was recorded before the answer is never charged.

```yaml
- file: /home/kid/Games/sonic/sonic_linux
  is: game
  name: Sonic
  since: '2027-01-11'
```

<a id="8-domains_starteryaml-title_brandsyaml-and-app_categoriesyaml"></a>

## 8. How an app or site is counted: `domains_starter.yaml`, `title_brands.yaml`, `app_categories.yaml`, `title_categories.yaml`

All four are mappings of `category -> list`. Overrides go in `/etc/familymon/<name>` or `$FAMILYMON_CONFIG_DIR` (1.1). `config set` rejects a key that is not a known category and a value that is not a list of strings.

| File | Value list | Matching | Consumers |
|---|---|---|---|
| `domains_starter.yaml` | domains | Apex suffix (`m.youtube.com` matches `youtube.com`). Lowercased, trailing `.` stripped. First occurrence of a domain wins. | `classify`, live warnings, `focused` chargeback, `enforce web-block` (block set) |
| `title_brands.yaml` | brand substrings | Lowercase substring on the window title; an entry that starts with `re:` is a regular expression, upper and lower case alike, tried on the first 500 characters. First match in file order wins. The schedule's `group_name` values are appended as `school` brands. | `classify`, live warnings, `focused` chargeback |
| `app_categories.yaml` | window classes of native apps | Case-insensitive, same candidates as the `.desktop` scan (the class, and its parts split on `_`). Wins over the category from the app's `.desktop` file; a later entry for the same class wins. Browser windows are never matched (they are classified by title). The bundled file sets nothing. An unreadable override is logged and ignored, and the `.desktop` categories apply. | `classify`, live warnings |
| `title_categories.yaml` | texts in browser titles | Same matching as `title_brands.yaml`, but asked before it and added on top of it, so the bundled list stays in use and keeps getting updates. An address in the title that `domains_starter.yaml` knows still wins. The bundled file sets nothing. A broken override is logged and ignored as a whole. | `classify`, live warnings, `focused` chargeback |

Rules:

- `title_categories.yaml` is for pages only this family knows: a tutor's meeting room, a course page, a studio site with a plain title. Prefer it to an override of `title_brands.yaml`, which replaces the bundled list.
- `app_categories.yaml` is for a parent's choice about one app, for example a chatbot app whose `.desktop` file says `Development` but which the child uses for homework.
- Bundled categories: `domains_starter.yaml` has `video, messaging, social, games, code, school, productivity`. `title_brands.yaml` has `video, social, messaging, code, school, productivity, music, games`.
- The classifier skips unknown category names silently (a hand-written override can contain them; `config set` refuses them). `web-block` keeps all keys but only blocks the categories named in `web_block.categories`.
- Empty files are tolerated. A non-mapping raises (`PolicyError` in `web-block`).
- Apply: next tick or process start (see section 2). To relabel history after a change, use `familymonctl classify --redo`. Check first what it would do to old rows: captures from before the stacking order was recorded (2026-12-16) count every window that is not minimized, even one covered by another, so a category raised for a background app can outrank what was really on screen. `classify --redo` discards heuristic-sourced classifications and re-runs the heuristics over the whole history (VLM and bootstrap labels are kept).

```yaml
games:
  - example-game.test
social:
  - example-social.test
```

Parent decides: category membership of a domain changes what is blocked and how time is reported.

## 9. Files familymon writes (do not hand-edit)

### 9.1 Chrome managed policy

`/etc/opt/chrome/policies/managed/familymon.json`, written by `enforce web-block` (root). It is a pure function of policy, schedule and current time, written atomically via a temp file in the parent directory, only on change, and deleted when `web_block.enabled` is false. Other files in that directory are never touched. Undo: set `web_block.enabled: false` and wait for the next tick, or run `familymonctl enforce web-block` as root.

| Key | Value | Present when |
|---|---|---|
| `DnsOverHttpsMode` | `"off"` | `web_block.enabled` |
| `EncryptedClientHelloEnabled` | `false` | `web_block.enabled` |
| `DeveloperToolsAvailability` | `0` | `web_block.enabled` |
| `IncognitoModeAvailability` | `1` | private windows blocked per `block_private` |
| `BrowserGuestModeEnabled` | `false` | private windows blocked |
| `URLBlocklist` | sorted domains | only while the block is up: a lesson, lead window, short break, morning rule, or school time switched on by hand (3.6) |
| `URLAllowlist` | never-block hosts plus `allow_domains` | with `URLBlocklist`, if non-empty |
| `ExtensionInstallForcelist` | `["<id>;<update_url>"]` | the package ships the extension |
| `3rdparty.extensions.<id>` | managed storage object (9.2) | same |

### 9.2 Extension managed-storage schema

Defined in `familymon/chrome_extension/schema.json`. No required keys.

| Property | Type | Written as |
|---|---|---|
| `active` | boolean | `true` when the block set is non-empty |
| `blocked` | array of string | the block set |
| `allowed` | array of string | the allow set, `[]` when nothing is blocked |
| `subject` | string | block subject, or `""` |
| `until` | string | block end as `HH:MM`, or `""` |
| `starts` | string | lesson start as `HH:MM` while the block is up ahead of the lesson (lead window or short break), else `""` |

The extension (Manifest V3, Chrome 120 or later, permissions `tabs`, `storage`, `alarms`) redirects matching tabs to its own `blocked.html` page, on policy change, install, startup, tab update and a 1-minute alarm. It does not run in private windows, hence `block_private`. If the package ships no extension, the extension keys are omitted.

## 10. `dashboard.env`

Create `/etc/familymon/dashboard.env`, owner root:root, mode 0600 (the package's postinst forces that mode if the file exists). It is a systemd environment file, one `KEY=value` per line, read by systemd as root before `familymon-dashboard.service` drops to the `familymon` user, so neither the dashboard process nor the kid can read the password. Not shipped, not a conffile. Without it the unit is skipped.

The recommended file (home network, port 443, HTTPS):

```
FAMILYMON_DASH_USER=parent
FAMILYMON_DASH_PASS=<long random string>
FAMILYMON_DASH_PORT=443
FAMILYMON_DASH_BIND=0.0.0.0
FAMILYMON_DASH_TLS=on
```

What each variable accepts: section 1.4. The steps, including the drop-in that keeps the kid's laptop itself off the page: [Set up the dashboard](../dashboard/setup.md#recommended-setup-home-network-port-443-https). Without the last three lines the page is view-only plain HTTP on `127.0.0.1:8765` ([Only from the laptop or through SSH](../dashboard/setup.md#only-from-the-laptop-or-through-ssh)).

Safety: a `0.0.0.0` or LAN bind exposes captured activity to that network behind the password only (with a throttle on wrong passwords); without TLS the password crosses the network in clear. Parent decides. The file is read at start only: `sudo systemctl restart familymon-dashboard.service`.

## 11. Common mistakes

- Editing `policy.yaml` under `/etc/familymon` or `$FAMILYMON_CONFIG_DIR`: ignored. It lives in the state dir.
- Sending a fragment (only the key you changed) to `policy set` or `config set`: the document replaces the whole file. For `policy.yaml` a fragment usually fails validation (`user`, `allowed_hours` and `daily_limits` are required); one that passes silently drops every other section. Read the whole file with `policy get` or `config get`, edit it, send the whole file back (comments are kept verbatim).
- Expecting `enforce apply` to pick up `web_block` or chargeback keys: those run on their own timers.
- Expecting `schedule_extras.yaml` edits to be live: run `schedule refresh`.
- Unquoted `HH:MM` times in schedules.
- Misspelled top-level keys in `policy.yaml`: silently ignored.
- Empty `messaging_apps.yaml`: raises at load.
- Assuming the enforce, chargeback and web-block timers are off: the package enables them, so they act as soon as `policy.yaml` exists. Preview with `enforce plan` and the `--dry-run` forms before saving (see [files and units](files-and-units.md)).
