# The test laptop

A Kubuntu laptop in a virtual machine, with a child's account that is logged in to a real KDE Plasma session. The unit tests use mocks for KWin, logind, timekpr and Chrome's policy folder. Here the package runs on the real ones, before a child's laptop gets it. All pages: [docs/README.md](../README.md).

Everything in it is made up: `kid`, `parent`, `kid-laptop`. No real child uses it, so its screen may be looked at.

## What you need

- libvirt with KVM, `virt-install`, `xorriso`, `qemu-img`, OVMF and ImageMagick, and your account in the group `libvirt`.
- 8 GB of free memory while it runs.
- `ubuntu-26.04-live-server-amd64.iso` from <https://releases.ubuntu.com/26.04/> in `~/Downloads`, checked against `SHA256SUMS` there. Another place: `FAMILYMON_VM_ISO`.
- A folder for the disk and the snapshots that **no backup includes**. Everything in it can be made again. Name it in `FAMILYMON_VM_DIR`, or once and for all in `private/vm.conf`, which the script reads. Without it libvirt's folder `/var/lib/libvirt/images` is used.

## Make it, once

```bash
scripts/vm/vm.sh create       # installs Ubuntu without a question
scripts/vm/vm.sh wait-off     # it switches itself off when done
scripts/vm/vm.sh start
scripts/vm/vm.sh provision    # Kubuntu, timekpr-next, Chrome and the child's account
scripts/vm/vm.sh stop
scripts/vm/vm.sh start        # now the child is logged in
scripts/vm/vm.sh snapshot     # the clean state, called "ready"; takes a few minutes
```

It takes about half an hour, most of it downloads. The steps in `scripts/vm/provision.sh` follow the [install guide](../operate/install.md), up to the point where familymon itself is installed.

## Check a package

```bash
scripts/vm/vm.sh check dist/familymon_<version>_amd64.deb
```

It goes back to the clean state, installs the package and runs `scripts/vm/check.py`. The exit code is 0 when all is good. Without a package it checks what is installed now, and with names it runs only these parts, for example `vm.sh check lesson list`.

Several packages are installed one after the other, which tries an update. The older one records and has a list before the next is installed:

```bash
scripts/vm/vm.sh check old.deb new.deb
```

What it covers, in an order that shares one session and takes a few minutes:

| Part | What is tried |
|---|---|
| `units` | No service has failed, every timer has a next time, timekpr has the limits of the rules |
| `recording` | A window is recorded with its title and shown in the picture. A pretended chat is recognised, and no pixel of it is in the picture |
| `chrome` | A chat that is open in the real Chrome gives way to the block page when the lesson begins. Needs the internet |
| `lesson` | Sites are blocked and another browser is closed in a lesson, and free after it |
| `notice` | A notice reaches the desktop under familymon's own name |
| `dashboard` | Password, state and buttons over HTTPS on port 443, asked from a second network namespace: the dashboard takes no button press from the laptop itself |
| `list` | An open task holds the day in school time, the child sees it, a parent's approval opens the day |
| `study` | A task such as "Finish Week 3" holds the day until a pretended study app says that it is finished. The real service asks it, over HTTPS |
| `games` | A game is found, may run, and is closed by "No games today" |
| `programs` | A program of the child's and a script under a false name are noticed by their files, asked about after five minutes, and after the answer recorded, charged and closed in a lesson. What Ubuntu brings raises no question |
| `jobs` | The job of every timer runs once without an error |
| `child` | What a child tries first: read the recordings, change the rules, stop the service |
| `tricks` | A pretended screen lock and a window hidden from the taskbar are reported and recorded |
| `closing` | The screen locks at closing time, and no picture is taken of it. "Free time" opens the laptop again |
| `updated` | After an update the recordings and the list are there, and the recording goes on. Only with several packages |
| `restarted` | After a restart everything goes on by itself |
| `removed` | The removal from the install guide leaves nothing running and Chrome free, and keeps the data |

The pretended day is the next Monday, with one lesson. The checks set the clock, so nothing waits for an hour to pass.

What it does **not** cover: suspend and the lid, a real graphics card and full-screen games, sound, Wi-Fi, a second screen, several days in a row.

## Try something by hand

```bash
scripts/vm/vm.sh ssh sudo familymonctl health   # as the parent
scripts/vm/vm.sh copy file                      # to its /tmp
scripts/vm/vm.sh shot screen.png                # a picture of its screen
scripts/vm/vm.sh reset                          # back to the clean state, within seconds
```

The Android app works with it too, from an emulator on the same computer: the debug build ([android/README.md](../../android/README.md)), the address from `vm.sh address`, user `parent` and the password at the head of `check.py`. Run `vm.sh check dashboard` first, which sets the dashboard up.

`virt-manager` shows the screen as a window, under the name `familymon-test`. The passwords are `kid` and `parent`. Do not edit `vm.sh` while it runs, because bash reads it as it goes. Keep a state of your own with `vm.sh snapshot NAME` and go back with `vm.sh reset NAME`.

Stop it when you do not need it, because it keeps its memory: `vm.sh stop`. `vm.sh reset` starts it again.

**Never point any of this at a real laptop.** `check.py` changes the clock, the rules and the session. It refuses to run on a computer that is not called `kid-laptop`.

## What it has shown so far

- In the first half second after a login the session exists and KWin does not yet. A recording at that moment fails and leaves one `capture_failed` event. Rare with one recording a minute, and left as it is: if a missing KWin counted as normal, the child could stop the recording unnoticed.

## Keep it up to date

The test laptop does not update itself, so that two runs can be compared. When the real laptops have got a new Plasma, timekpr or Chrome, do the same here: `vm.sh reset`, `vm.sh ssh 'sudo apt-get update && sudo apt-get -y full-upgrade'`, restart it, `vm.sh snapshot`.

**Undo everything:** `vm.sh destroy` removes the machine with its disk and snapshots. The key in `~/.local/share/familymon-test` can be deleted after that.
