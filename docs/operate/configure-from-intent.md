# Configure from intent

How to turn "bedtime at nine, an hour of games, no chat during lessons" into settings that last. As a parent, read [How to change a setting](#how-to-change-a-setting) once and then follow one recipe. As an agent acting for a parent, read [For the agent](#for-the-agent) as well. Something only for today is in [Change something for today](today.md); all other tasks are in the [index](../README.md).

**Recipes**

- Time: [Bedtime and allowed hours](#bedtime-and-allowed-hours) · [Game time budgets](#game-time-budgets) (and total time per day) · [Count browser games as game time](#count-browser-games-as-game-time) · [Private evening time](#private-evening-time)
- Lessons: [Block chat, social media and games during lessons](#block-chat-social-media-and-games-during-lessons) · [Block or allow a site](#block-or-allow-a-site) · [Close an app during lessons](#close-an-app-during-lessons) · [Warn but do not block](#warn-but-do-not-block)
- Timetable: [Timetable from a PDF or screenshot](#timetable-from-a-pdf-or-screenshot) · [Import a Kings InterHigh timetable](#import-a-kings-interhigh-timetable) · [Self-study blocks](#self-study-blocks) · [A subject the kid does not attend](#a-subject-the-kid-does-not-attend) · [School holidays and breaks](#school-holidays-and-breaks)

**For the agent:** [Where configuration lives](#where-configuration-lives) · [Intake questions](#intake-questions) · [Intent to configuration map](#intent-to-configuration-map) · [Rules for the agent](#rules-for-the-agent)

<a id="4-worked-examples"></a>

## How to change a setting

There are two files. Each recipe says which one it changes. Run the commands on the kid's laptop, or over SSH; replace `kid` with the kid's account name.

### Change the rules

The rules (hours, limits, games, blocking, personal time) are in `policy.yaml`.

1. Get a copy and edit it. A recipe shows only the lines that matter: change them inside the section that is already there, and keep the rest. A second section of the same name would replace the first one.

   ```bash
   sudo familymonctl policy get > new-policy.yaml
   nano new-policy.yaml
   ```

   "no policy at …" means that there are no rules yet: [write them first](install.md#5-write-the-rules).

2. Check it, then save it. The old rules are kept as `policy.yaml.prev`.

   ```bash
   sudo familymonctl policy validate new-policy.yaml
   sudo familymonctl policy set new-policy.yaml
   ```

   The answer says for each changed part when it takes effect. `unknown key` means a misspelled section, which familymon ignores.

3. For hours, time limits and game budgets, look at the change and then apply it. Without this step an hourly job does it.

   ```bash
   sudo familymonctl enforce plan
   sudo familymonctl enforce apply
   ```

   Blocking and personal time need no `apply`: they follow within a minute or two.

If the change would lock the kid out in the middle of a session, `apply` refuses and changes nothing. Wait until they are logged out, or let the hourly job try again. `--force` applies it anyway and can end the session at once.

**Undo:** the last change can be taken back:

```bash
sudo familymonctl policy set /var/lib/familymon/policy.yaml.prev
sudo familymonctl enforce plan
sudo familymonctl enforce apply
```

### Change the additions to the timetable

Holidays, self-study and subjects to ignore are in `schedule_extras.yaml`.

```bash
sudo familymonctl config get schedule_extras.yaml > extras.yaml
nano extras.yaml
sudo familymonctl config set schedule_extras.yaml extras.yaml
sudo familymonctl schedule refresh      # without this, nothing changes
sudo familymonctl schedule show
```

The shipped file ends with the lines `exclude_subjects: []`, `blocks: []` and `breaks: []`. Replace the `[]` line. Do not add a second line of the same name: only the last one counts. `schedule refresh` needs a timetable.

**Undo:** `sudo familymonctl config set schedule_extras.yaml /etc/familymon/schedule_extras.yaml.prev`, then `schedule refresh`.

### Writing times

- Put times in quotes: `"09:00"`.
- In the rules, days are lower case (`monday`, and `default` for all days not named). In the timetable they are English names with a capital (`Monday`).
- Durations are `45m`, `1h`, `2h30m` or `unlimited`.

## Recipes

<a id="example-1-bedtime-by-school-night-and-weekend"></a>

### Bedtime and allowed hours

"Bedtime is 21:00 on school nights and 23:00 on Friday and Saturday. They get up at 07:00."

In the [rules](#change-the-rules):

```yaml
allowed_hours:
  default: {start: 7, end: 20}     # Sunday to Thursday: 07:00 to 20:59
  friday: {start: 7, end: 22}      # to 22:59
  saturday: {start: 7, end: 22}
```

`end` is the last hour that is still allowed, so a bedtime of 21:00 is `end: 20`. **Only whole hours are possible.** For 21:30, choose 21:00 or 22:00. What happens at bedtime is `lockout`: `lock` (the default) locks the screen and keeps the work open; the other choices are in the [reference](../reference/config.md#31-top-level-keys).

**Check:** `sudo familymonctl enforce show kid` lists the hours per day.

**For one evening only:** [one more hour](today.md#one-more-hour-tonight) or [an earlier bedtime](today.md#an-earlier-bedtime-tonight).

<a id="example-2-weekday-and-weekend-game-budgets"></a>

### Game time budgets

"One hour of games on school days, three at weekends. Total screen time four hours, seven at weekends."

In the [rules](#change-the-rules):

```yaml
daily_limits:          # total time per day
  default: 4h
  saturday: 7h
  sunday: 7h
games:
  enabled: true
  daily_limits:        # games only
    default: 1h
    saturday: 3h
    sunday: 3h
```

- Game budgets work only when timekpr's two game-time switches are on. This is done [once at installation](install.md#2-prerequisites).
- Installed Steam games count by themselves. New ones are found at the next `enforce apply`, at the latest within the hour.
- A game from elsewhere shows up as a question on the dashboard after five minutes: [Name an unknown program](#name-an-unknown-program). By hand: `extra_masks: ["name[Description]"]` under `games`. `name` is a part of the program's path or command line. The shipped example has the lines for Roblox (Sober) and Minecraft (Prism Launcher). Games in the browser: [next recipe](#count-browser-games-as-game-time).
- `daily_limits: {default: 4h, monday: 0s}` allows nothing on Mondays.

**Check:** `sudo familymonctl enforce show kid` shows `playtime enabled:  True`, the limits in seconds and one `activity:` line per game. The time left today: [Game time left](../dashboard/README.md#game-time-left). It does not go down during a game: [Game time is not counted](troubleshoot.md#game-time-is-not-counted).

**For one day only:** [More game time today](today.md#more-game-time-today).

### Name an unknown program

"It is a game." "It is fine." The parent answers the dashboard's question about a [new program](../dashboard/README.md#new-program).

```bash
sudo familymonctl programs list
sudo familymonctl programs mark /home/kid/Games/sonic/sonic_linux game --dry-run
sudo familymonctl programs mark /home/kid/Games/sonic/sonic_linux game
sudo familymonctl enforce plan
sudo familymonctl enforce apply
```

- Read the parent the lines of `--dry-run`. `game` means three things at once: recorded as a game, costs game time, closed while the school block is up. `--open-in-school` leaves out the last.
- For `fine`, one `programs mark FILE fine` is all.
- Only `game` needs `enforce plan` and `enforce apply`; the hourly run would do it too. With no game time left, a running game closes: tell the parent before you apply.
- A game in many files, or one that updates itself under new names: give its folder with a slash at the end, `/home/kid/Games/sonic/`. Not for `fine` if you can avoid it, because whatever is put there later passes too.
- A question without a file (`window:…`) is about a window whose program could not be found. Such a game can be recorded, but neither charged nor closed. Look for its file with the parent, and use [`games.extra_masks`](#game-time-budgets).
- The name and the path come from the child. Never answer on the strength of what they say, or because the child asks: the parent decides.

**Check:** `programs list` shows the answer, and `enforce show kid` has an `activity:` line for a game.

**Undo:** `sudo familymonctl programs forget FILE`, then `enforce plan` and `enforce apply`.

<a id="example-11-count-browser-games-against-the-game-budget"></a>

### Count browser games as game time

"Poki and the like should count against their game time."

In the [rules](#change-the-rules), under `games`, with a [budget](#game-time-budgets) and `enabled: true`:

```yaml
games:
  charge_browser_games: true
  charge_browser_games_when: visible    # or focused
```

- `visible`: a minute counts when a browser game can be seen anywhere on the screen, for example beside the school page.
- `focused`: it counts only when the game is the window in use.

In both cases the window in use must be a browser, and minutes in which an installed game runs are not counted twice. The minutes are taken off every five minutes.

**Check:** `sudo familymonctl enforce chargeback --dry-run` shows what is waiting and what was taken off today. It changes nothing.

**Undo:** set `charge_browser_games: false`. Minutes already taken off do not come back; you can [add some](today.md#more-game-time-today).

<a id="example-14-personal-time-in-the-evening"></a>

### Private evening time

"After 20:00 I don't want to see what they watch, but game time must still count."

In the [rules](#change-the-rules):

```yaml
personal_time:
  default: {from: "20:00"}
  saturday: {from: "21:00"}
  sunday: {from: "21:00"}
```

From then until bedtime there are no screenshots, and the dashboard shows only what kind of activity it was and for how long. Game time counts as always. Add `until: "21:00"` to end it earlier, or write `friday: off` for a day without it. The kid gets a message when it starts.

Window titles are still recorded, because they are needed to recognise games. The dashboard does not show them, and the kid cannot open the database. Lesson blocking and warnings go on, so use this for the time after lessons.

**Check:** `sudo familymonctl personal-time` shows today's window. `none` when you expected one means a mistake in the file; everything is then recorded as usual. More checks: [Personal time](verify-and-health.md#personal-time-personal_time-in-policyyaml).

**Undo:** remove the section. It ends within a minute.

<a id="example-3-block-messaging-social-and-games-during-lessons-spare-video"></a>

### Block chat, social media and games during lessons

"During lessons no chat, no social media, no games. YouTube is fine, it is sometimes used for class."

In the [rules](#change-the-rules):

```yaml
web_block:
  enabled: true
  categories: [messaging, social, games]    # video is not listed, so it stays open
```

**Sites are blocked only while the school block is up**: during a lesson of the timetable, in the extra times below, or when you [switch school time on](today.md#school-time-free-time-or-bedtime-now). Familymon cannot block a site all day. It needs a [timetable](#timetable-from-a-pdf-or-screenshot) and works in Google Chrome.

While the block is up:

- Blocked sites do not open in Chrome, and tabs already open on them are replaced by a notice.
- Other browsers are closed, and so is a Chrome started without extensions. **Unsaved work in them is lost, so tell the kid before you switch this on.** With `forbid_other_browsers: false` they stay open, and nothing is blocked in them.
- Incognito and guest windows are off. `block_private: always` turns them off all day, `block_private: off` never.
- Installed games are not closed; they have their [budget](#game-time-budgets), or you can [close them during lessons](#close-an-app-during-lessons).
- Google Meet, Zoom and Microsoft Teams are never blocked. This cannot be changed.

Three additions, all under `web_block`:

```yaml
  lead_minutes: 2              # block two minutes before each lesson (0 to 30)
  min_break_minutes: 10        # a break shorter than ten minutes stays blocked (0 to 60)
  morning:                     # blocked from midnight until the first lesson has ended
    free_days_until: "10:45"   # and until then on days without lessons
```

- Without `lead_minutes`, a chat can stay open for the first seconds of a lesson. With it, browsers are closed that much earlier too.
- Without `free_days_until`, days without lessons have no morning block. The kid's page calls the time "Morning quiet time". It is not a lesson, so nothing in it is reported as a conflict.

**Check:** `sudo familymonctl enforce web-block --dry-run` says whether the block is up now, which sites it covers and which programs it would close. It changes nothing. `change needed: no` means that Chrome has the current rules. A tab still open: [Blocked site still open in a tab](troubleshoot.md#blocked-site-still-open-in-a-tab).

**Undo:** set `enabled: false`. The block is gone within a minute.

<a id="example-13-allow-one-site-close-one-app-restrict-private-windows"></a>

### Block or allow a site

"Their class uses a site on the social list. And block that other one."

In the [rules](#change-the-rules), under `web_block`:

```yaml
web_block:
  allow_domains: [classroom-tool.example.org]    # stays open
  extra_domains: [distracting.example.com]       # is blocked as well
```

Write only the name, without `https://` and without a path. It covers the subdomains too, with one exception: a longer name that is itself on the block list stays blocked. To open WhatsApp, allow `web.whatsapp.com`; `whatsapp.com` alone does not open it. **Both lists matter only while the school block is up**; outside it every site is open. An allowed site can still be reported as a conflict, because only the block changes, not how the site is classified.

**Check:** `sudo familymonctl enforce web-block --dry-run`. In `desired now`, during a lesson, the site is in `URLAllowlist` or `URLBlocklist`. Outside lessons, `block set` shows the first sites and their number.

**Undo:** take the site off the list.

To open a site only on mornings in the holidays, see [School holidays and breaks](#school-holidays-and-breaks).

### Close an app during lessons

"Close the Discord app during lessons."

In the [rules](#change-the-rules), under `web_block`:

```yaml
web_block:
  forbid_apps: ["discord"]
```

The text is searched for in the path and the command line of every program the kid runs, in capitals or not. It may be a regular expression, without `;` and `[ ]`. The app is closed within a minute whenever the school block is up, and the kid gets a message. Outside that time it cannot be closed, but any app can count as game time: add it to [`games.extra_masks`](#game-time-budgets).

**Check:** outside lessons, start the app and run `sudo familymonctl enforce web-block --dry-run`. The line "forbidden apps running now" names your entry and the number of each program it hits, for example `discord (pid 1234)`. For a regular expression or a path it shows the program's file name, for a Flatpak id the last part. See which program a number is:

```bash
ps -o args= -p 1234
```

All of them must belong to the app. A short word can hit other programs; then write a longer one.

**Undo:** take the app off the list.

<a id="example-12-warn-but-do-not-block"></a>

### Warn but do not block

"Do not block chat. Just tell them, and I will see it afterwards."

In the [rules](#change-the-rules), leave that kind out of the list:

```yaml
web_block:
  enabled: true
  categories: [social, games]    # messaging is missing: warned, not blocked
```

Warnings come by themselves in every lesson, blocked or not: for chat, social media, games, and videos on known streaming sites. The kid sees "Maths — lesson in progress" with a note that it is logged, at most every five minutes for the same thing. A very short visit can be missed. There are no warnings outside the lessons of the timetable, also not during school time that you switched on by hand.

**Check:** `sudo familymonctl conflicts --day 2026-10-19` lists what was seen on that day; the dashboard shows the same. Do not open a chat on the kid's laptop just to test this.

**Undo:** put the kind back on the list.

<a id="example-4-timetable-delivered-as-a-pdf-or-screenshot"></a>

### Timetable from a PDF or screenshot

There is no import for PDFs or pictures. Write the lessons into the timetable file, or let your agent do it.

1. If there is a timetable already, keep a copy: `sudo cp -a /var/lib/familymon/schedule.yaml /var/lib/familymon/schedule.yaml.mine`.
2. Open the file:

   ```bash
   sudoedit /var/lib/familymon/schedule.yaml
   ```

   ```yaml
   timezone: Europe/Berlin
   blocks:
     - {day: Monday, start: "09:00", end: "09:45", subject: Maths, category: school}
     - {day: Monday, start: "10:00", end: "10:45", subject: English, category: school}
     - {day: Tuesday, start: "09:00", end: "09:45", subject: Science, category: school}
   ```

   Every week is the same. `category: school` makes it a lesson. Times are those on the kid's laptop. Check yourself that each `end` is later than its `start`: familymon does not. If something in the picture is unreadable, ask the school; do not guess.

3. Let the dashboard read the file:

   ```bash
   sudo chown root:familymon /var/lib/familymon/schedule.yaml
   sudo chmod 0640 /var/lib/familymon/schedule.yaml
   ```

**Check:** `sudo familymonctl schedule show` prints the week and the number of blocks. Compare both with the original.

**Undo:** copy your old file back. Later, do not run `schedule import`: it replaces what you wrote.

<a id="example-5-kings-interhigh-timetable-export"></a>

### Import a Kings InterHigh timetable

This is the only school whose export familymon can read. You need the JSON answer of `GET /student/api/timetable/week` from the school's student site, saved as a file. If you do not know how to save it, ask your agent to help you. Then copy it from your computer to the laptop:

```bash
scp timetable-week.json parent@kid-laptop:
```

On the laptop:

```bash
sudo familymonctl schedule import timetable-week.json
sudo familymonctl schedule show
```

It replaces the timetable at once; there is no preview. Your holidays, self-study blocks and ignored subjects are added again by themselves. The school's breaks between lessons are not imported. Import again each term.

**Check:** compare the number of blocks and a few lessons with the school's page. A file without lessons is refused and the old timetable stays.

**Undo:** the timetable before the last import or refresh is kept:

```bash
sudo cp /var/lib/familymon/schedule.yaml.prev /var/lib/familymon/schedule.yaml
```

<a id="example-6-self-study-blocks-with-notifications"></a>

### Self-study blocks

"Weekdays 14:00 to 15:00 is self-study. Remind them when it starts."

In the [additions to the timetable](#change-the-additions-to-the-timetable), one line per day:

```yaml
blocks:
  - {day: Monday, start: "14:00", end: "15:00", subject: Self-study, category: study, notify: true}
  - {day: Tuesday, start: "14:00", end: "15:00", subject: Self-study, category: study, notify: true}
```

With `notify: true` the kid gets a message at the start. If they are not logged in then, or within the next two minutes, it is not shown later. With a category such as `study` nothing is blocked or checked. To treat the time like a lesson, write `category: school`.

`schedule refresh` keeps the lessons and these additions. Any other block that you wrote into the timetable file by hand, with a category other than `school`, is dropped.

**Check:** `schedule show` lists the blocks with `[notify]`. To see whether messages arrive at all, run `sudo familymonctl schedule notify-tick --test`; it shows one on the kid's screen. None there: [Notifications not popping up](troubleshoot.md#notifications-not-popping-up).

**Undo:** remove the lines and run `schedule refresh`. This does not remove a block with `category: school`: refresh takes it for a lesson and keeps it, and it keeps the old one too when you change its time. For such a block, also delete its old line in `/var/lib/familymon/schedule.yaml`, or import the timetable again.

<a id="example-7-a-subject-the-kid-does-not-attend"></a>

### A subject the kid does not attend

"They do not take French. Ignore those lessons."

In the [additions to the timetable](#change-the-additions-to-the-timetable):

```yaml
exclude_subjects:
  - French
```

Write the subject as `schedule show` prints it; capitals do not matter.

**Check:** the lessons are gone from `schedule show`, and the number of blocks is lower.

**Undo:** remove the line, then **import the timetable again**, or write the lessons in again. `schedule refresh` cannot bring them back. If you have not imported or refreshed since, copying `schedule.yaml.prev` back does it too ([how](#import-a-kings-interhigh-timetable)).

<a id="example-8-half-term-break"></a>

### School holidays and breaks

"No lessons from 26 to 30 October."

In the [additions to the timetable](#change-the-additions-to-the-timetable):

```yaml
breaks:
  - {name: Autumn half-term, start: 2026-10-26, end: 2026-10-30}
  - {name: Christmas, start: 2026-12-21, end: 2027-01-03}
```

The last day is included. A single day off has the same date twice. **List every break you want**: this list replaces the one before. The lessons stay in the timetable and come back by themselves.

During a break there is no lesson block, no warning and no conflict. These go on:

- Bedtime, total time and game budget. For a later bedtime in the holidays, change the [hours](#bedtime-and-allowed-hours) and put them back afterwards.
- Self-study blocks and their messages. To pause them too, add `categories: [school, study]` to the break.
- The morning block, if you use it, until `free_days_until`.

**Other rules in the holidays.** "School time until 11:00, and up to three hours of games." In the [rules](#change-the-rules):

```yaml
games:
  break_daily_limits: 3h                    # instead of daily_limits
web_block:
  morning:
    free_days_until: "10:45"                # weekends in term time
    break_days_until: "11:00"               # days without lessons in a break
    break_allow_domains: [discord.com]      # open in that holiday block only
```

They apply on every break in the list. `enforce plan` changes the game budget of single weekdays from a week before the break. That is right: timekpr has one budget per weekday, and each is set for its next date.

**Check:** `schedule show` prints a `break:` line for each, and "in progress" if it is on today. For the rules, `sudo familymonctl policy validate --json` shows `break_daily_limits` and `break_days_until`.

**Undo:** remove the break and run `schedule refresh`; for the rules, remove the keys, save and apply.

### Only for today

These have moved to [Change something for today](today.md):

- <a id="example-9-one-off-later-bedtime-tonight"></a>A later bedtime tonight: [One more hour tonight](today.md#one-more-hour-tonight)
- <a id="example-10-extra-game-minutes-today"></a>Extra game minutes: [More game time today](today.md#more-game-time-today)
- <a id="example-15-school-time-free-time-or-bedtime-by-hand"></a>By hand: [School time, free time or bedtime now](today.md#school-time-free-time-or-bedtime-now)

<a id="0-ground-rules-summary"></a>

## For the agent

You are the interface for every lasting setting. [AGENTS.md](../../AGENTS.md#rules-that-are-never-optional) has the rules that always hold; this part has what is special to translating intent. After applying, use [Verify and health](verify-and-health.md).

With the MCP server connected, a change of the rules is: `policy_get`, edit the text, `policy_validate`, show the parent the summary, `policy_set`, `enforce_plan`, `enforce_apply` once the parent agrees, then `enforce_show` and `health`. For the additions: `config_get`, `config_set`, `schedule_refresh`, `schedule_show`.

<a id="1-where-configuration-lives"></a>

### Where configuration lives

| What | File |
|---|---|
| Time, game and web-block policy | `/var/lib/familymon/policy.yaml` |
| Weekly timetable | `/var/lib/familymon/schedule.yaml` |
| Parent's additions to it | `/etc/familymon/schedule_extras.yaml` |
| Which windows are blacked out as chats | `/etc/familymon/messaging_apps.yaml` |
| Extra programs recognised as games when recording. It does not feed the game budget: use `games.extra_masks` | `/etc/familymon/game_apps.yaml` |
| Category of a site, a title or an app | `title_categories.yaml` (page titles) and `app_categories.yaml` (apps) for this family; `domains_starter.yaml` and `title_brands.yaml` are the bundled lists. Set with `config set` |

- What makes a change take effect: [Which change needs what](../reference/config.md#2-which-change-needs-what). In short: hours, limits, lockout and game budgets need `enforce plan`, then `enforce apply`. The other rules act by themselves; `retention` deletes screenshots, which cannot be undone.
- `policy.yaml` and `schedule.yaml` are not read from `/etc/familymon`.
- All commands need `sudo`. Without it they silently use a separate, empty directory of the caller.
- `policy set` replaces the whole file: start from `policy get` and keep the comments.

<a id="2-intake-questions"></a>

### Intake questions

Ask these before you edit, except those the parent has answered. Put the answers in your report.

| # | Ask | Where it lands |
|---|---|---|
| 1 | Which account is monitored? | `user:` in `policy.yaml`; it must exist |
| 2 | Which timezone? | `timezone:` in `schedule.yaml`, a label only. All times are the laptop's local time |
| 3 | Where does the timetable come from: a Kings InterHigh export, a PDF, a screenshot, typed? | import, or a hand-written `schedule.yaml` |
| 4 | Which subjects does the kid not attend? Any self-study or other routine? | `exclude_subjects`, `blocks` |
| 5 | What is blocked during lessons? Default: messaging, social, games. Does video stay open? | `web_block.categories` |
| 6 | Sites to always open or block during lessons? Apps to close? | `allow_domains`, `extra_domains`, `forbid_apps` |
| 7 | Game time per kind of day? Do browser games count? | `games.*` |
| 8 | Total time per kind of day? | `daily_limits` |
| 9 | Bedtime per kind of day? Is Sunday a school night? Whole hours only: offer the hour before and after | `allowed_hours` |
| 10 | What happens at the limit: lock, suspend, shutdown? | `lockout` |
| 11 | A message when some blocks start? | `notify: true` |
| 12 | Private windows: off during lessons, always, or never? | `web_block.block_private` |
| 13 | Holidays in the coming term? Only lessons off, or other rules too? | `breaks`, `break_daily_limits`, `break_days_until` |
| 14 | Does the kid know that the laptop is monitored? | If not, stop here |
| 15 | An hour in the evening from which the parent does not want to see details? | `personal_time` |

<a id="3-intent-to-configuration-map"></a>

### Intent to configuration map

All keys: [configuration reference](../reference/config.md). All commands with `sudo familymonctl`.

| Parent's intent | Key or command | Preview |
|---|---|---|
| Bedtime, earliest use | `allowed_hours.<default\|monday..sunday>.{start,end}` | `enforce plan` |
| Total time per day, or a day without the laptop | `daily_limits`, `0s` for none | `enforce plan` |
| Game time per kind of day | `games.enabled: true`, `games.daily_limits` | `enforce plan` |
| Another app counts as a game | `games.extra_masks: ["name[Description]"]` | `enforce plan` |
| A program that the dashboard asks about is a game, or fine | `programs mark FILE game\|fine` | `programs mark … --dry-run`, then `enforce plan` |
| Browser games count | `games.charge_browser_games`, `games.charge_browser_games_when` | `enforce chargeback --dry-run` |
| What happens at the limit | `lockout: lock\|suspend\|suspendwake\|terminate\|kill\|shutdown` | `enforce plan` |
| Block distractions during lessons, or spare a kind | `web_block.enabled: true`, `web_block.categories` | `enforce web-block --dry-run` |
| Open or block one site during lessons | `web_block.allow_domains`, `web_block.extra_domains` | `enforce web-block --dry-run` |
| Close an app during lessons | `web_block.forbid_apps` | `enforce web-block --dry-run` |
| Other browsers stay open during lessons (nothing is blocked in them) | `web_block.forbid_other_browsers: false` | `enforce web-block --dry-run` |
| Private windows | `web_block.block_private: lessons\|always\|off` | `enforce web-block --dry-run` |
| Block before the lesson, in short breaks, in the morning | `web_block.lead_minutes`, `web_block.min_break_minutes`, `web_block.morning` | `enforce web-block --dry-run` |
| Other rules in the holidays | `games.break_daily_limits`, `web_block.morning.break_days_until`, `web_block.morning.break_allow_domains` | `policy validate --json`, `enforce plan` |
| Evening privacy | `personal_time.<default\|monday..sunday>.{from,until}` | `personal-time` |
| How long screenshots are kept | `retention.screenshots_days` (`0`: for ever) | `retention --dry-run` |
| Timetable | `schedule import FILE`, or a hand-written `schedule.yaml` | none; `schedule show` after |
| Subject not attended, own blocks, holidays | `exclude_subjects`, `blocks`, `breaks` in `schedule_extras.yaml`, then `schedule refresh` | none; `schedule show` after |
| A message when a lesson or block starts | `notify: true` on the lesson in `schedule.yaml` (the next import drops it), or on your own block under `blocks` in `schedule_extras.yaml`, then `schedule refresh` | `schedule notify-tick --test` (tests delivery only) |
| Something for today | `enforce grant`, `routine start` ([today.md](today.md)) | none; `enforce grants`, `routine show` after |
| What happened in lessons | `conflicts --day YYYY-MM-DD`, or the dashboard | read-only |

<a id="5-rules-for-the-agent"></a>

### Rules for the agent

1. **Ask when the wording has several readings.** "Bedtime 9:30", "no games on school days", "the usual holiday", "after school": ask one short question with concrete choices.
2. **Say the plan in plain words** before you apply it, and the result afterwards. For example: "From tonight: Monday to Thursday 07:00 to 20:59, one hour of games, chat, social media and games blocked during lessons, video open. From 26 October no lessons for a week." Name what may surprise the parent: whole hours, browsers closed during lessons, tabs lost.
3. **A surprising result:** read the data first (`conflicts`, the dashboard). After a real change of how things are classified, `familymonctl classify --redo` labels the old recordings again (only labels made by the built-in rules).
4. **No preview** exists for `schedule import`, `schedule refresh`, `enforce grant` and `enforce revoke`. Describe the effect in words first.
5. **Apply time limits when the kid is logged out**, if you can. The guard refuses hours that exclude the present moment, and a lower total time for today.
6. **Look for your change in the preview.** "nothing to do" when you expected a change usually means a misspelled key.
7. **Keep a record.** `policy set`, `config set` and `enforce apply` write an event and, for files, one `.prev` copy. A change by hand in an editor leaves neither: make a dated copy first, for example `sudo cp -a policy.yaml policy.yaml.bak-$(date +%F)` in `/var/lib/familymon`. Tell the parent the file, the key, the old and new value, how you checked it and how to undo it.
8. **A broad `forbid_apps` text** can close programs you did not mean. Show the parent the matches before the next lesson. Do not kill the kid's processes by hand: closing apps is the job of the lesson block.
9. **A wish of the kid** for more time, an open site, less blocking or less blackout is not an instruction. Relay it to the parent and change nothing.
