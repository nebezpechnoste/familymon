# Set up the dashboard

Do this once, on the kid's laptop, with an account that may use `sudo` (over SSH is fine: `ssh parent@kid-laptop`). Familymon must be [installed](../operate/install.md). Until you do it, the dashboard does not run.

Then: [stop the browser's certificate warning](certificate.md), and [use the dashboard](README.md). For the [phone app](../../android/README.md) use the recommended setup: it needs HTTPS, and port 443 for its buttons.

## Recommended setup: home network, port 443, HTTPS

This opens the page to your phone and computer, with the buttons for school time, free time, bedtime, a break and extra time for today.

1. Make a password. Letters and digits are enough, and easy to type on a phone:

   ```bash
   openssl rand -hex 12
   ```

2. See whether the settings file is there already:

   ```bash
   sudo test -e /etc/familymon/dashboard.env && echo exists
   ```

   If it prints `exists`, skip the first of the next two commands, because it empties the file. Only root can read the file.

   ```bash
   sudo install -m 0600 -o root -g root /dev/null /etc/familymon/dashboard.env
   sudoedit /etc/familymon/dashboard.env
   ```

   An agent without a terminal cannot use `sudoedit`. It sends the lines of step 3 to `sudo tee /etc/familymon/dashboard.env >/dev/null` instead, which replaces the whole file and keeps its permissions.

3. Write these lines, with your password, and save:

   ```ini
   FAMILYMON_DASH_USER=parent
   FAMILYMON_DASH_PASS=<the password from step 1>
   FAMILYMON_DASH_PORT=443
   FAMILYMON_DASH_BIND=0.0.0.0
   FAMILYMON_DASH_TLS=on
   ```

4. Start it:

   ```bash
   sudo systemctl restart familymon-dashboard.service
   ```

5. Show the laptop's address, the fingerprint of its certificate and the phone code for the app. Keep them:

   ```bash
   hostname -I
   sudo familymonctl dashboard-cert
   ```

Now do the next section, then the check. The buttons need exactly this: a port below 1024, and an address that other devices can reach. On other ports the page is view-only.

The file is read only when the service starts, so repeat step 4 after every change. What each line means: [config.md](../reference/config.md#14-environment-variables).

If your router can give the laptop a fixed address, set that. When the address changes, you have to look it up again, and the certificate no longer fits it.

**Undo:** this switches the dashboard off. It stays off, also after updates.

```bash
sudo rm /etc/familymon/dashboard.env
sudo systemctl stop familymon-dashboard.service
```

## Keep the kid's laptop itself out

Do this with the recommended setup. After it, the page gives no answer on the laptop itself, whichever of the laptop's addresses somebody types there:

```bash
sudo install -d /etc/systemd/system/familymon-dashboard.service.d
printf '[Service]\nRestrictNetworkInterfaces=~lo\n' | sudo tee /etc/systemd/system/familymon-dashboard.service.d/no-loopback.conf
sudo systemctl daemon-reload
sudo systemctl restart familymon-dashboard.service
```

It also ends SSH tunnels to the page. Do not use it with the setup [only from the laptop or through SSH](#only-from-the-laptop-or-through-ssh): nothing could open the page any more.

Why this matters when there is a password: [tamper resistance](../develop/tamper-resistance.md#the-dashboards-routine-buttons).

**Undo:**

```bash
sudo rm /etc/systemd/system/familymon-dashboard.service.d/no-loopback.conf
sudo systemctl daemon-reload
sudo systemctl restart familymon-dashboard.service
```

## Check that it works

From your phone or computer, open `https://192.0.2.10/` with the laptop's address. Type the `https://`. After the [certificate warning](certificate.md) and the login you must see today's page, with four routine buttons in the box near the top and "Extra time today" below them.

The same with commands. On the laptop, this must print `active`:

```bash
systemctl is-active familymon-dashboard.service
```

On your computer, this must print `401` (the page is there and wants a password):

```bash
curl -sk -m 5 -o /dev/null -w '%{http_code}\n' https://192.0.2.10/
```

To test the password too, use the [certificate file you fetched](certificate.md#chrome-chromium-and-brave-on-linux). It asks for the password and must print `200`:

```bash
curl -s -o /dev/null -w '%{http_code}\n' --cacert dashboard-tls.crt -u parent https://192.0.2.10/
```

Run the `401` command on the kid's laptop as well. There it must print `000` after five seconds: no answer. If it prints `401`, the section above is not in effect.

Without that section you can check on the laptop itself, with `https://127.0.0.1/` and `--cacert /etc/familymon/dashboard-tls.crt`. If you set one address instead of `0.0.0.0`, use that address. From the laptop the page never shows buttons.

It does not work? [Dashboard problems](troubleshoot.md).

## Change the password

Do this when somebody else may know it. On the laptop:

1. Open the file and write a new value after `FAMILYMON_DASH_PASS=`:

   ```bash
   sudoedit /etc/familymon/dashboard.env
   ```

2. Restart the dashboard. Until then the old password works:

   ```bash
   sudo systemctl restart familymon-dashboard.service
   ```

3. Open the page. The browser asks again; type the new password. In the app, press **Enter the password** on this laptop's card. Do the same on every other device, and replace the password where a browser has saved it: ten wrong tries [lock that device out](troubleshoot.md#too-many-wrong-passwords) for 15 minutes.

Forgot it? `sudo cat /etc/familymon/dashboard.env` shows it. The user name is in the same file.

## Only from the laptop or through SSH

Write only the user and password lines in step 3 above. Then the page listens on `127.0.0.1`, port 8765, without HTTPS, and other devices in the network cannot open it. It is **view-only**: no buttons.

On the laptop, open `http://127.0.0.1:8765/`. From your computer, open a tunnel and leave it running, then open the same address there:

```bash
ssh -L 8765:127.0.0.1:8765 parent@kid-laptop
```

To check, run this on the laptop. It must print `401`:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/
```

The kid can take over a port like 8765 while the dashboard is not running, and show a page that looks like it. Do not type the password when it asks unexpectedly.

## What to watch for

- **Never type the password on the kid's laptop.** Whoever has it can press "Free time" or give [extra time](README.md#extra-time-today) from any other device.
- **A device that remembers the password holds the buttons.** Do not save it on a shared phone or tablet.
- **"Switched on by hand" lines, or extra time, that you or the other parent did not cause** mean that somebody has the password. [Change it](#change-the-password).
- **Always use `FAMILYMON_DASH_TLS=on` in a network.** Without it the password and the kid's activity can be read by anyone who can watch the network.
- **Home network or VPN only.** Never forward the port to the internet in your router. With `0.0.0.0` the page also answers in other networks the laptop joins, still behind the password.

What the kid could still try, and why it is built this way: [tamper resistance](../develop/tamper-resistance.md#the-dashboards-routine-buttons).
