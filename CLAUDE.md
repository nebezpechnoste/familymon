# Claude Code entry point: the agent guide is shared with other tools via AGENTS.md.
@AGENTS.md

## Code review before every push

Before you push a code change you made in this repository, run the `/code-review` skill on everything that is about to be pushed. This is not optional, however small the change is.

1. Commit or finish the change, with the tests green.
2. Run `/code-review` on the unpushed changes. Leave out another session's uncommitted work in the same folder.
3. Fix the real problems it finds, or tell the user why one is left as it is. Run the tests again. If the fixes are more than trivial, review them too.
4. Push. Tell the user what the review found.

Code means anything that runs or ships: Python, the Chrome extension, the Android app, scripts, units, packaging, CI and default configs. A change to documentation only does not need it, and neither does the nightly `uv.lock` upgrade, which a script pushes. If the review cannot run, do not push: say so and ask.
