---
name: implement-change
description: Build an accepted change record or a small change to Outpost test-first, then update the docs and verify. Use after plan-change is approved, or directly for fixes, refactors, tests and docs.
---

# Implement a change

1. Re-read the accepted change record (if any), the `design/current.md` sections it changes,
   `docs/development/style.md` and the package's `__init__.py` map.
2. **Tests first.** Write the tests and watch them fail for the expected reason:
   - server work: drive it with `FakeHost` (`tests/conftest.py`) and assert on the scripts and files sent,
     their order (the seal before the runtime install), and that a second run sends nothing new;
   - Gitea API or registry work: `FakeGitea`;
   - every error path, with its message ("[alias] ... ; do this");
   - for a bug: a test that reproduces it (`debug-failure`).
3. **Implement** the smallest code that passes (`keep-it-simple`): the right layer (AGENTS.md), servers
   only through `outpost.ssh`, `log=print` for progress, errors that say what to do, glossary words.
   Shell that runs on a server: `set -euo pipefail` is on (Host.run), quote with `shlex.quote`, no secret
   on a command line, safe to run twice.
4. Fast loop: `.venv/bin/python -m pytest -x -q <paths>`, `.venv/bin/ruff check outpost tests`,
   `.venv/bin/pyright`. The format hook formats each file you edit.
5. Commit each green step: `area: what changed`, lowercase; the body says why.
6. Run `sync-docs`, then `verify-before-done`. Server-side changes: `integration-tests`.
7. Report to the user: what changed, which tests prove it, what was not run. Then wait for "push" /
   "ship it" / "I'm happy", which starts `open-pr`.
