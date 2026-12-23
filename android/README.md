# familymon for Android

See what your children's laptops are doing, and press the dashboard's buttons, from your phone. One app for any number of laptops: each gets a card.

The app talks straight to the [dashboard](../docs/dashboard/README.md) of each laptop over your home network. There is no server in between, no account, no Google services and no analytics. What it can do is what the [dashboard API](../docs/reference/dashboard-api.md) offers, nothing more.

- **A card per laptop:** what holds now, whether it is recording, game time left, closing time, today by category, distractions during lessons. Read every 10 seconds while the app is open, never in the background.
- **Buttons:** school time, free time, break, bedtime, back to schedule; more game time and a later closing time for today. Every question names the laptop.
- **Timeline:** any day, as on the dashboard.
- **A laptop that does not answer** says so, and its last known state is greyed. It is never shown as fine.

## Pair a laptop

You need the dashboard set up [on port 443 with HTTPS and a password](../docs/dashboard/setup.md), and the phone in the same network.

1. **Add a laptop:** a name for it, and the address you use in the browser, for example `192.0.2.10`.
2. On Android 17 and later, allow access to the home network when asked.
3. **Compare the code** the app shows with the phone code at the foot of the dashboard page, opened on your own computer, or with `sudo familymonctl dashboard-cert` on the laptop. If they differ, stop: something else answers at that address. Your password has not been sent yet.
4. Enter the user name and password of the dashboard.

When the laptop's address changes, change it in the app; pairing stays. When the laptop gets a new key (`dashboard-cert --new-key`), the app refuses to talk to it until you pair again.

## Install by cable

Needs an Android SDK (`ANDROID_HOME`, or `sdk.dir` in `local.properties`) with platform 37.1 and build-tools 36.0.0, and JDK 17 or later. Android 8 or later on the phone.

```sh
./gradlew assembleDebug
adb devices                      # note the serial of the phone you mean
adb -s SERIAL install -r app/build/outputs/apk/debug/app-debug.apk
```

The debug app is installed beside a release one, as `….familymon.debug`. Always name the serial: with several devices connected, `installDebug` installs on all of them.

## Sign a release

Without a key `./gradlew assembleRelease` makes an unsigned APK, which no phone installs. Make a key once, outside the repository, and keep a copy: without it you cannot update the installed app.

```sh
keytool -genkeypair -keystore ~/familymon.jks -alias familymon -keyalg RSA -keysize 4096 -validity 10000
```

Give the build these values as Gradle properties in `~/.gradle/gradle.properties`, or as environment variables:

| Gradle property | Environment | Default |
|---|---|---|
| `familymon.keystore` | `FAMILYMON_KEYSTORE` | none: unsigned |
| `familymon.keystorePassword` | `FAMILYMON_KEYSTOREPASSWORD` | |
| `familymon.keyAlias` | `FAMILYMON_KEYALIAS` | `familymon` |
| `familymon.keyPassword` | `FAMILYMON_KEYPASSWORD` | the keystore password |
| `familymon.versionCode`, `familymon.versionName` | `FAMILYMON_VERSIONCODE`, `FAMILYMON_VERSIONNAME` | `1`, `0.1` |
| `familymon.applicationId` | `FAMILYMON_APPLICATIONID` | `io.github.nebezpechnoste.familymon` |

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

The tests run on the computer, without a phone. To try the app by hand, start two made-up laptops and an emulator:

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
