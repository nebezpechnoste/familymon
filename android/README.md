# familymon for Android

See what your children's laptops are doing, and press the dashboard's buttons, from your phone. One app for any number of laptops: each gets a card.

The app talks straight to the [dashboard](../docs/dashboard/README.md) of each laptop over your home network. There is no server in between, no account, no Google services and no analytics. What it can do is what the [dashboard API](../docs/reference/dashboard-api.md) offers, nothing more.

- **A card per laptop:** what holds now, whether it is recording, game time left, closing time, today by category, distractions during lessons. Read every 10 seconds while the app is open, never in the background.
- **Buttons:** school time, free time, break, bedtime, back to schedule; more game time and a later closing time for today. Every question names the laptop.
- **Timeline:** any day, as on the dashboard.
- **A laptop that does not answer** says so, and its last known state is greyed. It is never shown as fine.

- [Put it on a phone](#put-it-on-a-phone), [on a second one too](#a-second-phone)
- [Pair a laptop](#pair-a-laptop)
- [Update the app](#update-the-app), [remove it](#remove-it)
- [A phone is lost](#a-phone-is-lost)
- [What the app says when something is wrong](#what-the-app-says-when-something-is-wrong)
- For developers: [test](#test)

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
| `familymon.applicationId` | `FAMILYMON_APPLICATIONID` | `io.github.nebezpechnoste.familymon` |

## Pair a laptop

You need the dashboard set up [on port 443 with HTTPS and a password](../docs/dashboard/setup.md), the laptop switched on and awake, and the phone in the same network.

1. **Add a laptop:** a name for it, and the address you use in the browser, for example `192.0.2.10`.
2. On Android 17 and later, press **Allow access** and then allow what Android asks. Its question speaks of "nearby devices"; it means your home network.
3. Press **Connect** and **compare the code** the app shows with the phone code at the foot of the dashboard page, opened on your own computer, or with `sudo familymonctl dashboard-cert` on the laptop. If they differ, stop: something else answers at that address. Your password has not been sent yet.
4. Enter the user name and password of the dashboard, and press **Log in and save**.

When the laptop's address or the password changes, press **Change** on its card; pairing stays. When the laptop gets a new key (`dashboard-cert --new-key`), the app refuses to talk to it until you pair again.

## Update the app

Build it with the same signing key and a higher `versionCode`, and install it over the old one with `install -r`. The paired laptops stay:

```sh
FAMILYMON_VERSIONCODE=2 ./gradlew assembleRelease
adb -s SERIAL install -r --user 0 app/build/outputs/apk/release/app-release.apk
```

`INSTALL_FAILED_UPDATE_INCOMPATIBLE` means that the installed app has another signing key. Then you can only uninstall it first and pair again.

An update of familymon on the laptop needs no new app, unless the app says that it is too old.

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
| "familymon on this laptop is too old for the app" | [Update familymon](../docs/operate/install.md#update-familymon). |
| "This app is too old for the laptop" | [Update the app](#update-the-app). |
| The card, but no buttons | [There are no buttons](../docs/dashboard/troubleshoot.md#there-are-no-buttons) |

## Permissions and safety

| Permission | Why |
|---|---|
| `INTERNET` | Android has no smaller one for opening a connection |
| `ACCESS_LOCAL_NETWORK` | Android 17 and later ask before an app may reach devices at home |

- The app trusts one key per laptop, the one you compared. The name and the expiry date in the certificate do not matter. The password goes only over a connection that has shown this key.
- Addresses, user names, passwords and keys are encrypted with a key in the phone's key store and left out of backups. After moving to a new phone, pair again.
- It stops asking at the first refused password, because ten of them shut the phone out for 15 minutes.
- It never repeats a press by itself. When the answer is lost, it says so and shows what the laptop says now.
- Titles come from the child's screen and are shown as plain text.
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

In the app their addresses are `10.0.2.2:8441` and `10.0.2.2:8442`. The head of the script says how to make them refuse, hang or break.

| File in `app/src/main/kotlin` | What is in it |
|---|---|
| `Model.kt` | The API's data, addresses, small text helpers |
| `Client.kt` | The connection: the key check and the kinds of answers |
| `Store.kt` | The encrypted file |
| `AppModel.kt` | When to read, what a press came to, pairing |
| `Home.kt`, `Question.kt`, `Timeline.kt`, `Edit.kt`, `Theme.kt` | The screens |
| `MainActivity.kt` | Start, permission, reading only while visible |

## Not there yet

- Notifications. First planned: a distraction during a lesson.
- Use away from home. The phone has to be in the same network as the laptop.
- Pairing with a QR code instead of comparing.
