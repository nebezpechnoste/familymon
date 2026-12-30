# Install familymon

Install familymon on the kid's laptop, start it, check it, update it and remove it. All other tasks are in the [index](../README.md).

Run the commands on the laptop, from the parent's own admin account. In the examples the kid's account is `kid`, the parent's is `parent` and the laptop is `kid-laptop`.

1. [Tell the child](#1-disclosure-first)
2. [Prerequisites](#2-prerequisites): what the laptop needs, and timekpr's game-time switches
3. [The kid's account](#3-create-the-kids-standard-account)
4. [Install the package](#4-install-the-package)
5. [Write the rules](#5-write-the-rules), and what the shipped example switches on
6. [Start it](#6-start-it)
7. [Import the timetable](#7-import-the-timetable)
8. [Dashboard access](#8-dashboard-access) (optional)
9. [Connect your AI agent](#9-mcp-for-the-parents-agent-optional) (optional)
10. [First-run checks](#10-first-run-checks)

Later: [Update familymon](#update-familymon), [Uninstall or roll back](#11-uninstall-or-roll-back).

## 1. Disclosure first

Tell the child before you install. Familymon is for open monitoring only. [What your child sees, and what is recorded](../what-your-child-sees.md) is written for that talk. It also says [what the child can get around](../what-your-child-sees.md#what-the-child-can-get-around); read that before you rely on familymon.

## 2. Prerequisites

| The laptop needs | Notes |
|---|---|
| KDE Plasma 6 on Wayland, for the kid's session | The only desktop familymon can record. There is no X11 version. |
| A Debian or Ubuntu system, 64-bit (`amd64`) | The package needs the same Python 3 minor version as the machine it was built on. `apt` refuses it otherwise. The other packages it needs are installed with it. |
| `timekpr-next` | Enforces hours, total time and game time. Familymon's package only recommends it, so install it yourself, as below. |
| Google Chrome | The browser that familymon can block sites in. Use Google's own package. Chromium does not read the same rules. |
| An encrypted disk, and a password on the firmware setup and the boot loader | Familymon does not protect against somebody who starts another system from a USB stick. |
| Swap off or encrypted, and `/var/lib/familymon/screenshots` left out of backups | Screenshots pass through memory and stay on this laptop only. |

If an agent installs for you, it should show you the recommended way for each package and not choose silently.

Install timekpr-next:

```bash
sudo apt install timekpr-next
```

**Switch on timekpr's game time.** It has two switches for the whole laptop, and familymon never changes them. While they are off, game budgets have no effect, and nothing tells you so.

1. Open the file:

   ```bash
   sudoedit /etc/timekpr/timekpr.conf
   ```

2. In the section `[PLAYTIME]`, set both to `True`:

   ```ini
   TIMEKPR_PLAYTIME_ENABLED = True
   TIMEKPR_PLAYTIME_ENHANCED_ACTIVITY_MONITOR_ENABLED = True
   ```

   The second one is needed for Windows games (Proton, Wine) and Flatpak games.

3. Restart timekpr and look at the result:

   ```bash
   sudo systemctl restart timekpr
   sudo grep PLAYTIME /etc/timekpr/timekpr.conf
   ```

These names were checked with timekpr-next 0.5.10. Undo: set them back to `False` and restart timekpr. Problems later: [Game time is not counted](troubleshoot.md#game-time-is-not-counted).

## 3. Create the kid's standard account

The kid needs a normal account without admin rights. With admin rights they can stop everything familymon does. You need an admin account of your own first.

```bash
sudo adduser kid      # skip this if the account exists
id kid                # shows the groups
```

The groups must not include any of these:

| Group | Why not |
|---|---|
| `sudo`, `admin`, `wheel` | Full control of the laptop |
| `adm` | Can read the system logs, familymon's included |
| `timekpr` | Can change the time limits |
| `familymon`, `familymon-admin` | Can read the recordings, or control familymon |

Take the kid out of a group like this; it holds from their next login:

```bash
sudo gpasswd -d kid adm
```

The first account made on a laptop is normally in `sudo` and `adm`. If that is the kid's, remove both. Also give `kid` no password-less sudo rule. Undo: `sudo gpasswd -a kid adm`.

Undo a new account: `sudo deluser kid`. Add `--remove-home` only if the kid's files may go too.

<a id="what-the-kid-can-still-do"></a>

What stays possible for a standard user, and how it shows: [tamper resistance](../develop/tamper-resistance.md#detection-what-the-child-can-still-do-and-how-it-shows).

## 4. Install the package

Build the package on another machine ([Building the deb](../develop/testing-and-shipping.md#building-the-deb)), then use one of these ways.

**A. Copy the file** to the laptop and install it:

```bash
sudo apt install ./familymon_<version>_amd64.deb
```

**B. A small apt repository on the laptop.** Updates are easier this way. Set it up and publish as in [Publishing to an apt repo](../develop/testing-and-shipping.md#publishing-to-an-apt-repo), then:

```bash
sudo apt update
apt-cache policy familymon     # is the version there?
sudo apt install familymon
```

The repository is not signed, so only the parent may be able to write to `/srv/familymon-apt`.

**Check:**

```bash
dpkg -s familymon | head -5
familymonctl --help
ls /etc/familymon/             # messaging_apps.yaml, game_apps.yaml, schedule_extras.yaml
```

What the package contains and does on installation: [files and units](../reference/files-and-units.md) and [Building the deb](../develop/testing-and-shipping.md#building-the-deb).

<a id="5-state-directory"></a>

## 5. Write the rules

Familymon does nothing until its rules exist, in `/var/lib/familymon/policy.yaml`. Start from the shipped example, but read what it switches on. **Within minutes, at most about an hour, after you save the rules, they are in force**, without another command.

| The shipped example | Value |
|---|---|
| Account | `kid` |
| Laptop may be used | 07:00 to 21:59, Saturday and Sunday 08:00 to 22:59. Then the screen locks. |
| Total time per day | no limit |
| **Games** | one hour a day, two on Saturday and Sunday. Games in the browser count too. |
| **Web blocking** | on during lessons: chat, social media and game sites are blocked in Chrome, other browsers are closed, private windows are off. It needs a [timetable](#7-import-the-timetable), or school time switched on by hand. |
| **Personal time** | from 20:00 (Saturday and Sunday 21:00) until bedtime: no screenshots, and the dashboard shows no app names or titles. |
| Screenshots | deleted after 90 days |

1. Make a copy and change it. At least `user:` must be the kid's account. To leave a part out, set `games.enabled: false` or `web_block.enabled: false`, or delete the `personal_time` section.

   ```bash
   cp /usr/share/familymon/policy_example.yaml new-policy.yaml
   nano new-policy.yaml
   ```

2. Check it. The answer lists the hours, limits and personal time per day.

   ```bash
   sudo familymonctl policy validate new-policy.yaml
   ```

3. Save it as the rules:

   ```bash
   sudo familymonctl policy set new-policy.yaml
   ```

   Read the answer. `unknown key` means a misspelled section, which familymon ignores. A misspelled name inside a section is not reported.

How to say what you want: [Configure from intent](configure-from-intent.md). Every key: [configuration reference](../reference/config.md#3-policyyaml). Where files are kept and who can read them: [files and units](../reference/files-and-units.md#21-state-varlibfamilymon).

<a id="6-units"></a>

## 6. Start it

The package has enabled everything. Only the recording service must be started once, because it skipped itself while there were no rules:

```bash
sudo systemctl restart familymon-capture.service
```

Then look at the time limits and apply them. Do it while the kid is logged out:

```bash
sudo familymonctl enforce plan      # shows what would change
sudo familymonctl enforce apply     # changes it
```

If the change would end the kid's running session, `apply` refuses. Wait until they are logged out. An hourly job tries again by itself.

What each service does, how often it runs and how to preview it: [unit table](../reference/files-and-units.md#31-unit-table).

<a id="7-schedule-optional-but-needed-for-web-block-warnings-conflicts"></a>

## 7. Import the timetable

Without a timetable there are no lessons, so nothing is blocked and nobody is warned. Time and game limits work without it.

- The school is Kings InterHigh: [import the export](configure-from-intent.md#import-a-kings-interhigh-timetable).
- Any other school: [write it from a PDF or screenshot](configure-from-intent.md#timetable-from-a-pdf-or-screenshot).

Do it again when the timetable changes, usually each term, and enter the [holidays](configure-from-intent.md#school-holidays-and-breaks).

## 8. Dashboard access

Optional. The dashboard is a web page that shows the day and has buttons for school time, free time, bedtime, a break and extra time for today. It stays off until you give it a password: [Set up the dashboard](../dashboard/setup.md). How to use it: [Use the dashboard](../dashboard/README.md).

### Trust the certificate on the parent's computers

Moved to [Stop the browser's certificate warning](../dashboard/certificate.md).

### The app on the parents' phones

Optional, for Android. It shows one or several laptops and has the dashboard's buttons. It needs the dashboard with HTTPS on port 443. [Put it on a phone](../../android/README.md#put-it-on-a-phone), then [pair the laptop](../../android/README.md#pair-a-laptop).

## 9. MCP for the parent's agent (optional)

Your AI agent can use familymon through its own tools over SSH, without typing commands on the laptop. First make [SSH](#ssh-from-your-computer) work, then set it up in two steps: [on the laptop](../reference/mcp.md#2-setup-on-the-laptop) and [on your computer](../reference/mcp.md#3-setup-on-the-parents-machine).

Never add `kid` to the group `familymon-admin`: its members control familymon without a password.

### SSH from your computer

The agent needs this, and so does every command that you want to run from your own computer. On the laptop:

```bash
sudo apt install openssh-server
```

On your computer (skip the first line if you have a key):

```bash
ssh-keygen -t ed25519
ssh-copy-id parent@kid-laptop
ssh parent@kid-laptop
```

At the first login, accept the host key. After that the last command must log you in without asking for the laptop's password. Undo: `sudo apt remove openssh-server` on the laptop.

## 10. First-run checks

The kid must be logged in for something to be recorded. Do them in this order:

1. **Services.** `systemctl status familymon-capture.service` says "active (running)". `systemctl list-timers 'familymon-*'` shows a next time for each of the seven timers.
2. **Recording.** Wait three minutes, then `sudo familymonctl health`. The last lines are `privacy check:    OK …` and `db integrity:     ok`.
3. **Watcher.** `sudo familymonctl heartbeat-once` says `heartbeat: ok`, or `heartbeat: idle` when the kid is not logged in.
4. **Classification.** `sudo familymonctl classify`, then `health` again: `classified 24h` has gone up.
5. **Failures.** `sudo familymonctl events` shows no `capture_failed` or `capture_tamper` for today.
6. **Notifications.** `sudo familymonctl schedule notify-tick --test` shows a message on the kid's screen, so warn them. It says "no session to notify" if they are not logged in. Nothing seen? [Notifications not popping up](troubleshoot.md#notifications-not-popping-up).
7. **Limits.** `sudo familymonctl enforce show kid` shows your hours and limits, and `sudo familymonctl enforce plan` says "live state matches policy".
8. **Game time.** While a game runs, `sudo timekpra --getuserinfo kid` twice, a minute apart: `ACTUAL_PLAYTIME_LEFT_DAY` goes down.
9. **Blocking.** With a timetable, `sudo familymonctl enforce web-block --dry-run` says whether a lesson is on and lists the blocked sites. It changes nothing.

Never take a screenshot of the kid's session to check something: it would show their chats. How to read the results: [Verify and health](verify-and-health.md).

## Update familymon

Your rules, the timetable, the recordings and the files you edited in `/etc/familymon` stay.

1. [Build the new version](../develop/testing-and-shipping.md#building-the-deb) and copy or [publish](../develop/testing-and-shipping.md#publishing-to-an-apt-repo) it.
2. Install it on the laptop.

   ```bash
   sudo apt update
   sudo apt install --only-upgrade familymon         # from the apt repository
   sudo apt install ./familymon_<version>_amd64.deb  # or from a file
   ```

   If `apt` asks about a file in `/etc/familymon`, keep your version. Your copy of `messaging_apps.yaml`, the list of chats that are blacked out, then does not get newly added chats by itself. Look for them in the new list, which apt leaves beside it, and copy over what is missing:

   ```bash
   diff /etc/familymon/messaging_apps.yaml /etc/familymon/messaging_apps.yaml.dpkg-dist
   ```

3. Check it:

   ```bash
   dpkg -s familymon | grep Version
   sudo familymonctl health
   ```

4. If your agent is connected, restart its session. Until then it talks to the old version.

With the repository, updates can also come by themselves, if the laptop's `unattended-upgrades` accepts it. Familymon does not set that up.

The update restarts the recording and the dashboard, and switches on again every familymon service that you had disabled. If something still behaves as before, see [Stale code after upgrade](troubleshoot.md#stale-code-after-upgrade).

**Undo:** install the version you had before. The repository keeps the last three:

```bash
apt-cache policy familymon
sudo apt install familymon=<older version>
```

<a id="uninstall-or-roll-back"></a>

## 11. Uninstall or roll back

Removing the package stops familymon, but the last limits stay in timekpr and the last blocking rules stay in Chrome. So lift them first:

1. Open the rules with `sudo familymonctl policy get > new-policy.yaml` and change these keys:

   ```yaml
   allowed_hours:
     default: {start: 0, end: 23}    # and remove the lines for single days
   daily_limits:
     default: unlimited              # the same here
   games:
     enabled: false
   web_block:
     enabled: false
   ```

2. Save and apply them, and wait a minute:

   ```bash
   sudo familymonctl policy set new-policy.yaml
   sudo familymonctl enforce apply
   ls /etc/opt/chrome/policies/managed/    # familymon.json is gone
   ```

3. Remove the package:

   ```bash
   sudo apt remove familymon
   ```

If the package is already gone, delete `/etc/opt/chrome/policies/managed/familymon.json` and set the kid's limits in timekpr's own admin program.

What stays:

- `/var/lib/familymon`: recordings, screenshots, rules and timetable. Delete it only if you want the data gone; that cannot be undone.
- `/var/lib/familymon-list`: a copy of the last to-do list, for the child's page. Delete it any time after the removal.
- `/etc/familymon`, with the dashboard's password and certificate if you had set it up, and `/etc/systemd/system/familymon-dashboard.service.d`.
- `/etc/sudoers.d/familymon-mcp`, the rule for your AI agent's access. `sudo apt purge familymon` removes it, together with the three shipped files in `/etc/familymon`.
- With the apt repository: `/srv/familymon-apt` and `/etc/apt/sources.list.d/familymon.sources.list`.
- The accounts and groups `familymon`, `familymon-list` and `familymon-admin`, and the package `timekpr-next`.
- The app on the parents' phones, where the laptop shows as not reachable: [remove it](../../android/README.md#remove-it).

**Undo:** install the package again. With `/var/lib/familymon` still there, it goes on with the old data and the rules you saved last. To go back to an older version only, see [Update familymon](#update-familymon).

## 12. Upgrading from a per-user release

Only for releases before 2026-10-19, which ran under the kid's account. The package retires their old units, but takes no old data over: the kid could have changed it. Recordings start afresh. Then:

1. Write the [rules](#5-write-the-rules) and [import the timetable](#7-import-the-timetable) again.
2. [Change the dashboard password](../dashboard/setup.md#change-the-password). The kid could read the old one.
3. Take the kid out of the group `adm` ([section 3](#3-create-the-kids-standard-account)).
4. Do the [first-run checks](#10-first-run-checks).
5. The old recordings are still in `~/.local/state/familymon` of the kid's account. Delete that directory when you no longer want them.
