#!/usr/bin/env bash
# Nightly: upgrade familymon's locked Python deps to latest, run the full test
# suite against the upgraded set, and commit+push the new uv.lock ONLY on green.
# On red, the lock and the venv roll back — the environment never rots, and no
# untested dependency set ever reaches a deployed machine.
#
# Cron (user, alongside the yt-dlp/mise upgraders):
#   45 20 * * * <repo>/scripts/uv-upgrade.sh
#
# pyproject constraints stay deliberately loose (>=); uv.lock is the tested
# snapshot that `uv sync` reproduces on the target laptop.
set -uo pipefail
export PATH="$HOME/.local/bin:/usr/bin:/usr/local/bin:/bin:${PATH:-}"

# Cron has no SSH agent, and the GitHub key is passphrase-protected — adopt
# the desktop session's systemd-managed agent socket so the push step works.
# If the session is down, the night is skipped (logged) and the next run
# catches up.
AGENT_SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/openssh_agent"
[ -z "${SSH_AUTH_SOCK:-}" ] && [ -S "$AGENT_SOCK" ] && export SSH_AUTH_SOCK="$AGENT_SOCK"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG="${XDG_STATE_HOME:-$HOME/.local/state}/familymon-deps-up.log"
mkdir -p "$(dirname "$LOG")"
[ -f "$LOG" ] && { tail -n 1000 "$LOG" >"$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"; }
exec >>"$LOG" 2>&1

echo "================ deps up     $(date -Is) ================"
cd "$REPO" || exit 1

# One at a time.
exec 9>"$REPO/.git/uv-upgrade.lock"
flock -n 9 || { echo "another run holds the lock; skipping"; exit 0; }

SUBJECT="chore(deps): nightly locked-dependency upgrade (tests green)"

# Take back this script's own commits that never reached origin/main. Left
# here, they would keep main from following it, and the next night makes a new
# one anyway.
drop_unpushed() {
    while ! git merge-base --is-ancestor HEAD origin/main &&
        [ "$(git log -1 --format=%s)" = "$SUBJECT" ] &&
        [ "$(git diff --name-only HEAD~1 HEAD)" = uv.lock ]; do
        echo "dropping the unpushed commit $(git rev-parse --short HEAD)"
        git reset -q --keep HEAD~1 || return 1
    done
}

# Don't manage a lockfile that has local, uncommitted edits — not ours to lose.
# Unless a run of this script was cut short (shutdown, failed commit) and the
# file is still exactly what that run wrote.
UNFINISHED="$REPO/.git/uv-upgrade.unfinished"
if ! git diff --quiet -- uv.lock; then
    if [ "$(sha256sum <uv.lock)" != "$(cat "$UNFINISHED" 2>/dev/null)" ]; then
        echo "uv.lock has uncommitted changes; skipping"
        exit 1
    fi
    echo "restoring uv.lock after an unfinished run"
    git checkout -- uv.lock || { echo "could not restore it; skipping"; exit 1; }
fi
rm -f "$UNFINISHED"

# Agent sessions push to main from worktrees, so this checkout may be behind.
# Upgrading an old main would only make a commit that cannot be pushed.
if [ "$(git rev-parse --abbrev-ref HEAD)" = "main" ]; then
    git fetch -q origin main || { echo "fetch failed; skipping"; exit 0; }
    drop_unpushed
    if ! git merge -q --ff-only origin/main; then
        echo "main cannot be brought up to origin/main (local commits or uncommitted files); skipping"
        exit 1
    fi
fi

uv lock --upgrade; rc_lock=$?
if [ $rc_lock -ne 0 ]; then
    echo "uv lock --upgrade failed (rc=$rc_lock); restoring"
    git checkout -- uv.lock
    exit 1
fi

if git diff --quiet -- uv.lock; then
    echo "already current"
    exit 0
fi
sha256sum <uv.lock >"$UNFINISHED"

echo "---------------- lock changed; testing  $(date -Is) ----------------"
git --no-pager diff --stat -- uv.lock
# `uv run` syncs the venv to the upgraded lock before running the suite.
uv run --all-extras pytest -q; rc_test=$?

if [ $rc_test -eq 0 ]; then
    git commit -m "$SUBJECT" -- uv.lock; rc_commit=$?
    if [ $rc_commit -ne 0 ]; then
        echo "commit failed; the next run restores uv.lock"
        exit 1
    fi
    rm -f "$UNFINISHED"
    rc_push=-
    if [ "$(git rev-parse --abbrev-ref HEAD)" = "main" ]; then
        git push origin main; rc_push=$?
        if [ $rc_push -ne 0 ]; then
            echo "push failed" # somebody pushed during the tests, or no network
            drop_unpushed && uv sync --all-extras
            exit 1
        fi
    fi
    echo "================ done: upgraded (commit=$rc_commit push=$rc_push)  $(date -Is) ================"
else
    echo "tests FAILED on upgraded deps (rc=$rc_test) — rolling back"
    git checkout -- uv.lock && rm -f "$UNFINISHED"
    uv sync --all-extras   # restore the venv to the last-good lock
    echo "================ done: rolled back  $(date -Is) ================"
    exit 1
fi
