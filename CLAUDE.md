@AGENTS.md

## Claude Code

Read before you change code: `docs/development/style.md` (how the code is written; `outpost/ssh/` is the
model), `docs/glossary.md` (one word per idea) and the sections of `design/current.md` the task touches.

Every task follows one flow. Each step is a skill in `.claude/skills/`:

```text
new task      -> start-task (branch) -> design change? plan-change, then wait for approval
              -> implement-change (tests first) -> sync-docs -> verify-before-done
"push" / "ship it" / "I'm happy"
              -> open-pr -> claude[bot] reviews it on GitHub
answers on GitHub -> address-review -> push -> claude[bot] reviews the new commits
merged        -> finish-task
```

- Never edit on `main`: `.claude/hooks/guard-main.sh` blocks the Edit/Write tools on this repository's
  files there (`OUTPOST_ALLOW_MAIN=1` overrides it). Shell edits and commits are not blocked, so start
  every task with `start-task`.
- "Done" means `scripts/check.sh` exits 0 (format check, ruff, pyright, the unit tests and
  `tests/test_docs.py`). `.claude/hooks/format-python.sh` formats each Python file you edit.
- Work that touches what runs on servers (`egress.py`, `hostsfile.py`, `client_config/`, `infra/`,
  `gitea/setup/`) also needs the `integration-tests` skill, or a plain note that they were not run.
- Skills for this codebase: `add-kind` (a new kind of package in the box), `add-infra-type`,
  `add-distro`, `add-verification`, `add-check`, `add-command`, `write-lesson` (a chapter of
  `docs/learn/`), `integration-tests`. General ones: `debug-failure`, `keep-it-simple`, `triage-issue`,
  `learn-from-reviews`, and `release` (only when the maintainer asks).
- Reviewer agents in `.claude/agents/`: `pr-reviewer`, `test-auditor`, `simplicity-reviewer`,
  `server-script-reviewer` (the shell that runs as root on servers) and `docs-reviewer`. claude[bot] runs
  them on every pull request (`.github/claude-review.md`); run them locally only when the user asks, and
  give each only the branch's commit range.
- `.claude/settings.json`: the gates, read-only `git` and `gh` commands run without asking; commands that
  change real servers (`outpost gitea`, `upload`, `infra`, `egress`, `proxy`, `pki`, `demo push`) always
  ask; pushing to `main`, force-pushing and reading `secrets/` or `backups/` are denied. Machine-only
  settings go in `.claude/settings.local.json` (git-ignored).
- Recommended plugins, enabled in `.claude/settings.json`; install once with
  `/plugin install pyright-lsp@claude-plugins-official` and
  `/plugin install pr-review-toolkit@claude-plugins-official`.
- "The user" in the skills is the person in the session; "the maintainer" owns the repository. Only the
  maintainer accepts change records, merges and releases.
