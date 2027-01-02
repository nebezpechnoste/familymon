# The dashboard away from home

A relay of the parent's choice lets the parent's app reach the dashboard from elsewhere. It is off until the parent connects the laptop. Both the laptop and the app call out to a server that speaks the line protocol. There is no port to open on the home router.

The app still checks the dashboard's public key and sends the password inside its own TLS connection to the laptop. The server sees when the laptop is online, the key identifier and traffic times and sizes. It cannot read the password, the day's records or a press. It can drop a connection or try a password itself. Choose a server you trust and use a strong dashboard password.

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

Keep addresses, keys, tokens and who opened a line when out of logs, including proxy logs. Keep no per-child counts. A laptop connecting or leaving is an event for the parents.

See also [relay commands](cli.md#relay), [files and units](files-and-units.md#25-other-paths) and [what protects the socket](../develop/tamper-resistance.md#the-relay-socket).
