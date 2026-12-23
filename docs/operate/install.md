# Install familymon

Read this when you must install familymon on the monitored laptop (`kid-laptop`), start its units for the monitored account (`kid`), run first-run checks, reach the dashboard, connect the parent's agent over MCP, upgrade from a per-user release, or create the `kid` account. For configuring policy after install see [configure-from-intent.md](configure-from-intent.md). To prove changes took effect see [verify-and-health.md](verify-and-health.md). Terms are defined in [../concepts.md](../concepts.md). Paths and units are listed in [../reference/files-and-units.md](../reference/files-and-units.md).

Conventions: "the parent" decides policy. Commands marked `root` need sudo. Anything not confirmed in the code is marked UNVERIFIED.

## 1. Disclosure first

Parent decides: familymon is disclosed monitoring. Tell the monitored user what is captured (window metadata, screenshots with messaging windows blacked out, classifications) and what is enforced before installing.

## 2. Prerequisites

| Requirement | Why | Notes |
|---|---|---|
| KDE Plasma 6 on Wayland, in the monitored user's session | Capture enumerates windows through KWin D-Bus scripting and takes screenshots with `spectacle`. The only capture backend is `kwin_wayland`. There is no X11 backend. | Capture must run inside the kid's graphical session. |
| `timekpr-next` | Time and app enforcement backend (`enforce ...`). | The deb only Recommends it. Install it yourself. See below. |
| Google Chrome | Web blocking writes Chrome managed policy at `/etc/opt/chrome/policies/managed/familymon.json` and force-installs a bundled extension. | The path is Chrome's, not Chromium's. How to install Chrome is not defined by the code: use Google's own package and check the OS-recommended method first. |
| Debian-family system with `python3`, `kde-spectacle`, `sqlite3`, `libnotify-bin` | Declared as deb `Depends`. | `python3` must be the minor version the deb was built against (the deb pins `>= 3.N, << 3.N+1`). Check with `apt-cache policy familymon` before installing. |

Not needed by familymon: `tesseract-ocr`. Releases before 2026-10-21 recommended it for an OCR stage that was never built; it is still on the plan, and its packages will come back with the code that uses them. On a laptop upgraded from such a release it usually stays installed anyway, because `kde-spectacle` (a hard dependency) recommends it for Spectacle's own text-recognition feature; `apt-get autoremove` then has nothing to remove, which is fine.

Install-method rule: before installing any package, check the OS-recommended path and show alternatives. Do not pick silently.

timekpr-next, root:

```bash
sudo apt install timekpr-next
```

Safety (timekpr PlayTime): per-user PlayTime settings take no effect until the GLOBAL PlayTime switches (including the enhanced activity monitor) are enabled in `/etc/timekpr/timekpr.conf`. The exact key names are not documented in the familymon code. Read the comments in that file and the timekpr-next docs. Verify with `familymonctl enforce show kid` after an apply (see [verify-and-health.md](verify-and-health.md)).

## 3. Create the kid's standard account

Do this before installing capture. The account must be a standard, non-admin user.

Why:
- A user in `sudo`/`admin` can stop or edit anything familymon runs as root. That is now everything: the capture supervisor and every timer, `/etc/familymon/*`, `/etc/opt/chrome/policies/managed/`, `/etc/timekpr/`, and `/var/lib/familymon/`.
- A standard user cannot stop, mask or edit any of it, and cannot open `/var/lib/familymon` (root:`familymon` 0750). What the kid can still do is limited to making capture ticks fail, which is detected, not prevented (see section 12).
- Trust-resistant rule: the app-category lookup deliberately ignores `~/.local/share/applications` because the kid can forge it. Game detection keys on the installed Steam library plus a curated list, not on anything the kid controls.

Generic Debian/Ubuntu command, root. This is OS administration, not a familymon command:

```bash
sudo adduser kid
id kid        # verify: groups must NOT include sudo, admin or wheel (adm: see section 12)
```

Parent decides: the parent keeps a separate admin account. Do not give `kid` a password-less sudo rule. Do not add `kid` to the `timekpr` group (that group may drive timekpr over D-Bus, per the `enforce` help text).

Undo: `sudo deluser kid` (add `--remove-home` only if the parent wants the data deleted).

## 4. Install the package

The package is `familymon`, `amd64`, installed to `/opt/familymon/venv` with the wrapper `/usr/bin/familymonctl`. The postinst creates the `familymon` system user and group (it runs the dashboard), enables and starts the units, and moves an older release's per-user state into `/var/lib/familymon`. The package ships system units only.

Option A: a local `.deb` file, root:

```bash
sudo apt install ./familymon_<version>_amd64.deb
```

Option B: the project's local apt repo (`scripts/publish-deb.sh`). It is a flat, UNSIGNED repo at `/srv/familymon-apt` on the target host. `--setup` writes `/etc/apt/sources.list.d/familymon.sources.list` containing `deb [trusted=yes] file:/srv/familymon-apt ./`. Because it is unsigned, only use it on a host the parent controls. Build and publish steps are in [../develop/testing-and-shipping.md](../develop/testing-and-shipping.md). After publishing:

```bash
sudo apt-get update
apt-cache policy familymon     # confirm the candidate version
sudo apt install familymon
```

Verify the install (read-only):

```bash
dpkg -s familymon | head -5
familymonctl --help
ls /usr/share/familymon/ /etc/familymon/
```

Expected under `/etc/familymon/`: `messaging_apps.yaml`, `game_apps.yaml`, `schedule_extras.yaml` (dpkg conffiles: local edits are preserved on upgrade). `/usr/share/familymon/` holds `policy_example.yaml` and `chrome-extension/` (`familymon.crx`, `update.xml`, `id`, `version`). The deb also installs `/usr/share/applications/familymon.desktop`.

Upgrades: on every `configure` the postinst makes sure the `familymon` account exists, forces `/etc/familymon/dashboard.env` to root:root 0600, makes `/var/lib/familymon` root:`familymon` 0750, retires any old per-user units (section 12), runs `daemon-reload`, creates `/var/lib/familymon/requests` (root:`familymon` 0730), enables the capture and dashboard services, `familymon-routine.path` and the seven timers, and restarts the two services so they never keep old code in memory. Lesson: after an upgrade, if behaviour looks stale compare the unit's `ActiveEnterTimestamp` with the package install time (see [verify-and-health.md](verify-and-health.md)).

## 5. State directory

Production state is one directory, `/var/lib/familymon`, owned root:`familymon` 0750. `state_dir()` resolves `$FAMILYMON_STATE_DIR` first (the dashboard unit sets it to `/var/lib/familymon`), else `/var/lib/familymon` when running as root, else `~/.local/state/familymon` (dev runs only).

- Readable by the dashboard's `familymon` account (group): `captures.db` and its journal, and `schedule.yaml` (`schedule import`/`refresh` set the mode; a hand-written file needs `0640 root:familymon`).
- Root only: `screenshots/`, `policy.yaml`, `grants.json`, `playtime_charges.json`, `notified.json`, `warned.json`, `known_games.json`.
- The postinst creates the directory. It does not create `policy.yaml`. The monitored account is the `user:` key in `policy.yaml` (or the `FAMILYMON_USER` environment variable).

Create the policy from the example, root:

```bash
sudo install -m 0600 /usr/share/familymon/policy_example.yaml /var/lib/familymon/policy.yaml
```

Then edit `policy.yaml` following [configure-from-intent.md](configure-from-intent.md). Key reference: [../reference/config.md](../reference/config.md). Without a `policy.yaml`, `enforce plan`, `apply`, `revoke` and `grant --until` fail with a message pointing at the example file, and `enforce web-block` and `chargeback` fail with "no policy at <path>". `enforce show` and `enforce grants` do not read it.

Safety: the shipped example has `games.enabled`, `games.charge_browser_games` and `web_block.enabled` all set to `true`, and `user: kid`. Review it before the units start acting on it, since copying it unchanged turns web blocking and browser-game chargeback on.

## 6. Units

All units are system units, root, in `/usr/lib/systemd/system`. The package enables them, so on a fresh install you only have to supply the policy. Units that need configuration skip themselves until it exists: the capture, notify, enforce, chargeback and webblock units carry `ConditionPathExists=/var/lib/familymon/policy.yaml`, and the dashboard waits for `/etc/familymon/dashboard.env`. A condition-skipped service does not retry, so once `policy.yaml` exists, start capture yourself:

```bash
sudo systemctl restart familymon-capture.service
```

| Unit | Does | Preview first |
|---|---|---|
| `familymon-capture.service` | `capture-supervise`: follows the kid's graphical session via logind and records one tick a minute | none (read-only observation) |
| `familymon-classify.timer` | `classify`, 2 min after boot then every 5 min | none |
| `familymon-heartbeat.timer` | `heartbeat-once`, every minute | none |
| `familymon-notify.timer` | `schedule notify-tick`, every minute at :05 | `sudo familymonctl schedule notify-tick --test` |
| `familymon-enforce.timer` | `enforce apply` hourly (first run 5 min after boot, plus up to 5 min random delay) | `sudo familymonctl enforce plan` |
| `familymon-chargeback.timer` | `enforce chargeback` every 5 min (first run 3 min after the timer starts), needs `games.enabled` and `games.charge_browser_games` | `sudo familymonctl enforce chargeback --dry-run` |
| `familymon-webblock.timer` | `enforce web-block` every minute, needs `web_block.enabled: true` | `sudo familymonctl enforce web-block --dry-run` |
| `familymon-routine.path` | runs `familymon-routine.service` when the dashboard leaves a routine request | none (acts only on a button press) |
| `familymon-retention.timer` | `retention` daily (03:00 plus up to 1 h; catches up after boot): deletes screenshots older than `retention.screenshots_days` (default 90) | `sudo familymonctl retention --dry-run` |
| `familymon-dashboard.service` | the dashboard, as the `familymon` user: read-only apart from routine requests | none |

Because the enforce, chargeback and webblock timers are enabled as soon as `policy.yaml` exists, preview the policy with `plan` and the `--dry-run` forms before you save it, or keep the relevant sections off (`games.enabled: false`, `web_block.enabled: false`) until the parent has agreed.

Check them (section 10). Undo: `sudo systemctl disable --now <unit>`. Disabling the capture, heartbeat or enforce units stops monitoring or enforcement for the kid, so the parent decides. Disabling the enforce timer does not revert what was already applied to timekpr. Use `familymonctl enforce plan` and `enforce apply` to converge, or change timekpr by hand. Note that `apt` re-enables everything on the next upgrade.

Notes:
- `familymon-enforce.service` exits 3 and shows failed when the apply guard refuses (it would cut an active session). That is a refusal, not a crash. Read [verify-and-health.md](verify-and-health.md).
- Chrome policy only bites on navigation. Already-open tabs are closed by the force-installed extension. A Chrome started with `--disable-extensions` runs without it, so the lesson-time sweep closes it.
- The `--dry-run` of web-block still scans processes read-only. It does not kill.
- Nothing runs inside the kid's session between capture ticks. Each tick starts a short-lived helper as `kid` from root-owned code. Do not take a raw screenshot of their session to confirm anything (see section 10).
- Dev only: `deploy/systemd/user/` holds user units for running `familymonctl capture-run` inside your own session on a developer machine. They are not packaged; do not use them for installs.

## 7. Schedule (optional but needed for web-block, warnings, conflicts)

As root. The schedule lives in `/var/lib/familymon/schedule.yaml`, which every consumer reads:

```bash
sudo familymonctl schedule import timetable.json      # --format kingsinterhigh is the only format and the default
sudo familymonctl schedule show
```

`timetable.json` is the saved response of `GET /student/api/timetable/week` from the Kings InterHigh student API, refreshed manually each term. `schedule import` overwrites the existing schedule and has no dry run: copy the old file first.

## 8. Dashboard access

The dashboard is a system unit (`familymon-dashboard.service`) running as the unprivileged `familymon` user with `FAMILYMON_STATE_DIR=/var/lib/familymon`. It opens the capture database read-only, reads the schedule through group membership (it never reads screenshot files), and cannot read `policy.yaml` or anything else root-only. The unit is sandboxed (`ProtectSystem=strict`, `ProtectHome=yes`, `NoNewPrivileges=yes`, private `/tmp` and devices). Its one writable directory is `/var/lib/familymon/requests`, for the routine buttons.

It refuses to start unless both credentials are set. Create `/etc/familymon/dashboard.env`, root (not shipped by the package, not a conffile). The mode is 0600 root:root: systemd reads it as root before dropping privileges, so neither the dashboard process nor the kid can read the password. The postinst forces that mode if the file already exists.

```bash
sudo install -m 0600 -o root -g root /dev/null /etc/familymon/dashboard.env
sudoedit /etc/familymon/dashboard.env
```

```ini
FAMILYMON_DASH_USER=parent
FAMILYMON_DASH_PASS=<long random string>
# optional
# FAMILYMON_DASH_PORT=8765
# FAMILYMON_DASH_BIND=127.0.0.1
# FAMILYMON_DASH_TLS=on
```

HTTP Basic auth is the only control on who reads the page. Without `FAMILYMON_DASH_TLS=on` the password crosses the network in clear.

```bash
sudo systemctl restart familymon-dashboard.service
```

(The unit is enabled by the package but skipped until the env file exists, so start it once after creating the file.) Defaults: bind `127.0.0.1`, port `8765`. Reach it at `http://127.0.0.1:8765/` on the laptop, or via an SSH tunnel such as `ssh -L 8765:127.0.0.1:8765 kid-laptop`. `FAMILYMON_DASH_BIND=0.0.0.0` exposes it to the LAN; set `FAMILYMON_DASH_TLS=on` with it. The env file is read at process start only: restart the unit after editing.

For the routine buttons, use this instead of the optional lines:

```ini
FAMILYMON_DASH_PORT=443
FAMILYMON_DASH_BIND=0.0.0.0
FAMILYMON_DASH_TLS=on
```

Then keep the laptop itself away from the page. Traffic from the laptop to any of its own addresses arrives on `lo`, so this drop-in leaves the child's account no way to reach the dashboard from there, whatever address it uses:

```bash
sudo install -d /etc/systemd/system/familymon-dashboard.service.d
printf '[Service]\nRestrictNetworkInterfaces=~lo\n' | sudo tee /etc/systemd/system/familymon-dashboard.service.d/no-loopback.conf
sudo systemctl daemon-reload && sudo systemctl restart familymon-dashboard.service
sudo familymonctl dashboard-cert    # prints the fingerprint
```

It also ends SSH tunnels to the page and checks with `curl` on the laptop; do not use it with the default bind. Undo: delete the file and repeat the third line.

Open `https://192.0.2.10/` (the laptop's address; type the `https://`) from the parent's phone or computer. The browser warns, because the certificate is self-signed: compare the SHA-256 fingerprint it shows with the printed one, then accept. Chrome and Brave forget the answer after 7 days and warn again; Firefox on a computer keeps it, per profile. To end the warnings, [trust the certificate](#trust-the-certificate-on-the-parents-computers) on each computer. A warning after that means a new certificate (after `dashboard-cert --renew`, or within 30 days of its expiry) or somebody in between: compare again before typing the password.

The buttons need the port and the bind. The port must be below 1024, which no other account on the laptop can take over; the unit has the capability for it (`CAP_NET_BIND_SERVICE`). On the default 8765, or any port from 1024 up, the page is view-only and says why. The bind must reach the LAN or VPN, because the buttons are not shown to a client on the laptop itself, an SSH tunnel included.

Routes (all need auth, metadata only, no screenshot route): `GET /`, `GET /d/YYYY-MM-DD`, `GET /api/captures?day=`, `GET /api/stats?day=`, `POST /routine`. The routine buttons are school time, free time, bedtime and back to schedule. Read [../develop/tamper-resistance.md](../develop/tamper-resistance.md) before exposing them. The banner shows the capture heartbeat (see [verify-and-health.md](verify-and-health.md)) and, when there were problems that day, a red line counting failed captures and rejected forged window-list pushes.

### Trust the certificate on the parent's computers

For Chrome, Brave and other Chromium browsers on Linux. Run it on the parent's computer, as the user who browses, not on the kid's laptop. It trusts this one certificate and nothing else: it is not a certificate authority and cannot vouch for other sites.

1. Fetch the certificate over SSH, which already knows the laptop, so there is no fingerprint to compare. Without SSH, copy the file any other way and compare its fingerprint with the one `dashboard-cert` prints.

   ```bash
   scp parent@kid-laptop:/etc/familymon/dashboard-tls.crt .
   openssl x509 -in dashboard-tls.crt -noout -fingerprint -sha256
   ```

2. Install the tool that edits the browsers' certificate store (package `libnss3-tools` on Debian and Ubuntu, root) and find the store. All profiles of all Chromium browsers of the account share one. Older accounts have it in `~/.pki/nssdb`; where that does not exist, current Chrome uses `~/.local/share/pki/nssdb`. If neither exists, start the browser once.

   ```bash
   sudo apt install libnss3-tools
   db=~/.pki/nssdb; [ -d "$db" ] || db=~/.local/share/pki/nssdb
   cp -a "$db" "$db.bak"
   ```

3. Add the certificate and look at the result. `P,,` means a trusted server certificate; do not use `C`, which would make it an authority.

   ```bash
   certutil -A -d "sql:$db" -n "familymon dashboard" -t "P,," -i dashboard-tls.crt
   certutil -L -d "sql:$db"      # familymon dashboard   P,,
   ```

4. Restart the browser: `chrome://restart` or `brave://restart` in the address bar reopens the tabs. Browsers read the store only when they start, so until then the warning stays.

Undo: `certutil -D -d "sql:$db" -n "familymon dashboard"` and restart the browser. After `dashboard-cert --renew`, run the undo, then steps 1, 3 and 4 with the new file.

- **Firefox** has a store of its own per profile. Accept the warning once in each profile; it is kept (not in private windows).
- **The system-wide stores** (`/etc/pki/nssdb`, `update-ca-certificates`) do not help: these browsers do not read them.
- **Browsers in a Snap or Flatpak** may keep their own store elsewhere. Not tested, like Windows and macOS.
- **Phones** have no such route: they install authorities, and this certificate is not one. Accept the warning when it comes. A certificate on the parent's own domain would work there, but familymon has no setting for one yet.

## 9. MCP for the parent's agent (optional)

The agent can operate familymon through typed MCP tools instead of typing `ssh kid-laptop sudo familymonctl ...`. The server is `familymonctl mcp`: stdio only, launched by the parent's agent over SSH, running as root for the length of the session. Nothing listens on the network and the monitored account cannot reach it. Tool list and permissions: [../reference/mcp.md](../reference/mcp.md).

The package ships `/etc/sudoers.d/familymon-mcp` (a conffile, mode 0440): `%familymon-admin ALL=(root) NOPASSWD: /usr/bin/familymonctl mcp`. The postinst creates the empty system group `familymon-admin`. The parent's SSH key already reached root through password sudo, so the trust boundary does not move; one fixed command just needs no password. The wrapper runs Python in isolated mode (`python3 -I`), so a module planted in a directory the child can write (`/tmp`, a shared folder) cannot be picked up from the caller's current directory and run as root; `PYTHON*` variables and the user site-packages are ignored too, while `FAMILYMON_*` variables still pass.

1. On the laptop, add the parent's own account (`parent`) to the group, root. Group membership applies at the next SSH login:

   ```bash
   sudo usermod -aG familymon-admin parent
   ```

   Safety: never add `kid` to this group (see [../develop/tamper-resistance.md](../develop/tamper-resistance.md)). Undo: `sudo gpasswd -d parent familymon-admin`.

2. Check from the parent's machine. The sudoers rule names the arguments, so sudo allows exactly `familymonctl mcp` and nothing else (not even `--help`). Starting the server with stdin closed makes it exit 0 at once if sudo let it run; `sudo: a password is required` means the account is not in the group yet, or has not logged in again since:

   ```bash
   ssh kid-laptop sudo -n familymonctl mcp </dev/null; echo "exit=$?"
   ```

3. Register the server with the agent, on the parent's machine (Claude Code shown), then restart the session. The tools appear as `mcp__familymon__<tool>`:

   ```bash
   claude mcp add --scope user familymon -- ssh kid-laptop sudo -n familymonctl mcp
   ```

4. Permissions. Auto-allow the 14 read-only tools. Keep a prompt on `enforce_apply`, `grant`, `grant_revoke`, `routine_start`, `routine_stop`, `policy_set` and `config_set` (all marked destructive: `policy.yaml` can delete screenshots or re-target monitoring, and `messaging_apps.yaml` is the privacy contract). `schedule_import`, `schedule_refresh` and `games_forget` are non-destructive and keep a `.prev` copy, so they may be auto-allowed.

If the check fails, see "MCP server does not start / tools missing" in [troubleshoot.md](troubleshoot.md).

## 10. First-run checks

Run in order. Details of how to read each result are in [verify-and-health.md](verify-and-health.md).

1. Units active: `systemctl status familymon-capture.service` (active, "running") and `systemctl list-timers 'familymon-*'` (every timer has a NEXT time). The kid must be logged in for captures to appear.
2. Wait about 3 minutes, then run `sudo familymonctl health`. Expect exit 0, `privacy check: OK`, `db integrity: ok`.
3. `sudo familymonctl heartbeat-once`. Expect `heartbeat: ok` (or `heartbeat: idle` if the kid is not logged in).
4. `sudo familymonctl classify`, then health again. `classified 24h` should rise.
5. Failures: `sudo familymonctl events` should list no `capture_failed` or `capture_tamper` rows for today.
6. Notifications: `sudo familymonctl schedule notify-tick --test` (prints "no session to notify" if the kid is not logged in). Safety: this pops a real notification on their screen, so warn them. Confirm via Plasma's notification history or D-Bus state, not a screenshot. Plasma may only show popups for apps with a desktop entry. Familymon ships `/usr/share/applications/familymon.desktop` (`NoDisplay=true`) and sends the `desktop-entry` hint so they pop up.
7. Enforcement: `sudo familymonctl enforce plan`, review, then `sudo familymonctl enforce apply`, then `sudo familymonctl enforce show kid` after a few seconds.

8. Optional, if the MCP server is set up (section 9): `ssh kid-laptop sudo -n familymonctl mcp </dev/null` exits 0 without a password prompt, and the agent's `health` tool returns the same facts as step 2.

Safety (screenshots): never take a raw screenshot of the monitored session for diagnostics. It bypasses messaging-window redaction.

## 11. Uninstall or roll back

```bash
sudo apt remove familymon
```

The prerm disables and stops the capture and dashboard services, `familymon-routine.path` and all seven timers on `remove`. There is no postrm. The `familymon-admin` group stays (Debian convention for system groups). The Chrome policy file, timekpr settings, the `familymon` system account and `/var/lib/familymon` (captures, screenshots, policy, grants) are not removed. Remove `/etc/opt/chrome/policies/managed/familymon.json` and reset timekpr by hand if the parent wants a clean state, and delete `/var/lib/familymon` only if the parent wants the data gone.

## 12. Upgrading from a per-user release

Earlier releases ran capture, classify, heartbeat, notify and the dashboard as the kid's user units and kept their data in `~kid/.local/state/familymon/`. The kid owned all of that and could stop it. Installing the current package moves everything to root. The postinst does this automatically:

1. Stops the old units in every running user manager and kills any old `familymon.cli capture-run|dashboard` process.
2. Deletes `familymon-*` symlinks (enable and mask links) under every home's `~/.config/systemd/user`, without following symlinks.
3. When `/var/lib/familymon/policy.yaml` exists, runs `familymonctl migrate-state`: copies the kid's capture DB (via the SQLite backup API, rewriting screenshot paths), moves the screenshots, copies `schedule.yaml`, `notified.json` and `warned.json` if root has none, and moves the leftover directory to `/var/lib/familymon/migrated/<user>-<timestamp>/` as a root-only backup. Nothing is deleted. It is idempotent and resumable; the marker is `/var/lib/familymon/.migrated-from-<user>`. If it fails, re-run `sudo familymonctl migrate-state` (add `--user kid` if there is no `policy.yaml`).
4. Enables and starts the new units.

What you do afterwards (the parent decides the second item):

1. **Rotate the dashboard password.** Earlier releases suggested a world-readable `/etc/familymon/dashboard.env` (mode 0644), so treat the old password as known to the kid. Edit the file, set a new `FAMILYMON_DASH_PASS`, then `sudo systemctl restart familymon-dashboard.service`.
2. **Recommended: remove the kid from the `adm` group** if they are in it (`id kid`): `sudo gpasswd -d kid adm`. `adm` lets them read system logs, which include familymon's journal. Undo: `sudo gpasswd -a kid adm`.
3. Verify: `systemctl status familymon-capture.service`, `systemctl list-timers 'familymon-*'`, `sudo familymonctl health`, `sudo familymonctl events`. Once satisfied and the parent agrees, the backup under `/var/lib/familymon/migrated/` can be deleted.

### What the kid can still do

Detected, not prevented (full threat model: [../develop/tamper-resistance.md](../develop/tamper-resistance.md)):

- Log out, restart KWin, kill each capture helper, or squat the `org.familymon.WindowSink` bus name. Capture ticks then fail: `capture_failed` events appear, and the heartbeat goes stale or dead while the session is open (the dashboard banner turns red).
- Turn off familymon's notifications in Plasma settings. Notifications are advisory; monitoring and enforcement continue.
- Log in on a text console. There is no KWin session there, so nothing is captured.

Anything that needs root or physical access (boot another OS, a root shell) is out of scope.
