---
name: add-command
description: Add or change an Outpost CLI command or flag - one file in outpost/cli/, its place in COMMANDS, --help text, exit codes, the dashboard's allowed commands and the reference docs. Use when the command line changes.
---

# Add a command

A new command or flag is a design change (`plan-change` first).

1. `outpost/cli/<command>.py` with `add_parser(commands)` (declares the flags, sets `run`) and
   `run(args) -> int`: a short recipe that loads the `AirGappedSystem`, calls one or two functions of the
   package that does the work, and prints the outcome through `cli/output.py` (the only place that
   prints). No logic in the CLI.
2. Its module in `COMMANDS` in `outpost/cli/main.py`, in the order a user meets it, and a line in the
   `outpost/cli/__init__.py` docstring, which is `outpost --help`.
3. Errors: raise `ConfigError`, `RuntimeError`, `SshError`, `HttpError` or `ValueError` with a message
   that says what to do; `main()` turns them into one line and exit 1. Return 1 for "ran, but something
   failed" (a verification), 0 for success.
4. Progress lines that start with `==> ` (with `[i/n]` when the steps are known) become the dashboard's
   step list.
5. Dashboard: if the page should run it, `ALLOWED_COMMANDS` in `ui/runs.py`, a summarizer in
   `ui/explain.py`, and known failures in its pattern table.
6. Tests: `tests/test_cli.py` / `test_cli_commands.py` (parser, exit codes, output), plus the package's
   own tests.
7. `sync-docs`: `docs/reference/cli.md`, the guide chapter, `design/current.md` §4.
