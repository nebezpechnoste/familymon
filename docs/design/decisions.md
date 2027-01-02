# Decision log

Dated decisions with the reasoning, newest last. Each entry says what was decided, why, and what it changed. Family-specific policy choices (this household's bedtimes, budgets, excluded subjects) are deliberately not here; they live in the household's own `policy.yaml` and schedule extras.

## 2026-05 · Monitor and react, locally

**Decided:** capture screenshots and the window list every minute, classify on the device, compare with the school timetable, and only then act. Not a block-list-first tool.

**Why:** a block list can't see inside a browser, and the parent wanted to know what actually happened, not only to forbid. Local analysis keeps screenshots on the laptop and removes any running cost.

**Consequences:** the capture pipeline, the classifier and the schedule model came first; enforcement was designed in but built later. See [../PLAN.md](../PLAN.md).

## 2026-05-27 · One primary category per capture, by priority over all visible windows

**Decided:** each capture gets exactly one category, chosen by a fixed priority order over every visible window, not only the focused one. The full priority-ordered set of categories present is recorded alongside (`present_categories`).

**Why:** a focused chat window must not hide a visible game or video. A single category keeps the timeline readable and the statistics summing to wall-clock time. Recording the present set costs nothing and keeps the door open for overlap-aware time accounting later.

**Consequences:** the "also: …" annotation on the dashboard; overlap-aware time statistics remain deferred.

## 2026-05-27 · No off-switch, ever: GameMode gating reverted

**Decided:** nothing the child controls may pause or weaken monitoring. A GameMode-based pause, built shortly before, was removed. Game detection keys on the installed Steam library (real `appmanifest` entries) plus a parent-curated list, matched against running processes. Capture keeps running during games.

**Why:** `gamemoderun firefox` registers Firefox as a game, and the pause would have switched screenshots off while the child browsed. A monitored user holding the switch is backwards.

**Consequences:** the trust-resistant-signals principle; `familymon/capture/games.py`.

## 2026-06 · Perceptual-hash dedup; redact regions instead of dropping frames

**Decided:** a screenshot is persisted only when it is visually novel (pHash against the last few), not when the active window changed. When a chat window is visible, its rectangle is blacked out and the rest of the frame is kept; if the rectangle can't be mapped safely (non-uniform scaling, unknown geometry), the whole screenshot is dropped.

**Why:** a playing video keeps one window title while its content changes every second, so same-window dedup suppressed exactly the frames that mattered. The original privacy rule skipped the screenshot only when the *foreground* window was a chat: a chat in the background was captured in full, and a chat in front hid whatever was behind it, so a game behind a chat went unobserved. Blacking out every visible chat's rectangle fixes both without analysing its pixels.

**Consequences:** `capture/loop.py`, `capture/redact.py`, the uniform-scale guard, the privacy check in `familymonctl health`.

## 2026-08 · Adopt timekpr-next for time and per-app enforcement

**Decided:** don't build time windows, daily budgets, per-app budgets or lockouts; drive [timekpr-next](https://github.com/polesapart/timekpr-next) from a parent-editable policy file. Familymon stays the brain (capture, classification, schedule, reports, browser-level blocking); timekpr is the muscle.

**Why:** timekpr already does it, root-owned and tamper-resistant, with lock/suspend/terminate lockouts and per-process budgets whose masks our Steam-library scan produces for free. Hand-rolling it would have been months of work with worse edge cases.

**Consequences:** the policy driver (`enforce plan/apply`), reconciled hourly with a guard that refuses to cut a live session; date-bound grants that the reconciler never reverts; the PlayTime masks generated from installed games. Operational findings with timekpr 0.5.10 (global PlayTime switches, the CLI boolean display bug) are in the troubleshooting guide.

## 2026-08 · Ship a deb with a frozen, bundled environment

**Decided:** the child's laptop installs a `.deb` from a flat apt repo through its normal unattended upgrades. The package bundles a relocatable virtualenv frozen to the committed `uv.lock`; the laptop builds nothing and holds no repository credentials.

**Why:** the deployed machine should run exactly the dependency set that passed the tests, never a fresh resolution nobody ran; and upgrades should arrive the same way as every other package.

**Consequences:** `scripts/build-deb.sh`, `scripts/publish-deb.sh`, the nightly lock upgrader that commits only on green.

## 2026-10-05 · Browser games are charged to the game budget; the default rule is "visible"

**Decided:** minutes where the classifier sees a browser game are deducted from timekpr's PlayTime budget. By default a game tab visible anywhere on screen bills the minute; the stricter "focused" rule is available.

**Why:** timekpr budgets native games by process and can't see a game in a tab, which made browser games free. "Visible" mirrors how timekpr treats a native game that is merely running.

**Consequences:** `enforce chargeback` on a 5-minute timer, a watermark so a minute is billed at most once (it resets if the database is replaced), and no double charge while a native game is running.

## 2026-10-12 · Lesson-time web blocking through Chrome policy; video flagged, not blocked

**Decided:** during a scheduled lesson, Chrome's managed policy carries a URL blocklist of the configured categories (messaging, social, games by default). Streaming video is flagged in the timeline and the live warning but **not** blocked; school conferencing is never blocked. Other browsers and listed apps are closed while a lesson runs, rather than governed. The always-on part of the policy turns off DNS-over-HTTPS and ECH, as groundwork for a DNS layer that does not exist yet.

**Why:** timekpr matches processes, not what is inside a browser. A lesson may legitimately use YouTube, so blocking video would break classes; flagging keeps it visible. Governing every browser means maintaining every browser's policy format; closing the others is simpler and the child uses Chrome for school anyway.

**Consequences:** `enforce web-block` every minute, the lesson sweep, `forbid_apps`.

## 2026-10-13 · A force-installed extension closes tabs that were already open

**Decided:** the package ships a small Chrome extension, signed at build time and force-installed by the same policy file, that moves open tabs on blocked hosts to a "blocked during the lesson" page when a lesson starts. Developer tools are disabled for that extension only. Private windows (Incognito, Guest) are disabled during lessons by default, because policy can't push an extension into them.

**Why:** the URL blocklist applies to navigations, so a chat tab opened before the lesson kept working through it.

**Consequences:** `familymon/chrome_extension/`, `familymonctl extension build`, `web_block.block_private`. A Chrome started with `--disable-extensions` is treated as a bypass and closed by the sweep.

## 2026-10-19 · Open source instead of a product

**Decided:** publish under GPL-3.0-or-later; no commercialisation, no ports to Windows or macOS.

**Why:** the reachable market (homeschooling and online-school families who want this on a desktop) is small and crowded with free OS features; the author does not want to sell software to other parents; and a privacy-sensitive monitoring tool is more credible when its code can be read. The market research behind this is kept in the maintainer's private notes, not in this repository.

**Consequences:** the public repository starts from one clean commit; family-specific configuration lives outside it; the docs are written for any parent's AI agent.

## 2026-10-19 · The documentation is written for an AI agent

**Decided:** there is no settings UI. The docs are organised by the task an agent is asked to do (install, configure from the parent's intent, verify, troubleshoot, look up, change the code), with [`AGENTS.md`](../../AGENTS.md) as the entry point and a short list of rules that are never optional.

**Why:** the parent already operated familymon this way, and it is the only setup path that scales to "paste a timetable and say what you want".

**Amended 2026-12-23:** still no settings UI, but the agent is no longer the only way to act. See "The parent can act on today without an agent" below.

## 2026-10-19 · Everything runs as root; capture through a per-tick helper

**Decided:** every unit is a system unit running as root; all state lives in `/var/lib/familymon`, which the child can't read. Capture is a root supervisor that follows the child's session through logind and, once per tick, runs a short-lived helper under the child's uid to ask KWin for the window list and the screenshot. The dashboard runs as a dedicated unprivileged user, read-only and sandboxed. Rejected alternatives: a dedicated system user for capture (it can't reach the session bus at all), running the capture as root directly (KWin only serves its own session's clients), KDE Kiosk lockdown (UI-only, not a boundary). Automatic escalation when tampering is detected (for example locking the session) was left out on purpose: it is policy, and the parent hasn't asked for it.

**Why:** the child can kill any process under their own uid and can mask any user unit, including global ones. Before this change they could stop capture, delete their history, edit the schedule to switch lesson blocking off, recreate the database to escape browser-game billing, forge the window list, and read the dashboard password.

**Consequences:** `familymon/capture/supervisor.py`, the window-list sink that trusts only KWin's own connection plus a per-tick nonce, `capture_failed` and `capture_tamper` events, a session-aware heartbeat, remembered game directories. Full write-up: [../develop/tamper-resistance.md](../develop/tamper-resistance.md).

## 2026-10-19 · A window on another virtual desktop is not on screen

**Decided:** windows on other virtual desktops or activities are treated like minimized ones: not redacted, not counted as present by the classifier. Missing desktop information still counts as on screen.

**Why:** a chat parked on desktop 1 was blacking out a rectangle of whatever desktop 2 showed, tagging every capture as "messaging present", and counting as a visible app for classification. Over-redaction remains the failure mode when KWin can't say where a window is.

## 2026-10-19 · Screenshots are kept 90 days by default

**Decided:** a daily root job deletes screenshot files older than `retention.screenshots_days` (default 90; `0` keeps them forever), judged by the date of their day directory, and clears the paths on the affected capture rows. Capture rows, titles and classifications are kept; they are about a kilobyte each.

**Why:** screenshots were never purged (the plan's 14-day and 24-hour windows belonged to a labeling pipeline that was never built) and had reached 3.3 GB after three weeks on the deployed laptop, now on the root filesystem. Three months keeps a term's worth of history to look back over while bounding both disk use and the amount of sensitive imagery at rest. The parent sets the number.

**Consequences:** `familymonctl retention`, `familymon-retention.timer`, the `screenshots_pruned` event, and a `retention` section in `policy.yaml`.

## 2026-10-19 · Personal time: no screenshots and no titles after an evening hour, game time still counts

**Decided:** `personal_time` in `policy.yaml` names a daily window, from a clock time until that day's bedtime lock (or an explicit end). Inside it the capture takes no screenshot and flags the row; the dashboard and its API show only categories and durations for the period, no app names or titles. Classification and the browser-game chargeback run on those rows as usual. Rejected: pausing capture entirely (browser games would become free time, and the parent would lose the only signal that counts them), and keeping the screenshots but hiding them (every reader of captures would need its own exclusion, and the images would still sit on disk).

**Why:** the parent's words: "I don't want to peek into what he watches, but I don't want to lose control over gaming time either." Titles are the classification signal, so they stay in the root-only database; what changes is what the parent looks at.

**Consequences:** `policy/personal_time.py`, the `personal_time` capture column, a per-tick gate in the supervisor, masking in the dashboard, `familymonctl personal-time`, and a once-a-day notice to the child. Lessons inside the window are still blocked and warned about, and `familymonctl conflicts` is not masked.

## 2026-10-19 · No port to SteamOS (Steam Machine, Steam Deck); no publication on Steam

**Decided:** familymon is not ported to SteamOS and is not offered through Steam. Evaluated after the parent asked how hard a port would be and whether it could be published as a Steam addon.

**Why:** Desktop Mode would be the easy part. SteamOS 3.8 runs Plasma 6.4 on Wayland by default, so the capture path (KWin scripting, spectacle, the root supervisor with the per-tick helper) would work unchanged. Everything around it would not. The root filesystem is replaced on every update, and only an allow-list of `/etc` files survives (extendable through `/etc/atomic-update.conf.d`), so the whole install would have to live under `/var/lib` with its own Python, and the root units, the service user and the sudoers line would need keep-list entries. timekpr-next is not available there and could not persist, so the bedtime, daily-limit and game-budget enforcement has no muscle. Browsers are Flatpaks, so the Chrome managed policy and the force-installed extension would need sandbox plumbing. Gaming Mode, where a child actually plays, runs under gamescope with no KWin and no spectacle: a new backend would have to read the running title from the Steam launcher's process tree, and the only enforcement levers would be suspend or killing the game. Publishing on Steam has no viable shape: a Software listing runs as the device user from the Steam client, cannot keep a root service and can be uninstalled from the library; Steam has no plugin API for system tools; the community channel, Decky Loader, breaks on SteamOS updates and is reinstalled by the device's user, so it cannot carry parental control. Valve's own Steam Families already gives child accounts playtime limits, reports, extension requests, store, community and chat restrictions and age-based game access, account-level and server-side, so it works on every device and cannot be defeated with local root.

**Consequences:** on a Steam Machine or Deck the parent uses Steam Families. Familymon's value, screen-content classification, lesson-time blocking and chat redaction, stays on the school laptop. The one piece that might be worth writing later is a Gaming Mode title tracker without screenshots (about a day), for non-Steam apps added to the library, which Steam Families does not see. Rough effort if ever revisited: Desktop Mode monitoring a few days; enforcement on SteamOS not worth building.

## 2026-10-21 · Unbuilt stages do not ship their dependencies

**Decided:** `pytesseract` (with the deb's `tesseract-ocr` recommendation), `scikit-learn` and `httpx` are removed from the `analyze` extra, the CI image and the package (`httpx` stays test-only, for FastAPI's test client). The OCR, keyword and local vision-model stages they were declared for remain on the plan; the dependencies come back with the code that imports them.

**Why:** nothing imported them. They cost a 32 MB library in every deb, an OCR engine installed on the child's laptop, an apt install on every CI run, and a line in the known-gaps list admitting the waste. Declaring a dependency is not a plan; the plan lives in the decision log and `docs/PLAN.md`.

**Consequences:** a deb a third smaller (85 MB to 57 MB); the reserved classification source names stay in the schema. `tesseract-ocr` itself stays on the deployed laptop, because `kde-spectacle` recommends it for its own text-recognition feature; familymon simply no longer asks for it. The same check found that the deb's `--all-extras` had been bundling the `dev` extra (pytest, ruff); the build now syncs the `dashboard` and `analyze` extras only.

## 2026-10-21 · Timers count from their own activation, never from boot

**Decided:** every familymon system timer that is not calendar-based uses `OnActiveSec=` for its first run (then `OnUnitActiveSec=`), not `OnBootSec=`.

**Why:** the child's laptop boots through a disk-passphrase prompt, so systemd started the timers 2 min 5 s after boot. The heartbeat (`OnBootSec=1min`) and classify (`OnBootSec=2min`) points were already in the past, systemd 259 did not fire them, and with the service never having run `OnUnitActiveSec=` had nothing to count from: both timers sat "active" with no next elapse for a whole day while capture kept running. The dashboard showed "Heartbeat watcher not running" and 329 unclassified captures. The same gotcha had hit the user timers on 2026-10-01 and was fixed there with `OnActiveSec=`; the system units written for the root redesign on 2026-10-19 reintroduced it. Enforce survived only because its point was 5 minutes.

**Consequences:** `familymon-heartbeat.timer`, `familymon-classify.timer` and `familymon-enforce.timer` changed; `familymon-chargeback.timer` already used `OnActiveSec=`; the calendar timers are unaffected. Recovery on an affected machine: start the two services once by hand, or install the fixed package.

## 2026-10-28 · MCP over stdio and SSH, not HTTP

**Decided:** the parent's AI agent gets a typed tool surface through an MCP server, `familymonctl mcp`, on the stdio transport only. The agent launches it over SSH as `ssh kid-laptop sudo -n familymonctl mcp`; a sudoers file shipped in the deb (`/etc/sudoers.d/familymon-mcp`) lets the empty system group `familymon-admin` run exactly that command without a password. The 21 tools call the same functions (`familymon/ops.py`) as the CLI commands. Tool reference: `docs/reference/mcp.md`.

**Why:** per-tool permissions match the preview, apply, verify rule: the agent's client can auto-allow the read-only tools and keep a prompt on `enforce_apply`, `grant`, `grant_revoke`, `policy_set` and `config_set` (the non-destructive write tools keep a `.prev` copy and may be auto-allowed). Stdio over SSH adds no listener: nothing opens a port, and the child's account cannot reach it. The parent's SSH key was already root-capable through password sudo, so the trust boundary does not move; one fixed command just needs no password. One operations layer shared with the CLI means the two surfaces cannot drift, and the `--json` output on the read commands comes from the same data.

**Rejected:** (1) An HTTP MCP endpoint, for example on the dashboard: it would hand the child a root-privileged control surface on localhost, which breaks the tamper-resistance rule that the monitored account never reaches root-level control. (2) A parent-side wrapper around `ssh` and `familymonctl`: it would still copy whole files, validate them on the wrong machine, and give the agent's host nothing finer than "allow ssh" to decide on.

**Consequences:** the monitored account must never be in `familymon-admin` (documented in `docs/develop/tamper-resistance.md`). The `mcp` extra is bundled in the deb and optional in a dev checkout. The CLI stays the fallback when no MCP server is connected.

**Review on the same day:** a security and code review of the first commit changed three things. (1) The wrapper now runs `python3 -I -m familymon.cli`. Without `-I`, `python -m` put the caller's current directory first on the module path, so a module planted in a directory the child can write would have run as root under `sudo familymonctl ...`, and the password-less `mcp` rule would have amounted to a root shell for `familymon-admin`. (2) `grant` now runs the live-session guard. It had none on the argument that grants only widen, but a grant is folded into the policy, so applying it also applied any policy change still pending on disk and could cut the live session. Now only today's widened window is applied and the rest is reported as deferred, and when even that would not cover now, nothing is stored and it refuses. (3) `policy_set` and `config_set` are marked destructive and get a prompt: `policy.yaml` can delete screenshots (`retention`) or re-target monitoring (`user`), and `messaging_apps.yaml` is the privacy contract. The server's instructions also gained a rule that window titles, app names, game directory names and grant notes are untrusted text from the child.

## 2026-12-01 · The lesson block can start before the lesson, and its block page is plain browsing

**Decided:** `web_block.lead_minutes` (default 0, at most 30) raises the Chrome block, the extension sweep and the process sweep that many minutes before each `school` block. The extension's page then says "<subject> starts at HH:MM" instead of "in progress". The page's title, `<host> — blocked during the lesson`, is classified as `browsing_other` before the domain and brand rules run.

**Why:** the dashboard showed two "messaging during a lesson" conflicts on a day the block had worked. One was a chat tab open from the break, captured five seconds after the policy file was written: Chrome reloads the file a few seconds after it changes and the extension sweeps after that, so the first capture of a lesson could still see the tab. The other was the extension's own block page: its title carries the blocked site's domain, so the domain rule filed a successful block under `messaging` and the conflict detector flagged it.

**Rejected:** writing the policy file earlier for every install by default. Whether the last minutes of a break are lesson time is the parent's call, so the lead is a policy key and ships as 0.

**Consequences:** `WebBlockConfig.lead_minutes`, `WebBlockPlan.upcoming`, the `starts` field in the extension's managed storage (schema, `rules.js`, `blocked.js`), the `upcoming` field of the `web_block` event, `LESSON_BLOCK_TITLE_RE` in `familymon/analyze/heuristics.py` with a test that pins it to the extension's `document.title`. Captures classified before the fix keep their label; the classify pass does not relabel.

## 2026-12-01 · The day starts with school: a morning block until the first lesson has ended

**Decided:** `web_block.morning` applies the lesson block set, the browser sweep and `forbid_apps` from midnight until the first `school` block of the day has ended, and on days without lessons until `free_days_until`. It is a synthetic block named "Morning quiet time" inside the web-block planner only: the conflict detector, live warnings and the classifier do not see it, so nothing in that window is flagged.

**Why:** the parent wants no chat or games before school. The data showed the behaviour the rule targets is almost entirely WhatsApp in Chrome before the first lesson (over 300 captures in 35 days), which the web layer stops; native games in that window were rare.

**Rejected:** schedule extras of category `school` for the morning. They would have to be re-typed per weekday every term, would flag mornings as lesson conflicts, and a break would switch them off on exactly the days the weekend rule should cover.

**Consequences:** `WebBlockConfig.morning` and `morning_free_days_until`, `morning_block()`, `WebBlockPlan.morning`, the `morning` field of the `web_block` event. The lead window is checked after the morning rule, so the document does not flip between the two before the first lesson.

## 2026-12-01 · Short breaks stay blocked

**Decided:** `web_block.min_break_minutes` keeps the block up through a break shorter than that between two `school` blocks of the same day. The next lesson is reported as upcoming (`starts` on the extension's page, `short_break` in the event).

**Why:** the timetable has five-minute gaps between consecutive lessons. Unblocking chat for five minutes, then closing it again, invites exactly the "tab open from the break" captures the lead window was added for, and the parent does not consider such a gap a break.

**Consequences:** `upcoming_block()` replaces the lead-only lookup in `plan_web_block`; the lead and the short-break rule share it, with the lead checked first.

## 2026-12-16 · School breaks can have their own game budget and morning end

**Decided:** `games.break_daily_limits` replaces `games.daily_limits` and `web_block.morning.break_days_until` replaces `free_days_until` on dates covered by a break in `schedule.yaml`. Both are optional; without them a break day is treated like any day without lessons. Because timekpr holds one PlayTime budget per weekday, the planner sets each weekday's slot for that weekday's next date (today through today+6), so the hourly reconciler has every slot right before its day starts and today's slot never changes at midnight.

**Why:** a parent wanted a longer school morning and a different daily game budget during holidays, while term weekends keep theirs. Before this, both could only be set per weekday, so a break meant editing the policy at the start and reverting it at the end of every break.

**Rejected:** date-bound overrides typed into the policy for each break. The break dates already live in the schedule (imported or from `schedule_extras.yaml`); a second list would drift. Also rejected: making bedtime and total limits break-aware in the same change; nobody asked for it, and `allowed_hours` interacts with the live-session guard.

**Consequences:** `break_playtime_limits()` and `apply_break_limits()` in `familymon/policy/enforcement.py`, applied in `ops.desired_settings()` before grants; `WebBlockConfig.morning_break_days_until` and the extra argument of `morning_block()`. A missing or unreadable schedule means no break days, so the term budgets (the stricter side) apply.

## 2026-12-16 · A window covered by another is not on screen, and the parent can set an app's category

**Decided:** the capture records each window's position in KWin's stacking order (`stack` in `capture.windows`, and the active window's frame in the new `capture.active_frame` column). The classifier skips a window that a window above it covers completely; the focused window always counts, and a window with unknown geometry or stacking (rows from before this) counts as before. Separately, `app_categories.yaml` (category -> window classes, empty by default, override in `/etc/familymon`) sets a native app's category and wins over its `.desktop` file.

**Why:** a chatbot desktop app whose `.desktop` file says `Development` sat maximized behind a maximized browser all day. Every capture of a chat in the browser was labelled `code`, because `code` outranks `messaging` and the classifier counted every non-minimized window. The priority rule exists so a small focused window cannot hide a game that is on screen; a window with no pixel on screen is not part of what is being looked at. The parent also decided the app is homework, not code, which the `.desktop` scan could not express.

**Rejected:** ranking by focus alone (reopens the loophole the priority rule closed: a focused chat beside a visible game). Partial-overlap or pixel-area visibility (needs the stacked geometry of every window and a rule for "how visible is visible"; full cover settles the observed case). Overrides read from the child's `~/.local/share/applications` (forgeable by the child).

**Consequences:** `WindowSnapshot.stack`, `Capture.active_frame` (added by `_ADDED_COLUMNS`), `WindowView` geometry, `covered()` in `familymon/analyze/heuristics.py`; `AppCategoryLookup.load_overrides()` and `from_system()`, used by `classify` and the live-warning tick; `app_categories.yaml` in `config get/set`. Screenshot redaction still ignores stacking (over-redacting is the safe side). Captures classified before keep their labels; `classify --redo` would re-run old rows without stacking data, where a covered app can still win.

## 2026-12-23 · The break-day block can leave chosen sites open

**Decided:** `web_block.morning.break_allow_domains` lists hosts that stay open while the morning rule holds the block on a school-break day without lessons. Everything else of the block (other domains, the browser sweep, `forbid_apps`) is unchanged. On those days the window is named "School time" instead of "Morning quiet time", because `break_days_until` may be an afternoon time.

**Why:** a parent wanted holidays to have a school day too, with one difference from term: a messaging site stays reachable.

**Rejected:** `web_block.allow_domains`, which would open the site during real lessons as well. A separate set of break categories: one exception list covers the request.

**Consequences:** `WebBlockConfig.morning_break_allow_domains`, `is_break_day()`, the `also_allow` argument of `build_blocklist()`, which also drops listed subdomains of an allowed host because Chrome lets the more specific pattern win.

## 2026-12-23 · Routines can be switched on by hand, also from the dashboard

**Decided:** the parent can switch school time, free time or bedtime on at any moment, until a time today or midnight, over the schedule. It is a dated period in `routines.json`, started from the CLI, the MCP tools or buttons on the dashboard. The dashboard stays unprivileged: a press leaves a request file that a root path unit validates and applies. Buttons work only on a port below 1024 (443 recommended; the unit gets `CAP_NET_BIND_SERVICE`; the default 8765 stays view-only and says why), are refused from the laptop's own addresses, and wrong passwords are throttled. timekpr minute ranges are written with an exclusive end (22:29 as the last minute is `22[00-30]`). Manual bedtime cuts today's allowed hours after a short notice and uses `lock`. Manual school time is not flagged as conflicts.

**Why:** the schedule says what is normal; a parent also needs "school now", "let them off" and "bed now", from a phone, without editing files and without remembering to undo it. A port above 1023 can be bound by any account, so the child could stand in for the dashboard and collect the password. timekpr counts a range up to but not including its end, so the earlier inclusive spelling ended grants one minute early.

**Rejected:** editing the schedule or the policy for one day (has to be undone by hand, and rewrites history: lifted lessons would later show as conflicts). HTTP control with root rights in the dashboard (a root-level surface on a port the child can reach). `sudo` from the dashboard (the unit has `NoNewPrivileges`, and relaxing it would weaken the sandbox). Suspend as the lockout of a manual bedtime (a sleeping laptop cannot be told to end it). Buttons on the high default port with a warning in the docs (nothing would detect a look-alike page). Changing the default port (the parent opts in; view-only installs keep working). Changing what `end_min` means inside familymon (only the command-line spelling and the D-Bus reader need timekpr's convention).

**Consequences:** the dashboard is no longer purely read-only; this is the one exception to "no listener for operator tools", described with its residual risks in `docs/develop/tamper-resistance.md`. New: `familymon/policy/routines.py`, `dashboard/control.py`, `familymonctl routine`, the `routine_*` MCP tools, `familymon-routine.path` and `.service`, events `routine_start` and `routine_stop`, the `manual` field of `web_block`. A grant of hours is refused while a manual bedtime holds. Button users set `FAMILYMON_DASH_PORT=443`, `FAMILYMON_DASH_TLS=on`, a LAN bind and the `RestrictNetworkInterfaces=~lo` drop-in. `HourWindow.cli()` adds one to the last minute and `_normalize_hours` takes it off, so grants now last through their `--until` minute. The live-session guard no longer refuses a change when the live hours already exclude the current time (unless it brings in a lockout that ends sessions), so the reconciler converges during the night.

## 2026-12-23 · The dashboard can serve HTTPS with its own certificate

**Decided:** `FAMILYMON_DASH_TLS=on` serves HTTPS with a self-signed certificate. The unit makes it as root before the start if there is none (`familymonctl dashboard-cert`), valid for 825 days, renewed within 30 days of expiry. The parent compares the fingerprint, and can trust that one certificate on their computers so that browsers stop warning. Installs with buttons also cut the unit off from `lo` with a drop-in.

**Why:** the password now also switches routines, and HTTP Basic sends it with every request. Deciding by client address alone whether a request comes from the laptop could be raced; the interface it arrives on cannot be chosen by the sender.

**Rejected:** a public certificate (needs a domain and a renewal path into the home). A private authority to install on every device (whoever gets its key can imitate any site to those devices; trusting the one server certificate has no such reach). TLS by default (existing installs would change address). `RestrictNetworkInterfaces=~lo` in the shipped unit (it would break the default loopback bind and SSH tunnels). An HSTS header (it takes away the button to accept the certificate). A redirect from port 80 (a second listener).

**Consequences:** `familymon/dashboard/tls.py`, `dashboard-tls.crt` and `.key` in `/etc/familymon`, package dependencies `openssl` and `hostname`. A wrong value of the setting stops the dashboard; it never falls back to HTTP. Phones keep warning: a web page cannot vouch for its own certificate, so that needs an app that pins it, or a certificate on the parent's domain. Neither is built.

## 2026-12-23 · The parent can act on today without an agent

**Decided:** the dashboard is the parent's own tool for the current day: it shows what happened and switches school time, free time or bedtime on and off. Everything lasting (timetable, holidays, allowed hours, budgets, blocked sites) and every grant stays with the agent or the command line. The page has its own guide for parents, [`dashboard/README.md`](../dashboard/README.md).

**Why:** the parent asked to start, stop or switch a routine at any time, as other parental-control products allow, with buttons as well as through the agent. The line between "today" and "lasting" keeps it safe to press without a preview: a wrong press is undone with one button and at the latest by midnight, and it leaves no trace in the policy or the timetable.

**Rejected:** a settings page. It would need a preview, validation and an undo for every key, which the agent already has, and it would give a web page on the kid's laptop the power to change the rules for good.

**Consequences:** an agent can no longer assume that it made every change: it checks `routine_show` before it treats a block, or a missing one, as a bug. A new button needs its own decision; the test is whether it ends by itself.

## 2026-12-23 · The docs are organised by what the reader wants to do

**Decided:** [`docs/README.md`](../README.md) is an index of tasks in the reader's words, and each entry links to the exact page and heading. The parent has pages of their own, apart from the agent's: the [dashboard](../dashboard/README.md) with its setup, certificate and problems, [today](../operate/today.md), and [what the child sees](../what-your-child-sees.md). Every fact has one home; other pages say it in one sentence at most and link. Headings name the task or the symptom. This refines "The documentation is written for an AI agent" (2026-10-19): `AGENTS.md` stays the agent's entry point.

**Why:** the parent could not find how to trust the dashboard certificate, although it had just been written. It was a sub-section of the install guide, under no heading that a parent would look for. Pages were organised by kind of document (install, configure, verify, reference), there was no index, and the same fact stood in several places that had begun to disagree. Pi-hole, Dokku and the Diataxis guide were looked at for structure.

**Rejected:** more cross-links in the old layout: pages already opened with a paragraph of links, and the reader still had to guess which page holds a task. Moving all pages to a new tree: links that are already published would break, so existing paths and anchors stay.

**Consequences:** `tests/test_docs_links.py` checks every relative link and heading, that the index names every page under `docs/`, and that pages named in the code exist. A new page needs an entry in the index, and a renamed heading keeps its old anchor.

## 2026-12-23 · Music is a category, and the parent can set a page's category

**Decided:** a twelfth category, `music`, for making, practising and playing music. It is never a lesson-time distraction, and it ranks below `messaging` and above `browsing_other`. Google Meet calls count as `messaging`. A second parent file, `title_categories.yaml` (category -> texts in the window title, empty by default), is asked before the bundled `title_brands.yaml` and does not replace it. An entry in either file may be a regular expression, marked `re:`.

**Why:** a review of three months of captures. A sound editor was counted as `video`, because its `.desktop` file says `AudioVideo` like every player's, and hours of tab reading and recording were plain browsing. The parent chose a category of its own over `productivity`, so that the time is visible. Course pages, a tutor's meeting room and similar pages can only be named by the family, and those names must not be in this repository.

**Rejected:** ranking `music` with `code` and `productivity`, above `messaging`: in the captures with both on screen, the chat was the front window nine times out of ten, so music would have hidden it. A full override of `title_brands.yaml` for family pages: it freezes the bundled list. Letting the parent's titles win over a known address: a page can choose its title, and a game site must not pass as school.

**Consequences:** `Category.MUSIC`; `freedesktop.py` asks for `Video`/`TV`, then for `Audio`/`Music`, then for the general `AudioVideo`; `BrandTitleLookup.load_parent()`; `title_categories.yaml` in `config get/set`. Captures classified before keep their label until `classify --redo`.

## 2026-12-23 · A break locks the laptop for a while and keeps it awake

**Decided:** a fourth manual routine, `break`: after the same notice as bedtime the laptop locks, for 30 minutes or until a time the parent gives, and never past the day's allowed hours. The laptop is kept awake meanwhile. It lies on top of school or free time started by hand instead of replacing it. It has a button on the dashboard, because it passes the test for one: it ends by itself.

**Why:** the parent wants the child to rest from the screen and to be able to end that at any moment, which needs a laptop that still answers. Bedtime by hand already locks instead of suspending, but on battery the desktop suspends an idle or closed laptop. A break is short, so losing the free time that was given before it would be a surprise.

**How it fits timekpr:** timekpr holds one minute range per clock hour, so 17:13 to 17:43 cannot be written down at once. Before the lock the hour keeps its first piece, from then on its last one, and the every-minute web-block tick makes the change. A missed tick can only make a break longer, until the next tick or the hourly reconciler. timekpr remembers the lockout with which a lock began, so after a break that runs into the end of the day the laptop stays locked and on that night, also when the policy says `suspend`; bedtime by hand has always done the same.

**Rejected:** rounding a break to whole hours. A second lock mechanism beside timekpr (`loginctl lock-session` in a loop), which would have to learn who is logged in, when to lock again and what a restart does. A unit file for the inhibitor: a transient unit needs no install step and ends with the break. Letting a break go past the allowed hours: the page would promise an end at which nothing opens. Replacing timekpr or taking its code over: one limit with a small way round it does not justify owning session tracking, time accounting and the child's client.

**Consequences:** `cut_hours` takes `now`; `ops.routine_tick`; the transient unit `familymon-awake.service`; `routines.json` may hold a break on top of one other period, and `break_pending` until timekpr is back in order; the button that ends a break names it, so that a second press cannot end the routine under it; `routine_start`, `routine_stop` and `routine_show` report what `continues`. The sleep hold is a block inhibitor, which an administrator can override; the child's account cannot.

## 2026-12-23 · Extra time for today from the dashboard and the app

**Decided:** today's page, and the parent's app, can add game time (+15, +30 or +60 minutes, at most 120 a day, with a confirmation) and set today's closing time ("open until"). The buttons never make the closing time earlier than the rules, `00:00` means midnight, and there is no other upper limit. The time given is the moment the laptop closes. A second press replaces the first, and the normal closing time ends the extension. Hours given on the command line or by the agent are kept apart. The kid is told. The box also shows the game time left, the total time left and until when the laptop is open.

**Why:** the parent wanted to give more game time or a later evening from a phone, and wanted the same in the dashboard. This refines "The parent can act on today without an agent", which left every grant to the agent or the command line. Extra time passes the test set there: it ends by itself. Game minutes cannot be taken back, so a password that the child learned must not give a whole day of games. A limit on the closing time was offered to the parent for the same reason; the parent chose none before midnight.

**How it fits timekpr:** the closing time is one grant, marked as the button's, and only today's hours and the lockout are written to timekpr. The dashboard may not ask timekpr for the figures, so root writes them to `limits.json` once a minute.

**Rejected:** putting the dashboard's account into timekpr's group, which would let it change limits too. No limit on the game minutes. Presses that add up to a later closing time, because a wrong one could not be put right. Using the buttons to close earlier (that is bedtime).

**Consequences:** `POST /extra`, `familymon/policy/today.py`, `limits.json`, the `extra_games` counter in `routines.json`, a third request action `extra`, `source: dashboard` on `grant_playtime` and `grant_hours` events. A stolen password now also opens extra time: [tamper resistance](../develop/tamper-resistance.md#what-the-password-opens). A limit on the total time per day still has no button.

## 2026-12-23 · The parents' Android app talks to each laptop and knows it by its key

**Decided:** a native Android app in `android/`, for the home network. It holds several laptops, and talks to each one's dashboard directly over HTTPS with that laptop's password. It does not check the certificate's authority or name. It remembers the SHA-256 of the laptop's public key and trusts nothing else. When a laptop is added, the parent compares a short "phone code" of that hash with what the laptop prints. A renewal of the certificate now keeps the key; `dashboard-cert --new-key` makes a new one.

**Why:** the parent wants to see the day and press the buttons on a phone, for more than one child's laptop, in one place. A phone browser cannot be told to trust this certificate, so it warns every time it forgets. An app can compare the key itself. No server or account is needed, so nothing leaves the home network.

**Rejected:** a browser page or PWA (it cannot check the certificate itself, so the warning stays). A domain with a public certificate (needs a domain and a renewal path into the home). A private authority on every device (whoever gets its key can imitate any site to them). A WebView wrapper around the dashboard page. A central server (an account and data outside the home). Notifications, for now: without a server they arrive only while the phone can reach the laptop, and may be minutes late.

**Consequences:** `GET /api/state` and `GET /api/day`, and JSON answers to the button routes, written down as a contract in [dashboard-api.md](../reference/dashboard-api.md). The phone code in `dashboard-cert` and at the foot of the page. `/openapi.json` is switched off. Browsers still warn. Not built yet: notifications ("distraction in a lesson" first), use away from home, pairing by QR code.

## 2026-12-28 · No games today, without school time

**Decided:** a button on the dashboard and in the app (also `enforce games-off` and MCP `games_switch`) stops games for the rest of the day. After a two-minute notice the game time left becomes 0, and the domain table's `games` sites are blocked in Chrome. So are private windows (unless `block_private` is `off`) and a Chrome without extensions, where the tab closer does not run. Nothing else is touched. It ends at midnight; "Allow games again" gives back what was left. More game time is refused meanwhile.

**Why:** the parent wanted a day without games that is not a school day: chat, video and other browsers stay. School time does more than that, and it does not even stop a native game that is not on the list. The parent said "no games at all", so browser games are included: the budget only charges them and would not have stopped them. It passes the test for a button: it ends by itself.

**How it fits timekpr:** the counter "left today" is changed, not the day's limit. With a limit of 0, extra minutes given before would still count, and timekpr forgets the time already played above the limit at the next change of the counter, so the full budget would come back. The counter also starts afresh at midnight, and the hourly reconciler leaves it alone. The every-minute tick takes away whatever appears later, for example from a raised limit.

What is remembered is the time used, not the time left: a changed limit does not touch it, and what comes back is what the child would have had without the switch. timekpr's answers give only the time left and never less than 0, so the time used is read from its own file. Every change is written down before it is asked for, and settled at the next look.

**Rejected:** closing other browsers, as in a lesson: they are used for more than games. Blocking `web_block.extra_domains` too: that list is for lessons and holds sites of other kinds. Letting +15 minutes end it: the two buttons would contradict each other.

**Consequences:** `POST /games`, the request actions `games-off` and `games-on`, `games_off` in `routines.json`, `games` in `/api/state`, `ops.games_tick`, and `reason: "games"` in the extension's settings, by which the dashboard tells this from a school block.

## 2026-12-28 · The app updates itself from GitHub releases

**Decided:** the app looks for a newer version in the latest GitHub release of this repository when it is opened, at most every six hours, and installs it after one press. `scripts/release-app.sh` builds and publishes it from a pushed commit, signed on the maintainer's computer. This refines "The parents' Android app talks to each laptop and knows it by its key": for updates alone the app talks to a server outside the home. A build of one's own looks nowhere unless it is given an address.

**Why:** the parents did not want to connect each phone by cable for every version. SmartTube, which the parent named as the example, does the same: a small JSON file and an APK in a GitHub release. Nothing has to be trusted on the way: Android installs an update only if it is signed with the installed app's key and is newer, and the app names itself as the only package the file may hold.

**Rejected:** serving the APK from the children's laptops, which works only at home and needs a new route there. Installing without a press: the app would vanish while it is used. Signing in CI: the key would leave the maintainer's computer. Play or F-Droid: an account and a review for an app with two users.

**Consequences:** `Update.kt`, the permissions `REQUEST_INSTALL_PACKAGES` and `UPDATE_PACKAGES_WITHOUT_USER_ACTION`. Whoever holds the signing key can replace the app on the phones, so the key matters more than before. The latest release of this repository must always be one of the app.

## 2026-12-29 · YouTube blocked or allowed for today

**Decided:** a button on the dashboard and in the app (also `enforce youtube` and MCP `youtube_switch`) blocks YouTube for the rest of the day or allows it, whatever the lessons, the routines and the rules say. It ends at midnight.

It is one red button: the opposite of what holds, and after a press "YouTube as usual", which takes it back. The first version had three buttons, and the parent found that too much. Block and allow by turns was tried and dropped: a press by mistake, taken back with the opposite, would leave YouTube open in every lesson of the day. Given up for the one button, and left to the command: blocking it for the whole day while a lesson's rules block it already, and allowing a video in a lesson whose rules leave YouTube open, so that it does not count as a distraction.

**Why:** the parent asked for it. Teachers now and then show a YouTube video in a lesson or link one in the homework, but most of the time it distracts. So neither "always blocked in school time" nor "always open" is right, and the exception has to be one press away. It passes the test for a button: it ends by itself.

**Against the rules' lists:** a block by hand wins over `allow_domains`, and "allow" opens YouTube although `extra_domains` or a category lists it, a single subdomain included. Both cover the same sites, YouTube Music too. While YouTube is allowed by hand it is no distraction: no live warning and no conflict, on that day or when it is looked at later.

**Rejected:** closing other browsers outside school time. The parent expects to use the button mostly in school time, when they are closed anyway. A general switch for any site: the parent named one site, and each such button would need its own list. A question before the press: nothing is lost by it, and one more press undoes it.

**Consequences:** `POST /youtube`, the request actions `youtube-block`, `youtube-allow` and `youtube-usual`, `youtube` in `routines.json` and in `/api/state`, `youtube_allowed` in `routines.json`. The extension's `reason` can be `games`, `youtube` or `games youtube`; `no_youtube` tells its page, in a lesson too, that YouTube does not come back after the lesson.

## 2026-12-30 · School time and free time open a closed laptop

**Decided:** school time or free time by hand takes effect at any time. Outside the allowed hours it opens the laptop: until its end, else until midnight, in the early morning until the hours begin. While the laptop is open, an end past bedtime moves the bedtime to it, for today; without an end the closing time stays as it is, also one that another routine has moved. Personal time that runs until bedtime follows, as it does with extra hours. When only the routine keeps the laptop open, "Back to schedule" closes it after the notice that bedtime gives.

**Why:** a parent gave a few minutes of free time after closing time, and nothing happened, because routines only decided the lesson block. The first answer was a message that said so. The parent expects a routine to work whenever they switch it on. An explicit end is a clear wish; without one, moving the bedtime of an open laptop would be a surprise, since "free time" at noon mostly means "no lessons".

**Rejected:** a message only. A grant made by the button: it would outlive "Back to schedule" and would have to be undone by hand. Free time only: school work can be late too. Opening it when the daily limit is used up: that is another rule, with its own command.

**Consequences:** a period in `routines.json` can carry `opens`, and `desired_settings` adds that time before a bedtime or a break is cut out. `opens_until` and `closes` in the results of the tools. The dashboard and the app say what a press will do to a closed laptop.

## 2026-12-30 · The day stays in school time until a parent has approved the to-do list

**Decided:** with `todo.enabled`, a day on which a task of the to-do list is not approved stays in school time, on weekends and in school breaks too. Only a parent's approval counts, from the dashboard, the app or the command line. A child's "done" can one day only ask for it. (Since 2026-12-31 there is [one exception](#2026-12-31--a-task-can-be-finished-in-the-study-app-and-opens-the-day-by-itself): tasks that the study app checks.) A task added after the day has opened does not close it again. Free time by hand lifts the list for the day.

**Why:** the parent wants chores and homework done before games and chat. School time already is "work first" and closes everything needed, so there is no second kind of block to explain, and timekpr's game counter is not touched. A tick by the child that opened the day by itself would be no check at all.

**A list that cannot be read holds the day:** otherwise damaging it would open the day. The lesson rules go on all the same, and free time does not need the list.

**Rejected:** closing YouTube with the list as well: put off, to keep it simple; its own button works meanwhile. A stored "today is done": whether the list holds is worked out anew each minute, so that a missed tick or a restart corrects itself. A question before Approve: Send back undoes it.

**Consequences:** `todo.json` with an append-only log, `familymonctl todo`, `POST /todo` with the request actions `todo-approve` and `todo-send-back`, `todo` in `/api/state` and in the extension's settings. A press names the day it is about, and root takes only today's.

## 2026-12-30 · The child sees the to-do list on the laptop and can say "done"

**Decided:** a small page on the laptop itself, "My to-do list" in the start menu, without a password. Anybody at the laptop sees today's tasks and can mark one as done. That is a claim: it opens nothing and approves nothing, and a parent still looks at every task. It is the second exception to the rule that the child's account gets no way to root ([the page](../develop/tamper-resistance.md#the-childs-to-do-list-page)); the parent agreed to it.

**Why:** the list has to be where the child is, and a parent who sees "says it is done" knows when to look. It comes before an app on the child's phone, because it is simpler and needs nothing outside the laptop.

**An account of its own, and root's own reader:** the dashboard's account can read the records and ask for free time, so a page without a password must not run as it. The reader of the dashboard's requests knows actions such as approve and free time; the one for claims knows none, so that no file in the wrong directory can become one.

**Rejected:** a page of the dashboard: it has the password and the wrong account, and it refuses the laptop's own buttons on purpose. A window with check boxes (`kdialog`) run as the child: root would read the child's bytes directly, and it shows "waiting" and "approved" badly. A message to the parent for each "done": put off until there is a way that does not depend on the home network.

**Consequences:** `familymon-list.socket` and `.service`, `familymon-claims.path` and `.service`, the system account `familymon-list`, `/var/lib/familymon-list/`, the event `todo_claim`. The extension's blocked page links to the list while the list holds the day.

## 2026-12-31 · A task can be finished in the study app, and opens the day by itself

**Decided:** a task on the to-do list can name a school week of the study app, a separate program with questions by theme, or a single theme of it. Root asks that program every two minutes how many questions are answered. When all are and enough of them are right, the task is approved without a parent, and if it was the last one the day opens. With too few right it always waits for a parent.

**This is the parent's decision.** The first version, which was never released, waited for a parent unless the task was added with `--opens`. The parent turned that round: "let this one open by itself, because the app can check it". So it is the normal case now, and `--ask-parent` makes a single task wait. There is no setting in the policy for it.

**It changes the entry of 2026-12-30 for this kind of task only.** That entry says that only a parent's approval counts. The reason was that a tick by the child is no check. Here another program marks the answers, on its own machine. Nobody can check the dishwasher like that, so every ordinary task still needs a parent, always, and there is no option to change that.

**Why:** the parent wants "finish week 3 to unlock free time", and a child who finishes in the afternoon should not have to wait until a parent looks at a phone.

**Whole weeks and single themes, mixed.** The parent picks from what the study app has. A week is one task; several themes in one command are one task each, so that the child sees each of them done. They are added in one change or not at all: half of a wish on the list would be easy to miss.

**Nothing twice:** a week or a theme of which every part is in an unfinished task is refused. It would add no work, and it would not be clear which share or which `--ask-parent` holds. This counts all tasks together: two themes on the list cover a week that has only these two. A part is no reason to refuse, only to say so, because the rest is new.

**What the check can and cannot prove:** it proves that somebody answered all questions there, and how many were right. It does not prove who: the study app has no logins. It does not prove that the child knows it: two wrong answers close a question, and so does asking for the solution. The least share of right answers (60% by default) is there against plain guessing. Opening by itself does not remove these limits; `--ask-parent` is there for a task where they matter. More in [tamper resistance](../develop/tamper-resistance.md#study-tasks).

**Later rather than wrong:** without a good answer nothing opens. A parent's Send back ends the program's say for that task, also when it came before the program spoke. The price is that a parent who sends a task back has to approve it themselves.

**A repeated theme brings no right answers.** The study app shows the solution when a question closes, and "Do this theme again" brings the same questions. So a child could ask for every solution, start again and copy them, and any share was reached in minutes. The study app now counts a question as right only by its first two tries, whatever round they were in, and by none after the solution was asked for. The price: a child who did a theme badly and then honestly learned it cannot open the day alone. The page says to ask a parent, and the parent decides.

**A theme that cannot be used is left out, not the whole answer.** One theme with a week or a title outside the limits must not stop the tasks of the other weeks. A task that needs that theme is not judged, and there is a `study_fault`. Fields that were not agreed still refuse the whole answer. `todo add` warns about themes that are missing at that moment, because a task keeps the themes it was added with.

**The share counts over the whole task,** not for each theme, because that is the number the parent sees. So a weak theme can hide behind a strong one.

**The goal is kept as an entry in the log** that an older familymon reads as "sent back", on a task that nobody has approved, which changes nothing. A new field in the task would be cleaner, but the older version refuses fields that it does not know, and a list that cannot be read holds every day. A package without this feature can reach a laptop by accident. Then the week is an ordinary task that a parent approves, and it is a study task again after the next update. A second file for the goals was the other way; then a task and its goal could get apart.

**Rejected:** letting the study app call familymon: that would be a listener on the laptop. A repeating study task: a week is finished once. A button "check now" for the child: another way to make root do something, to save two minutes. Asking from the web-block tick: a slow network would hold up the lesson rules.

**Consequences:** `study` in `policy.yaml`, `todo study`, `todo add` with `--study-week` or `--study-theme`, `--ask-parent` and `--dry-run`, `familymon-study.timer` and `.service`, `study.json`, the event `study_fault`, `study` in the tasks of `/api/state`. The Android app shows such a task like any other, without the numbers.

## 2026-12-31 · A parent picks study tasks on the dashboard and in the app

**Decided:** the dashboard has "Add study tasks": the weeks and themes of the study app with a box to tick, a preview, and "Add". Unfinished study tasks can be removed in the same place. This is a new route that writes, `POST /study`, and so a change to the list of what the buttons may request ([tamper resistance](../develop/tamper-resistance.md#changing-the-code)).

**This is the parent's wish:** "I want to be able to tick his [study app] assignments from his to-do list." Typing a command or asking an agent for each week was too slow for something that is done every few days.

**Root decides, the page only asks.** The dashboard's account is not trusted. It sends the ids of what was ticked and the time of the list that the parent saw. Root looks each one up in its own copy, makes the titles itself, and adds all of them or none.

**Only from a list that is at most 10 minutes old, and the one the parent saw.** So nobody adds something else than the preview showed. The price: when both parents look at the same time, one of them has to look again.

**Root makes the preview too,** with the same function that adds. Only root knows whether today still counts, because the dashboard cannot read the policy. If that changes before "Add", for example because a lesson has ended, nothing is added and the parent looks again.

**A press starts a unit of its own** that asks the study app. The dashboard gets no task on the network, the unit that carries out the buttons never waits for a slow server, and the look every two minutes stays as it is.

**Stricter than the command line:** a week with one theme on the list already is refused, and so is anything that is finished, also with too few right. On the page the parent can tick the other themes instead. Another share than 60% stays on the command line.

**The child gets no notification** when a task is added. It appears on their list, as a task does that an agent adds.

**Rejected:** removing ordinary tasks here: a repeating task would be gone for good after one press. Scripts on the page: titles come from another program, and the page works without. Letting the dashboard ask the study app: it would need the network and the certificate.

**Consequences:** `study_list.json`, `familymon-study-list.service`, `GET /study`, `GET /api/study`, `POST /study`, `study_tasks` in `/api/state`, `source` in the events `todo_add` and `todo_remove`.

## 2027-01-01 · The Android app in three modules

**Decided:** the app's code is split into `laptops` (everything about the laptops), `update` and a thin `app`. Another app can include the first two in its own build. For the parent nothing changes.

**Why:** the code must exist once. An app that shows more than laptops can have them as one of its screens, without a copy that grows apart.

**What decides in between:** the host is asked before each press that changes something on a laptop, and is told whether the press may give the child more. So an app with a lock can ask for a fingerprint for just these. The module says it, not the host, because it depends on familymon's rules. When it is not sure, it says yes. What a laptop said a while ago does not count as sure. The host also hears when a laptop takes a typed password, with that laptop's key, so that it can renew a lock. The key is needed because a child can pair a computer of their own.

**The names of texts got a prefix,** because Android lets an app's text silently replace a module's text of the same name, and "Back" or "Close" are names that every app has.

**Rejected:** a published package: every small change would need a release, and there is one more service to trust.

**Consequences:** the application id and the full class name of `MainActivity` are fixed, though the module `app` has another namespace. `familymon.json` has a `sha256`, which the app compares with the file it has downloaded.

## 2027-01-02 · The rules of the to-do list in a file of their own

**Decided:** `policy/todo_rules.py` has the rules: which tasks a day has, how they stand, whether they hold the day, and when a study task is done. It imports nothing of familymon, opens no files and does not look at the clock. `policy/todo.py` keeps the switch in the policy and `todo.json`. For the parent and the child nothing changes.

**Why:** the rules must exist once. Another program that keeps the list, such as a server of one's own, can take the file as it is. [Shared examples](../develop/testing-and-shipping.md#shared-examples-of-the-to-do-list) show whether it still gives the same answers, also in another language.

**The time zone comes from the caller.** Until now the rules took the zone of the computer. On the child's laptop that is the family's. On a computer in UTC an approval at 00:30 in Berlin was refused with "that day has not come yet". Now `now` must have its zone, and one without is an error, so nobody forgets it.

**Rejected:** a package of its own: a second project to release for one file. Passing the zone as a second value next to the time: the two could disagree.

**Consequences:** `tests/data/todo_examples.json`, `tests/test_todo_examples.py`. The format of `todo.json` is the same.

## 2027-01-02 · A relay of the parent's choice

**Decided.** A parent can connect the laptop to a server that speaks the [line protocol](../reference/relay.md). It is off by default. The app checks the dashboard key it learned at home. The dashboard still asks for its password.

**Why.** The parent wants to see the day and press the same buttons away from home. A call out from the laptop works behind a home router. TLS between app and dashboard protects the password, timeline and presses from the server.

**Rejected.** A local TCP port or a header saying “from outside” would let the child make the same claim. Only the relay account can reach the dashboard through its private UNIX socket. It has no access to the records or the dashboard key file.

**Consequences.** One extra system service when paired. All lines share one count of wrong passwords, separate from the laptop and the home network. Losing the relay leaves recording and enforcement alone.

## 2027-01-02 · Laptops on the family's one page

**Decided.** A paired laptop sends a small [day report](../reference/relay.md#day-report-version-1) on its standing call. The dashboard prepares it and passes it through a private socket. The parent can assign the laptop to a child and see it alongside that child's phone. When the laptop is offline, the last report appears greyed out with the time it was last seen.

**Why.** The parent wants one page for the family, including a laptop that is asleep. The family chose to let the server read and keep this summary. The app still has its own TLS connection for reading the timeline and pressing buttons.

**Rejected.** A separate `look` message duplicates the report and gives the page nothing to show. Asking the laptop on each page visit leaves the page empty while the laptop sleeps.

## 2027-01-02 · The relay server's own page may use the dashboard

**Decided.** After `relay portal on` the relay server reaches the dashboard's interface for the app, without the dashboard's password, for a closed list of requests. It is off by default and after each pairing.

**Why.** The parent wants the same details and buttons on the family's one page as in the app and on the dashboard. One interface for both keeps them alike.

**Price.** The server can read the days and press. The end-to-end protection of the app's line does not hold for what goes to the page. That is a parent's choice for their own server, so it is a switch and not a default.

**The switch is the dashboard's.** Without root's file there is no socket. The relay service talks to the internet, so its word alone must not open the day.

**Rejected.** Keeping the dashboard's password on the server: it opens more than the list and cannot be taken back by a switch. TLS in the browser: a page cannot check the laptop's certificate. New messages on the standing call for each button: a second interface to keep in step.

## 2027-01-02 · An Android host can give the laptops module a line

**Decided:** a host gives `LaptopWays` to its tab, page and lines. The module asks for a stream of bytes by the paired key and uses its usual TLS key check on that stream. Android's TLS gets a socket on the phone's loopback address.

**Why:** the host knows how to open a line. Only the laptop can show the paired key and take the dashboard password. The same check holds at home and away.

**Which way:** a look starts at home when it can. It uses the line if home gives no answer before the request leaves, or shows a different key. After a reply over the line, it tries home about once a minute, when the host gives new ways, and at once when the line stops answering. A different key at home is named only when the line gives no answer either: it may be a stranger with the same address, or the laptop with a new key. A press goes once by the way that last answered.

**Consequences:** the app in this repository uses the home network. Pairing still needs it. A host can reach paired laptops over its line without Android's home network permission. The card says when the answer came over the line.

## 2027-01-02 · A parent gives tasks in their own words from the dashboard and the app

**Decided:** a parent can add an ordinary task and take off any unfinished task from the dashboard or the Android app. This was asked for by the maintainer: a parent gives tasks from the app, not through the agent.

**What a press means:** the preview says when the task first counts. Root checks the day and recalculates the preview before saving. An unfinished repeating task is taken off from today onwards, so the question comes before the press. In the app, taking a task off can give more time and follows the host's confirmation for that.

**Consequences:** `POST /tasks` uses the existing request folder and calls the same operations as `todo add` and `todo remove`. A preview gives the task its ID, so a second copy of the same add still gives only one task. A lost answer is followed by a read. The laptop advertises the buttons in `/api/state`. The same [checks on who may press](../develop/tamper-resistance.md#who-may-press) apply.

## 2027-01-02 · Familymon asks about a program that it does not know

**Decided.** A program is known when an administrator installed it, when it is a known game, or when the parent has answered for it. Any other that is on screen for five minutes in a day becomes one question to the parent, on the dashboard and in the app. The answer is "game" or "fine". Until then familymon only tells.

**Why.** A game unpacked from an archive was recorded as `unknown`, cost no game time and stayed open in lessons, and nobody was told. Lists of names cannot keep up with such games.

**By the file, not by the name.** A window's class, its title and the file's name are the child's to choose. The owner of the file is not. So root looks at the file that runs. Tried on the records of one laptop over three months: the category `unknown` missed too much, and asking about every window without a category would have brought more than twenty questions, nearly all about harmless programs. This rule would have asked once, about the game.

**One answer for everything.** "Game" means recorded, charged and closed in school time. Before, that took three settings in three files, and the one that was forgotten was the gap. An answer can leave the game open in school time. Time played before the answer is not charged: the child was not told that it counts.

**Only telling until then.** A harmless tool that is closed or charged by mistake costs trust, and a game goes uncounted for a day at most if the parent looks.

**No button.** The dashboard's buttons act on today. This answer lasts, so it goes through the agent, as every lasting rule does.

**No message to the child at first.** The page for parents and children says that it happens. A message when the question opens can come later.

**Consequences.** Replacing a file that is "fine", and games inside an installed program, are not noticed. Messages to a phone are a later step.
