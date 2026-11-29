---
name: sync-docs
description: Update every file an Outpost change affects - design/current.md, docs/ (guide, architecture, reference), the course in docs/learn/, README, glossary, CHANGELOG, AGENTS.md. Use after implementing any change and before verify-before-done; reviewers use the same table to find missing updates.
---

# Keep the docs in sync

Look at `git diff main...HEAD --stat` and the diff, then apply every row that matches:

| If the change... | Update |
|---|---|
| changes behaviour | `design/current.md` (its section, §9 guarantees), the matching `docs/architecture/` page, the `docs/guide/` chapter that shows it |
| adds or changes a command or flag | `docs/reference/cli.md`, `outpost/cli/__init__.py` docstring (it is `outpost --help`), `design/current.md` §4, the guide chapter |
| changes `servers.yml`, `mirrors.yml`, needs or checks | `docs/reference/servers.md`, `needs.md` or `checks.md`, `design/current.md` §5, `outpost init`'s templates in `outpost/templates/workspace/` |
| changes the workspace layout or a `state/` file | `docs/reference/workspace.md`, the `outpost/workspace.py` docstring, `design/current.md` §6 |
| changes what lands on a server | `design/current.md` §7, `docs/architecture/nodes.md` / `gitea.md` / `proxy.md` |
| changes the seal | `docs/architecture/egress.md`, `design/current.md` §8, `docs/learn/08-firewall.md` |
| changes code a lesson quotes or links | the chapter in `docs/learn/` (grep it for the file and function name); excerpts must match the code |
| teaches something new worth learning | a section in a `docs/learn/` chapter, or a new chapter (`write-lesson`) |
| adds a word | `docs/glossary.md` |
| bumps a pinned version | `outpost/versions.py`, `design/current.md` §10, the README and docs that name it |
| adds, moves or renames a module | the package `__init__.py` map, `AGENTS.md` "Layout", `docs/architecture/code-map.md` |
| is visible to users | `CHANGELOG.md`, the unreleased section: Added / Changed / Fixed / Removed |
| implements a change record | its status: `implemented in <next version>` |
| is a judgment call without a record | `design/decisions.md`, next `D-` number |
| teaches a lesson the hard way | `design/decisions.md` "What we learned", and the "What went wrong here" of the matching lesson |
| changes a rule or command contributors use | `CONTRIBUTING.md`, `AGENTS.md`, the skill in `.claude/skills/`, `docs/development/` |

Rules:
- Every relative link must resolve and every `docs/` page must be in `mkdocs.yml`'s nav:
  `.venv/bin/python -m pytest -q tests/test_docs.py`.
- Code excerpts in docs are copied from the code, not retyped; commands are ones that really work.
- Write for the reader of that page: plain words, short sentences, the glossary's words.
