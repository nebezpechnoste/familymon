# The dashboard away from home

A relay of the parent's choice lets the parent's app reach the dashboard from elsewhere. It is off until the parent connects the laptop. Both the laptop and the app call out to a server that speaks the line protocol. There is no port to open on the home router.

The app still checks the dashboard's public key and sends the password inside its own TLS connection to the laptop. That protects the password, the timeline and button presses from the server. The server sees when the laptop is online, the key identifier and traffic times and sizes. It can also read the separate day report described below, and after your yes [use the dashboard itself](#the-servers-own-page-for-parents). It can drop a connection or try a password itself. Choose a server you trust and use a strong dashboard password.

## Set up and check

1. [Turn on HTTPS](../dashboard/setup.md#recommended-setup-home-network-port-443-https) and start the dashboard. Pair the app at home and [compare the phone code](../dashboard/certificate.md#phones-and-tablets).
2. On the server's parent page, name the laptop and ask for a code. It works once, for 15 minutes.
3. On the laptop, check the current setting with `sudo familymonctl relay status`. Then run the following command with the server's HTTPS address, and type the code when it asks.

```
sudo familymonctl relay connect https://guard.example.org
```

The code is not part of the command, because other accounts can read a running command, and the shell and `sudo` keep it.

Check again with `sudo familymonctl relay status`. It should say when the laptop connected. If the dashboard is down, check its unit and TLS. If the token was refused, the laptop tries once an hour. Pair again with a fresh code. A second pairing for the same key replaces the previous token. If that pairing fails after the server has answered, the previous token is gone too, so pair once more with a new code.

To stop, run `sudo familymonctl relay disconnect` and check for “The relay is off.” This removes the token here. Delete the laptop on the server to revoke it there. Monitoring and the dashboard at home work without the relay.

## Line protocol, version 1

Use HTTPS and secure WebSockets (`wss`) at the same origin. On every WebSocket both ends must agree on subprotocol `family-line.1`. A login below means a parent's app signed in at this server.

### Pairing and removal

| Request | Server's answer and duties |
|---|---|
| Parent page, `POST /api/laptops/code` with `{"name":"Laptop"}` | Return `code` and `expires_at`. Protect against guessing as for a child's phone. Enforce one use and a 15 minute lifetime. |
| Laptop, `POST /api/laptop/pair` with header `X-PG: 1` and JSON `{"code":"CODE","key":"KEY"}` | Return `token`, `id` and `name`. For an existing key keep the id, use the new name, issue a fresh token and revoke the old one. |
| Parent page or app, `GET /api/laptops` | Return an object with a `laptops` array. Each entry has `id`, `name`, `key`, `connected_at`, `online` and `last_seen`. |
| Parent page, `DELETE /api/laptops/{id}` | Revoke the token and end all its lines immediately. |

`KEY` is the SHA-256 digest of the dashboard certificate's DER SubjectPublicKeyInfo, in 64 lower-case hex digits. The laptop reads it from the running dashboard on the private socket. A renewal normally keeps the key. After a key change pair the app again at home.

### Standing call

The laptop opens `/api/laptop/line` with `Authorization: Bearer TOKEN` and `Line-Key: KEY`. Store a changed key unless another laptop has it, in which case refuse the call. A second call for the same laptop closes the first with 4409. For an invalid token refuse with HTTP 403 before upgrading or close with 4401.

The server sends a text message `{"type":"open","line":"ID"}`. If it cannot open that line, the laptop replies with text `{"type":"failed","line":"ID"}`. Ignore unknown types.

The laptop pings every 20 seconds and gives up after 10 seconds without a reply. After any end it calls again. The wait starts at one second, doubles up to 60 seconds and varies randomly by up to a fifth below each step. A minute connected resets it. For 403 or 4401 it waits an hour instead. Time asleep counts towards the wait. On waking or when the dashboard socket changes, the laptop makes a fresh call.

### Day report, version 1

The laptop sends one JSON text message of at most 16 KiB on the standing call after it connects. It checks every 30 seconds and sends again when something changes other than the report time, the activity minutes or the number of game minutes left. Otherwise it refreshes every five minutes. If the dashboard's report socket does not answer with a valid report, the laptop tries again at the next check. The server sends no reply. A server that does not know this message type ignores it.

```json
{"type":"report","v":1,"at":"2027-01-11T16:20:05+01:00","date":"2027-01-11","version":"0.0.1",
 "now":{"kind":"school","by":"hand","until":"2027-01-11T18:00:00+01:00"},
 "minutes":{"school":58,"games":20},
 "games":{"left":130,"limit":150,"off_today":false},
 "open_until":"22:00","recording":{"ok":true,"since":null},
 "tasks":[{"title":"Put away the dishes","state":"waiting","counts":true}],
 "distractions":{"count":1,"minutes":7},"questions":0}
```

| Field | What the laptop sends |
|---|---|
| `at`, `date`, `version` | Local time with offset, local date, and familymon's version. |
| `now` | The active manual routine (`school`, `free`, `bedtime` or `break`, with `by: "hand"`), or `school` when the dashboard shows a school block from the schedule or to-do list (`by: "schedule"` or `"tasks"`). A routine still in its notice period is not active. With no known active state, all three values are null. `until` is a local timestamp with offset if the end time is known, and null for a task block or an unknown end. |
| `minutes` | Today's dashboard totals in whole minutes, rounded down, keyed only by familymon's activity categories. Categories without a total are omitted. An empty object means there are no totals to show. |
| `games`, `open_until` | Game minutes left and the limit, rounded down, or null when there's no current figure. `off_today` records the parent's switch for today, including its notice period. `open_until` uses the dashboard's current timekpr hours. It is null if closed or unknown, and `"24:00"` means midnight. |
| `recording` | `ok` is true if the heartbeat says capture is healthy or no one is logged in, false if it says capture is stale, dead or has never run, and null if the watcher is down or the verdict is unknown. On a capture fault, `since` is the last known capture time if there is one. Otherwise it is null. |
| `tasks` | Today's task titles, states (`open`, `waiting` for approval, `done`) and whether each task holds the day. An empty list means no tasks are due. An unreadable list is null. The laptop sends the first 50 at most, cuts titles to 120 characters, and drops tasks from the end if needed to fit the byte limit. |
| `distractions`, `questions` | The number of today's lesson-time distraction episodes and their combined duration in whole minutes, rounded down. `questions` is how many programs that familymon does not know wait for a parent's answer, without their names. |

Task titles are the only free text. The report carries no pictures, timeline, window titles, page addresses, program names, file names or lesson subjects. Distractions are totals only. The full day is still read through the app's own connection to the laptop.

A server that supports reports checks every field, ignores unknown fields and keeps the last good report when it drops an invalid one. Display text only as text. The server keeps the latest report and a summary per day alongside the phone summaries. The parent assigns a laptop to a child on the server's page. Until then it has its own card. When the call is down, the page shows when the laptop was last seen and greys out the old report.

### The server's own page for parents

With `sudo familymonctl relay portal on` the server's page can show what the app shows and press the same buttons. Off is the default, and the switch goes back to off with every new pairing and with `disconnect`. A pairing that is refused changes nothing.

**When on, the server needs no password of the laptop.** It can read each recorded day with window titles, and switch routines, game time, closing time, games, YouTube and tasks. So whoever takes over the server, or a parent's login there, can do that too. It gets no pictures. What it keeps is up to the server: choose one that only passes the day through.

Root's yes is the file `/etc/familymon/relay-portal`. The dashboard opens the socket `/run/familymon-line/portal.sock` only when it is there, and checks it again at each request.

1. After connecting, a laptop with an open portal sends `{"type":"hello","portal":true}` on the standing call. Without that message there is no portal.
2. The server sends `{"type":"open","line":"ID","to":"portal"}`. The laptop calls `/api/laptop/line/{ID}` as for the app. If it has no portal it answers `failed`.
3. The line carries plain HTTP/1.1, protected by the secure WebSocket. Send one request with `Connection: close`, `Host: portal` and, for a press, `Origin: https://portal`. Close the line when you have the whole answer; the laptop waits for that, ten seconds at most.
4. The [dashboard's interface](dashboard-api.md) applies, with this closed list: `GET /api/state`, `/api/day`, `/api/study` and `POST /routine`, `/extra`, `/games`, `/youtube`, `/todo`, `/tasks`, `/study`. Anything else is 404.
5. Check on the server that the request comes from your own page and a parent who is signed in: the laptop cannot. Never repeat a press by yourself.

### A line for one connection

1. The app first tries home. On mobile data alone or without an answer at home it opens `/api/app/laptops/{KEY}/line` with its usual login headers. Without a login refuse with HTTP 403 before upgrading.
2. The server makes a random 43-character ID safe for a URL path (letters, digits, `-`, `_`), sends `open` and waits up to eight seconds. Only the chosen laptop may use this ID, once.
3. The laptop opens its dashboard socket and calls `/api/laptop/line/{ID}` with the same bearer token and subprotocol.
4. The server sends the app the text `{"type":"ready"}`. From then on pass only binary messages, at most 64 KiB each, unchanged and in order both ways. Keep no copy. When a reader falls behind the sender must wait.
5. The first byte from the app must be `0x16`, a TLS handshake. The laptop closes the line otherwise. The app checks the same key as at home. A press goes once over the path that just answered. Never repeat it on the other path.
6. When either end closes, close the other too. TLS inside the line has its own end. There is no half-close.

The server allows six lines per laptop, eight per login and 32 in total, with at most 120 new lines per minute per login. Check the login and laptop every 15 seconds. End a line after 60 seconds without a byte, ten minutes in all or 32 MiB in both directions together. The laptop also enforces the six-line, size and time limits.

| Close code to the app | Meaning |
|---|---|
| 4404 | No such laptop here |
| 4408 | Laptop offline or too late |
| 4429 | Too many lines |
| 4401 | Login ended |
| 4410 | Line reached a limit |

Keep addresses, keys, tokens, report contents and who opened a line when out of logs, including proxy logs. Keep no per-child counts of lines. A laptop connecting or leaving is an event for the parents.

See also [relay commands](cli.md#relay), [files and units](files-and-units.md#25-other-paths) and [what protects the socket](../develop/tamper-resistance.md#the-relay-socket).
