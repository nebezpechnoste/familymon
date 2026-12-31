#!/bin/bash
# A throwaway Kubuntu laptop in a virtual machine, to try familymon in a real KDE session.
# docs/develop/test-vm.md says how to use it. Nothing in it belongs to a real family, and nothing leaves this computer.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [ -f "$HERE/../../private/vm.conf" ]; then . "$HERE/../../private/vm.conf"; fi # The maintainer's own settings.
NAME=${FAMILYMON_VM:-familymon-test}
STATE=${XDG_DATA_HOME:-$HOME/.local/share}/$NAME
ISO=${FAMILYMON_VM_ISO:-$HOME/Downloads/ubuntu-26.04-live-server-amd64.iso}
# Where the disk and the snapshots lie, some 30 GB. Name a folder that no backup includes: all of it can be made again.
DIR=${FAMILYMON_VM_DIR:-}
POOL=${DIR:+$NAME}
POOL=${POOL:-default}
export LIBVIRT_DEFAULT_URI=qemu:///system

die() { echo "vm.sh: $*" >&2; exit 1; }
exists() { virsh dominfo "$NAME" >/dev/null 2>&1; }
state() { virsh domstate "$NAME" 2>/dev/null | head -1; }
address() { # From the machine itself: after a reset libvirt may have forgotten its lease.
    { virsh domifaddr "$NAME" --source agent 2>/dev/null; virsh domifaddr "$NAME" 2>/dev/null; } |
        awk '$1 ~ /^(en|vnet)/ && $3 == "ipv4" && !ip {sub("/.*", "", $4); ip = $4} END {if (ip) print ip}'
}
options() { printf '%s\n' -i "$STATE/key" -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes -o ConnectTimeout=5 -o "UserKnownHostsFile=$STATE/known_hosts" -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR; }

run() { # as the parent, who may use sudo
    local ip opts; ip=$(address); [ -n "$ip" ] || die "it has no address (is it running?)"
    mapfile -t opts < <(options)
    ssh "${opts[@]}" "parent@$ip" "$@"
}

wait_ssh() {
    local until=$((SECONDS + ${1:-120}))
    until [ -n "$(address)" ] && run true 2>/dev/null; do
        [ $SECONDS -lt $until ] || die "no answer over ssh"
        sleep 1
    done
}

wait_off() {
    local until=$((SECONDS + ${1:-1200}))
    until [ "$(state)" = "shut off" ]; do
        [ $SECONDS -lt $until ] || die "still running"
        sleep 3
    done
}

drop_volumes() { # The disk belongs to the machine, so only without one.
    local v; for v in "$NAME.qcow2" "$NAME-vars.qcow2" "$NAME-install.iso"; do virsh vol-delete --pool "$POOL" "$v" >/dev/null 2>&1 || true; done
}

make_pool() {
    [ -n "$DIR" ] || return 0
    virsh pool-info "$POOL" >/dev/null 2>&1 || { virsh pool-define-as "$POOL" dir --target "$DIR"; virsh pool-build "$POOL"; virsh pool-autostart "$POOL"; } >/dev/null
    virsh pool-info "$POOL" | grep -q "State: *running" || virsh pool-start "$POOL" >/dev/null
}

create() { # the unattended installation, about 10 minutes
    exists && die "$NAME exists already. Remove it with: $0 destroy"
    [ -r "$ISO" ] || die "no $ISO. Get it from https://releases.ubuntu.com/26.04/ and check its SHA256SUMS, or set FAMILYMON_VM_ISO"
    mkdir -p "$STATE"; chmod 700 "$STATE"
    [ -f "$STATE/key" ] || ssh-keygen -q -t ed25519 -N '' -C "$NAME" -f "$STATE/key"
    rm -f "$STATE/known_hosts"
    make_pool
    local work; work=$(mktemp -d "$STATE/build.XXXX")
    trap "rm -rf '$work'" EXIT
    mkdir "$work/seed"; : > "$work/seed/meta-data"
    # The password is of no use outside: ssh takes only the key.
    sed -e "s|@KEY@|$(cat "$STATE/key.pub")|" -e "s|@HASH@|$(openssl passwd -6 parent)|" "$HERE/user-data" > "$work/seed/user-data"
    printf 'set timeout=1\nmenuentry "Install" {\n  linux /casper/vmlinuz autoinstall "ds=nocloud;s=/cdrom/seed/" console=ttyS0 ---\n  initrd /casper/initrd\n}\n' > "$work/grub.cfg"
    xorriso -report_about WARNING -indev "$ISO" -outdev "$work/install.iso" -boot_image any replay \
        -map "$work/grub.cfg" /boot/grub/grub.cfg -map "$work/seed" /seed
    drop_volumes # What an attempt that failed has left.
    virsh vol-create-as "$POOL" "$NAME-install.iso" "$(stat -c %s "$work/install.iso")" --format raw >/dev/null
    virsh vol-upload --pool "$POOL" "$NAME-install.iso" "$work/install.iso"
    # Snapshots with the memory need the firmware's settings as qcow2.
    qemu-img convert -f raw -O qcow2 /usr/share/OVMF/OVMF_VARS_4M.fd "$work/vars.qcow2"
    virsh vol-create-as "$POOL" "$NAME-vars.qcow2" 528K --format qcow2 >/dev/null
    virsh vol-upload --pool "$POOL" "$NAME-vars.qcow2" "$work/vars.qcow2"
    virt-install --name "$NAME" --osinfo ubuntu24.04 --machine q35 \
        --xml ./os/loader=/usr/share/OVMF/OVMF_CODE_4M.fd --xml ./os/loader/@readonly=yes --xml ./os/loader/@type=pflash --xml ./os/loader/@format=raw \
        --xml "./os/nvram=$(virsh vol-path --pool "$POOL" "$NAME-vars.qcow2")" --xml ./os/nvram/@format=qcow2 \
        --memory 8192 --vcpus 8 --cpu host-passthrough --disk "pool=$POOL,size=60,format=qcow2,discard=unmap" \
        --cdrom "$(virsh vol-path --pool "$POOL" "$NAME-install.iso")" --network network=default,model=virtio \
        --graphics vnc,listen=none --video virtio --sound ich9 --audio id=1,type=none --channel unix,target.type=virtio,target.name=org.qemu.guest_agent.0 \
        --serial pty --noautoconsole --wait 0
    rm -rf "$work"; trap - EXIT
}

provision() { # Kubuntu, timekpr-next, Chrome and the child's account, about 10 minutes
    run 'cat > /tmp/provision.sh && sudo bash /tmp/provision.sh' < "$HERE/provision.sh"
}

copy() { # FILE... to /tmp of the test laptop
    local ip opts; ip=$(address); [ -n "$ip" ] || die "it has no address (is it running?)"
    mapfile -t opts < <(options)
    scp -q "${opts[@]}" "$@" "parent@$ip:/tmp/"
}

shot() { # The screen as a picture. Only made-up things are on it.
    local raw; raw=$(mktemp); virsh screenshot "$NAME" "$raw" >/dev/null
    convert "$raw" "$1"; rm -f "$raw"
}

snapshots() { virsh snapshot-list "$NAME" --name | grep -E "^$1(-[0-9]+)?\$" | sort -V || true; } # Oldest first.

snapshot() { # with the memory, so that a reset is back in the running session within seconds
    local old s; old=$(snapshots "$1")
    virsh snapshot-create-as "$NAME" "$1-$(date +%s)" >/dev/null # Only then the old one goes.
    for s in $old; do virsh snapshot-delete "$NAME" "$s" >/dev/null; done
}

reset() {
    local s; s=$(snapshots "$1" | tail -n 1); [ -n "$s" ] || die "there is no snapshot $1"
    virsh snapshot-revert "$NAME" "$s" --running >/dev/null
    wait_ssh 60
    run "sudo date -s @$(date +%s) >/dev/null" # Its clock stood still meanwhile.
}

MONDAY=$(date -d 'next monday' +%F) # The pretended day, near today: websites' certificates must be valid.
inside() {
    copy "$HERE/check.py" # A restart empties /tmp.
    run "sudo env MONDAY=$MONDAY /opt/familymon/venv/bin/python -I /tmp/check.py $*"
}

restart() {
    local before; before=$(run cat /proc/sys/kernel/random/boot_id)
    run "sudo systemctl reboot" || true
    local until=$((SECONDS + 120)) now
    until now=$(run cat /proc/sys/kernel/random/boot_id 2>/dev/null) && [ -n "$now" ] && [ "$now" != "$before" ]; do
        [ $SECONDS -lt $until ] || die "it did not come back after the restart"
        sleep 1
    done
}

check() { # [DEB...] [PART...]
    local deb fresh= bad=0
    while [[ ${1:-} == *.deb ]]; do
        deb=$1; shift
        [ -r "$deb" ] || die "no $deb"
        if [ -z "$fresh" ]; then reset ready; else inside recording list || bad=1; fi # An update finds a laptop at work.
        copy "$deb"
        run "sudo apt-get install -y -q --allow-downgrades '/tmp/$(basename "$deb")' >/tmp/install.log 2>&1 || { tail /tmp/install.log; exit 1; }"
        echo "installed $(run "dpkg-query -W -f '\${Version}' familymon")"
        [ -z "$fresh" ] || inside updated || bad=1
        fresh=1
    done
    if [ $# != 0 ]; then inside "$@" || bad=1; return $bad; fi
    inside || bad=1
    restart
    inside restarted || bad=1
    [ -z "$fresh" ] || inside removed || bad=1
    return $bad
}

destroy() {
    if exists; then
        virsh destroy "$NAME" >/dev/null 2>&1 || true
        local s; for s in $(virsh snapshot-list "$NAME" --name); do virsh snapshot-delete "$NAME" "$s" --metadata >/dev/null; done
        virsh undefine "$NAME" --keep-nvram
    fi
    drop_volumes
    [ -z "$DIR" ] || { virsh pool-destroy "$POOL"; virsh pool-delete "$POOL"; virsh pool-undefine "$POOL"; } >/dev/null 2>&1 || true
}

usage() { sed -n '/^case/,/^esac/s/^    \([a-z-]*\)) .*# /  \1\t/p' "$0" | expand -t 14; exit 2; }

case ${1:-} in
    create) create ;; # make the machine and start the unattended installation
    wait-off) wait_off "${2:-}" ;; # until it has switched itself off
    start) [ "$(state)" = running ] || virsh start "$NAME"; wait_ssh ;; # start it and wait for ssh
    stop) virsh shutdown "$NAME" >/dev/null; wait_off 120 ;; # shut it down
    provision) wait_ssh; provision ;; # once after create: make a Kubuntu laptop with a child's account of it
    snapshot) snapshot "${2:-ready}" ;; # [NAME] keep this moment, with everything that runs
    reset) reset "${2:-ready}" ;; # [NAME] back to that moment, within seconds
    check) shift; check "$@" ;; # [FILE.deb...] [PART...] reset, install one package after the other, and check; without a package, as it is
    copy) shift; copy "$@" ;; # FILE... to its /tmp
    shot) shot "${2:?file}" ;; # FILE.png a picture of its screen
    destroy) destroy ;; # remove it with its disk and snapshots
    ssh) shift; run "$@" ;; # a command as the parent, who may use sudo
    address) address ;; # its address
    *) usage ;;
esac
