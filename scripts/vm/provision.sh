#!/bin/bash
# Runs as root inside the test laptop, once: from an Ubuntu server to a Kubuntu laptop with a child's account.
# The order is that of docs/operate/install.md. Only made-up names in here.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer || true # Tests need a laptop that stands still.
echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/90retries
apt-get update
apt-get -y full-upgrade
apt-get -y install kubuntu-desktop software-properties-common
# timekpr-next and Chrome from where the guide says to get them.
add-apt-repository -y ppa:mjasnik/ppa
apt-get -y install timekpr-next python3-dbus xdotool
curl -fsSLo /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
apt-get -y install /tmp/chrome.deb && rm /tmp/chrome.deb
sed -i -E 's/^(TIMEKPR_PLAYTIME_ENABLED|TIMEKPR_PLAYTIME_ENHANCED_ACTIVITY_MONITOR_ENABLED) *=.*/\1 = True/' /etc/timekpr/timekpr.conf
# The child: an ordinary account, logged in by itself after a start.
id kid 2>/dev/null || adduser --disabled-password --gecos Kid kid
echo 'kid:kid' | chpasswd
mkdir -p /etc/sddm.conf.d
printf '[Autologin]\nUser=kid\nSession=plasma\n' > /etc/sddm.conf.d/autologin.conf
# No page of its own in the way at the first login.
install -d -o kid -g kid /home/kid/.config
printf '[General]\nLastSeenVersion=99.0.0\n' > /home/kid/.config/plasma-welcomerc
chown kid:kid /home/kid/.config/plasma-welcomerc
systemctl set-default graphical.target
apt-get -y autoremove
apt-get clean
sync
