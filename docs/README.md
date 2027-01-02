# familymon documentation

Find your task below and follow the link. Familymon is parental control for a child's Linux laptop; the [project page](../README.md) says what it is and who it is for.

- [I am the parent: I want to…](#i-am-the-parent-i-want-to)
- [I am an AI agent acting for a parent](#i-am-an-ai-agent-acting-for-a-parent)
- [I want to understand or change the code](#i-want-to-understand-or-change-the-code)
- [Placeholders in these pages](#placeholders-in-these-pages)

## I am the parent: I want to…

You can do everything here yourself, or say it to your AI agent in your own words.

### The dashboard

- [Open the dashboard on my phone or computer](dashboard/README.md#open-it) - the address, the login, and where it does not work
- [Set the dashboard up](dashboard/setup.md#recommended-setup-home-network-port-443-https) - home network, port 443, HTTPS, first password
- [Turn on HTTPS](dashboard/setup.md#recommended-setup-home-network-port-443-https) - so that the password is encrypted on its way
- [Put the dashboard on port 443](dashboard/setup.md#recommended-setup-home-network-port-443-https) - on a high port such as 8765 there are no buttons
- [Stop the browser's certificate warning](dashboard/certificate.md) - "Your connection is not private": trust the certificate in Chrome, Brave or Firefox
- [Deal with the certificate warning in a browser on a phone or tablet](dashboard/certificate.md#phones-and-tablets) - what is possible there and what is not
- [Change the dashboard password](dashboard/setup.md#change-the-password) - also when the child may know it
- [See what happened today or on another day](dashboard/README.md#read-the-day) - time by category, conflicts, timeline
- [Know if it is recording right now](dashboard/README.md#is-it-recording) - "OK", "stale", "DOWN", "Not logged in", and what a red line or box means

### The app on my phone

- [See what the Android app does](../android/README.md) - several laptops in one place, at home, with no certificate warning
- [Put it on my phone](../android/README.md#put-it-on-a-phone), or [on a second one](../android/README.md#a-second-phone)
- [Use the dashboard away from home](reference/relay.md) with a relay of the parent's choice
- [Add a laptop](../android/README.md#pair-a-laptop) - and [compare the phone code](dashboard/certificate.md#phones-and-tablets)
- [Update the app](../android/README.md#update-the-app), or [remove it](../android/README.md#remove-it)
- [Know what to do when the phone is lost](../android/README.md#a-phone-is-lost)
- [Understand a message of the app](../android/README.md#what-the-app-says-when-something-is-wrong)

### Today

The buttons are on the dashboard and [in the app](../android/README.md).

- [Start school time right now](dashboard/README.md#switch-a-routine) - with a button; [or without the dashboard](operate/today.md#school-time-free-time-or-bedtime-now)
- [Let the child play, there are no lessons today](dashboard/README.md#switch-a-routine) - the "Free time" button; it adds no game time
- [Give one more hour tonight](operate/today.md#one-more-hour-tonight) - the "Keep open" button: a later closing time, for today only
- [Give more minutes of games](operate/today.md#more-game-time-today) - with a button, for today only
- [Give more time when the daily limit is used up](operate/today.md#more-total-time-today) - for today only
- [Have the child take a break from the screen](operate/today.md#a-break-from-the-screen) - half an hour or until a time you choose, with a button
- [Send the child to bed earlier tonight](operate/today.md#an-earlier-bedtime-tonight) - what to do at bedtime, and what to do when you decide in the afternoon
- [See how much game time is left](dashboard/README.md#game-time-left) - on the dashboard, with the total time and the closing time
- [Know what cannot be changed for one day](operate/today.md#what-cannot-be-changed-for-one-day)
- [Hold free time until the to-do list is done](operate/today.md#approve-the-to-do-list) - chores, or a week or a theme of questions in the study app

### Rules

- [Set bedtime and the hours the laptop may be used](operate/configure-from-intent.md#bedtime-and-allowed-hours)
- [Set how long games may be played](operate/configure-from-intent.md#game-time-budgets) - per day; [browser games too](operate/configure-from-intent.md#count-browser-games-as-game-time)
- [Say whether an unknown program is a game](operate/configure-from-intent.md#name-an-unknown-program) - when the dashboard asks about a "New program"
- [Block chat, social media and games during lessons](operate/configure-from-intent.md#block-chat-social-media-and-games-during-lessons) - or [only warn](operate/configure-from-intent.md#warn-but-do-not-block)
- [Block a site](operate/configure-from-intent.md#block-or-allow-a-site) - and when a block applies
- [Allow a site](operate/configure-from-intent.md#block-or-allow-a-site) - keep it open while others are blocked
- [Block an app](operate/configure-from-intent.md#close-an-app-during-lessons) - close it during lessons
- [Enter the timetable](operate/configure-from-intent.md#timetable-from-a-pdf-or-screenshot) - from a PDF or a screenshot; [from Kings InterHigh](operate/configure-from-intent.md#import-a-kings-interhigh-timetable), again each term
- [Add self-study time](operate/configure-from-intent.md#self-study-blocks), or [leave out a subject the child does not attend](operate/configure-from-intent.md#a-subject-the-kid-does-not-attend)
- [Enter next week's holidays](operate/configure-from-intent.md#school-holidays-and-breaks) - school breaks, with their own game time if you like
- [Give the child private time in the evening](operate/configure-from-intent.md#private-evening-time) - no pictures, no titles on the dashboard
- [Change how an app or site is counted](reference/config.md#8-domains_starteryaml-title_brandsyaml-and-app_categoriesyaml) - for example a chat program used for homework, or a tutor's meeting room
- [Black out another chat in the pictures](reference/config.md#6-messaging_appsyaml-privacy-contract) - only listed apps and sites are blacked out
- [Keep the pictures for a shorter or longer time](reference/config.md#39-retention) - 90 days by default

### Problems

- [The dashboard does not open](dashboard/troubleshoot.md#the-page-does-not-open)
- [The browser says the connection is not private](dashboard/troubleshoot.md#the-browser-says-the-connection-is-not-private)
- [The password is refused](dashboard/troubleshoot.md#the-password-is-refused), or there were [too many wrong passwords](dashboard/troubleshoot.md#too-many-wrong-passwords)
- [The dashboard has no buttons](dashboard/troubleshoot.md#there-are-no-buttons)
- [A button did nothing](dashboard/troubleshoot.md#the-laptop-did-not-pick-the-request-up), [the page says "Not switched" or "Not given"](dashboard/troubleshoot.md#the-page-says-not-switched), or [the page shows an old state](dashboard/troubleshoot.md#the-page-shows-an-old-state)
- [The child was locked or logged out, and I want to know why](operate/troubleshoot.md#the-kid-was-locked-or-logged-out)
- [Games are played but the game time does not go down](operate/troubleshoot.md#game-time-is-not-counted)
- [Something else is wrong](operate/troubleshoot.md) - all symptoms, written for the agent

### Looking after it

- [Tell my child what they will see, and what is recorded](what-your-child-sees.md) - to read together
- [Know what the child can get around](what-your-child-sees.md#what-the-child-can-get-around)
- [Install familymon](operate/install.md) - written for the agent
- [Update familymon](operate/install.md#update-familymon)
- [Remove familymon](operate/install.md#11-uninstall-or-roll-back) - uninstall, and what stays behind
- [Connect my AI agent](reference/mcp.md#2-setup-on-the-laptop) - so that it can work on the laptop over SSH
- [Undo a change](operate/verify-and-health.md#8-undo-reference)
- [Check that everything is healthy](operate/verify-and-health.md#2-familymonctl-health)
- [Renew the certificate](dashboard/certificate.md#renew-the-certificate)

## I am an AI agent acting for a parent

Start with [AGENTS.md](../AGENTS.md): it has the rules that are never optional.

- [Turn the parent's wish into configuration](operate/configure-from-intent.md) - questions to ask, which key to change, recipes
- [Change something for today only](operate/today.md) - grants and routines
- [Read the dashboard from a program](reference/dashboard-api.md) - the API that the app uses
- [Set up HTTPS, the port or the password of the dashboard](dashboard/setup.md), or [stop the certificate warning](dashboard/certificate.md)
- [Install](operate/install.md), and [connect over MCP](reference/mcp.md)
- [Verify a change and read the health report](operate/verify-and-health.md)
- [Find the cause of a problem](operate/troubleshoot.md), or of a [dashboard problem](dashboard/troubleshoot.md)
- Look up exact names: [commands](reference/cli.md), [configuration keys](reference/config.md), [files, units, database and events](reference/files-and-units.md), [MCP tools](reference/mcp.md#4-tools)
- [Understand the model](concepts.md) - categories, schedule, who enforces what, what is recorded

## I want to understand or change the code

- [How the parts fit together](concepts.md) - read this first
- [Code layout and data flow](develop/architecture.md)
- [The dashboard's API](reference/dashboard-api.md) - the contract with the app
- [Build the Android app](../android/README.md#put-it-on-a-phone), and [test it](../android/README.md#test), or [use its modules in another app](../android/README.md#use-the-modules-in-another-app)
- [Add a category](develop/architecture.md#add-a-category)
- [Why the child can't switch it off](develop/tamper-resistance.md) - read it before you touch capture, units, state or permissions
- [Run the tests](develop/testing-and-shipping.md#running-tests)
- [Try a package on a test laptop](develop/test-vm.md): a virtual Kubuntu laptop with a real KDE session
- [Build the package](develop/testing-and-shipping.md#building-the-deb) and [publish a release](develop/testing-and-shipping.md#publishing-to-an-apt-repo)
- [Goals and principles](design/goals.md)
- [Decision log](design/decisions.md) - what was decided, why, and what was rejected
- [Contribute](../CONTRIBUTING.md), or [report a security problem](../SECURITY.md)
- [The original plan](PLAN.md) - history; parts of it are superseded, and the decision log says which

## Placeholders in these pages

The examples use invented names. Put your own in their place:

| In the examples | Means |
|---|---|
| `kid` | the child's account on the laptop, the one that is monitored |
| `parent` | your own account on that laptop, with administrator rights (`sudo`) |
| `kid-laptop` | the name of the child's laptop in your network |
| `192.0.2.0/24`, for example `192.0.2.10` | an address in your home network |
| `Europe/Berlin` | your timezone |

Unless a page says otherwise, commands run on the child's laptop, from your account. From your own computer you get there with `ssh parent@kid-laptop`.
