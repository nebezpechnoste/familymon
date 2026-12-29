# Dashboard problems

Find what you see. Commands run on the kid's laptop, for example over SSH; only the restart, `enable`, `install` and `dashboard-cert` ones change something.

| You see | Go to |
|---|---|
| Nothing, an error, "refused to connect", a page that loads for ever | [The page does not open](#the-page-does-not-open) |
| A security warning | [The browser says the connection is not private](#the-browser-says-the-connection-is-not-private) |
| The login comes back again and again | [The password is refused](#the-password-is-refused) |
| "Too many wrong passwords from this address" | [Too many wrong passwords](#too-many-wrong-passwords) |
| The page, but no buttons | [There are no buttons](#there-are-no-buttons) |
| "The laptop did not pick the request up", "still working on it" | [The laptop did not pick the request up](#the-laptop-did-not-pick-the-request-up) |
| "Not switched: …" or "Not given: …" | [The page says Not switched](#the-page-says-not-switched) |
| No figures of the day, or no "+… min games" buttons | [Figures or game buttons are missing](#figures-or-game-buttons-are-missing) |
| Old or missing data | [The page shows an old state](#the-page-shows-an-old-state) |
| A message in the app on your phone | [What the app says when something is wrong](../../android/README.md#what-the-app-says-when-something-is-wrong) |
| "Capture stale", "Capture DOWN", something red | [Is it recording?](README.md#is-it-recording) |

## The page does not open

Check in this order:

1. **The address starts with `https://`.** With `FAMILYMON_DASH_TLS=on` plain `http://` gets no page.
2. **You are not on the kid's laptop.** With the [recommended setup](setup.md#keep-the-kids-laptop-itself-out) it gets no answer there, on purpose. An SSH tunnel gets none either.
3. **The laptop is on, awake and in the same network,** and its address is still the same: `hostname -I`.
4. **The dashboard is running:**

   ```bash
   systemctl status familymon-dashboard.service
   sudo journalctl -u familymon-dashboard.service -n 30 --no-pager
   sudo ls -l /etc/familymon/dashboard.env
   ```

   | What you find | What to do |
   |---|---|
   | "inactive", or no `dashboard.env` | The dashboard was never set up: [Set up the dashboard](setup.md). If the file exists, just restart the service. |
   | "Dashboard requires FAMILYMON_DASH_USER and FAMILYMON_DASH_PASS" | One of the two lines is missing or empty. |
   | "FAMILYMON_DASH_TLS must be on or off, not …" | Correct that line. It never falls back to plain HTTP. |
   | "no certificate: run 'familymonctl dashboard-cert' as root" | `sudo familymonctl dashboard-cert`, then restart. |
   | "cannot assign requested address" | `FAMILYMON_DASH_BIND` names an address the laptop no longer has. Use `0.0.0.0` or the new one. |

5. **It listens where you look.** The process is called `python3`:

   ```bash
   sudo ss -ltnp | grep python3
   ```

   `0.0.0.0:443` is the recommended setup. `127.0.0.1:8765` is the default, which other devices cannot open: [change the setup](setup.md#recommended-setup-home-network-port-443-https).
6. **A firewall** on the laptop, if you have set one up, must let port 443 in.

After every change in `dashboard.env`:

```bash
sudo systemctl restart familymon-dashboard.service
```

`{"detail":"invalid date"}` means that the date in the address is wrong. Remove everything after the laptop's address.

## The browser says the connection is not private

If you have never told this browser to trust the dashboard, this is expected: [Stop the browser's certificate warning](certificate.md).

If you have, look at the error code on the warning page and find the reason:

| Reason | What to do |
|---|---|
| You accepted it in Chrome or Brave without adding it; they forget that after 7 days | [Add the certificate](certificate.md#chrome-chromium-and-brave-on-linux) |
| The browser has not been closed completely since you added it | Type `chrome://restart` or `brave://restart` in the address bar |
| Another account, another computer, or a browser from a Snap or Flatpak: it has another store | Do the steps there; Snap and Flatpak are untested |
| The laptop has a new address, or you opened it by another name (`ERR_CERT_COMMON_NAME_INVALID`). The certificate names the host name, `<host>.local` and the addresses it had when it was made. | Open it by one of those, or [renew the certificate](certificate.md#renew-the-certificate) |
| The certificate was renewed, by you or by itself in its last 30 days | [Trust the new one](certificate.md#renew-the-certificate) |
| It has run out (`ERR_CERT_DATE_INVALID`) | `sudo systemctl restart familymon-dashboard.service` makes a new one; trust that |
| None of these | Somebody may be in between. Do not type the password before you have [compared the fingerprint](certificate.md#check-that-it-is-the-right-certificate). |

## The password is refused

The browser asks again, or shows `{"detail":"Unauthorized"}` when you cancel. There is one user name and one password, and both must match exactly.

- See what is set: `sudo cat /etc/familymon/dashboard.env`.
- The file was changed, but the dashboard was not restarted since: `sudo systemctl restart familymon-dashboard.service`.
- The browser sends an old password it has saved. Delete that one, or try a private window.
- You want a new one: [Change the password](setup.md#change-the-password).

## Too many wrong passwords

> Too many wrong passwords from this address; try again in 15 minutes.

Ten wrong passwords within 15 minutes lock the device they came from, and then the right password does not help either. Wait 15 minutes, or clear the count:

```bash
sudo systemctl restart familymon-dashboard.service
```

Other devices are not affected: if the kid guesses on the laptop, your phone still gets in. An SSH tunnel counts as the laptop itself, so the kid's guessing does lock that out.

If it was not you, and not a browser with an old saved password, somebody is guessing. [Change the password](setup.md#change-the-password). The attempts are in the journal, as lines with `401` and `429`:

```bash
sudo journalctl -u familymon-dashboard.service --since today | grep -E ' (401|429) '
```

The address stands in front of the request. A single `401` before a successful visit is normal: the browser asks once without a password. Many in a row from one address, or a `429`, are guesses.

## There are no buttons

First: only **today's** page has them. Press "today" at the top. Then read the note in the box:

- **"Routines can be switched here only when the dashboard runs on a port below 1024 (FAMILYMON_DASH_PORT=443), which nobody else on the laptop can take over."** The page is view-only on the default port 8765 and on every port from 1024 up. Use the [recommended setup](setup.md#recommended-setup-home-network-port-443-https).
- **"Routines cannot be switched from the laptop itself; use another device."** You are on the kid's laptop, or you came through an SSH tunnel or a proxy on it. This is on purpose. Open the page from your phone or computer. With the default address `127.0.0.1` no button can work.
- **"Routines cannot be switched here: the laptop's folder for requests is missing."** `sudo ls -ld /var/lib/familymon/requests` must show `drwx-wx---`, `root` and `familymon`. If not, make it as the package does:

  ```bash
  sudo install -d -m 0730 -o root -g familymon /var/lib/familymon/requests
  sudo systemctl restart familymon-routine.path familymon-dashboard.service
  ```

  Reinstalling does the same: `sudo apt install --reinstall familymon` with the apt repository. If you installed from a file, apt cannot download it again; use `sudo apt install --reinstall ./familymon_<version>_amd64.deb`.

Without buttons you can still switch a routine through your agent or with a command: [School time, free time or bedtime now](../operate/today.md#school-time-free-time-or-bedtime-now).

## The laptop did not pick the request up

After a press the page waits up to 12 seconds for an answer.

- **"The laptop did not pick the request up. Nothing was switched."** The page took the request back, so it will not happen later. Press again. If it repeats, look below.
- **"The laptop is still working on it."** It may still happen. The page reloads once by itself. Reload it again in a moment, before you press another button. If it was refused after all, the page says "Not switched: …" for two minutes.

```bash
sudo familymonctl routine show
systemctl status familymon-routine.path familymon-routine.service
sudo journalctl -u familymon-routine.service --since '-30min'
sudo ls -ld /var/lib/familymon/requests
```

- The journal has one line for each press that arrived: `request <id>: done` or `request <id>: refused: <reason>`.
- `familymon-routine.path` is not "active": `sudo systemctl enable --now familymon-routine.path`.
- `requests` does not show `drwx-wx---`, `root` and `familymon`, or the page answered `{"detail":"this install takes no routine requests"}`: make the directory again, as under [There are no buttons](#there-are-no-buttons).

## The page says Not switched

The laptop refused, and the text gives the reason. "Not switched" is about a routine, "Not given" about extra time. The app says "Not done" for both, with the same reasons.

| "Not switched: …" | Meaning |
|---|---|
| "until 09:00 is already past (now 09:12)" | The end must be later today. |
| "bedtime must last into the next clock hour; for less, take a break" | Choose an end in a later hour than the start, 20:00 or later for a bedtime that starts at 19:10. Or press **Break**: it may be short. |
| "the laptop locks at 17:12, so give a later end" | The kid gets two to three minutes first, and the end you gave comes before the lock. |
| "the day is over in a moment; …" | Too late to start a bedtime or a break, or to switch games off, today. |
| "by the rules the laptop is closed at 22:01, and a break fits only inside the allowed hours" | The allowed hours end before the break would begin. If the laptop is still open then, a stricter rule or extra time that you took back is waiting for the kid to log out: ask your agent. |
| "the break is over already" | You pressed **End the break** twice, or on a page that was open for a while. Nothing else was changed. |
| "bedtime was switched on by hand, so the laptop is locked already" | To have a break instead, press **Back to schedule** first. |
| "web_block is off in policy.yaml, so school time would block nothing" | Blocking during lessons is not switched on: [Block chat, social media and games during lessons](../operate/configure-from-intent.md#block-chat-social-media-and-games-during-lessons). |
| "timekpr stopped answering (…), so look whether the laptop is open; …" | It is not known whether the press worked. Look at the laptop, or wait a minute and reload the page. **Back to schedule** takes it back either way. |
| "the laptop would close at …, only a moment away" | The "until" you gave would lock the laptop without a warning. Give a later one, or press **Back to schedule** to close it. |
| "free time keeps the laptop open until …", "school time keeps the laptop open until …" | **Keep open** cannot make it shorter. Press that routine again with the time you want. |
| "timekpr did not take the change, nothing switched: …" | The time control on the laptop did not answer. Try again, then ask your agent. |
| "break is on; end it first", "bedtime is on; end it first" | No later closing time while a routine that locks is on. Press **End the break** or **Back to schedule** first. |
| "without extra time from the buttons the laptop is open until 21:00; to close it earlier, use bedtime" | **Keep open** only makes the evening longer. It also says this when hours from the command line or your agent already reach further. |
| "until 20:00 is already past (now 20:30)" | The new closing time must be later than now. |
| "timekpr does not answer (…); look at the closing time before you press again" | It is not known whether the change was made. The box shows the closing time again within a few minutes. |
| "that is only a moment away; give a later time, or use bedtime to close now" | Give a time at least three minutes ahead. |
| "the buttons give 120 minutes of games a day at most, and …" | The daily maximum of the buttons. For more, ask your agent or [use a command](../operate/today.md#more-game-time-today). |
| "games are off for today; allow them again first" | More game time while **No games today** is on. Press **Allow games again** first. |
| "games are off for today already", "games are not switched off" | You pressed twice, or on a page that was open for a while. |
| "YouTube is blocked today already", "YouTube is allowed today already", "YouTube is as usual today already" | You pressed twice, or on a page that was open for a while. |
| "web_block is off in policy.yaml, so familymon does not touch YouTube" | Web blocking is not switched on: [Block chat, social media and games during lessons](../operate/configure-from-intent.md#block-chat-social-media-and-games-during-lessons). |
| "the limit on games is not in force yet: the policy must be applied first" | Your rules have a game budget, but timekpr does not know it yet. Ask your agent to apply the rules. |
| "games have no limit in the policy, so they cannot be switched off" | [Game budgets](../operate/configure-from-intent.md#game-time-budgets) are off. |
| "timekpr does not answer, nothing switched: …", "the game time did not come back, games stay off (…)" | The time control on the laptop did not answer. Try again, then ask your agent. |
| "the day is over in a moment; games are allowed again at midnight" | You pressed **Allow games again** in the last minute of the day. |
| "there is no limit on games, so there is nothing to add to" | [Game budgets](../operate/configure-from-intent.md#game-time-budgets) are off. |
| "the game time was not given (timekpr is still beginning the day; …)" | The kid logged in less than a minute ago. Press again in half a minute. |
| "the game time was not given (…)" | The time control on the laptop did not answer. Nothing was added. Try again, then ask your agent. |
| "too old, press the button again" | The press waited more than 60 seconds, for example because the laptop slept. |
| "it is not known whether the game time was given …" | timekpr-next did not answer in time. Look at the game time left before you press again. The minutes count towards the 120 of the day either way. |
| "the day is over; press again if you mean the new one" | You pressed just before midnight, and the laptop handled it after. Nothing changed. |
| "internal error (…), see the journal" | `sudo journalctl -u familymon-routine.service --since '-30min'` |

**"Not in force: Chrome's rules on the laptop say something else"** beside the YouTube line means that Chrome's policy does not follow the button. The usual reason is that web blocking was switched off in the rules (`web_block.enabled`) after the press. **YouTube as usual** ends the switch. Otherwise look at `sudo systemctl status familymon-webblock.timer`.

**"Not in force: the game time could not be taken away"** beside "No games today" means that timekpr-next did not take the change, so games may still run. The usual cause is timekpr's own admin window (`timekpra`) left open on the laptop: close it. Otherwise look at `sudo systemctl status timekpr`. The laptop tries again every minute.

`{"detail":"not sent from the dashboard page"}` means that the press came from another page or address. Open the dashboard itself and press the button there.

Extra time does not go together with a bedtime or a break: [Bedtime and grants](../operate/troubleshoot.md#bedtime-and-grants).

## Figures or game buttons are missing

The box shows [today's figures](README.md#game-time-left) and the game buttons only while the laptop knows them. "Keep open" stays in any case.

- **Only the game buttons are missing:** [game budgets](../operate/configure-from-intent.md#game-time-budgets) are off, or the day's 120 minutes are given.
- **The figures are missing too:** they are older than three minutes, or could not be read. Right after the laptop woke up, wait a minute and reload.

If it stays, look at the job that writes them every minute:

```bash
systemctl status familymon-webblock.timer
sudo journalctl -u familymon-webblock.service --since '-10min'
sudo ls -l /var/lib/familymon/limits.json
```

"today's limits not published" in the journal means that timekpr-next did not answer: `systemctl status timekpr`. The file must be `root`, group `familymon`, and newer than three minutes.

## The page shows an old state

- **The page does not refresh by itself,** except once after a button press. Reload it.
- **The newest rows say `unknown`.** They get their category every five minutes. If it stays, see [Captures shown as unknown](../operate/troubleshoot.md#captures-shown-as-unknown).
- **The capture line is not "OK".** Nothing new is recorded: [Is it recording?](README.md#is-it-recording)
- **A switched routine is not shown, or the school block does not follow.** `sudo familymonctl routine show` says what applies now and why.
- **It behaves like the version before an update.** The dashboard still runs the old program: `sudo systemctl restart familymon-dashboard.service` ([more](../operate/troubleshoot.md#stale-code-after-upgrade)).
- **No data at all, or "Internal Server Error".** The dashboard may not read the database. `sudo ls -ld /var/lib/familymon` must show `drwxr-x---`, `root` and `familymon`; `sudo ls -l /var/lib/familymon/captures.db` must show that the group `familymon` can read it.
