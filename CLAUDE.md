# Claude Code entry point: the agent guide is shared with other tools via AGENTS.md.
@AGENTS.md

## Every change in a worktree of its own

Several sessions work on this repository at the same time. So do not edit files in the main checkout: before the first edit, enter a worktree with the EnterWorktree tool, named after the task. Reading there is fine.

- **`private/`** has to be there as a link to the main checkout's (`.claude/settings.json` sets it up). Check with `ls private/publish-denylist.txt`. If it is missing, run `ln -s "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/private" private`. Without it the pre-push guard refuses, and `scripts/build-deb.sh` makes a new signing key for the Chrome extension.
- **`.venv` and `dist/`** belong to the worktree. Run `uv sync --locked --all-extras` once. Build and publish a package from the same worktree, rebased on `origin/main` and with everything committed: the later build wins on the laptop, whatever it lacks. Only `dist/repo`, the package repository with the older versions, is shared: it stays in the main checkout.
- **Push** with `git fetch`, `git rebase origin/main`, the tests, the review below, then `git push origin HEAD:main`. Never force.
- **The main checkout** stays on `main` and falls behind until the nightly upgrade (`scripts/uv-upgrade.sh`) brings it along. Uncommitted files there can stop that, so do not leave any.
- **When the work is pushed,** offer to remove the worktree. Do not remove one that belongs to another session.

## Commit private changes right away

After you change anything in `private/` or a setting on a laptop, run `private/commit.sh` in the same session, without asking. It commits and pushes everything in `private/`, except what looks like a secret, and first copies the current settings from the laptops, so do not edit those copies by hand. It also runs every night from cron. If it reports a problem, tell the user. These changes are data and notes, so they need no code review; a change to a script in there does.

## Code review before every push

Before you push a code change you made in this repository, run the `/code-review` skill on everything that is about to be pushed. This is not optional, however small the change is.

1. Commit or finish the change, with the tests green.
2. Run `/code-review` on the unpushed changes (`origin/main..HEAD`).
3. Fix the real problems it finds, or tell the user why one is left as it is. Run the tests again. If the fixes are more than trivial, review them too.
4. Push. Tell the user what the review found.

Code means anything that runs or ships: Python, the Chrome extension, the Android app, scripts, units, packaging, CI and default configs. A change to documentation only does not need it, and neither does the nightly `uv.lock` upgrade, which a script pushes. If the review cannot run, do not push: say so and ask.
