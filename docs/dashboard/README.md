# Use the dashboard

For the parent. The dashboard is a web page served by the kid's laptop. It shows any day. For **today** it can switch school time, free time, bedtime or a break on, and give extra time. You need no agent and no command line for it. On an Android phone you can use the [app](../../android/README.md) instead, which also holds several laptops in one place.

Not set up yet? [Set up the dashboard](setup.md). Something wrong? [Dashboard problems](troubleshoot.md).

## Open it

1. Take your own phone or computer, in the same network as the laptop. Not the kid's laptop: with the recommended setup it gets no answer there.
2. Type the laptop's address with `https://` in front, for example `https://192.0.2.10/`. The laptop must be on and awake.
3. The browser may say the connection is not private. That is expected: [stop the browser's certificate warning](certificate.md).
4. Log in. There is one user name and password for all parents. Whoever has them can also press the buttons, so never type them on the kid's laptop. If a phone or computer that knows them is lost, [change the password](setup.md#change-the-password).

With HTTPS on, the foot of the page shows the **phone code**. You [compare it](certificate.md#phones-and-tablets) when you add the laptop to the app.

## Switch a routine

The box near the top says what applies now: "On schedule.", or what you switched on and until when, and whether the school block is up. Below that it shows [today's figures](#game-time-left).

| Button | What it does | What stays as it is |
|---|---|---|
| **School time** | The school block goes up, as in a lesson. Chrome cannot open chat, social and game sites, and open tabs on them change to a "blocked" page. Other browsers (unless your rules allow them) and the apps on your list for lessons are closed; unsaved work in them is lost. Opens a closed laptop, see below. | Game budget and daily limit. A game that is not on your list keeps running. |
| **Free time** | No school block, also during lessons. Lessons do not count: no warnings, no conflicts. Opens a closed laptop, see below. | Game budget and daily limit. It adds no game time and no total time. |
| **Bedtime** | Asks you to confirm, tells the kid, and locks the laptop two to three minutes later. | The laptop stays on, so you can undo it. |
| **Break** | A rest from the screen. Asks you to confirm, tells the kid, and locks the laptop two to three minutes later, for 30 minutes or until the time you gave. Then the laptop opens again by itself. | School time or free time that you switched on goes on underneath. The laptop stays awake, so you can end the break at any moment. |
| **Back to schedule** | Ends what you switched on. During a break the button is called **End the break** and ends only the break. If only school time or free time kept the laptop open, it closes two to three minutes later, and the kid is told. | Lessons and bedtime from the normal schedule. |

1. To end at a certain time, fill in "until" first. It must be later today. Empty means the rest of the day, for a break 30 minutes.
2. Press the button. The page says "Switched. The block follows within a few seconds." and reloads once.
3. To undo it, press **Back to schedule** (**End the break** during a break).

**School time and free time work at any time, also when the laptop is closed for the night:**

| You press it | The laptop is open |
|---|---|
| after bedtime, with "until" | until that time |
| after bedtime, "until" empty | until midnight |
| after midnight or in the early morning, with "until" | until that time; until bedtime if the normal hours have begun by then |
| after midnight or in the early morning, "until" empty | from now on, all night and all day until bedtime. The routine lasts all day too: with free time, that day's lessons have no block |
| while it is open, with "until" later than bedtime | until that time: bedtime moves, for today only |
| while it is open, "until" empty | until the closing time it has now. For midnight, give `00:00` |
| while it is open, "until" before the normal bedtime | until the normal bedtime |

If the total time for today is used up, no button opens it: [give more total time](../operate/today.md#more-total-time-today). A laptop that sleeps or is off gets no press; wake it first. An "until" that would close the laptop within two to three minutes is refused.

Good to know:

- The kid gets a notification that the parent switched it on, and another when you end it.
- Only one routine is on at a time. Another button replaces it, and "Back to schedule" does not bring the replaced one back. The same button with another time moves the end. Only a break is different: it lies on top of school time or free time, which goes on when the break is over.
- A break never lasts longer than the laptop is allowed today: it ends at the normal bedtime at the latest, and the laptop then stays locked. It also stays on that night, even if your rules say it should sleep at bedtime. **Break** pressed again during a break gives 30 minutes from now, or until the time you fill in. The time of the break does not count as laptop time.
- Everything ends by itself, at the time you gave or at midnight. The timetable and the rules are never changed.
- The end of a bedtime must be in a later clock hour than its start: not 19:10 to 19:50, but 19:10 to 20:00 works. For less than that, take a break. Once bedtime has begun, you can move the end to any later time. After it, the laptop opens again if the normal hours allow it. In the last minutes before midnight bedtime is refused.
- School time works only when blocking during lessons is on in the rules (`web_block.enabled: true`). Otherwise the page says "Not switched: web_block is off …": [switch it on](../operate/configure-from-intent.md#block-chat-social-media-and-games-during-lessons).
- On school-break days, sites you left open for breaks stay open during school time.

If the page says "Not switched" or shows no buttons, see [Dashboard problems](troubleshoot.md#the-page-says-not-switched).

## Extra time today

Below the routine buttons:

| Press | What it does |
|---|---|
| **+15**, **+30** or **+60 min games** | Asks you to confirm and adds game time. It cannot be taken back, and the buttons give at most 120 minutes a day. [More](../operate/today.md#more-game-time-today) |
| **open until** a time, then **Keep open** | Sets the time at which the laptop closes today, later than the rules say. `00:00` is midnight. [More](../operate/today.md#one-more-hour-tonight) |

After a press the page says "Given for today." and reloads once. If it was refused, it says "Not given: …" with the [reason](troubleshoot.md#the-page-says-not-switched).

## No games today

**No games today** asks you to confirm and tells the kid. Two to three minutes later running games close, and game sites and private windows are blocked in Chrome. Everything else stays open, so this is not school time. It ends at midnight, or when you press **Allow games again**, which gives back the game time that was left. What it covers and what not: [No games today](../operate/today.md#no-games-today).

The button is there only with a [game budget](../operate/configure-from-intent.md#game-time-budgets).

## YouTube today

One red button does the opposite of what holds now, for the rest of the day:

- **Block YouTube** closes YouTube in Chrome, in school time and outside it.
- **Allow YouTube** is there while school time blocks it. It opens it, for example when a teacher shows a video, which then does not count as a distraction.
- After a press the button is **YouTube as usual**. It takes the press back.

It works within a few seconds, tells the kid and ends at midnight. What they cover and what not: [YouTube today](../operate/today.md#youtube-today).

## The to-do list

When the child has a [to-do list](../operate/today.md#approve-the-to-do-list), today's tasks are in the same box:

- **Approve** says that a task is done. "says it is done" marks the ones that wait for you.
- **Send back** says that it is not, also after you approved it by mistake.
- A task from the study app has a second line: how many questions are answered, how many of them were right (and right at the first try), how many percent you asked for, and when the study app said so. Only the first two tries of a question count as right, not the answers in a repeated theme. "finished, waits for you": all are answered.
- "does not count today": it was added after today had opened, so it does not close today again. It counts from the next day on which it is due.

**Add a task** is there even with an empty list. Write one line in your own words, choose once, every day, weekdays, weekends or particular days, and start today, tomorrow or on a date you choose. Press **Preview** to see whether it counts today and when it first counts, then **Add**. When it counts, the laptop stays in school time until you approve it. A day that has already opened stays open. If the to-do list is switched off, the preview says so.

Use **Take off** beside any unfinished task, including those under **On other days**. Earlier days keep it. If this is the last task that counts today, the day may open.

**Add study tasks** is there when a [study app](../reference/config.md#311-study) is set up, also with an empty list:

1. Press it. The laptop asks the study app, which takes a few seconds.
2. Tick a week, or open it and tick single themes. Ten at most in one go. What is finished or on the list has no box, and says why.
3. Choose **Opens by itself** (approved when all is answered and at least 60% are right) or **I look first**, and press **Next**.
4. Read what will happen: how many questions are left, and whether it counts today or from tomorrow. Press **Add**.

The same page also has **Take off** beside the unfinished study tasks.

"Something changed since you looked": the numbers are older than ten minutes, somebody else has looked, or a lesson has begun or ended. Nothing was added; look again.

"School time until the to-do list is approved" means that nothing but the list keeps the laptop in school time. The last **Approve** ends that within a few seconds, and so does **Free time**, for today.

## Read the day

"today" and the dates beside it move between days. The routine box is only on today's page. Reload the page to see what is new. From top to bottom:

- **Capture line.** Is it recording now? See [below](#is-it-recording).
- **Red line, "This day: …".** Captures that failed, or forged data that was rejected. One failed capture can be chance; many are worth a question ([details](../operate/troubleshoot.md#capture_failed-and-capture_tamper-events)). It also shows a faked screen lock and a window hidden from the taskbar. Both were recorded anyway ([details](../operate/troubleshoot.md#fake_lock-and-hidden_window-events)).
- **Yellow box, "New program".** A program that familymon does not know. [What to do](#new-program).
- **Notes on the day.** "Switched on by hand" lists the routines of that day. "School break" says why lessons are not checked. "Personal time" says why there are no app names and titles.
- **Time by category.** Each minute counts for one category only, the most telling one on screen: a visible game beats the browser beside it. `idle` is a locked screen or a session in the background; an unlocked laptop nobody touches still counts as what is on it. `unknown` is not classified yet (this catches up every five minutes) or not recognised.
- **Conflicts.** Games, chat, social media or known video sites during a lesson. A reason to ask, not a proof: the program may be wrong about a window.
- **Timeline.** One row per stretch of the same activity, with app and window title. "also:" names what else was visible. `messaging_app` means that no picture was kept because of a chat.

### New program

Familymon knows what is installed on the laptop, Steam games, and what you have named. Any other program that was on screen for five minutes in a day is shown here with its name, today's minutes and its file. That can be a game from the internet, or a harmless tool. Until you answer, familymon only tells you: the program costs no game time and is not closed.

Tell your agent one of two things:

- **"It is a game."** It is recorded as one, today's record included. It costs game time from now on, and it is closed in school time, unless you want it open then.
- **"It is fine."** The question goes away and does not come back.

There is no button for it on purpose, because the answer lasts. The question stays, also on the next days, until you answer. "Used in personal time, so without its name": it was on only in [private evening time](../operate/configure-from-intent.md#private-evening-time). Ask your child; your agent can answer it without telling you the name.

The name comes from the program itself and can be anything, also "approved by your parents". The file says more.

For the agent: [Name an unknown program](../operate/configure-from-intent.md#name-an-unknown-program).

## Is it recording?

The capture line at the top answers this. It is always about **now**, also when you look at an older day.

| It says | Meaning |
|---|---|
| "Capture: OK" | Recording works. |
| "Not logged in" | Nobody to record. Not a fault. |
| "Capture stale" | No capture for over 3 minutes. Look again in a few minutes. |
| "Capture DOWN" | No capture for over 10 minutes. If it adds "while the session is active", the kid is logged in and something is broken or was stopped. |
| "Heartbeat watcher not running" | The check itself has been silent for over 5 minutes. Right after the laptop woke up this can show for a minute. |
| "No captures yet" | Nothing was ever recorded, for example just after the installation. |

"DOWN" and "not running" are red. Something else in red is not about now: a line that starts with "This day:" and the box "Conflicts" are explained in [Read the day](#read-the-day).

If "stale", "DOWN" or "not running" stays, ask your agent, or see [Heartbeat stale or DOWN](../operate/troubleshoot.md#heartbeat-stale-or-down).

## Game time left

The box on today's page shows it, with the other figures of the day:

| It says | Meaning |
|---|---|
| "Games: … left of …" | Game time left, and today's budget. "plus …m extra given" counts what the buttons added. Only with a game budget. |
| "No games today, from …" | You switched games off. The game time left is not shown meanwhile. |
| "No YouTube today", "YouTube is allowed today" | You switched it by hand. |
| "Total time: … left." | Only if you set a limit on the total time per day. |
| "Open until …" | When the laptop closes today. "(extra time)" means later than the rules say. `24:00` is midnight. |
| "The laptop is closed now." | Outside the allowed hours, or a bedtime or a break is on. **School time** and **Free time** open it at any time, [until when](#switch-a-routine) depends on "until". In the evening **Keep open** does it too. |
| "Today's total time is used up." | No button adds any. [Give more total time](../operate/today.md#more-total-time-today) with your agent or the command line. |

The laptop writes these figures once a minute, and again right after extra time from a button. When they are older than three minutes, they are not shown: [Figures or game buttons are missing](troubleshoot.md#figures-or-game-buttons-are-missing).

Without the dashboard, ask your agent, or run this on the laptop, for example over SSH:

```bash
sudo timekpra --getuserinfo kid
```

`ACTUAL_PLAYTIME_LEFT_DAY` is the game time left today, in seconds: 1800 is half an hour.

## What the dashboard cannot do

| You want to… | Where |
|---|---|
| Take back some game minutes | Not possible. You can only [stop games for the day](#no-games-today). |
| Give more than 120 minutes of games in a day | [More game time today](../operate/today.md#more-game-time-today), with your agent or a command |
| Give more time when the daily total is used up | [More total time today](../operate/today.md#more-total-time-today) |
| Get a notification when something happens | Not built, neither here nor in the app. |
| Plan a bedtime or another routine for later today | Not possible: a button acts now. See [An earlier bedtime tonight](../operate/today.md#an-earlier-bedtime-tonight). |
| Switch a routine for tomorrow | Not possible. The buttons are for today only. |
| Change the timetable, holidays, allowed hours, game budgets or blocked sites | Your agent, with [these recipes](../operate/configure-from-intent.md) |
| See screenshots | Not on the page: no address of the dashboard serves them. |

Why the page stops there: [the parent can act on today](../design/decisions.md#2026-12-23--the-parent-can-act-on-today-without-an-agent) and [extra time for today](../design/decisions.md#2026-12-23--extra-time-for-today-from-the-dashboard-and-the-app).
