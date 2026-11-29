# Contributing to Outpost

Thank you for helping. This page says how to set up, the rules the code follows, how it is tested and
how the design changes. AI coding tools follow the same rules, from [AGENTS.md](AGENTS.md).

## Setup and the one gate

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
scripts/check.sh               # format check, ruff, pyright, unit tests, docs links: "green" means exit 0
scripts/check.sh --fix         # format first, then check
pre-commit install             # optional: format and lint on each commit (.venv/bin/pip install pre-commit)
```

The unit suite needs no network, ssh or Docker. The integration suite needs Docker and the internet, and
takes about half an hour:

```bash
OUTPOST_INTEGRATION=1 .venv/bin/python -m pytest -q tests/integration -x
```

To try a change on real servers without owning any, use the lab: `outpost lab up` starts a Gitea
server and nodes as containers on your laptop ([guide chapter 3](docs/guide/03-lab.md)).

## How the code is written

- [docs/development/style.md](docs/development/style.md): names, order, one idea per file, small
  named steps instead of comments, docstrings, errors, logging, types. `outpost/ssh/` is the model.
- [docs/glossary.md](docs/glossary.md): one word for each idea, in code, docs and messages.
- [AGENTS.md](AGENTS.md) "Rules": the layers, servers only through `outpost.ssh`, idempotent setup, the
  seal, secrets off command lines, verifications with both halves, files as the state.
- [docs/architecture/code-map.md](docs/architecture/code-map.md): where everything is, and where to start
  for the usual changes.

## Tests

[docs/development/testing.md](docs/development/testing.md) describes both suites and their fakes
(`FakeHost`, `FakeGitea`). Every server step gets a test of what it sends, in what order, and that a
second run sends nothing new. Never weaken a test to make it pass.

## Changing the design

[design/](design/README.md) says why Outpost is built the way it is; [design/current.md](design/current.md)
is the design today, with the guarantees the tests check. A change to a command or flag, a config schema,
the workspace layout, a state file, what lands on servers, the seal, or a new kind, infrastructure type,
distro family or dependency starts as a record in [design/changes/](design/changes/) with status
`proposed`. The maintainer accepts it before it is built. Small judgment calls go into
[design/decisions.md](design/decisions.md).

## Docs

Docs change with the code, in the same pull request. There are two tracks:

- **Use and understand Outpost**: [docs/](docs/index.md): the quickstart, the guide, the architecture, the
  reference and the glossary.
- **Learn**: [docs/learn/](docs/learn/README.md), a course in systems engineering that uses Outpost's code
  as its worked example. A chapter that quotes code you change must be updated too. New chapters and
  better explanations are very welcome contributions.

## Pull requests

- One topic per pull request, on a branch named `<type>/<slug>` (`feat/`, `fix/`, `docs/`, `learn/`,
  `refactor/`, `test/`, `chore/`).
- Commit messages are lowercase `area: what changed` (`egress: hook the security table too`); the body
  says why.
- Fill in the [template](.github/pull_request_template.md): what changes, why, what runs on servers, how
  it was tested, which docs changed, and the end of `scripts/check.sh`.
- claude[bot] reviews every push with the reviewers in `.claude/agents/`
  ([how](.github/claude-review.md)); a person approves and merges.

Security problems (a way past the seal, a leaked secret) go to [SECURITY.md](SECURITY.md), not an issue.
