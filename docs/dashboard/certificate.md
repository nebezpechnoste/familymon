# Stop the browser's certificate warning

You open the dashboard and the browser stops you:

> **Your connection is not private** … `NET::ERR_CERT_AUTHORITY_INVALID` (Chrome, Brave)
>
> **Warning: Potential Security Risk Ahead** (Firefox; the wording differs between versions)

This is expected. The laptop made its certificate itself, and your browser does not know it yet. The connection is encrypted either way. What the browser cannot tell is whether the other end really is the kid's laptop, so check that once, then tell the browser to trust it.

| You use | Do this |
|---|---|
| Chrome, Chromium or Brave on Linux | [Add the certificate](#chrome-chromium-and-brave-on-linux), about five minutes. No more warnings until the certificate is renewed. |
| Firefox | [Accept it once per profile](#firefox) |
| Android phone | [Use the app](#phones-and-tablets): no warning |
| Browser on a phone or tablet | [Accept the warning when it comes](#phones-and-tablets). It cannot be switched off there. |
| Windows or macOS | [Accept the warning](#windows-and-macos). Adding the certificate is untested. |

Only accepting the warning in Chrome or Brave works too, but they forget it after 7 days and warn again.

## Chrome, Chromium and Brave on Linux

Do this on **your** computer, not on the kid's laptop, logged in as the person who browses. Use one terminal window for all steps. Replace `192.0.2.10` with the laptop's address and `parent` with your account there.

1. Get the certificate from the laptop over SSH:

   ```bash
   scp parent@192.0.2.10:/etc/familymon/dashboard-tls.crt .
   ```

   Without SSH, copy that file any other way, for example on a USB stick. Then the first line of step 2 must also match the fingerprint that `sudo familymonctl dashboard-cert` prints on the laptop.

2. Compare. These two commands must print the same line: the first reads the file you fetched, the second asks the dashboard itself. If they differ, stop and read [Check that it is the right certificate](#check-that-it-is-the-right-certificate).

   ```bash
   openssl x509 -in dashboard-tls.crt -noout -fingerprint -sha256
   openssl s_client -connect 192.0.2.10:443 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
   ```

3. Install the tool that edits the browsers' certificate store (Debian and Ubuntu; on Fedora the package is `nss-tools`):

   ```bash
   sudo apt install libnss3-tools
   ```

4. Find the store and make a copy of it. It is in one of two places, `~/.pki/nssdb` or, on newer accounts, `~/.local/share/pki/nssdb`; the first line picks the right one:

   ```bash
   db=~/.pki/nssdb; [ -d "$db" ] || db=~/.local/share/pki/nssdb
   cp -a "$db" "$db.bak"
   ```

   "No such file or directory" means there is no store yet: start the browser once, then repeat this step.

5. Add the certificate, and look at the result. The list must show `familymon dashboard` with `P,,`:

   ```bash
   certutil -A -d "sql:$db" -n "familymon dashboard" -t "P,," -i dashboard-tls.crt
   certutil -L -d "sql:$db"
   ```

   Type `P,,` exactly. It trusts this one certificate for this one server. `C` would turn it into an authority that can vouch for other sites.

6. Close **every** window of the browser, or type `chrome://restart` (`brave://restart` in Brave) in the address bar, which opens your tabs again. Browsers read the store only when they start.

**Check:** open `https://192.0.2.10/`. There must be no warning.

What this covers:

- **All profiles and all these browsers** of your account share one store. Once is enough; restart each browser.
- **Another account on the same computer** has a store of its own. Repeat the steps there. The same goes for every other computer.
- **A browser installed as a Snap or Flatpak** (Chromium on Ubuntu is a Snap) may keep its store somewhere else. Not tested.
- The system-wide stores (`/etc/pki/nssdb`, `update-ca-certificates`) do not help: these browsers do not read them.

Still a warning? See [The browser says the connection is not private](troubleshoot.md#the-browser-says-the-connection-is-not-private).

## Firefox

Firefox has a store of its own in each profile and does not use the one above.

1. On the warning page click **Advanced**, then **View Certificate**, and [compare the SHA-256 fingerprint](#check-that-it-is-the-right-certificate).
2. Go back and click **Accept the Risk and Continue**.

Firefox keeps this until you remove it. Do it once in every profile you use. A private window does not remember it.

## Phones and tablets

**On Android, use the [app](../../android/README.md).** It shows no certificate warning, because it checks the laptop itself: it remembers the laptop's key, and talks to nothing that has another one.

When you add a laptop, the app shows a **phone code**, for example `3F2A 91C4 07BE 55D0 A1E9`. Compare it with the one that the laptop prints:

```bash
sudo familymonctl dashboard-cert
```

The same code stands at the foot of the dashboard page. It is safer to take it from the command, because a page that you have not checked yet could be somebody else's.

- **They match:** it is the kid's laptop. Go on and log in.
- **They do not match:** do not type the password. Check the address, and who else is in your network.

**A browser on a phone or tablet still warns.** Phones can only install certificate *authorities*, and this certificate is deliberately not one. So there is no way to end the warning in a browser there. What you can do:

1. The first time, [compare the fingerprint](#check-that-it-is-the-right-certificate) if your browser shows it.
2. Accept the warning, and accept it again when it comes back. How often that is depends on the browser; it is not tested.

Do this in your home network, and be careful if the warning comes at an unusual moment or place.

Why it is built this way: [decision log](../design/decisions.md#2026-12-23--the-parents-android-app-talks-to-each-laptop-and-knows-it-by-its-key).

## Windows and macOS

Adding the certificate to the system there is **not tested**, so there are no steps for it. Compare the fingerprint and accept the warning. Chrome and Brave ask again after 7 days. In Firefox, follow [the steps above](#firefox): it keeps the answer.

## Check that it is the right certificate

Every certificate has its own fingerprint, a long number. Compare the one the laptop prints with the one your browser gets. Run this on the laptop, or over SSH:

```bash
sudo familymonctl dashboard-cert
```

It prints the file, the `SHA-256 fingerprint` and the date until which it is valid. In the browser, open the certificate details from the warning page (Firefox: **Advanced**, **View Certificate**) or from the "Not secure" sign beside the address, and find the SHA-256 fingerprint of the *certificate*, not of the public key. Capital letters and colons do not matter; all the rest must be the same.

- **They match:** it is the kid's laptop. Accept or add it.
- **They do not match:** do not type the password. The harmless reason is that the certificate was renewed and the dashboard has not been restarted since. Run `sudo systemctl restart familymon-dashboard.service` on the laptop and compare again. If they still differ, you are not talking to the laptop: check the address, and who else is in your network.

If you fetched the file with `scp`, SSH has already made sure that it came from the laptop, as long as you have connected to it before.

## Renew the certificate

Renew it when the laptop's address has changed for good, because the certificate names the addresses the laptop had when it was made:

```bash
sudo familymonctl dashboard-cert --renew
sudo systemctl restart familymon-dashboard.service
```

A certificate is valid for 825 days, a bit over two years. In the last 30 days a new one is made by itself when the dashboard starts, or when you run `dashboard-cert`.

After either, every browser warns again. In Chrome, Chromium and Brave, do the [undo](#undo) and then steps 1, 2, 5 and 6 again. In Firefox and in phone browsers, accept the new one.

The app goes on as before: a renewal keeps the key, and with it the phone code. Only if somebody may have a copy of the key, make a new one:

```bash
sudo familymonctl dashboard-cert --new-key
sudo systemctl restart familymon-dashboard.service
```

After that, pair every phone again and compare the new phone code.

## Undo

**Chrome, Chromium and Brave:** remove the certificate from the store, then close every window of the browser. The warning is back.

```bash
db=~/.pki/nssdb; [ -d "$db" ] || db=~/.local/share/pki/nssdb
certutil -D -d "sql:$db" -n "familymon dashboard"
```

The copy from step 4 (`nssdb.bak`, beside the store) can be deleted when everything works.

**Firefox:** Settings, Privacy & Security, View Certificates, tab **Servers**: select the laptop's address and delete it.
