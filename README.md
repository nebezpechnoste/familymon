<img src="familymon/dashboard/logo.svg" alt="" width="72" height="72">

# familymon

[![tests](https://github.com/nebezpechnoste/familymon/actions/workflows/tests.yml/badge.svg)](https://github.com/nebezpechnoste/familymon/actions/workflows/tests.yml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/nebezpechnoste/familymon/actions/workflows/tests.yml)
[![CodeQL](https://github.com/nebezpechnoste/familymon/actions/workflows/github-code-scanning/codeql/badge.svg)](https://github.com/nebezpechnoste/familymon/actions/workflows/github-code-scanning/codeql)
[![CodeRabbit reviews](https://img.shields.io/coderabbit/prs/github/nebezpechnoste/familymon?label=CodeRabbit%20reviews&labelColor=171717&color=FF570A)](https://coderabbit.ai)
[![license](https://img.shields.io/github/license/nebezpechnoste/familymon?color=blue)](LICENSE)
[![python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fnebezpechnoste%2Ffamilymon%2Fmain%2Fpyproject.toml&logo=python&logoColor=white)](pyproject.toml)
[![last commit](https://img.shields.io/github/last-commit/nebezpechnoste/familymon?color=informational)](https://github.com/nebezpechnoste/familymon/commits/main)

[![KDE Plasma 6 on Wayland](https://img.shields.io/badge/KDE_Plasma_6-Wayland-1d99f3?logo=kde&logoColor=white)](docs/concepts.md)
[![Ubuntu .deb](https://img.shields.io/badge/Ubuntu_26.04-.deb-E95420?logo=ubuntu&logoColor=white)](docs/operate/install.md)
[![timekpr-next](https://img.shields.io/badge/enforcement-timekpr--next-555?logo=linux&logoColor=white)](https://launchpad.net/timekpr-next)
[![Chrome extension](https://img.shields.io/badge/Chrome_extension-MV3%2C_force--installed-4285F4?logo=googlechrome&logoColor=white)](familymon/chrome_extension)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)

[![privacy](https://img.shields.io/badge/privacy-local_first-2ea44f)](docs/design/goals.md)
[![AI agent](https://img.shields.io/badge/operated_by-your_AI_agent_(AGENTS.md)-D97757?logo=anthropic&logoColor=white)](AGENTS.md)

Parental-control software for a child's Linux laptop (KDE Plasma 6 on Wayland). It records what is on screen, classifies the activity on the device, compares it with the school timetable, and enforces time, game and lesson-time limits. It works without a cloud account. The optional relay and who can see what are covered under [Privacy](#privacy).

Familymon has no settings UI. An AI agent acting for the parent (for example Claude Code) is the interface: the parent says what they want, in words or by pasting a timetable, and the agent turns that into configuration, previews it, applies it, verifies it and explains it back. For the day itself the parent needs no agent: the dashboard shows what happened and has buttons for school time, free time, bedtime, a break and extra time ([how to use it](docs/dashboard/README.md)). An [Android app](android/README.md) does the same from a phone. If you are that agent, start at [`AGENTS.md`](AGENTS.md).

## Documentation

**[docs/README.md](docs/README.md) is the index: it lists the tasks in plain words and links to the exact place.** The most common ones:

- [Open the dashboard](docs/dashboard/README.md#open-it) and [switch school time, free time, bedtime or a break on](docs/dashboard/README.md#switch-a-routine)
- [Stop the browser's certificate warning](docs/dashboard/certificate.md) ("Your connection is not private")
- [Give one more hour tonight](docs/operate/today.md#one-more-hour-tonight), or [more game time today](docs/operate/today.md#more-game-time-today)
- [Put the app on your Android phone](android/README.md#put-it-on-a-phone) and [pair a laptop](android/README.md#pair-a-laptop)
- [Read what your child sees, and what is recorded](docs/what-your-child-sees.md)
- [Install familymon](docs/operate/install.md), or [update it](docs/operate/install.md#update-familymon)

## Who it is for

Parents supervising their own minor children, **openly**. The child knows the laptop is monitored and knows what is recorded. Familymon is not for covert monitoring of anyone: not partners, not employees, not adults, not children who haven't been told. Monitoring another adult's device without their knowledge is abuse and, in most places, a crime. Changes that hide the monitoring from the monitored person will not be accepted. The goals and principles are in [docs/design/goals.md](docs/design/goals.md).

## What it does

- **Captures** the window list and a screenshot every 60 s, keeping a screenshot only when it differs from the recent ones. No screenshot while the screen is locked or the session is in the background.
- **Redacts the chats it knows before anything is stored.** The windows of the apps and sites listed in `messaging_apps.yaml` (native apps by window class, web chats by page title) are blacked out of the screenshot using the window manager's geometry, never by looking at pixels. If such a window can't be mapped safely, the whole screenshot is dropped. Web chats are recognised by the tab's title only, so some are missed ([what is and is not covered](docs/concepts.md#82-messaging-redaction)). Windows on other virtual desktops count as not on screen, like minimized ones.
- **Classifies** each capture locally with cheap heuristics: application categories from desktop files, domain categories from a bundled list, brand keywords in browser titles. One primary category per capture, chosen by a priority rule over all visible windows (a focused chat can't hide a visible game), plus the full set of categories present.
- **Knows the school timetable.** Imports the weekly schedule (Kings InterHigh student-portal JSON is the supported format), merges parent extras (subjects to ignore, custom blocks, holidays), and flags distraction during lessons: games, social media, messaging, and streaming video from known platforms. Plain browsing is not flagged, because lessons run in the browser.
- **Lets the parent override the day.** School time, free time, bedtime or a break from the screen can be switched on at any moment, over the schedule, from the CLI, the MCP tools or buttons on the dashboard and in the app (from another device, with the dashboard on a port below 1024), and ends by itself.
- **Gives extra time for today** from the same places: more minutes of games, or a later closing time ([how](docs/dashboard/README.md#extra-time-today)). Or [no games at all today](docs/operate/today.md#no-games-today), with everything else open.
- **Blocks or allows YouTube for today** from the same places, also in school time ([how](docs/operate/today.md#youtube-today)).
- **Has an Android app for the parent** ([android/](android/README.md)). At home, over your own network, it shows and switches several children's laptops in one place, with no server in between.
- **Shows** a per-day timeline, the lesson conflicts and capture health on a LAN dashboard, and pops desktop notifications when a block starts and when a distraction is seen during a lesson.
- **Enforces** through [timekpr-next](https://github.com/polesapart/timekpr-next): allowed hours, daily budgets, and game budgets for games detected from the installed Steam library plus a parent list. A policy file is reconciled every hour, with a guard that refuses to cut a live session; one-off grants extend a day without being reverted; browser-game minutes, which timekpr can't see, are charged to the same budget.
- **Blocks during lessons** with Chrome's managed policy: a URL blocklist by category, a force-installed extension that moves tabs already open on blocked sites to a "blocked" page, private windows off. Other browsers and listed apps are closed while a lesson runs.
- **Resists tampering.** Everything that stores, decides or enforces runs as root with state the child can't read; the dashboard has an unprivileged account of its own. The only familymon code under the child's account is a short-lived capture helper, once per tick, and the lesson-block extension in Chrome, which Chrome's managed policy installs and the child can't remove. When the child stops that helper, the dashboard shows it. What they can still do, and what of it does not show, is in [What the child can get around](docs/what-your-child-sees.md#what-the-child-can-get-around).
- **Operable by the parent's AI agent as MCP tools.** The same operator surface (status, health, policy get/validate/set, enforce plan/apply, grants and more) is available as typed MCP tools over SSH (`familymonctl mcp`, stdio, nothing listens on the network), with per-tool permissions. See [docs/reference/mcp.md](docs/reference/mcp.md).
- **Checks itself.** A root heartbeat knows whether the child is logged in; `familymonctl health` audits the data, including a hard privacy check; a damaged database recovers itself when opened.

## Privacy

What the code does:

- Screenshots never leave the laptop. The parent can read titles, app names and classifications on the dashboard, in the Android app, with the CLI over SSH or through MCP into their AI agent, which may pass them on to its model provider.
- A [relay of the parent's choice](docs/reference/relay.md) can connect the app to the dashboard away from home. If the parent connects a laptop to a relay, that server can read a small day report with activity totals, limits, faults and tasks. The app's timeline and button presses stay inside its own encrypted connection to the laptop. The server's own page gets them only after [a separate yes](docs/reference/relay.md#the-servers-own-page-for-parents).
- Chats are blacked out at capture time, but only for the apps and sites listed in `messaging_apps.yaml`. As shipped that is the common chat apps, two mail programs and, in a browser, WhatsApp Web, Discord, Messenger (not verified) and Telegram Web, as far as the tab's title gives them away. A Telegram Web tab that shows only the chat's name, a chat inside Facebook, webmail, any other web chat, a chat program that is not on the list and a message in a desktop notification are captured like everything else ([details](docs/concepts.md#82-messaging-redaction)). The parent can add to the list. `familymonctl health` fails if a screenshot with a listed chat on screen reaches disk unredacted; it cannot notice a chat that the list misses.
- Screenshots are deleted after 90 days by a daily job (`retention.screenshots_days` in `policy.yaml`; `0` keeps them). Capture rows and classifications stay, so the timeline keeps its history without the images.
- Personal time: from an evening hour the parent picks (`personal_time` in `policy.yaml`) until the bedtime lock, no screenshots are taken and the dashboard shows only categories and durations, no app names or titles. Game time still counts.
- Window titles of everything on screen are recorded; they are the classification signal. They live in a database that only root and the unprivileged dashboard account can open; the dashboard opens it read-only. Logs carry capture ids, states and errors.
- The dashboard binds to localhost unless configured otherwise, uses HTTP basic auth (the buttons need a LAN or VPN bind), and serves HTTPS with a self-signed certificate if told to (`FAMILYMON_DASH_TLS=on`): expose it on a trusted LAN or over a VPN such as Tailscale, never on the internet.

What the host should do: encrypt the disk; keep swap off or encrypted, because screenshot bytes pass through memory; exclude `/var/lib/familymon/screenshots` from backups.

## Requirements

- A Linux laptop with systemd and KDE Plasma 6 on Wayland. The capture uses KWin's scripting interface and Spectacle. Developed and used on Ubuntu; shipped as a `.deb`.
- Python 3.14 or newer (the package bundles its own environment).
- timekpr-next for time and game enforcement; Google Chrome for lesson-time blocking.
- For the app, optional: a phone with Android 8 or newer in the same network.
- The child uses a standard account without sudo, and the firmware and boot loader are password-protected. Familymon does not defend against root or physical access.

## Install and operate

[Build the package](docs/develop/testing-and-shipping.md#building-the-deb) on another machine (`scripts/build-deb.sh`), publish it to a flat apt repo (`scripts/publish-deb.sh`), install it on the child's laptop, write `/var/lib/familymon/policy.yaml` from the shipped example, and import the timetable. The step-by-step guide is [docs/operate/install.md](docs/operate/install.md). From there, configuration is a conversation with the agent: [docs/operate/configure-from-intent.md](docs/operate/configure-from-intent.md).

## Status and known gaps

Familymon is in daily use in one household. Gaps, deliberate for now:

- Only chats that the list in `messaging_apps.yaml` recognises are blacked out. In a browser it goes by the tab's title, which [misses some chats](docs/concepts.md#82-messaging-redaction). Filtering by address is planned, not built.
- Only Chrome is governed during lessons; other browsers are closed, not filtered. There is no DNS layer, so what non-browser apps do on the network is timekpr's business (process budgets), not familymon's.
- The lesson rule flags known entertainment video and allows everything else. The planned inversion (allow only class platforms during lessons) is not built.
- Classification is heuristic only. The OCR, keyword and local vision-model stages of the original plan are still planned, not built; their dependencies are not shipped until they are.
- The live lesson warning only sees captures that the 5-minute classification pass has labelled, so a short distraction can escape the warning. It still shows in the timeline.
- The dashboard's HTTPS is off by default and uses a self-signed certificate. [Computers can be told to trust it](docs/dashboard/certificate.md); [browsers on phones keep warning](docs/dashboard/certificate.md#phones-and-tablets), the app does not.

To do for the app:

- Notifications, "distraction in a lesson" first, above all for YouTube and the like. There are none yet.
- Use away from home. It works only in the home network.
- Pairing by QR code. Today you type the address and compare a code.

## Contributing and security

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Report security issues privately as described in [`SECURITY.md`](SECURITY.md); that includes any way for the monitored user to disable or evade enforcement without the parent noticing.

## License

GPL-3.0-or-later. See [`LICENSE`](LICENSE).
