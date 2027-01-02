# Testing and shipping

Running the tests, building the `.deb`, releasing it, CI, the pre-push leak guard and the extension signing key. All pages: [docs/README.md](../README.md).

All commands here run on the dev machine, not on `kid-laptop`, and need no root unless stated.

## Running tests

Python (uses the locked environment):

```
uv run pytest -q
```

The MCP server needs the optional `mcp` extra (`mcp>=2.3`, the official Python SDK, 2.x `MCPServer` API). Without it `tests/test_mcp_server.py` cannot run, so use `uv run --extra mcp pytest -q`; `familymonctl mcp` in a checkout without the extra exits with "the MCP server needs the 'mcp' extra". CI uses `uv run --python 3.14 --all-extras --locked pytest -q`, which includes it. `tests/test_ops.py` and `tests/test_mcp_server.py` call the operations and the tools in-process with a fake timekpr transport; nothing real is touched. The extension rules are tested with node (`tests/js/rules.test.mjs`) and are run from pytest by `tests/test_extension_js.py`, which is skipped when `node` is not installed. It passes files, not a directory, to `node --test` because older node treats a directory as a module. CI installs node 22 and nothing else system-wide.

The Android app is built and tested on its own: [android/README.md](../../android/README.md#test). Name no module in the Gradle command, so that the tests and the lint of all three run. The dashboard routes it uses are a contract ([Dashboard API](../reference/dashboard-api.md)), and `tests/test_extra_time.py` checks the example there against the real answer.

The unit tests use mocks for the desktop. A change to capture, blocking, limits, units or packaging is also tried on the [test laptop](test-vm.md), a virtual machine with a real KDE session: `scripts/vm/vm.sh check dist/familymon_<version>_amd64.deb`.

Test files live in `tests/` and mirror modules (for example `test_heuristics.py`, `test_webblock.py`, `test_recovery.py`).

The docs are tested too. `tests/test_docs_links.py` checks every relative link and heading anchor in the Markdown files at the repository root and under `docs/`, that `docs/README.md` names every page under `docs/`, and that the `docs/` paths named in `familymon/`, `scripts/` and `deploy/` exist. It does not check external links. Run the tests after moving a page or renaming a heading.

## Shared examples of the to-do list

`tests/data/todo_examples.json` says what the rules of the to-do list (`familymon/policy/todo_rules.py`) give in cases that are easy to get wrong: midnight in three time zones, the days when the clocks change, a task added to an open day, something sent twice. Any program that has these rules can run them, whatever language it is in. familymon does it in `tests/test_todo_examples.py`, with the computer in two time zones that are not the family's.

Each example has a `name`, the family's time `zone`, and `steps` that begin with an empty list. A step has:

- `at`: the moment, in UTC. "Today" is its date in `zone`.
- `do`, with the fields that it needs:

| `do` | Fields |
|---|---|
| `add` | `task` (the id, and the title too). `weekdays`, 0 is Monday; without them it is a one-off task. `start`, without it today. `study`, the goal as in `todo.json`. `school_time`: is it school time now, by the lessons? |
| `claim`, `approve`, `send_back` | `task`, `day`, and the `id` of what is said |
| `remove` | `task` |
| `study` | `themes`: for each theme the questions in all (`total`), `closed` and `right`. Every study task of today is judged by them |
| `look` | none, it changes nothing |

- `gives`, except for `look`: `changed`, `nothing new` (the list is the same as before) or `refused`.
- `then`, where there is something to check after the step. `today` is the date. `days` has for each date whether the list `holds` it, and how each of its `tasks` stands. `held` names the days that are held, of today and the 13 days after it.

A program must refuse an example with a field that it does not know, or it would pass without checking it. Write down what is right by the rules and not what the program says.

## Test rules

Safety: tests and dev runs must never touch real processes or real user state.

- Destructive paths (process sweeps, kills) are tested only against processes the test itself spawned. A sweep test that used the default browser list against the dev uid once killed the developer's browser.
- The process sweep refuses to run against uid 0 and refuses to kill without root, which protects a dev machine's own browser. Do not weaken those guards to make a test pass.
- Do not run `enforce`, `capture-once`, `capture-run`, `notify-tick` or timekpr commands from tests. Use temporary state directories (`FAMILYMON_STATE_DIR`, `FAMILYMON_CONFIG_DIR`).
- Never take a raw screenshot of the monitored user's session for diagnostics. It bypasses messaging redaction. Use the desktop's notification history, D-Bus state, or familymon's own redacting capture.
- Jobs that only report (chargeback, `events`, the dashboard) open the kid's DB read-only (`mode=ro`). Keep tests consistent with that.

Gate on real exit codes. Never chain a test run through a pipe into a build or publish:

```
# wrong: the pipe hides pytest's exit code
uv run pytest -q | tail && scripts/build-deb.sh

# right: separate steps, check each result
uv run pytest -q
echo $?
```

Run verify and ship as separate calls.

## Dependency policy and nightly upgrader

Environments are kept continuously upgraded. `uv.lock` is a tested snapshot, never frozen.

`scripts/uv-upgrade.sh` (intended for user cron, example `45 20 * * *`):

1. Adopts `$XDG_RUNTIME_DIR/openssh_agent` if `SSH_AUTH_SOCK` is unset.
2. Takes `flock -n` on `.git/uv-upgrade.lock`; skips if held.
3. If `uv.lock` has uncommitted changes: restores it when an interrupted run left them (`.git/uv-upgrade.unfinished` holds the checksum of what the script wrote), otherwise skips the night and exits 1.
4. On `main`, fetches and fast-forwards to `origin/main`: changes are pushed from worktrees, so this checkout is often behind. First drops its own commits from an earlier night that were never pushed. Skips the night if the fetch fails, and exits 1 if `main` cannot follow (local commits, or uncommitted edits to the same files).
5. Runs `uv lock --upgrade`; on failure restores the lock, exits 1.
6. If the lock is unchanged, exits 0 ("already current").
7. Runs `uv run --all-extras pytest -q`. On green, commits `chore(deps): nightly locked-dependency upgrade (tests green)` and pushes `origin main` only if on `main`. If the push fails, drops the commit again and exits 1.
8. On red, runs `git checkout -- uv.lock` and `uv sync --all-extras`, exits 1.

Log: `${XDG_STATE_HOME:-~/.local/state}/familymon-deps-up.log`, trimmed to 1000 lines. It runs the test suite, so it also spawns test processes; the test rules apply.

## Building the deb

```
scripts/build-deb.sh
```

Writes `dist/familymon_<VERSION>_amd64.deb`. Changes the local tree only (`dist/`, a temp staging dir, and `private/chrome-extension-key.pem` if it must be generated).

- Version: `<pyproject version>+<YYYYMMDD.HHMM>.g<short sha>[.dirty]`.
- Bundles a relocatable venv at `/opt/familymon/venv` (`uv venv --relocatable`, `uv sync --frozen --no-dev --extra dashboard --extra analyze --extra mcp --no-editable`). The `dev` extra (pytest, ruff, the test HTTP client) is deliberately not synced into the package. `/usr/bin/familymonctl` is a wrapper that runs `/opt/familymon/venv/bin/python3 -I -m familymon.cli`; [why `-I`](tamper-resistance.md#mcp-server-and-familymon-admin).
- Checks: the venv python resolves to system python3; the staged `familymon` package is byte-identical to the working tree (else exit 1). A smoke test runs `familymon.cli --help` from the staged venv.
- Depends: `python3` (matching the build host's minor version), `kde-spectacle`, `sqlite3`, `libnotify-bin`, `adduser`, `util-linux` (`runuser`), `procps` (`pkill`), `findutils`, `openssl` and `hostname` (both for the dashboard certificate). Recommends: `timekpr-next`. The `analyze` extra declares only what the built pipeline imports (`imagehash`, `pillow`); the OCR, keyword and local-VLM stages stay on the plan and bring their dependencies (`pytesseract` with `tesseract-ocr`, `scikit-learn`, an HTTP client for Ollama) back when they are built. `httpx` remains in the `dev` extra only because FastAPI's test client needs it.
- Conffiles: `/etc/familymon/{messaging_apps,game_apps,schedule_extras}.yaml` and `/etc/sudoers.d/familymon-mcp`. The sudoers file (mode 0440) lets the `familymon-admin` group run `familymonctl mcp` without a password; the build runs `visudo -c` on `deploy/deb/sudoers/familymon-mcp` first and fails if it does not parse, because a broken sudoers file locks sudo out. The postinst creates the empty system group `familymon-admin`.
- Installs the system units (services, timers, path units and the socket) from `deploy/deb/systemd-system/` to `/usr/lib/systemd/system/` (the deb ships no user units; `deploy/systemd/user/` holds units for running `familymonctl capture-run` inside your own session on a developer machine, never for installs; their `ExecStart` has a fixed checkout path, so change it to yours first), and `familymon.desktop` (`NoDisplay=true`, used as the notification `desktop-entry` hint) and `familymon-list.desktop` ("My to-do list" in the menu).
- Builds the Chrome extension into `/usr/share/familymon/chrome-extension` with version `1.<yymm>.<d>.<Hmm>`. Each build must have a higher version or Chrome keeps the old one.
- postinst: on `configure` only: creates the `familymon` system user and group; forces `/etc/familymon/dashboard.env` to root:root 0600 if present; makes `/var/lib/familymon` root:`familymon` 0750 and `/var/lib/familymon/requests` 0730; creates the system user `familymon-list` with `/var/lib/familymon-list` and its `claims/`; stops the old per-user units in every running user manager and `pkill`s old `familymon.cli capture-run|dashboard` processes; deletes `familymon-*` symlinks (enable and mask links) under every home's `~/.config/systemd/user` with `find -delete` (no symlink following); `daemon-reload`; enables the capture and dashboard services, `familymon-routine.path`, `familymon-claims.path`, `familymon-list.socket` and all eight timers (classify, heartbeat, notify, enforce, chargeback, webblock, retention, study); restarts the path units, the socket and the two services and starts the timers.
- prerm: on `remove` only, `systemctl disable --now` for the services, the two path units, the socket and the eight timers. On purge, postrm cleans up the relay files, account and group.
- The [relay](../reference/relay.md) uses `websockets` from the dashboard extra. The build imports the client from the staged venv. postinst creates the relay account and socket directory and restarts the service on upgrade if paired.
- Compression: `dpkg-deb --build --root-owner-group -Zzstd`.

Parent decides: the package enables every unit itself. Units that need configuration skip themselves via `ConditionPathExists` until `policy.yaml` (or `dashboard.env`) exists, so a fresh install does nothing until the parent's policy is in place. Changes to the postinst touch a kid's laptop on every unattended upgrade: test them on the [test laptop](test-vm.md), never on a real family's machine.

Verify: `dpkg-deb -I dist/familymon_*.deb` and `dpkg-deb -c dist/familymon_*.deb`. Undo: delete the file in `dist/`.

## Publishing to an apt repo

`scripts/publish-deb.sh` builds a flat repo and pushes it over ssh. Requires `FAMILYMON_APT_HOST=user@host` (or `private/deploy.conf`, which it sources if present); aborts if unset. A value in the environment wins over the file, so a second laptop can be named for one run: run the one-time setup below for it once, then `FAMILYMON_APT_HOST=user@host scripts/publish-deb.sh`.

A release, in order. Each step is a separate command; check it before the next.

1. `uv run --extra mcp pytest -q`, then `uv run ruff check` and `uv run ruff format --check`.
2. Commit. An uncommitted change to a tracked file puts `.dirty` in the version.
3. `scripts/build-deb.sh`.
4. `FAMILYMON_APT_HOST=user@host scripts/publish-deb.sh`.
5. Install it on the laptop, or let unattended upgrades do it (see Safety below): [Update familymon](../operate/install.md#update-familymon).
6. On the laptop: `sudo familymonctl health`.

The version comes from `pyproject.toml`, the build time and the commit; the scripts make no tag and no release notes.

One-time setup (touches the remote, needs sudo there):

```
FAMILYMON_APT_HOST=user@host scripts/publish-deb.sh --setup
```

Creates `/srv/familymon-apt` owned by the login user and writes `/etc/apt/sources.list.d/familymon.sources.list` with `deb [trusted=yes] file:/srv/familymon-apt ./`.

Publish:

```
FAMILYMON_APT_HOST=user@host scripts/publish-deb.sh
```

Steps: pick the newest `dist/familymon_*_amd64.deb` (exit 1 if none), refuse it if its commit lacks something that is on `origin/main` (`FAMILYMON_PUBLISH_BEHIND=1` overrides; `FAMILYMON_PUBLISH_OFFLINE=1` when GitHub cannot be reached), copy to `dist/repo` of the main checkout (all worktrees share it, so the older versions stay available), keep the 3 newest, run `dpkg-scanpackages --multiversion`, gzip `Packages`, write `Release`, `rsync -az --delete` to the host, then `apt-get update` remotely and show `apt-cache policy familymon`.

Safety:

- The repo is unsigned and relies on `[trusted=yes]`. Treat the host as trusted.
- The script comment assumes the target's unattended-upgrades allows `origin=*`, so new versions install unattended. The repo does not configure that.
- If the laptop behaves like the old version after an upgrade, see [Stale code after upgrade](../operate/troubleshoot.md#stale-code-after-upgrade).
- Run the tests (separate step) and `familymonctl health` on the target before shipping each iteration; keep capture running.

## CI

`.github/workflows/tests.yml`: runs on push to `main` and on every pull request, on `ubuntu-latest`, with a read-only `GITHUB_TOKEN`. Steps: `actions/checkout`, `astral-sh/setup-uv`, `actions/setup-node` (node 22), then `uv run --python 3.14 --all-extras --locked pytest -q`. The action versions are whatever the file pins; Dependabot bumps them (below). A second job, `lint`, runs `uv run ruff check` and `uv run ruff format --check` over `familymon`, `tests` and `scripts`; the tree has been clean since 2026-10-20, so any new finding fails CI. Run both locally before pushing (`uv run ruff check --fix` and `uv run ruff format` fix most of it). The one-off formatting commit is listed in `.git-blame-ignore-revs`; run `git config blame.ignoreRevsFile .git-blame-ignore-revs` once so local blame skips it, as GitHub's blame view already does. Note for the maintainer: a `gh` token without the `workflow` scope cannot merge a PR that edits a workflow file; merge such a PR with git over SSH (`git fetch origin pull/N/head`, merge, push) or run `gh auth refresh -s workflow` once.

GitHub-side checks on the public repository, all free for a public repo (set up 2026-10-19):

- **Dependabot alerts and security updates**: an alert and a PR when a locked Python or npm dependency has a published vulnerability. The nightly upgrader usually gets there first; such a PR can be closed. `.github/dependabot.yml` also opens one grouped PR a month for new major versions of the workflow's Actions. Python packages are deliberately not managed by Dependabot (see the dependency policy above).
- **CodeQL** default setup for Python, JavaScript and Actions: scans every push to `main`, every PR and weekly. Findings land in the Security tab and never fail a build.
- **Ruleset "protect main"**: blocks force-pushes and deletion of `main` for everyone, maintainer included. A history rewrite needs the ruleset disabled first, then re-enabled.
- **CodeRabbit** (`.coderabbit.yaml`): reviews pull requests only, skips Dependabot's PRs, and carries the project's privacy and safety rules as path instructions. Direct pushes to `main` are not reviewed, so open a PR for anything non-trivial. The app is installed on this repository only, never on the maintainer's private repository.

## Pre-push leak guard (maintainer)

`.githooks/pre-push` blocks pushes that would publish private strings. Enable once per clone:

```
git config core.hooksPath .githooks
```

- Reads an extended-regex denylist, one pattern per line, `#` comments, case-insensitive. Default `private/publish-denylist.txt`; override with `$FAMILYMON_DENYLIST`.
- Fails closed: a missing denylist makes the push exit 1.
- Scans commit messages, author and committer identity, and added lines (not removed lines). New branch: everything not on any remote. Existing branch: `remote..local`.
- Prints up to 20 hits and exits 1 on any match.
- Read-only (runs `git log`). `private/` is gitignored; keep the denylist there. Never commit its contents or put real names, hostnames or addresses in public files.

## Extension signing key

- Key: `private/chrome-extension-key.pem`, RSA 2048 via `openssl genrsa`, chmod 0600, gitignored. Never commit or publish it.
- `build-deb.sh` generates it if missing. Build manually:

```
familymonctl extension build --key private/chrome-extension-key.pem --out <dir> [--version V]
```

  Writes `familymon.crx`, `update.xml`, `id`, `version`. Needs `openssl`, not root.
- The extension id derives from the public key (first 16 bytes of the SHA-256 of the DER public key, mapped to a-p). A lost key only changes the extension id; the build generates a new key and the policy picks up the new id.
- Chrome fetches updates via a `file://` update manifest, and the policy force-installs `<id>;file://<dir>/update.xml`.
- Back up the key privately if you want a stable id across rebuilds.
