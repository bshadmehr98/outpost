# 0003: An environment for working in the repository, and a docs split

## Status

`accepted` (asked for by the maintainer, 2026-11-29). Being built on the branch
`chore/agentic-environment`.

## Context

Outpost is built by one maintainer with AI coding tools doing much of the typing. After the
cleanup ([0002](0002-readability-cleanup.md)) the rules for the code lived in three places:
`CLAUDE.md` (a page of rules for the cleanup), [docs/development/style.md](../../docs/development/style.md)
and the [glossary](../../docs/glossary.md). Nothing said how a task starts and ends, which changes
need the maintainer's approval first, how a pull request is reviewed, or which file describes the
behaviour the tests should hold. The design lived in `docs/development/decisions.md` and
`docs/architecture/target.md`, between pages written for users.

The sibling projects hone-flow and ragcourt already work this way: an `AGENTS.md` with the rules,
a `design/` folder with a `current.md` that numbers its guarantees, change records with a status,
skills for each step of a task, reviewer agents run on every pull request, and hooks that keep the
basics.

## Problem

- An AI tool (or a new contributor) has to rediscover the rules each session, and some of them
  (the seal, secrets off the command line, idempotent setups, no aliases) are easy to break without
  noticing.
- There is no one place that says what Outpost guarantees and which test proves it.
- Design changes have no place to be proposed and accepted before code is written.
- The docs mix use, learning and design: a reader who wants to run Outpost meets the target map of
  a refactor.

## Options

1. **Leave it as it is.** No work now. The rules stay spread out and implicit, and every review
   catches the same things again.
2. **Only a better `CLAUDE.md`.** Cheap and helps Claude Code. It does not give other tools or people
   the rules, does not record the design or the guarantees, and adds no checks.
3. **The full environment, as in the sibling projects.** Rules, design folder, skills, reviewers,
   hooks, one gate, docs split. More files to keep up to date, but each has one job, and the docs
   links are checked by a test.

## Decision

Option 3:

- **[AGENTS.md](../../AGENTS.md)**: the brief for any AI tool, and the rules (simple first, layers,
  one word per idea, servers only through `outpost.ssh`, idempotent steps, the seal, both halves of a
  verification, secrets, files as state, errors that say what to do, design before code, no aliases,
  docs with the code, offline tests, git). **[CLAUDE.md](../../CLAUDE.md)** imports it and adds what
  is specific to Claude Code.
- **`.claude/`**: skills for the task flow (`start-task`, `plan-change`, `implement-change`,
  `sync-docs`, `verify-before-done`, `open-pr`, `address-review`, `finish-task`, and others such as
  `debug-failure`, `keep-it-simple`, `triage-issue`, `learn-from-reviews`, `release`) and for this
  codebase (`add-kind`, `add-infra-type`, `add-distro`, `add-verification`, `add-check`,
  `add-command`, `write-lesson`, `integration-tests`); reviewer agents (`pr-reviewer`,
  `test-auditor`, `simplicity-reviewer`, `server-script-reviewer`, `docs-reviewer`); hooks:
  `guard-main` (no edits on `main`), `format-python` (formats each Python file edited) and
  `after-push` (says so when a pushed branch has no open pull request); and `settings.json` with the
  permissions (commands that change real servers always ask; pushing to `main` and reading
  `secrets/` or `backups/` are denied).
- **[scripts/check.sh](../../scripts/check.sh)**: the one gate. Format check, ruff, pyright and the
  unit tests, in the order CI runs them. "Done" means it exits 0.
- **[tests/test_docs.py](../../tests/test_docs.py)**: every relative link in every Markdown file
  resolves, and every page of `docs/` is in the site's navigation.
- **`design/`**: [README.md](../README.md) (why Outpost exists), [current.md](../current.md) (the
  design today, with numbered guarantees and their tests), [decisions.md](../decisions.md) (moved
  from `docs/development/`, with D-NNN entries from now on), `changes/` (this record and the two
  before it) and [history/](../history/README.md) (the cleanup's target map, moved from
  `docs/architecture/target.md`).
- **The docs split** ([D-001](../decisions.md#d-001-the-docs-are-split-into-use-and-learning-and-the-design-has-its-own-folder)):
  `docs/` for using Outpost (the quickstart, [guide/](../../docs/guide/01-the-problem.md), renamed
  from `tutorial/`, architecture, reference) and [docs/learn/](../../docs/learn/README.md), a course
  of 20 chapters that teaches the subjects behind Outpost with its code as the example.
- **`.github/`**: a workflow in which claude[bot] reviews every pull request with the reviewer
  agents (its procedure is `.github/claude-review.md`), a pull request template, issue templates and
  `CODEOWNERS`.

## Consequences

- A design change now starts as `design/changes/NNNN-<name>.md` with status `proposed`, and code
  waits for the maintainer to accept it (AGENTS.md, rule 11). Small choices get a D-NNN entry.
- `design/current.md` must move with the code: a change to behaviour updates its section, and a new
  guarantee names its test. Where a guarantee has no test, it says so.
- Some guarantees have no test yet (see [current.md §9](../current.md#9-guarantees)); they are
  candidates for the next work.
- More files to keep true. `sync-docs` has the table of what to update for each kind of change, the
  `docs-reviewer` checks it on every pull request, and `tests/test_docs.py` catches broken links.
- Links to `docs/tutorial/`, `docs/development/decisions.md` and `docs/architecture/target.md` must
  be changed everywhere in this change; there are no redirect pages.
- The code is not changed by this record.

## Migration

None for users: no command, file format or server changes. Contributors read
[AGENTS.md](../../AGENTS.md) first, and run `scripts/check.sh` before a commit.
