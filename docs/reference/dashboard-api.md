# Dashboard API

What the [Android app](../../android/README.md) uses, and any other client of your own can. Each laptop serves it on its [dashboard](../dashboard/README.md) address, for example `https://192.0.2.10/`. There is no central server: a client for two laptops talks to two dashboards, each with its own address, password and key.

## Connect

- **Login:** HTTP Basic, on every request. A wrong password gets 401. Ten wrong ones from one address within 15 minutes get 429 for that address, so a client must stop at the first 401 and ask for the password again.
- **Certificate:** self-signed. Do not switch the check off, and do not check the name: the address can change. Compare the **phone code** instead, before the password is sent.
- **Phone code:** the first 20 hex digits of the SHA-256 of the certificate's public key (the DER `SubjectPublicKeyInfo`), as `3F2A 91C4 07BE 55D0 A1E9`. `sudo familymonctl dashboard-cert` prints it, and so does the foot of the dashboard page. It stays the same when the certificate is renewed, and changes with `dashboard-cert --new-key`. A client should store and compare the whole SHA-256.
- **Times** are the laptop's local time without a zone, except `now`, which carries its offset.
- A client must ignore fields it does not know. `api` goes up when a field changes its meaning or goes away.

## GET /api/state

What holds now, and today's totals. Contains no app names and no window titles.

```json
{
  "api": 1,
  "now": "2027-01-11T16:20:05+01:00",
  "date": "2027-01-11",
  "routine": {
    "active": "break",
    "label": "Break",
    "start": "2027-01-11T16:23:00",
    "end": "2027-01-11T16:53:00",
    "rest_of_day": false,
    "pending": true,
    "then": {"active": "free", "label": "Free time", "end": "2027-01-12T00:00:00", "rest_of_day": true}
  },
  "block": {"up": true, "subject": "Physics", "until": "16:40"},
  "limits": {
    "at": "2027-01-11T16:20:01",
    "games_left_seconds": 1500,
    "games_limit_seconds": 5400,
    "games_limited": true,
    "time_left_seconds": null,
    "open_now": true,
    "open_until": "21:00",
    "stays_closed": null
  },
  "extra": {"games_minutes_given": 30, "games_minutes_max": 120, "open_until": null},
  "games": {"off": false, "from": null, "failing": false},
  "youtube": {"by_hand": null, "blocked": false, "failing": false},
  "todo": {
    "holds": false,
    "error": null,
    "task_buttons": true,
    "other_tasks": [],
    "tasks": [{"id": "3f9c2a1b5d7e8064", "title": "Empty the dishwasher", "state": "claimed", "counts": true, "every": ["monday", "thursday"], "study": null, "removable": true}]
  },
  "control": {"enabled": true, "why_not": null, "break_minutes": 30, "opens_laptop": true},
  "last_request": {"id": "9f1c…", "action": "extra", "ok": true, "error": null, "at": "2027-01-11T16:20:04"},
  "heartbeat": {"status": "ok", "session": "active", "age_seconds": 12.0, "last_capture_at": "2027-01-11T16:19:53", "checked_at": "2027-01-11T16:20:00"},
  "capture_problems": {"capture_failed": 0, "capture_tamper": 0, "fake_lock": 0, "hidden_window": 0},
  "seconds_per_category": {"homework": 5400.0, "games": 3900.0},
  "conflicts": [{"start": "2027-01-11T10:05:00", "end": "2027-01-11T10:12:00", "duration_seconds": 420.0, "category": "video", "subject": "Maths"}],
  "programs": {"open": [{"name": "sonic", "file": "/home/kid/Games/sonic/sonic_linux", "seconds_today": 720, "asked_at": "2027-01-11T15:02:00"}], "more": 0},
  "school_break": null
}
```

| Field | Meaning |
|---|---|
| `routine` | The routine switched on by hand, or `null` when the schedule applies. `active` is `school`, `free`, `bedtime` or `break`. `pending`: a bedtime or a break whose notice is still running; the laptop locks at `start`. `then`: what goes on after a break, or `null` |
| `block` | The lesson block as Chrome has it. It follows a press by a few seconds. `until` is a time today as `HH:MM`, `23:59` for the rest of the day. `subject` and `until` can be `null` while it is up |
| `limits` | What timekpr-next said at `at`, once a minute. The whole object is `null` when that is unknown or older than three minutes. Single values are `null` when there is no such limit: `games_left_seconds` and `games_limit_seconds` without a game budget, `time_left_seconds` without a daily limit. `games_limited` says whether there is a game budget at all, also on a day without a limit. `open_until` is when the laptop closes, `"24:00"` for midnight, and `null` when it is closed now (`open_now` is false). `stays_closed` says why the laptop is closed, apart from a bedtime or a break by hand: `"today"` when the allowed hours are over (`school` and `free` open it until their `until`, else until midnight; so does a later closing time), `"hours"` when it opens by itself later today (`school` and `free` open it now), `"time"` when the total time for today is used up (no button adds any). `null` when it is open, or closed only by a bedtime or a break by hand, which school time and free time end. Missing in an older familymon |
| `extra` | `games_minutes_given` counts the game minutes given today with the buttons; `games_minutes_max` is the most they give in a day. `open_until` is the end of today's extra hours, from a button, the command line or an agent; `null` when they do not go past the normal closing time, or when `limits` is `null` |
| `games` | `off`: the parent switched games off for the rest of the day; `from` is when they close, up to two minutes ahead. `failing`: games may still run, because the laptop has not seen for three minutes that no game time is left. `games_left_seconds` is then 0 and `block` says nothing about it, because it is no lesson block. Missing on a laptop whose familymon cannot do it: show no button |
| `youtube` | `by_hand`: `block` or `allow` when the parent switched YouTube for the rest of the day, else `null`. `blocked`: whether Chrome blocks it now, for whatever reason; it follows a press by a few seconds. `failing`: three minutes after the press Chrome's policy still says something else. For one button: offer `usual` when `by_hand` is set, else `allow` when `blocked` is true, else `block`. A block by hand outside school time is not in `block`, because it is no lesson block. Missing on a laptop whose familymon cannot do it: show no button |
| `todo` | Today's [to-do list](../operate/today.md#approve-the-to-do-list). `holds`: the unfinished list, and nothing else, keeps the laptop in school time, as Chrome has it; it follows a press by a few seconds. `block` is then up with the subject "To-do list" and no `until`. `error`: a sentence when the list cannot be read; `tasks` is then empty. In a task, `state` is `open`, `claimed` (the child says it is done) or `approved`. `counts`: it is not approved and counts today; false also for one added after the day had opened, which counts from the next day. `every`: the days on which it comes back, or `null` for a one-off task. `study`: for a [study task](cli.md#study-tasks) an object with `closed` of `total` questions answered, `right` and `first` (right at the first try), `min_right` (percent), `opens`, `finished`, `enough`, `at` (when the study app said so), `fault` (a sentence, or `null`), `themes` and `next`; the numbers and `at` are `null` while there are none. `null` for any other task, and missing in an older familymon. Titles are plain text, never markup. `study_tasks`: study tasks can be added, so offer it ([below](#get-apistudy)); missing in an older familymon. The whole object is missing on a laptop whose familymon cannot do it: show no list |
| `control` | Whether this client may press buttons, and if not, a sentence that says why. `opens_laptop`: `school` and `free` open a closed laptop; missing in an older familymon, where they do not |
| `last_request` | How the last press went, or `null`. `id` is that of the press, as its answer gave it. `action` is `start`, `stop`, `extra`, `games-off`, `games-on`, `youtube-block`, `youtube-allow`, `youtube-usual`, `todo-approve`, `todo-send-back`, `study-add`, `study-remove`, `task-add` or `task-remove`, or `null` for a request that could not be read. Looking and previewing change nothing and do not show here |
| `heartbeat.status` | `ok`, `stale`, `dead`, `never`, `idle` (nobody logged in) or `watcher_down`; see [Is it recording?](../dashboard/README.md#is-it-recording). `session`, `age_seconds` and `last_capture_at` can be `null` |
| `programs` | Programs that familymon did not recognise and that wait for the parent's answer, the newest first: at most five in `open`, and `more` that are not listed. `name` and `file` are `null` for one that was used in personal time only. Both come from the child: plain text, never markup. There is nothing to press: the answer lasts, so the parent gives it to the agent. Missing in an older familymon |
| `seconds_per_category`, `conflicts`, `capture_problems`, `school_break` | Today, as on the page |

`todo.task_buttons` advertises [`POST /tasks`](#post-tasks). Treat a missing flag as false. Show **Add a task** and **Take off** only with this flag, `control.enabled` and a readable list. A task in `tasks` can be taken off when `removable` is true. That includes a repeating task whose occurrence today is approved. `other_tasks` has the unfinished tasks that are not on today's list, with `id`, `title`, `removable: true`, `counts: false`, `every` as in `tasks`, and `start`, its first day. Show the days too: two tasks may have the same title.

## GET /api/day

`?day=YYYY-MM-DD`, today without it. The timeline of that day: `date`, `blocks`, `seconds_per_category`, `total_captures`, `conflicts`, `personal_time_spans`, `school_break`, `routines`, `heartbeat` and `capture_problems`. An entry of `conflicts` has `start`, `end`, `duration_seconds`, `category`, `conflict_subject` (here not `subject`) and `detail` (a streaming service, or `null`). A block has `start`, `end`, `duration_seconds`, `category`, `also` (a list of categories), `wm_class` and `title` (both can be `null`; hidden during [personal time](../operate/configure-from-intent.md#private-evening-time)), `skipped_reason`, `personal_time` and `conflict_subject` (missing or `null` without a conflict).

Titles come from the child's screen. Show them as plain text, never as a link or as markup.

## GET /api/study

What a parent can pick from the study app for the [to-do list](../operate/today.md#a-task-from-the-study-app). Only when `study_tasks` in `/api/state` is true. It reads what root has kept and asks nobody: for new numbers send `study=look`.

```json
{
  "state": "ready",
  "at": "2027-01-04T18:05:00+01:00",
  "fault": null,
  "missing": 0,
  "weeks": [
    {
      "week": 3, "subject": "maths", "title": "Week 3",
      "closed": 24, "total": 28, "right": 18,
      "pick": null, "why_not": "One theme is on the list already. Tick the others, or remove it first.",
      "themes": [
        {"id": "algebra", "title": "Algebraic manipulation", "closed": 10, "total": 14, "right": 8, "pick": "theme:algebra", "why_not": null},
        {"id": "ratio", "title": "Ratio and proportion", "closed": 14, "total": 14, "right": 10, "pick": null, "why_not": "already on the list"}
      ]
    }
  ],
  "on_list": [{"id": "3f9c2a1b5d7e8064", "title": "Finish: Ratio and proportion", "closed": 14, "total": 14, "right": 10}]
}
```

| Field | Meaning |
|---|---|
| `state` | `never`: nobody has looked yet. `asking`: the study app is being asked, for 60 seconds at most; read again every 2 or 3 seconds. `ready`: pick. `old`: the numbers are older than 10 minutes, look again before adding. `fault`: the last look failed, and `fault` says why |
| `at` | When the numbers were fetched, or `null`. Send it back unchanged as `list` |
| `fault` | A sentence for the parent when `state` is `fault`, else `null`. `weeks` can still have the numbers of `at` |
| `missing` | How many themes the study app has that cannot be used now, `null` when that is not known. If one belongs to a week that is added, the task stays without it |
| `weeks` | Each week of a subject with its `themes`; `closed` of `total` questions answered, and `right`. Exactly one of `pick` and `why_not` is `null`: the value to send, or a text why it cannot be picked. Themes without questions are left out |
| `on_list` | The unfinished study tasks, which can be removed. The three numbers are `null` while there are none |

Titles, subjects and `why_not` can hold text from the study app: plain text, never markup.

## POST /routine, POST /extra, POST /games, POST /youtube, POST /todo and POST /study

The buttons. The body is a form (`application/x-www-form-urlencoded`).

| Route | Field | Value |
|---|---|---|
| `/routine` | `routine` | `school`, `free`, `bedtime`, `break`, `end-break` or `schedule` (back to the schedule) |
| | `until` | optional, `HH:MM` later today. Without it: the rest of the day, for a break 30 minutes. `00:00` is midnight; for a break it is refused |
| `/extra` | `games` | minutes of games to add, 1 to 120. **Cannot be taken back** |
| | `until` | the new closing time for today, `HH:MM`, `00:00` for midnight (not `24:00`, which is how the answers write it) |
| `/games` | `games` | `off`: no games for the rest of today. `on`: allow them again, with the game time that was left |
| `/youtube` | `youtube` | `block` or `allow`, for the rest of today. `usual`: back to the rules. |
| `/todo` | `todo` | `approve`, or `send-back`: not done after all, which also takes an approval back |
| | `task` | the `id` of the task |
| | `day` | the `date` of the state in which the parent saw it. Another day than today is refused, so that a page left open overnight cannot approve the new day's task |
| `/study` | `study` | `look`: ask the study app; the answer comes at once, the numbers later in `/api/study`. `try`: what adding would do, saves nothing. `add`: add. `remove`: take a study task off the list, which can open the day |
| | `day` | for `try`, `add` and `remove`: today, as for `/todo` |
| | `list` | for `try` and `add`: `at` of the list that the parent saw |
| | `picks` | for `try` and `add`: 1 to 10 values of `pick`, with commas between them or the field repeated |
| | `opens` | for `try` and `add`: `1` approved by itself with enough right, `0` a parent looks first |
| | `counts_from` | for `add`: as the preview gave it |
| | `task` | for `remove`: the `id` from `on_list` |

`/extra` takes one of the two fields. What is refused, such as a closing time earlier than the rules or more than the day's game minutes: [extra time](../operate/today.md#one-more-hour-tonight) and [game time](../operate/today.md#more-game-time-today). Game minutes are refused while games are off.

- Send `Origin: https://<host>`, with exactly the value of `Host`: without `:443`, with any other port. Without it, or with `http://` on an HTTPS dashboard, the answer is 403.
- With `Accept: application/json` the answer is `{"id": "9f1c…", "outcome": "ok", "error": null}`. Other clients get the redirect that the page uses.
- After `study=try` the answer also has `preview`, `null` unless the outcome is `ok`:

  ```json
  {"tasks": [{"title": "Finish Week 3", "themes": 2, "total": 28, "left": 18, "right": 8}],
   "counts_from": "2027-01-04", "opens": true, "min_right": 60, "missing": 0, "blocked": false, "enforced": true}
  ```

  `themes` is a number here. `counts_from` is today or tomorrow. `blocked`: the lesson block closes the study app, so the child cannot do the task in school time. `enforced`: false when the to-do list is switched off and holds no day.
- The answer can take 12 seconds. Use a read timeout of 20.
- **Never repeat a press by yourself**, also not after a timeout. Read `/api/state` and let the parent decide.

| `outcome` | Meaning |
|---|---|
| `ok` | Done. The lesson block follows within a few seconds |
| `refused` | Not done; `error` says why, in a sentence for the parent |
| `timeout` | The laptop did not pick it up, and it will not happen |
| `pending` | Picked up, not finished. The result comes in `last_request`: only when its `id` is the one of this answer. Until then it is about an earlier press |

A time that is no time is `refused` too. Other answers: 400 for an unknown routine, for `games` out of range or, at `/games`, neither `off` nor `on`, for any other value at `/youtube`, `/todo` or `/study`, for a missing `task` or a `day` that is no date, for a missing or wrong field of `/study`, and for none or both of the fields of `/extra`, 413 for a form that is too large (1 KB, at `/study` 4 KB), 403 when this client may not press (the laptop itself, a port from 1024 up, a missing `Origin`), 503 when the install takes no requests. The reason is in `detail`.

What the buttons can do, and who may press them: [tamper resistance](../develop/tamper-resistance.md#who-may-press).

## POST /tasks

The same login, origin, form encoding and outcomes apply. The limit is 4 KB. Send `Accept: application/json`.

| Field | Value |
|---|---|
| `do` | `try` to preview, `add` to save the preview, or `remove` to take off an unfinished task of any kind |
| `day` | Today's `date` from `/api/state`, for all three |
| `title` | For `try` and `add`, one line of plain text, at most 120 characters after the same cleaning as the command line |
| `every` | For `try` and `add`, empty for once, `daily`, `weekdays`, `weekends`, or days such as `mon,thu` |
| `start` | For `try` and `add`, the start date as `YYYY-MM-DD`, today or later on the laptop |
| `task` | For `add`, the preview's `id`. For `remove`, the task's `id` from the state |
| `counts_from` | For `add`, the preview's `holds_from` |
| `enforced` | For `add`, `1` or `0` as the preview's `enforced` was true or false |

After `do=try`, the answer has `task_preview`, null unless the outcome is `ok`:

```json
{"id": "3f9c2a1b5d7e8064", "title": "Empty the dishwasher", "start": "2027-01-02",
 "holds_from": "2027-01-03", "every": ["monday", "thursday"],
 "first_count": "2027-01-04", "enforced": true}
```

`holds_from` is the earliest date the task can count. `first_count` is the first matching date on or after it, or null if there is no matching date. The task counts today if `enforced` is true and `first_count` is today's date. When enforcement is off the preview still gives the dates, but the task holds nothing. A pending preview leaves the list as it is. Ask for a fresh preview before offering to save it.

The ID in the preview becomes the ID of the new task. Sending the same add with that ID cannot create another task. The ID returned by the **add or remove request** identifies its answer in `last_request`. If the reply was lost, read today's state again and check for the task ID in both `tasks` and `other_tasks`. Never resend a press automatically.
