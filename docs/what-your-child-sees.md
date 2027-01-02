# What your child sees, and what is recorded

This page is for you as the parent, and you can read it together with your child. Familymon does not hide: tell your child about it before you install it, and again when you change something that matters. You decide the rules.

## What the child sees

These messages pop up on the child's screen, under the name "familymon":

| When | What it says, for example |
|---|---|
| A timetable entry begins, if you asked for a reminder | "Maths: 09:00–09:45, time for Maths" |
| A game, chat, social media or a known video site is seen during a lesson | "Maths, lesson in progress: A game seen at 09:12 during Maths (until 09:45). This is logged." At most every five minutes for the same kind. |
| Another browser or a listed app is closed during a lesson | "Firefox isn't available during Maths (until 09:45). Use Chrome for lessons." |
| You switch school time or free time on by hand | "Switched on by your parent until 18:00." When you stop it, a message says so too. If the laptop then closes, it says when: "The laptop closes at 22:23. Save your work now." |
| You switch bedtime or a break on by hand | "The laptop locks at 20:03 … Save your work now." This is two to three minutes ahead. When you end it early, a message says so too. |
| You give more game time with a button | "30 more minutes of games today." |
| You switch games off for the day | "Your parent switched games off for the rest of the day. They close at 16:07. Save your game now." When you allow them again, a message says so too. |
| You block or allow YouTube for the day | "Your parent blocked YouTube for the rest of the day.", or "allowed". When you go back to the usual rules, a message says so too. |
| You keep the laptop open longer with a button | "The laptop is open until 22:00 today." |
| An app is closed because the to-do list is not approved, if you use the list | "Firefox isn't available until everything on it is approved. You find it in the menu: My to-do list." |
| You approve a task or send it back, or a task from the study app is approved by itself | "Approved: Dishwasher. 2 left on your to-do list for today.", or "Not done yet. Please have another look: Dishwasher" |
| Private evening time begins, if you set one | Until when no pictures are taken, and that game time still counts. |

An app that is closed gets three seconds to finish. Work that was not saved in it is lost.

In Chrome, while the school block is up:

- A tab that is open on a blocked site changes to a page that says "… isn't available right now" and until when. After the block, Back returns to the site.
- A blocked site that is opened new shows Chrome's own page for blocked sites.
- Private windows (Incognito) and guest windows are off, unless you changed that.
- The extension "familymon lesson block" is in Chrome's list of extensions at all times. It cannot be removed there.

During a break the laptop shows the lock screen. The child can enter the password, but it locks again within seconds until the break is over. No message says that a break has run out by itself.

When the normal bedtime comes or the time is used up, the laptop locks, or does what you chose instead. Familymon sends no message of its own for that; the program that keeps the hours, timekpr-next, has its own.

There is **no sign at the moment a picture is taken**. The child cannot open the dashboard without the password, and cannot see the records. If you want, look at a day together.

### The child's to-do list

"My to-do list" in the start menu opens a small page in Chrome with today's tasks: not done yet, waiting for a parent, or approved. The page is there also when you do not use the [to-do list](reference/cli.md#todo); then it says that nothing is on it.

"Done" beside a task asks you to have a look. It opens nothing. The dashboard and the app then show "says it is done"; no message is sent to you. School time ends when everything is approved.

A task from the study app, such as "Finish Week 3" or "Finish: Ratio", shows how far the child is ("10 of 28 questions, as of 14:05") and a link to the questions. It has no "Done" button until all questions are answered, because the study app says when they are. Such a task is approved by itself when enough answers are right, and the page says so and how many percent that is. If you chose to look first, it says nothing about it, and the task waits for you. If everything is answered and that share was not reached, the page says that too, and to ask you. Doing a theme again does not change the share, because the study app has shown the solutions by then. The page does not show how many were right; you see it on the dashboard.

The page needs no password, so anybody at the laptop, a brother or sister too, can see the tasks and press "Done". Look before you approve. It cannot be opened from another device, and it never asks for a password: if it does, it is a fake.

## What is recorded

Once a minute, while the child is logged in:

- **Every open window:** the name of the app, the window title, and where it is on the screen, also when it is minimized. A title can say a lot: the name of a video, the subject of an email, or, if a chat app puts it there, the name of a contact.
- **A picture of the whole screen,** but only when it looks different from the last ones. None is taken while the screen is locked. Chats on the list below are blacked out first.
- **What kind of activity it was,** worked out on the laptop from titles and app names: school, games, video, chat and so on. It can be wrong.
- **The file of each program with a window,** and, if nobody installed it on the laptop and familymon does not know it, how long it was on screen.

**Tell your child this too:** if you use a program that familymon does not know, your parents see its name and are asked what it is. Until they answer, nothing happens to it. If they say that it is a game, it counts as game time and is closed in school time. No message on the laptop says any of this. In [private evening time](operate/configure-from-intent.md#private-evening-time) the minutes count, but your parents see no name.

It also keeps a record of what familymon did: sites blocked, apps closed, extra time given, routines switched on by hand, and recordings that failed. Tasks on the to-do list that were marked as done, approved or sent back are recorded too. For a task from the study app that includes how many questions were answered and how many were right, not the questions or the answers.

A parent can also see the day and switch routines on this laptop from elsewhere by [setting up a relay](reference/relay.md). The app's connection to the laptop protects what they say to each other. While connected, the laptop also sends the relay server a report it can read and keep. It shows today's activity minutes by kind, what rules are in force, game and closing times, whether recording is working, task titles and states, and how many distractions there were in lessons and for how long in all. It sends no pictures, window titles, page addresses, program names or timeline.

The parent can also allow [the server's own page](reference/relay.md#the-servers-own-page-for-parents). Then that server can read what the dashboard shows, including window titles and the timeline of each day, and press the same buttons. It gets no screenshots. This is off unless the parent switched it on.

**Who can see it.** The dashboard, and the [app](../android/README.md) on a parent's phone, show times, app names and titles, never the pictures. The pictures can be opened only by somebody with administrator rights on the laptop. They never leave it. If you use an AI agent, it can read titles and app names, and may pass them on to the company that runs its model.

**For how long.** Pictures are deleted after 90 days, or [after the time you set](reference/config.md#39-retention). Titles, app names and activities are kept.

## What is not recorded

- **What is written in the chats on the list.** Their windows are black in every picture. If familymon cannot tell exactly where such a window is, it keeps no picture at all. The list as shipped: Telegram, Discord, Signal, Element, WhatsApp, Messenger, Skype and Viber as apps, the mail programs Thunderbird and Betterbird, and in a browser WhatsApp Web, Discord, Messenger (not verified) and Telegram Web, as far as the title of the tab gives them away.
- **What is typed, said or filmed.** Familymon does not record keys, the microphone or the camera.
- **Pictures during private evening time,** if you set one. The dashboard then shows only the kind of activity and how long. Titles are still stored, because game time is counted from them.
- **Phones, other computers and other accounts on the laptop.**

**Other chats are in the pictures.** Familymon knows a chat in a browser only by the title of its tab. It misses Telegram Web when the title is just the name of the chat, a chat inside Facebook's own pages, mail in a browser, and every site that is not on the list. The same goes for every installed program that is not on the list, for example Slack, or the chat in Steam or inside a game. A message that pops up as a desktop notification is not blacked out either. Say this to your child plainly. More chats can be put on the list: [how the blackout works](concepts.md#82-messaging-redaction), [how to add one](reference/config.md#6-messaging_appsyaml-privacy-contract).

## What the child can get around

With a normal account, without administrator rights, the child cannot stop familymon, change its rules, read or delete its records, or move the clock. Some things remain:

| The child can… | Do you notice? |
|---|---|
| Disturb the recording, for example by stopping its helper program every minute | Yes: a red line on the dashboard, and "stale" or "DOWN" |
| Log out or lock the screen | Yes, but it is normal: "Not logged in", or `idle` |
| Pretend that the screen is locked, or hide a window from the taskbar | Yes: a red line on the dashboard. Both are recorded anyway |
| Turn off familymon's messages in the desktop settings | **No.** Blocking goes on, the child just gets no warning |
| Log in on a text screen without a desktop | Nothing is recorded there |
| Watch video during a lesson | Yes, known video sites are listed as a conflict. They are not blocked unless you add them |
| Use a game from the internet that familymon does not know | Yes: after five minutes in a day the dashboard and the app [ask you what it is](dashboard/README.md#new-program). Not when it runs inside an installed program, such as an emulator |
| Use a site that familymon does not recognise | Only from the title in the timeline |
| Use a phone or another computer | No |
| Press the dashboard's buttons from another device, if they know the password, and so give themselves extra time | Yes: "Switched on by hand" or "extra" time on the dashboard. [Change the password](dashboard/setup.md#change-the-password) |

Outside the school block no site is blocked and every browser may be used. The one exception is a day on which you [switch games off](operate/today.md#no-games-today): then the listed game sites and private windows are blocked in Chrome. Allowed hours and game time still hold.

Somebody with administrator rights, or who can start the laptop from a USB stick, can get around everything. Give the child a normal account, and protect the firmware settings with a password.

The full account, with the technical reasons, is in [Tamper resistance](develop/tamper-resistance.md#detection-what-the-child-can-still-do-and-how-it-shows).
