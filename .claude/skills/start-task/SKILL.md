---
name: start-task
description: Start any new piece of work on Outpost (feature, fix, docs, lesson, refactor) on its own branch and decide whether it needs a change record. Use as soon as the user asks for a change, before editing any file.
---

# Start a task

1. `git status`. If there are uncommitted changes that don't belong to this task, stop and ask the user
   what to do with them.
2. `git switch main && git pull --ff-only`.
3. `git switch -c <type>/<short-slug>`: `feat/`, `fix/`, `docs/`, `learn/` (a course chapter),
   `refactor/`, `test/`, `chore/` (for example `feat/rpm-upgrade`).
4. Classify the task (AGENTS.md rule 11):
   - **Design change**: it changes a CLI command or flag, the `servers.yml` / `mirrors.yml` / needs /
     check schema, the workspace layout, the shape of a `state/*.json` file, what lands on a server
     (`design/current.md` §7), the seal or the egress proxy (§8), a guarantee (§9), or adds a kind, an
     infrastructure type, a distro family or a dependency. Next: `plan-change`.
   - **Small change**: a fix that restores documented behaviour, docs, a lesson, tests, a refactor that
     keeps behaviour. Next: `implement-change`; a judgment call goes into `design/decisions.md` as a
     `D-` entry.
5. Tell the user in one or two lines: the branch, the classification, the next step.

The whole flow is in `CLAUDE.md`.
