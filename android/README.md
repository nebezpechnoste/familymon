# familymon for Android

See what your children's laptops are doing, and press the dashboard's buttons, from your phone. One app for any number of laptops: each gets a card.

The app talks straight to the [dashboard](../docs/dashboard/README.md) of each laptop over your home network. There is no server in between, no account, no Google services and no analytics. Only for its own updates it looks at GitHub. What it can do is what the [dashboard API](../docs/reference/dashboard-api.md) offers, nothing more.

- **A card per laptop:** what holds now, whether it is recording, game time left, closing time, the to-do list of today, today by category, distractions during lessons, and a [new program](../docs/dashboard/README.md#new-program) that familymon does not know. Read every 10 seconds while the app is open, never in the background.
- **Buttons:** school time, free time, break, bedtime, back to schedule; more game time, no games, YouTube blocked or allowed, and a later closing time for today. Every question names the laptop.
- **To-do list:** the laptop stays in school time until every task of the day is approved. A task that your child says is done stands out. **Approve** it, or **Send back** what is still to do. Send back also undoes an approval. Give [a task in your own words](#add-a-task) or [a task from the study app](#add-study-tasks).
- **Timeline:** any day, as on the dashboard.
- **A laptop that does not answer** says so, and its last known state is greyed. It is never shown as fine.

- [Put it on a phone](#put-it-on-a-phone), [on a second one too](#a-second-phone)
- [Pair a laptop](#pair-a-laptop)
- [Add a task](#add-a-task), [add study tasks](#add-study-tasks)
- [Update the app](#update-the-app), [remove it](#remove-it)
- [A phone is lost](#a-phone-is-lost)
- [What the app says when something is wrong](#what-the-app-says-when-something-is-wrong)
- For developers: [test](#test), [use the modules in another app](#use-the-modules-in-another-app)

## Put it on a phone

The app is not in a store. You build it on your computer and install it by cable. The phone needs Android 8 or later; the computer needs JDK 17 or later and an Android SDK (`ANDROID_HOME`, or `sdk.dir` in `local.properties`) with platform 37.1 and build-tools 36.0.0.

1. **Make a signing key, once.** Android accepts an update only if it is signed with the same key. Keep the key outside the repository, and keep a second copy of it and its password, for example in your password manager: without them you cannot update the installed app.

   ```sh
   keytool -genkeypair -keystore ~/familymon.jks -alias familymon -keyalg RSA -keysize 4096 -validity 10000
   ```

2. **Tell the build about it** with [these settings](#build-settings), and build:

   ```sh
   cd android
   ./gradlew assembleRelease
   ```

   Without a key this makes an unsigned APK, which no phone installs.
3. **Prepare the phone.** In Android's settings, switch on the developer options (tap "Build number" seven times) and in them "USB debugging". Connect the cable, unlock the phone and allow the computer.
4. **Install it.** Name the phone by its serial number, so that it cannot land on another one:

   ```sh
   adb devices
   adb -s SERIAL install --user 0 app/build/outputs/apk/release/app-release.apk
   ```

   `--user 0` is the phone's main profile. Without it the app can also land in another profile, for example one for work.
5. Switch USB debugging off again if you do not need it, and [pair the laptop](#pair-a-laptop).

### A second phone

Install the same APK on it and pair it there. Each phone keeps its own list of laptops. All phones use the same login of the dashboard:

- The buttons do the same on each, and familymon does not show who pressed. Only the dashboard's journal has the address of the phone.
- The 120 minutes of extra games a day are for all phones and the dashboard together.

### Build settings

Set them as Gradle properties in `~/.gradle/gradle.properties`, or as environment variables:

| Gradle property | Environment | Default |
|---|---|---|
| `familymon.keystore` | `FAMILYMON_KEYSTORE` | none: unsigned. Give the full path. |
| `familymon.keystorePassword` | `FAMILYMON_KEYSTOREPASSWORD` | |
| `familymon.keyAlias` | `FAMILYMON_KEYALIAS` | `familymon` |
| `familymon.keyPassword` | `FAMILYMON_KEYPASSWORD` | the keystore password |
| `familymon.versionCode`, `familymon.versionName` | `FAMILYMON_VERSIONCODE`, `FAMILYMON_VERSIONNAME` | `1`, `0.1` |
| `familymon.updateUrl` | `FAMILYMON_UPDATEURL` | none: the app looks for no updates |
| `familymon.applicationId` | `FAMILYMON_APPLICATIONID` | `io.github.nebezpechnoste.familymon` |

## Pair a laptop

You need the dashboard set up [on port 443 with HTTPS and a password](../docs/dashboard/setup.md), the laptop switched on and awake, and the phone in the same network.

1. **Add a laptop:** a name for it, and the address you use in the browser, for example `192.0.2.10`.
2. On Android 17 and later, press **Allow access** and then allow what Android asks. Its question speaks of "nearby devices"; it means your home network.
3. Press **Connect** and **compare the code** the app shows with the phone code at the foot of the dashboard page, opened on your own computer, or with `sudo familymonctl dashboard-cert` on the laptop. If they differ, stop: something else answers at that address. Your password has not been sent yet.
4. Enter the user name and password of the dashboard, and press **Log in and save**.

When the laptop's address or the password changes, press **Change** on its card; pairing stays. When the laptop gets a new key (`dashboard-cert --new-key`), the app refuses to talk to it until you pair again.

## Add a task

1. On the laptop's card, press **Add a task**, even when the list is empty.
2. Write one line, for example "Empty the dishwasher". Choose once, every day, weekdays, weekends or particular days, and start today, tomorrow or on a date you enter.
3. Press **Preview**. It says whether the task counts today and when it first counts. A day that has opened stays open. When the task counts, the laptop stays in school time until you approve it. The preview also says if the list is switched off.
4. Press **Add**. The card says what happened. When due, the task appears on the child's list.

Press **Take off** by any unfinished task, including one under **On other days**. The app asks first. Earlier days keep it, and if it was the last task that counts today, the day may open. Older laptops have neither of these buttons.

## Add study tasks

A [study task](../docs/reference/cli.md#study-tasks) is a week or a theme of questions in the study app, such as "Finish Week 3".

1. Press **Add study tasks** under the to-do list. The laptop asks the study app how far your child is. That takes a few seconds, at most a minute.
2. Tick whole weeks, or press **Themes** and tick single ones, at most ten at once. A week becomes one task, and so does each single theme. What cannot be ticked says why, for example "already on the list".
3. Under the weeks, choose what happens when a task is finished: it is approved by itself, or you look first.
4. Press **Next**. You see what would be added, how many questions are left, and whether it counts today or from tomorrow. Nothing is added yet.
5. Press **Add**. The laptop's card says whether it worked.

**Take one off again:** the same screen lists the unfinished study tasks under "On the list already". Press **Take off** (**Remove** on an older laptop) and confirm.

There is no such button when the study app is not set up on the laptop, or when its familymon is too old for it. Your child gets no notification; the task appears on their list.

## Update the app

The app updates itself, without a cable. When you open it, it looks for a newer version, at most every six hours; **Check for updates** at the foot of the list looks at once. When there is one, a box at the top says so:

1. Press **Update**.
2. The first time, Android says that familymon may not install apps yet. Press **Settings**, allow it, go back, and press **Update** again.
3. If you left the app and nothing seems to happen, press **Update** again.
4. The app may close for a moment. The paired laptops stay.

Nothing is installed before you press **Update**. The app gets the file from this project's [releases](https://github.com/nebezpechnoste/familymon/releases) on GitHub, so for this the phone needs the internet. Android refuses a file that is signed with another key or is older than the installed app.

An app installed before this existed has no such box: install the `familymon-N.apk` of the latest [release](https://github.com/nebezpechnoste/familymon/releases) by cable once more, with `adb -s SERIAL install -r --user 0 familymon-N.apk`. An APK that you build yourself without `familymon.updateUrl` looks for no updates. An update of familymon on the laptop needs no new app, unless the app says that it is too old.

### Publish an update

For the maintainer, from a clean and pushed `main`, with the [signing key](#build-settings) in the environment and `gh` logged in:

```sh
scripts/release-app.sh build      # tests, then dist/app/familymon-N.apk and familymon.json
scripts/release-app.sh publish    # the GitHub release app-N
```

`familymon.json` names the APK and its SHA-256. The app does not install a file that is another one. The version is the number of commits. The app always reads the *latest* release of the repository, so a release of something else must not be marked as latest.

**Your own build** looks nowhere unless you set `familymon.updateUrl` to the address of such a `familymon.json`. The APK's name in it is looked up beside it. Without that, build with a higher `versionCode` and install it by cable:

```sh
FAMILYMON_VERSIONCODE=2 ./gradlew assembleRelease
adb -s SERIAL install -r --user 0 app/build/outputs/apk/release/app-release.apk
```

`INSTALL_FAILED_UPDATE_INCOMPATIBLE` means that the installed app has another signing key. Then you can only uninstall it first and pair again.

## Remove it

**Change**, then **Remove this laptop** takes one laptop off this phone. Uninstalling the app removes all of them. Nothing changes on the laptops: what you switched on goes on until its end.

## A phone is lost

[Change the dashboard password](../docs/dashboard/setup.md#change-the-password) on every laptop that was in the app. The lost phone is then refused at its next request. Enter the new password on the other phones. The laptop's key can stay: it is not on the phone, only its fingerprint is.

## What the app says when something is wrong

| The app says | What to do |
|---|---|
| "Not reachable since …" | The laptop is off, asleep or in another network, or the phone is. The card shows the last known state. If the laptop is on: [the page does not open](../docs/dashboard/troubleshoot.md#the-page-does-not-open). |
| "Nobody answers there" (when you add it) | The same, or the address is wrong, or the dashboard does not use [HTTPS](../docs/dashboard/setup.md#recommended-setup-home-network-port-443-https). |
| "This app may not use your home network" | Press **Open the settings**, then Permissions, Nearby devices, Allow. |
| "Something else answers at this address" | Another device has the address now, or the laptop has a new key. Pair again only if you know why, and compare the code. |
| "The password is refused" | The password was changed. Press **Enter the password**. |
| "Too many wrong passwords" | Wait up to 15 minutes; the app tries again by itself. [More](../docs/dashboard/troubleshoot.md#too-many-wrong-passwords) |
| "Not done: …" | The laptop refused the press. The reason is the same text as on the dashboard: [what it means](../docs/dashboard/troubleshoot.md#the-page-says-not-switched). |
| "Nothing was changed: the laptop did not take the request." | Press again. If it repeats: [the laptop did not pick the request up](../docs/dashboard/troubleshoot.md#the-laptop-did-not-pick-the-request-up). |
| "It is not known whether it worked" | The connection broke off. Look at the card before you press again. |
| "Game time and closing time are not known right now." | [Figures are missing](../docs/dashboard/troubleshoot.md#figures-or-game-buttons-are-missing) |
| "Recording is behind", "Not recording" | [Is it recording?](../docs/dashboard/README.md#is-it-recording) |
| "The study app did not answer", or another reason under "Nothing was changed" | The laptop is fine, but it got no numbers. Is the computer with the study app on? Then press **Look again**. You can still remove study tasks. |
| "These numbers are from …. Look again to add tasks." | The list is too old to add from. Press **Look again**. |
| "The laptop blocks the study app in school time" | A task that keeps the laptop in school time could then not be done there. Ask your agent to allow the study app's address. |
| "The to-do list is switched off on this laptop" | You can add tasks, but the laptop does not wait for them. Ask your agent to switch the list on. |
| "familymon on this laptop is too old for the app" | [Update familymon](../docs/operate/install.md#update-familymon). |
| "The update did not work" | Try again. If it repeats, the phone may be short of space or offline. The installed app is as it was. |
| "This app is too old for the laptop" | [Update the app](#update-the-app). |
| The card, but no buttons | [There are no buttons](../docs/dashboard/troubleshoot.md#there-are-no-buttons) |

## Permissions and safety

| Permission | Why |
|---|---|
| `INTERNET` | Android has no smaller one for opening a connection |
| `ACCESS_LOCAL_NETWORK` | Android 17 and later ask before an app may reach devices at home |
| `REQUEST_INSTALL_PACKAGES`, `UPDATE_PACKAGES_WITHOUT_USER_ACTION` | [Updating itself](#update-the-app), and nothing else: the app names itself as the only thing to install |

- The only address outside your home is GitHub, for updates. It sees that a phone at your internet address looks for this app's updates, and nothing about you or your laptops.
- The app trusts one key per laptop, the one you compared. The name and the expiry date in the certificate do not matter. The password goes only over a connection that has shown this key.
- Addresses, user names, passwords and keys are encrypted with a key in the phone's key store and left out of backups. After moving to a new phone, pair again.
- It stops asking at the first refused password, because ten of them shut the phone out for 15 minutes.
- It never repeats a press by itself. When the answer is lost, it says so and shows what the laptop says now.
- Titles come from the child's screen or the study app and are shown as plain text.
- It never talks to the study app itself. The laptop does, and checks again everything you add.
- Whoever holds your unlocked phone can press the buttons. The app has no lock of its own.

## Test

```sh
./gradlew lintDebug testDebugUnitTest assembleDebug assembleRelease
```

The tests run on the computer, without a phone. To try the app by hand, start two made-up laptops and an emulator. The debug app needs no key of yours. It is installed beside the real one, as `….familymon.debug`. `installDebug` installs on every connected device, so name the one you mean:

```sh
python3 dev/fake_dashboard.py    # user parent, password secret; prints the codes
export ANDROID_SERIAL=emulator-5554
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

In the app their addresses are `10.0.2.2:8441` and `10.0.2.2:8442`. The head of the script says how to make them refuse, hang or break, and the study app slow, silent or old.

The app has three modules. Each has its code in `src/main/kotlin` and its tests in `src/test/kotlin`:

| File | What is in it |
|---|---|
| **`laptops/`** | Everything about the laptops |
| `Model.kt` | The API's data, addresses, small text helpers |
| `Client.kt` | The connection: the key check and the kinds of answers |
| `Away.kt` | The host's ways to a laptop and the socket for TLS over a line |
| `Store.kt` | The encrypted file |
| `AppModel.kt` | When to read, what a press came to, pairing |
| `LaptopsTab.kt` | All of it as one composable: permission, back key, reading only while visible |
| `Laptops.kt` | For a host's own screens: the laptops as lines, and the card of one as a page |
| `Confirm.kt` | The kinds of presses, and the question to the host before each |
| `HostPress.kt` | For a host's own buttons: what it knows before a press, and what became of it |
| `Home.kt`, `Question.kt`, `Study.kt`, `Timeline.kt`, `Edit.kt`, `Category.kt` | The screens |
| **`update/`** | Looking for a new version of the app that it is in, and installing it |
| `Update.kt`, `UpdateBox.kt` | The work, and how it is shown |
| **`app/`** | What is only this app: name, icon, build settings, signing |
| `MainActivity.kt`, `Theme.kt` | The two modules put together, and the colours |

Installed phones hang on some names. Do not change them: the application id, the full name of `MainActivity` (the icon starts it), the file `laptops` and the key `laptops` in the key store (the paired laptops), and `familymon.json` in the releases.

## Use the modules in another app

`laptops` and `update` do not know each other or the app, and can be built from any Gradle build that has this repository beside it, for example as a git submodule:

```kotlin
// settings.gradle.kts
include(":laptops", ":update")
project(":laptops").projectDir = file("familymon/android/laptops")
project(":update").projectDir = file("familymon/android/update")
```

Your version catalogue `libs` needs these names, as in [`gradle/libs.versions.toml`](gradle/libs.versions.toml), and your root build file the four plugins with `apply false`. Keep the versions close to the ones here: the modules are tested only with these.

- **Plugins:** `android-library`, `compose-compiler`, `kotlin-serialization`, and `android-application` for your app.
- **Libraries:** `activity-compose`, `compose-bom`, `compose-material3`, `compose-ui`, `coroutines-android`, `lifecycle-runtime-compose`, `lifecycle-viewmodel-compose`, `okhttp`, `serialization-json`.
- **For their tests:** `compose-ui-test-junit4`, `compose-ui-test-manifest`, `coroutines-test`, `junit`, `mockwebserver`, `okhttp-tls`, `robolectric`.

Your app needs Android 8 (`minSdk` 26) or later. The permissions and the receiver for updates come with the modules. They need no R8 rules of their own.

**`LaptopsTab(file, title, top, foot, confirm, onPasswordAccepted, ways)`** fills the place it gets, with a title bar of its own. In a `Scaffold`, give it the padding and mark that as used: `Modifier.padding(inside).consumeWindowInsets(inside)`. It takes its colours from your `MaterialTheme`.

- `file`: put it into `noBackupFilesDir`, and switch backup off in your manifest. Its key in the key store is called `laptops`, so give yours another name.
- `top` and `foot` stand above and below the cards. Give null when there is nothing to show.
- `confirm` is asked before each press that changes something on a laptop, and only `true` sends it. It gets a `PressRequest`: the laptop's name, the `PressKind`, and `mayGiveMore`. That is false only where the press surely gives the child nothing, such as blocking YouTube, or a break while nothing is switched on by hand. Where it hangs on what the laptop does now, it is false only if the laptop has just said so. School time always counts as true, because it opens a closed laptop. When the press has come to mean more while your question was open, `confirm` is called a second time, with `mayGiveMore = true`. Of what is changed only on the phone, a new name or address of a laptop is asked about (`CHANGE_LAPTOP`): at a wrong address a laptop looks like one that is off. Reading, pairing, typing its password again and removing it are not: a laptop that was removed is missing in `lines`. This app has no lock, so it always answers `true`.
- Wait for your prompt with `suspendCancellableCoroutine`, and close it in `invokeOnCancellation`: when the tab leaves the screen, the question is cancelled. A yes that comes later sends nothing.
- `onPasswordAccepted` (optional) tells you that a laptop has just taken a password typed in the tab, for example to renew a key of your lock. It gets the SHA-256 of that laptop's key. **Compare it with the keys you knew before:** anybody can pair a computer of their own and knows its password. It is not called for the stored password, nor when the laptop does not answer at once or the tab has gone meanwhile.
- Its model belongs to the `ViewModelStoreOwner` around it. That has to outlive a change of tabs: the activity, or a navigation destination with saved state. Otherwise a press on its way is cut off, and nobody learns whether it worked.
- Your activity needs `android:windowSoftInputMode="adjustResize"`, or the keyboard covers the password field.

**`rememberLaptops(file, asking, ways)`** gives you the same laptops for a screen of your own: what each says, in a line or two, and [presses of your own](#press-from-a-screen-of-your-own). It draws nothing. Call it where the screen is composed: it asks every 10 seconds, only while it is composed, the app is in front and `asking` is true.

| `Laptops` | |
|---|---|
| `lines` | a `LaptopLine` for each, null until they are read from the file |
| `plan()`, `send()` | [a press from your own button](#press-from-a-screen-of-your-own) |
| `network`, `allow()` | `ASK` or `DENIED`: the app may not use the home network. A line can still reach a laptop. Call `allow()` only when the parent presses a button: it shows Android's question, or the settings |

| `LaptopLine` | |
|---|---|
| `key`, `name` | `key` is what `onPasswordAccepted` gives. Keep by it what you know about a laptop, for example whose it is. **The name proves nothing:** anybody can pair a computer and call it so |
| `reach` | `ANSWERS`: within the last 25 seconds. `NO_ANSWER`: off, asleep or not at home, which is normal. With a line also when something else has its address and the line is silent: only the card names that. `FAULT`: a parent has to look, for example at a refused password. `NOT_KNOWN`: nobody has asked for a while, or the first answer is not there yet |
| `now`, `figures` | the sentences of the card, shorter: `now` is what holds, the most important first ("School block is up: Maths", or "On schedule" when nothing else is to be said), `figures` is game time and closing time |
| `openTasks`, `claimedTasks` | on the to-do list: not done yet and counting today; said to be done and waiting for you |
| `asOf` | the time of all these. **They hold only with `ANSWERS`.** Else show them in grey with their time, or not at all. Nothing is kept when the app ends |
| `away` | the last answer came over the away line. The card says so beside the time |
| `since` | since when it is `NO_ANSWER` or `FAULT`. With `NO_ANSWER` and no `asOf` it is only when the app first asked: do not say "off since" |
| `faults` | for red: what `FAULT` is, or that a laptop which answers does not record now. Distractions in lessons and the number of failed pictures of the day are only on the card. A `FAULT` stays when nobody asks any more: without `asking` show it as old |
| `facts` | `LaptopFacts` for a press of your own: see below. Null unless it is `ANSWERS` |

A laptop that you know and that is missing in `lines` was removed, or the file could not be read any more. The tab says which.

**`LaptopPage(file, laptopKey, asking, title, top, confirm, onPasswordAccepted, onBack, ways)`** is the card of one laptop, the one that the tab shows, with its buttons and everything that they lead to. It fills the place it gets, like the tab, and has an arrow back.

- `onBack` is called from the arrow, from the back key on the card, and when the laptop is not paired (any more). Inside, the back key goes back to the card.
- Without `asking` the card is grey, its buttons are off, and pulling the page down asks nobody. Say why in `top`.
- A laptop that is paired again there gets another `key`. The page stays, and `onPasswordAccepted` tells you the new one.
- It closes what was open in the tab about another laptop, also a pairing that is not finished.

Give all three the same `file` and the same `ViewModelStoreOwner`. Then they share one model: a laptop is asked once, however many of them are on the screen, and a wrong password is not tried twice.

### Reach a paired laptop away from home

Give all three the same `ways`. The default is `LaptopWays()`, for the home network alone. If the host can open a line, give `LaptopWays(home = onHomeNetwork, away = line)`. Keep that instance while the ways are the same, for example with `remember(onHomeNetwork, line)`. Give a new one when the ways change. Keep `asking` true on mobile data if a line can reach the laptops.

`AwayLine.open(key)` gets the paired key as 64 lower-case hex digits. It blocks off the main thread until the line is ready. Throw `IOException` if it fails, and end the wait when interrupted. Its `AwayStream` carries bytes in order in both directions. Reads and writes may wait. `close()` must promptly release both, including when either is blocked. The module sends TLS over those bytes and checks the paired key before it sends a password or a request. Opening the line and connecting with TLS share a 12-second limit.

A look tries home first if home is available and Android allows it. It tries the line if home shows a different key or gives no answer before anything was sent. After a reply over the line, it uses the line for looks and tries home again in about a minute, or when `ways` changes. If the line stops answering, the same look tries home at once. If neither way answers, the card says the laptop is unreachable. If home showed a different key and the line is silent, the card says that, because the laptop may have a new key and only that card offers **Pair again**. A press goes once by the way that last answered, if that way is available. Pairing needs the home network.

### Press from a screen of your own

For one button of yours that means several devices. It is the press of the card, by the same model: the card shows it and what came of it, and its buttons are off meanwhile. Only the question is yours.

```kotlin
val planned = laptops.plan(line.key, LaptopPress.Break(until)) ?: return // does not answer: leave it out
if (!askForAFinger(planned.request)) return                              // once, for all your devices
when (val result = laptops.send(planned)) { … }
```

1. **Show what will happen**, from `facts`:

   | `LaptopFacts` | |
   |---|---|
   | `clock` | the laptop's own clock with its offset, at `asOf`. All times below are by it. Work out the end from it, not from the phone's clock: the parent can be abroad |
   | `open`, `openUntil` | `OPEN` with the closing time (midnight is 00:00 of the next day), `CLOSED`, `CLOSED_BY_HAND` (only by a break or a bedtime), `TIME_USED_UP`, or `NOT_KNOWN`, also for up to a minute after a break or a bedtime by hand has ended. During a break the laptop does not say when it closes for the day. They can be a minute old |
   | `byHand` | what a parent switched on, until when, and for a break what goes on `then` |
   | `takesPresses`, `whyNot` | false when the laptop takes no press from here now, and its own sentence about that, or null. Leave it out of the question |
   | `opensForSchool` | false with an older familymon: school time is "done" there, but a closed laptop stays closed. Do not offer it. Such a laptop says `CLOSED` also when only a break or a bedtime closes it |

2. **`plan(key, press)`** when the parent presses your button. It asks nobody. Null means that the press cannot be sent now: the laptop does not answer or takes no presses, or the end is not later on the laptop's day. `request` is the `PressRequest` that `confirm` would get, with the same `mayGiveMore`. Decide by it what to ask for. Several laptops need several plans, and one question can cover them all.
3. **`send(planned)`** after the yes. It reads the laptop once more. The press goes out only if the yes still covers it:
   - It could not give more, and that is still so.
   - Or it may give more, and what it ends is still the same: the same routine with the same end. For school time the closing time must be the same too.
   - And its end is still to come, on the same day.
   - And no other press was sent from this phone since, of which nobody knows yet what it did.

What the laptop does, whoever presses. This is from its code, run without a real laptop:

| | `SchoolTime(until)` | `Break(until)` | `EndBreak` | `BackToSchedule` |
|---|---|---|---|---|
| nothing by hand | on at once | locks after 2 to 3 minutes | refused: "the break is over already" | done, nothing changes |
| during a break | ends the break | replaces its end, also by an earlier one, and gives no second notice | ends it; school or free time below goes on | ends only the break |
| during a bedtime by hand | ends it. **It does not come back** when school time is over | refused | refused | ends it |
| closed by its hours | opens it until `until` | refused | refused | done, nothing changes |
| closes before `until` | the closing time moves to `until` | **done, but it ends at the closing time.** Then the laptop stays closed | – | – |
| school time kept it open | replaces it, also with an earlier end | as above | as above | closes after 2 to 3 minutes |
| `until` in less than 3 minutes | for a closed laptop refused | refused | – | – |

With `TIME_USED_UP` school time is on afterwards, but the laptop stays closed.

| `PressResult` | When |
|---|---|
| `Done` | the laptop said so. For a break `facts` then has the end that it really got |
| `Refused(reason)` | it said no, in a sentence for the parent |
| `NothingHappened` | the laptop did not answer before the press, or did not take it, or another press to it was on its way |
| `Changed` | not sent, by step 3. Show the new state and plan anew |
| `NotKnown` | sent, and no answer came. Show what the laptop says now. **Do not send it again by yourself** |
| `StillWorking` | the laptop took it and was not ready. Its card says later what came of it; `send` does not |

- Call all of it on the main thread. `send` takes a second as a rule, and longer when a connection hangs.
- A plan is good for one yes and goes out once. When your screen is gone, the press goes on. Keep the `PlannedPress` and call `send` with it again: you get the same answer, and nothing is sent. For "again" make a new plan and ask again.
- The laptop cannot check what you saw. If somebody else presses in the moment between the last look and your press, yours still counts.

**`UpdateModel(Updates(url, login), PhoneInstaller(context), versionCode, versionName)`** looks at `url` for a file like `familymon.json`:

```json
{"version_code": 8, "version_name": "1.8", "apk": "app-8.apk", "sha256": "…"}
```

- `apk` is an address, looked up beside `url`. `sha256` is optional; with it, another file is not installed.
- `login` is asked before each request for the value of the `Authorization` header. It goes only to the server of `url`, and only over HTTPS.
- Call `check()` when the app comes to the front. Show `UpdateBox` and `VersionLine` where you like. `note` ends the text of the box; this app says there that the laptops stay paired.

Names of resources begin with `laptops_` and `update_`. Use other names: an app's text silently replaces one of the same name in a module.

## Not there yet

- Notifications. First planned: a distraction during a lesson.
- Use away from home in this app. A host app can [give the library a line](#reach-a-paired-laptop-away-from-home).
- Pairing with a QR code instead of comparing.
