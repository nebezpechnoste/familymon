# Contributing to familymon

Thanks for your interest. Familymon is a small project maintained in spare
time, so please open an issue to discuss anything bigger than a bug fix before
you write code.

## Ground rules

- **Disclosed monitoring only.** See [Who it is for](README.md#who-it-is-for) in
  the README. Features
  whose purpose is to hide monitoring from the monitored person will be
  declined.
- **Trust-resistant signals.** Never let the monitored user control a signal
  that turns monitoring or enforcement off. (Example: GameMode was rejected as
  a "game running" signal because anyone can wrap any process in
  `gamemoderun`.) Detect from installed or system state instead.
- **Privacy by default.** Screenshots stay on the machine that captured them.
  Windows on the messaging list (`messaging_apps.yaml`) are never captured to
  image. Chats that the list misses are; web chats are recognised by the tab's
  title only ([the gaps](docs/concepts.md#82-messaging-redaction)). Don't
  weaken this, and don't add network egress without an explicit, documented
  opt-in.
- **Tests never touch real processes or real user state.** Destructive code
  paths (killing processes, applying timekpr limits, writing browser policy)
  must be tested only against things the test itself spawned or created in a
  temp dir.

## Development

Where the code is: [architecture](docs/develop/architecture.md). Test rules, the
package and releases: [testing and shipping](docs/develop/testing-and-shipping.md).
All pages: [docs/README.md](docs/README.md).

```bash
uv sync --all-extras
uv run pytest -q             # Python suite
node --test tests/js/*.test.mjs   # Chrome extension rules (also run by pytest)
```

`uv.lock` is committed and refreshed nightly by `scripts/uv-upgrade.sh`, but
only when the tests pass. Keep `pyproject.toml` constraints loose (`>=`).

## Pull requests

- Keep each PR to one focused change, with tests for new behaviour.
- In the description, say what you verified and on which distribution and
  Plasma version (the capture works on KDE Plasma 6 on Wayland only).
- By contributing you agree that your contribution is licensed under
  GPL-3.0-or-later.
