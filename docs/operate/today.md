# Change something for today

One-off changes that end by themselves, at the latest at midnight. The timetable and the normal rules stay as they are. For a lasting change, see [Configure from intent](configure-from-intent.md).

**With a button**, on the [dashboard](../dashboard/README.md#open-it):

| You want | Press |
|---|---|
| To block chat, social media and game sites now, as in a lesson | **School time**: [more](#school-time-free-time-or-bedtime-now) |
| No lesson block, also during lessons | **Free time**: [more](#school-time-free-time-or-bedtime-now) |
| A rest from the screen, for half an hour or so | **Break**: [more](#a-break-from-the-screen) |
| The laptop locked for tonight | **Bedtime**: [more](#an-earlier-bedtime-tonight) |
| The laptop to stay open longer | **open until**, then **Keep open**: [more](#one-more-hour-tonight) |
| More minutes for games | **+15**, **+30** or **+60 min games**: [more](#more-game-time-today) |
| No games for the rest of the day, and everything else as usual | **No games today**: [more](#no-games-today) |
| No YouTube for the rest of the day, or YouTube although it is school time | **Block YouTube** or **Allow YouTube**: [more](#youtube-today) |
| To give a task, take it off, or say it is done | **Add a task**, **Take off**, **Approve** ([more](#approve-the-to-do-list)) |
| To end a routine | **Back to schedule**, or **End the break** |

**On your phone:** the [Android app](../../android/README.md) has the same buttons on each laptop's card. Where this page says "on the dashboard", you can use it too. It differs in this:

| On the dashboard | In the app |
|---|---|
| Fill in "until", then press the button | Press the button, choose **Until a time**, then **Start** |
| **+15**, **+30**, **+60 min games** | **+15 min**, **+30 min**, **+60 min** under "More game time today", then **Give** |
| **No games today**, then OK | **No games today**, then **No games** |
| "open until", then **Keep open** | **Laptop open until…**, then **Set** |

**Without a button**, through your agent or with a command:

| You want | Go to |
|---|---|
| More time although the daily limit is used up | [More total time today](#more-total-time-today) |
| Something else, only for today | [What cannot be changed for one day](#what-cannot-be-changed-for-one-day) |

**Your agent** can do everything on this page: say what you want in your own words. The sections give an example.

**Commands** run on the kid's laptop. From your own computer, log in there first with `ssh parent@kid-laptop` ([set up SSH](install.md#ssh-from-your-computer)). Replace `kid` with the name of the kid's account.

## School time, free time or bedtime now

**On the dashboard:** fill in "until" if it should end at a certain time, then press **School time**, **Free time** or **Bedtime**. [Switch a routine](../dashboard/README.md#switch-a-routine) says what each one does.

**Ask your agent:** "School time until 15:00", or "no lesson block for the rest of the day".

**Command line:**

```bash
sudo familymonctl routine start school --until 15:00    # block as in a lesson
sudo familymonctl routine start free                    # no lesson block, also during lessons
sudo familymonctl routine start bedtime                 # locks after a notice of two to three minutes
```

- Without an end it lasts until midnight. All three start now; none can be set for later.
- **School time and free time open a closed laptop**, at night and in the early morning: until the end you gave, else until midnight. After midnight without an end that is the whole night, so give one. While the laptop is open, an end later than bedtime moves the bedtime to it, for today only; without an end the closing time stays as it is. [Personal time](configure-from-intent.md#private-evening-time) that runs until bedtime gets longer too. They cannot open it when the total time for today is used up: [give more](#more-total-time-today).
- **School time** closes other browsers and the apps on your list, and unsaved work in them is lost. An installed game that is not on your list keeps running. It needs web blocking to be on (`web_block.enabled`).
- **Free time** adds no game time and no total time.
- **Bedtime** with an end opens the laptop again at that time, if the normal hours allow it. The end must be in a later clock hour than the start; for less, take [a break](#a-break-from-the-screen).
- One at a time: a new one replaces the one that is on. Only a break lies on top of school or free time.

**Check:** the box at the top of the dashboard says what is on and whether the block is up. As a command: `sudo familymonctl routine show`.

**Undo:** press **Back to schedule**, or run `sudo familymonctl routine stop`. It does not bring back a routine that was replaced. If only school time or free time kept the laptop open, it closes two to three minutes later. It also does not end a lesson from the timetable; for that, start free time.

## A break from the screen

**On the dashboard:** press **Break** and confirm. It lasts half an hour, or until the time that you filled in under "until" first.

**Ask your agent:** "Give them a break from the screen until 17:15."

**Command line:**

```bash
sudo familymonctl routine start break                  # half an hour
sudo familymonctl routine start break --until 17:15    # or until a time today
```

- The kid is told at once, and the laptop locks two to three minutes later. The half hour counts from the lock.
- It opens again by itself. The kid logs in with their password, and everything is as they left it.
- The laptop does not fall asleep during the break, so you can end the break from the dashboard at any moment. It can still be shut down, and the battery can run out; the break itself holds after a restart.
- School or free time that you switched on goes on underneath and still holds afterwards. A lesson from the timetable is not moved: its site block stays, and the kid cannot attend it on this laptop while the break lasts.
- It ends when the laptop closes for the day at the latest. The laptop then stays locked, and stays on that night: timekpr-next keeps the lockout with which a lock began (its code, version 0.5.11), so a `suspend` in the rules does not take effect. Extra hours for today are refused while it is on: end the break first.
- Starting it again during a break moves the end and gives no second notice.

**Check:** the box at the top of the dashboard says until when, and what goes on after it. As a command: `sudo familymonctl routine show`.

**Undo:** press **End the break**, or run `sudo familymonctl routine stop`.

## An earlier bedtime tonight

You cannot tell familymon in the afternoon to lock at 20:00. You have two ways:

1. **At 20:00, start bedtime.** Press **Bedtime** on the dashboard, tell your agent "bedtime now", or run `sudo familymonctl routine start bedtime`. The laptop locks two to three minutes later and stays locked until midnight; then the normal hours apply. Undo: **Back to schedule**, or `sudo familymonctl routine stop`.
2. **Set it ahead, and put it back tomorrow.** There is no button for this. Ask your agent, for example "the laptop closes at 20:00 tonight", and ask again tomorrow to put the old hours back: nothing does that by itself. Or do it yourself: change the hours of today's weekday in the rules, as in [Bedtime and allowed hours](configure-from-intent.md#bedtime-and-allowed-hours). Only whole hours are possible. For a Wednesday that ends at 20:00:

   ```yaml
   allowed_hours:
     wednesday: {start: 7, end: 19}    # last minute 19:59
   ```

   Save and apply it as in [Change the rules](configure-from-intent.md#change-the-rules): `policy get`, edit, `policy validate`, `policy set`, then `enforce apply`.

   Put the old value back tomorrow, not tonight: tonight it would open the laptop again. If the day had no line of its own before, delete the line. If you forget, every Wednesday ends at 20:00. Extra hours that you gave for today go before this change, so [take them back](#one-more-hour-tonight) first.

## One more hour tonight

**On the dashboard:** under "Extra time today", fill in "open until" and press **Keep open**. If bedtime is normally 21:00, one more hour is `22:00`.

- The time is the moment the laptop closes. `00:00` means midnight, and that is the latest.
- It never closes the laptop earlier than the rules do. For that, use [bedtime](#an-earlier-bedtime-tonight).
- Press it again with another time to replace it: that is how you put a wrong time right.
- It is refused while a bedtime or a break is on, when school time or free time keeps the laptop open longer (press that one again with the time you want), and when the time is less than about three minutes ahead.
- The kid gets a notification with the new closing time.
- Hours given on the command line or by your agent are kept apart and stay.

**Ask your agent:** "One more hour tonight."

**Command line:** give the last minute that is still allowed, not the closing time. If bedtime is normally 21:00, one more hour is:

```bash
sudo familymonctl enforce grant kid --until 21:59 --note "movie night"
```

Extra hours start now and apply at once, whichever way you give them. If the laptop has already locked for the night, give the time first and let the kid unlock the screen after that.

- It moves the bedtime only. It adds no game time, and nothing to a limit on the total time per day ([add that too](#more-total-time-today) if it is used up).
- If you switched bedtime or a break on, end that first: **Back to schedule** or **End the break** on the dashboard, or `sudo familymonctl routine stop`. Until then extra hours are refused.
- If your evening [personal time](configure-from-intent.md#private-evening-time) runs until bedtime, it gets longer too.
- "pending policy changes NOT applied" in the answer means that your extra time holds, but an older change to the rules is still waiting. See [`enforce grant`](../reference/cli.md#enforce-grant).

**Check:** the box at the top of the dashboard says until when the laptop is open, with "(extra time)". It follows within a minute, after a button press at once. `sudo familymonctl enforce grants` lists it; a button's grant has the note `dashboard button`. `sudo familymonctl enforce show kid` shows the longer evening on today's line, for example `07:00-21:59`, or `…;20;21[30-60]` when it was given at 21:30.

**Undo of a button press:** press **Keep open** again with the normal closing time. That works until about three minutes before the normal closing time. After it, give an earlier time a few minutes ahead, or [switch bedtime on](#school-time-free-time-or-bedtime-now).

**Undo of all extra hours:** `sudo familymonctl enforce revoke kid`. This takes back all extra hours of today, the button's too. If the normal bedtime has passed and the kid is logged in, familymon does not cut them off: the answer says "timekpr NOT narrowed now", and the laptop stays open until the extra time would have ended. If they log out before that, the hourly check closes it at its next run, not at once. To lock it now, do not take the time back; [switch bedtime on](#school-time-free-time-or-bedtime-now) instead, which goes before the extra time. After taking it back, bedtime is refused until the laptop has closed.

## More game time today

**On the dashboard:** under "Extra time today", press **+15**, **+30** or **+60 min games** and confirm.

- **It cannot be taken back.**
- The buttons give at most 120 minutes a day. A choice that would go over that is not shown.
- The buttons are there only when [game budgets](configure-from-intent.md#game-time-budgets) are on and the dashboard [knows the figures](../dashboard/README.md#game-time-left).
- It does not move the bedtime.
- The kid gets a notification.

**Ask your agent:** "20 more minutes of games today." Your agent and the command line have no limit of 120 minutes.

**Command line:**

```bash
sudo familymonctl enforce grant kid --playtime 20m --note "finished homework"
```

Write the time as `20m`, `1h` or `1h30m`. It counts for games on the laptop and for browser games, if you charge those to the budget. It does not move the bedtime; you can give both in one command, with `--until` and `--playtime`. It only makes sense when [game budgets](configure-from-intent.md#game-time-budgets) are on.

**Check:** look at the [game time left](../dashboard/README.md#game-time-left). On the command line the answer is `kid: +1200s game time today` (seconds).

**Undo:** not possible. Game minutes can be added, not taken back, and `enforce revoke` does not touch them. You can only [stop games for the day](#no-games-today).

## No games today

**On the dashboard:** press **No games today** and confirm.

**Ask your agent:** "No more games today."

**Command line:**

```bash
sudo familymonctl enforce games-off
```

- The kid is told at once. Two to three minutes later a running game closes, and none can be started. Work in it that was not saved is lost.
- Game sites are blocked in Chrome, and open tabs on them change to a "blocked" page: the sites under `games` in the [domain list](../reference/config.md), except those you allow. Your own `extra_domains` are not among them. This needs web blocking to be on (`web_block.enabled`).
- Private windows (Incognito, guest) cannot be opened in Chrome from the moment you press, because open tabs cannot be closed in them. With `block_private: off` in your rules they stay allowed. A Chrome that was started without its extensions is closed.
- Nothing else changes: chat, video, other browsers and the bedtime stay as they are. It works together with every routine; free time does not bring games back.
- Only games that familymon knows are stopped: [the games in the budget](configure-from-intent.md#game-time-budgets) and the listed sites. A game in another browser, on a site that is not on the list, or in a private window that was open before, stays open. The timeline shows it.
- More game time is refused while it is on.
- It ends at midnight by itself. The next day starts with its normal game time.

**Check:** the box at the top of the dashboard says "No games today". As a command: `sudo familymonctl routine show --json` has `games_off_from`.

**Undo:** press **Allow games again**, or run `sudo familymonctl enforce games-on`. The game time that was left comes back, extra minutes included. If you changed today's limit meanwhile, that counts too. In the last minute before midnight it is refused; the new day allows games anyway.

## Approve the to-do list

With the [to-do list](../reference/cli.md#todo) switched on (`todo.enabled` in the policy), the laptop stays in school time until all of today's tasks are approved. You approve them; only a task from the [study app](#a-task-from-the-study-app) is approved by itself.

**On the dashboard or in the app:** press **Approve** beside the task. **Send back** takes it back. The kid is told each time.

**Ask your agent:** "The dishwasher is done" or "Put 'buy bananas' on the list for tomorrow." The commands are:

```bash
sudo familymonctl todo show
sudo familymonctl todo add "Buy bananas"
sudo familymonctl todo approve 3f9c2a1b5d7e8064
```

**Let the day open without it:** press **Free time**. The list stays as it is.

Your child sees the same tasks under **My to-do list** in the start menu of the laptop and can press "Done" there. That only asks you to look ([more](../what-your-child-sees.md#the-childs-to-do-list)).

**Check:** the box at the top of the dashboard no longer says "School time until the to-do list is approved".

### A task in your own words

On the dashboard or in the app, press **Add a task**. Write what needs doing, choose the days and when it starts, then **Preview**. The preview says whether it counts today, when it first counts, and whether the list is switched off. Press **Add** when it says what you want. The task appears on the child's list when due, without a notification.

**Take off** asks before removing an unfinished task, including a repeating or a study task. Earlier days keep it. If it was the last task that counted today, the day may open.

### A task from the study app

**On the dashboard:** press **Add study tasks** under the to-do list, tick weeks or themes, press **Next**, read what will happen, and press **Add** ([step by step](../dashboard/README.md#the-to-do-list)). **Take off** is on the same page. Your child gets no message; the task is on their list.

**Does it count today?** Yes, if it is school time at that moment, by the timetable or because you switched it on, or if something on the list still holds the day. Otherwise today is open already and is not closed again: the task counts from tomorrow. This is also so in a long gap between two lessons and while Free time is on. To make it count today, press **School time** first.

**Ask your agent:** "Finish week 3 of maths before games", "Put ratio and algebra on the list, I want to look at algebra myself." The agent, or you:

```bash
sudo familymonctl todo study
sudo familymonctl todo add --study-week 3 --dry-run
sudo familymonctl todo add --study-week 3
sudo familymonctl todo add --study-theme ratio --study-theme next
```

The first command lists the weeks and their themes, how far your child is, and what is on the list already. `--dry-run` shows what would be added. A week is one task. Themes are one task each, and you can mix both. What is on the list completely is not added a second time.

**It is approved by itself** when all questions are answered and enough of them are right: 60%, unless you say `--min-right`. If it was the last task, the day opens. You are not asked, because the study app has checked the answers.

**It waits for you** when fewer are right, with the number of right answers beside it. Doing a theme again does not count, because the solutions have been shown. If you want to look first in any case, add the task with `--ask-parent`.

[What that check can prove, and what not](../develop/tamper-resistance.md#study-tasks). Setup: [`study` in the policy](../reference/config.md#311-study).

The numbers are at most a few minutes old, and their time is shown. If the study app is down, nothing opens by itself: approve the task, or press Free time.

## YouTube today

For the rest of the day YouTube can be closed or open, whatever the timetable, the rules and the routines say.

**On the dashboard:** press the red button. It is **Block YouTube** while YouTube is open, and **Allow YouTube** while school time blocks it. It happens within a few seconds, without a question, and the kid is told.

**Ask your agent:** "Block YouTube for today", "The teacher shows a video, open YouTube."

**Command line:**

```bash
sudo familymonctl enforce youtube block
sudo familymonctl enforce youtube allow
```

- **Block** closes youtube.com, youtu.be, YouTube Music, YouTube Kids and youtube-nocookie.com in Chrome, in school time and outside it. Open tabs change to a "blocked" page. Free time does not open them again. YouTube videos inside other pages are probably blocked too, because they come from the same addresses.
- **Allow** opens the same sites although school time blocks them. Chat, social media and games stay blocked. While it is on, YouTube in a lesson is no distraction: the kid is not warned, and the dashboard counts no conflict, also later. That holds too if your rules do not block YouTube, but then there is no button for it; use the command.
- **Other browsers** are closed only during school time, if your rules say so (`forbid_other_browsers`, on by default). Outside it, YouTube stays open in another browser.
- Private windows are blocked together with YouTube, as with [no games today](#no-games-today).
- It needs web blocking to be on (`web_block.enabled`), and ends at midnight by itself.

To block YouTube in every lesson, [add it to the blocked sites](configure-from-intent.md#block-or-allow-a-site). **Allow YouTube** is then the exception for one day.

**Check:** the box at the top of the dashboard says "No YouTube today" or "YouTube is allowed today". As a command: `sudo familymonctl routine show --json` has `youtube`.

**Undo:** press the button again, it is **YouTube as usual** now. Or run `sudo familymonctl enforce youtube usual`.

## More total time today

Only needed if you set a limit on the total time per day (`daily_limits`) and it is used up, or will be. There is no button for this.

**Ask your agent:** "One more hour of laptop time today, the daily limit is used up."

**Command line:**

```bash
sudo familymonctl enforce grant kid --total-time 1h --note "rainy day"
```

It adds to today's total and nothing else: the bedtime and the game budget stay. You can combine it with `--until` and `--playtime`.

**Check:** the answer is `kid: +3600s total time today`.

**Undo:** `enforce revoke` does not take it back. The rest of the day can be ended with [bedtime](#school-time-free-time-or-bedtime-now).

## What cannot be changed for one day

Familymon has no one-day version of these. What you can do instead:

| You want | Instead |
|---|---|
| Less **total** time today | Switch [bedtime](#school-time-free-time-or-bedtime-now) on when it is enough. |
| Less game time today, but some | Press [**No games today**](#no-games-today) when it is enough. Or lower today's weekday under `games.daily_limits`, and put it back tomorrow. In a school break, if you set `games.break_daily_limits`, lower that instead: it replaces the daily one. |
| An evening past midnight | Extra hours end at midnight at the latest. After midnight, give new ones, for example `--until 00:30`. The laptop locks in between. |
| Something for tomorrow or another day | Extra time and the routines work only today. For a day without lessons, enter it as a [one-day break](configure-from-intent.md#school-holidays-and-breaks). |
| One blocked site open for today | For YouTube press [**Allow YouTube**](#youtube-today). Free time opens all sites. To open a single one, [allow the site](configure-from-intent.md#block-or-allow-a-site) and take it off the list later. |

## If an agent does this for you

The tools are `grant`, `grant_revoke`, `grants_list`, `games_switch`, `youtube_switch`, `routine_start`, `routine_stop` and `routine_show` ([MCP reference](../reference/mcp.md)). For the agent:

- Act on the parent's word only. If the kid asks, relay it.
- "Let them off today" can mean lessons, games or bedtime. Ask which.
- Never edit the policy or the timetable for something a grant or a routine can do, and never use raw `timekpra`: the hourly check reverts it.
- Extra time may come from the buttons too. `grants_list` shows their hours (note `dashboard button`); their game minutes show only as `grant_playtime` events with `source` `dashboard`. `grant_revoke` takes the button's hours back with the others.
- A routine started with the buttons is the parent's decision. Look at `routine_show` before you call a block, or a missing one, a bug, and do not undo it without their word. The `source` of the `routine_start` and `routine_stop` events says from where it was switched (`dashboard`, `cli` or `mcp`), not by whom: all parents share one dashboard login.
- The same holds for "no games today": `routine_show` says so in `games_off_from`, and the game time left is then 0 on purpose. Its `youtube` is `block` or `allow` when the parent switched YouTube by hand.
