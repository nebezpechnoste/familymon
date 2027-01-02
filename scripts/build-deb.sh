#!/usr/bin/env bash
# Build familymon_<version>_amd64.deb on the dev machine.
#
# The package bundles a relocatable uv venv at /opt/familymon/venv built
# --frozen from the committed uv.lock — the deployed machine gets exactly the
# dependency set that passed the test suite here, and never builds anything
# itself (no compiler, no PyPI access, no repo credentials on the kid's box).
#
# Contents:
#   /opt/familymon/venv                 bundled env + familymon (non-editable)
#   /usr/bin/familymonctl               thin wrapper into the venv
#   /usr/lib/systemd/system/familymon-* all system units
#   /etc/familymon/{messaging_apps,game_apps}.yaml   parent-editable conffiles
#                                       (dpkg preserves local edits on upgrade)
#   /usr/share/familymon/policy_example.yaml
#   /usr/share/familymon/chrome-extension/   signed lesson-block extension
#                                       (crx + update.xml + id), built here
#   /etc/sudoers.d/familymon-mcp        lets the familymon-admin group (created
#                                       empty) start `familymonctl mcp` without
#                                       a password, for the parent's agent over SSH
#
# The venv ties to the system python3 minor version — Depends pins it. Both
# machines track the same Ubuntu release, so this is a non-constraint.
set -euo pipefail
export PATH="$HOME/.local/bin:/usr/bin:/usr/local/bin:/bin:${PATH:-}"
# The staging tree inherits the build user's umask; 002 would ship every
# file group-writable (by root's group: harmless, but wrong). Normalize.
umask 022

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

# ---- version: <pyproject>+<date>.g<sha>[.dirty] ----------------------------
BASE_VERSION="$(/usr/bin/python3 -c \
    'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"
GIT_SHA="$(git rev-parse --short HEAD)"
DIRTY=""
git diff --quiet && git diff --cached --quiet || DIRTY=".dirty"
VERSION="${BASE_VERSION}+$(date +%Y%m%d.%H%M).g${GIT_SHA}${DIRTY}"
PY_MINOR="$(/usr/bin/python3 -c 'import sys; print(f"3.{sys.version_info.minor}")')"
PY_NEXT="$(/usr/bin/python3 -c 'import sys; print(f"3.{sys.version_info.minor+1}")')"

STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
echo "building familymon ${VERSION} (python ${PY_MINOR}) in ${STAGING}"

# ---- bundled venv, frozen to uv.lock ---------------------------------------
# --python /usr/bin/python3 forces the SYSTEM interpreter — a uv-managed
# CPython would leave the venv's symlink dangling on the target machine.
# --relocatable rewrites entry-point shebangs so the venv works at
# /opt/familymon/venv even though it was built in a temp dir.
VENV="$STAGING/opt/familymon/venv"
uv venv --python /usr/bin/python3 --relocatable "$VENV"
# --reinstall-package familymon: the project version in pyproject is static,
# so uv would happily reuse a CACHED familymon wheel from an earlier build —
# which shipped stale code under a fresh version stamp once. Always rebuild
# the project itself; dependencies still come from the cache/lock.
# Runtime extras only: `dev` is an extra too (pytest, ruff, the test HTTP
# client), and --all-extras used to ship it inside the package.
UV_PROJECT_ENVIRONMENT="$VENV" uv sync --frozen --no-dev --extra dashboard --extra analyze \
    --extra mcp --no-editable --reinstall-package familymon

# Sanity: the venv must point at the system interpreter.
TARGET="$(readlink -f "$VENV/bin/python3")"
case "$TARGET" in
    /usr/bin/python"${PY_MINOR#3.}"*|/usr/bin/python3*) ;;
    *) echo "ERROR: venv python resolves to ${TARGET}, not the system python3"; exit 1 ;;
esac

# Sanity: the staged package must be byte-identical to the working tree —
# the only guard against shipping cached/stale code again.
STAGED_PKG="$(ls -d "$VENV"/lib/python3.*/site-packages/familymon)"
if ! diff -r --exclude=__pycache__ familymon "$STAGED_PKG" >/dev/null; then
    echo "ERROR: staged familymon package differs from the working tree:"
    diff -rq --exclude=__pycache__ familymon "$STAGED_PKG" | head
    exit 1
fi
echo "staged package matches working tree"

# ---- Chrome extension (closes already-open blocked tabs) --------------------
# Signed with a per-deployment key kept OUT of the repo (private/ is
# gitignored). The extension id derives from the key: Chrome force-installs
# exactly this build, and a lost key just means a new id on the next policy
# write. The version must increase every build or Chrome keeps the old one.
EXT_KEY="$REPO/private/chrome-extension-key.pem"
[ -f "$EXT_KEY" ] || echo "no $EXT_KEY — generating a new extension signing key"
"$VENV/bin/python3" -m familymon.cli extension build --key "$EXT_KEY" \
    --out "$STAGING/usr/share/familymon/chrome-extension" \
    --version "1.$(date +%y%m).$(date +%-d).$(date +%-H%M)"

# ---- filesystem payload -----------------------------------------------------
# uv materializes the venv from its cache and keeps the cached modes, which
# predate the umask above; nothing in the package may be group- or
# world-writable (it all runs as root).
chmod -R go-w "$VENV"
install -D -m 0755 deploy/deb/bin/familymonctl "$STAGING/usr/bin/familymonctl"
# Every unit is system-scope: the monitored user can neither stop nor mask
# them (docs/develop/tamper-resistance.md).
install -D -m 0644 deploy/deb/familymon-line.conf "$STAGING/usr/lib/tmpfiles.d/familymon-line.conf"
install -d "$STAGING/usr/lib/systemd/system"
install -m 0644 deploy/deb/systemd-system/*.service deploy/deb/systemd-system/*.timer \
    deploy/deb/systemd-system/*.path deploy/deb/systemd-system/*.socket \
    "$STAGING/usr/lib/systemd/system/"
install -D -m 0644 familymon/defaults/messaging_apps.yaml \
    "$STAGING/etc/familymon/messaging_apps.yaml"
install -D -m 0644 familymon/defaults/game_apps.yaml \
    "$STAGING/etc/familymon/game_apps.yaml"
install -D -m 0644 familymon/defaults/schedule_extras.yaml \
    "$STAGING/etc/familymon/schedule_extras.yaml"
install -D -m 0644 familymon/defaults/policy_example.yaml \
    "$STAGING/usr/share/familymon/policy_example.yaml"
# Desktop entry so Plasma treats familymon notifications as a known app
# (popups on by default) instead of "[@other]", which users often mute.
install -D -m 0644 deploy/deb/familymon.desktop \
    "$STAGING/usr/share/applications/familymon.desktop"
# "My to-do list" in the child's menu.
install -D -m 0644 deploy/deb/familymon-list.desktop \
    "$STAGING/usr/share/applications/familymon-list.desktop"
# The one sudoers line behind `ssh kid-laptop sudo -n familymonctl mcp`. A
# sudoers file with a syntax error locks sudo out, so it is checked here.
/usr/sbin/visudo -c -q -f deploy/deb/sudoers/familymon-mcp
install -D -m 0440 deploy/deb/sudoers/familymon-mcp "$STAGING/etc/sudoers.d/familymon-mcp"

# ---- package metadata -------------------------------------------------------
INSTALLED_SIZE="$(du -sk --exclude=DEBIAN "$STAGING" | cut -f1)"
install -d "$STAGING/DEBIAN"
cat > "$STAGING/DEBIAN/control" <<EOF
Package: familymon
Version: ${VERSION}
Section: admin
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= ${PY_MINOR}), python3 (<< ${PY_NEXT}), kde-spectacle, sqlite3, libnotify-bin, adduser, util-linux, procps, findutils, openssl, hostname
Recommends: timekpr-next
Maintainer: $(git config user.name) <$(git config user.email)>
Description: Local-first parental-control monitoring
 Captures screenshots and window state, classifies activity locally,
 surfaces schedule conflicts on a LAN dashboard, and drives timekpr-next
 for time/app enforcement. Bundles its Python environment (frozen to the
 tested uv.lock) under /opt/familymon.
EOF
# postinst: the dashboard's system user, the end of the per-user units of
# releases before the root supervisor, then enable and (re)start everything.
# It takes no data or settings over from a home directory: the child owns theirs. Long-running units are restarted so they never
# keep OLD code in memory (the dashboard once ran stale rules for a week).
cat > "$STAGING/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
UNITS_LONG="familymon-capture.service familymon-dashboard.service"
TIMERS="familymon-classify.timer familymon-heartbeat.timer familymon-notify.timer familymon-enforce.timer familymon-chargeback.timer familymon-webblock.timer familymon-retention.timer familymon-study.timer"
PATHS="familymon-routine.path familymon-claims.path"
SOCKETS="familymon-list.socket"
OLD_USER_UNITS="familymon-capture.service familymon-dashboard.service familymon-classify.timer familymon-heartbeat.timer familymon-notify.timer familymon-classify.service familymon-heartbeat.service familymon-notify.service"

if [ "$1" = "configure" ]; then
    if ! getent passwd familymon >/dev/null; then
        adduser --system --group --no-create-home --home /nonexistent --quiet familymon
    fi
    # The page with the child's own list. Not in the group familymon: it must not
    # read what the dashboard may read.
    if ! getent passwd familymon-list >/dev/null; then
        adduser --system --group --no-create-home --home /nonexistent --quiet familymon-list
    fi
    if ! getent passwd familymon-relay >/dev/null; then
        adduser --system --group --no-create-home --home /nonexistent --quiet familymon-relay
    fi
    systemd-tmpfiles --create familymon-line.conf
    if [ -f /etc/familymon/relay.json ]; then
        UNITS_LONG="$UNITS_LONG familymon-relay.service"
        # Connected before there was a report: the parent has not been told yet.
        if [ -n "$2" ] && dpkg --compare-versions "$2" lt 0.0.1+20270102.1830; then
            echo "New: the relay server can read this laptop's day report (docs/reference/relay.md)."
        fi
    fi
    # Empty by default: the parent adds their own account to it (install guide).
    if ! getent group familymon-admin >/dev/null; then
        addgroup --system --quiet familymon-admin
    fi
    # The dashboard password: read by systemd as root, by nobody else.
    if [ -f /etc/familymon/dashboard.env ]; then
        chown root:root /etc/familymon/dashboard.env
        chmod 0600 /etc/familymon/dashboard.env
    fi
    install -d -m 0750 -o root -g familymon /var/lib/familymon
    chown root:familymon /var/lib/familymon
    chmod 0750 /var/lib/familymon
    # The one directory the dashboard may write: routine requests, which
    # familymon-routine.path hands to root. No listing for the group.
    install -d -m 0730 -o root -g familymon /var/lib/familymon/requests
    # Today's list for that page (root writes it), and the one directory it may
    # write: "done, please look", which familymon-claims.path hands to root.
    install -d -m 0750 -o root -g familymon-list /var/lib/familymon-list
    install -d -m 0730 -o root -g familymon-list /var/lib/familymon-list/claims
    # Earlier releases left it readable for the dashboard's account.
    if [ -f /var/lib/familymon/grants.json ]; then
        chmod 0600 /var/lib/familymon/grants.json
    fi

    # Retire earlier releases' per-user units: stop them in every running
    # user manager, then drop enable/mask links from every home. find(1)
    # never follows symlinks and deletes relative to the directory it walked,
    # so a link planted in a home can't redirect the deletion elsewhere.
    for u in $(loginctl list-users --no-legend 2>/dev/null | awk '{print $2}'); do
        systemctl --user -M "$u@" stop $OLD_USER_UNITS 2>/dev/null || true
        pkill -u "$u" -f 'familymon\.cli (capture-run|dashboard)' 2>/dev/null || true
    done
    getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 {print $6}' | while read -r home; do
        [ -d "$home/.config/systemd/user" ] || continue
        find "$home/.config/systemd/user" -mindepth 1 -maxdepth 2 -type l \
            -name 'familymon-*' -delete 2>/dev/null || true
    done

    systemctl daemon-reload || true
    systemctl enable $UNITS_LONG $TIMERS $PATHS $SOCKETS >/dev/null 2>&1 || true
    # The socket starts the page when somebody opens it, with the new code. It
    # does not start while an old page runs.
    systemctl stop familymon-list.service >/dev/null 2>&1 || true
    systemctl restart $SOCKETS || true
    systemctl restart $PATHS || true
    systemctl restart $UNITS_LONG || true
    systemctl start $TIMERS || true
fi
exit 0
EOF
chmod 0755 "$STAGING/DEBIAN/postinst"
cat > "$STAGING/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ]; then
    systemctl disable --now familymon-capture.service familymon-dashboard.service familymon-relay.service \
        familymon-classify.timer familymon-heartbeat.timer familymon-notify.timer \
        familymon-enforce.timer familymon-chargeback.timer familymon-webblock.timer \
        familymon-retention.timer familymon-study.timer familymon-routine.path familymon-claims.path \
        familymon-list.socket familymon-list.service familymon-study-list.service >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$STAGING/DEBIAN/prerm"
cat > "$STAGING/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "purge" ]; then
    rm -f /etc/familymon/relay.json /etc/familymon/relay-portal
    rm -rf /run/familymon-line /run/familymon-relay
    if getent passwd familymon-relay >/dev/null; then
        deluser --system --quiet familymon-relay
    fi
    if getent group familymon-relay >/dev/null; then
        delgroup --system --quiet familymon-relay
    fi
fi
exit 0
EOF
chmod 0755 "$STAGING/DEBIAN/postrm"
cat > "$STAGING/DEBIAN/conffiles" <<EOF
/etc/familymon/messaging_apps.yaml
/etc/familymon/game_apps.yaml
/etc/familymon/schedule_extras.yaml
/etc/sudoers.d/familymon-mcp
EOF

# ---- build + smoke ----------------------------------------------------------
mkdir -p dist
DEB="dist/familymon_${VERSION}_amd64.deb"
dpkg-deb --build --root-owner-group -Zzstd "$STAGING" "$DEB"

echo "---- smoke: CLI runs from the staged venv ----"
"$VENV/bin/python3" -I -c 'import familymon.relay.client'
"$VENV/bin/python3" -I -m familymon.cli --help >/dev/null
echo "---- package info ----"
dpkg-deb -I "$DEB"
echo
echo "built: $DEB"
