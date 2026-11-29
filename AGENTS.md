# AGENTS.md: Outpost

A brief for AI coding tools (Claude Code, Codex, Cursor and others) working in this repository.
People follow the same rules; they are in [CONTRIBUTING.md](CONTRIBUTING.md).

## What this is

Outpost (package `outpost-airgap`, import and command `outpost`) is a Python command-line tool, standard
library plus PyYAML, that builds and looks after one **air-gapped system** from a laptop:

1. `fetch` downloads what the projects need (images, wheels, npm tarballs, apt/apk/rpm packages, files)
   into a **box**, a plain folder with a signed manifest;
2. `gitea setup` installs one Gitea server over ssh and **seals** it (iptables: Gitea, DNS and private
   networks only);
3. `upload` pushes the box into Gitea's package registries through an ssh tunnel;
4. `infra setup` prepares the nodes of an infrastructure (compose, swarm or k3s): names, client files,
   trust, package sources, seal, CoreDNS, the runtime and an Actions runner, all from Gitea, after the seal;
5. `infra verify`, `check`, `demo` and `report` prove it works with no internet.

Nothing of Outpost runs on the servers: they get shell scripts, static binaries and small config files over
ssh. Read [design/current.md](design/current.md) before changing behaviour: §2 is the model, §9 the
guarantees the tests check. Why it looks like this: [design/README.md](design/README.md),
[design/decisions.md](design/decisions.md) and [design/changes/](design/changes/).

## Commands

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'   # once
scripts/check.sh                       # every gate: format check, lint, types, unit tests, docs links
scripts/format.sh                      # ruff format + import sort
.venv/bin/python -m pytest -q tests/test_ssh.py -x          # one file, fast loop (pick yours)
OUTPOST_INTEGRATION=1 .venv/bin/python -m pytest -q tests/integration -x   # Docker + internet, ~30 min
outpost lab up                         # throwaway servers in Docker, to try a change for real
```

## Layout

```
outpost/
  ssh/  versions.py  http.py  workspace.py  config/  distros.py         layer 0: no outpost imports above it
  system.py  endpoints.py  needs/  box.py  pki.py  oci/  fetch/          layer 1
  hosts/  egress.py  hostsfile.py  client_config/
  gitea/                                                                 layer 2: setup, upload, API, backup
  infra/  checks/  demo/                                                 layer 3: nodes, runtimes, proxy, verify
  report/  ui/  lab.py  rotate_ca.py  cli/                               layer 4: what people run
  templates/                                                             copied into a workspace or the lab image
tests/            unit tests (FakeHost, FakeGitea in conftest.py); tests/integration: the lab, real Gitea
design/           why and how: README, current.md, decisions.md, changes/, history/
docs/             for people: quickstart, guide/ (use it), architecture/, reference/, learn/ (the course)
scripts/          check.sh (the one gate), format.sh
```

Each package's `__init__.py` has an overview, a usage example, a map of its files and `__all__`
(`docs/development/style.md`). Code outside a package imports only what its `__init__.py` exports.

## Rules

1. **Simple first.** The plainest code that keeps the guarantees. Standard library plus PyYAML; a new
   dependency is a design change. Functions and dataclasses, sequential code, no magic. One idea per
   file; when a module holds two, it becomes a package. The model to copy is `outpost/ssh/`. How code is
   written: [docs/development/style.md](docs/development/style.md).
2. **Layers import only downward** (the table above, design §3). No lazy imports to dodge a cycle.
3. **One word per idea.** Use the words of [docs/glossary.md](docs/glossary.md) in code, docs, logs and
   the dashboard: workspace, box, fetch, upload, seal, verification, check, egress proxy.
4. **Servers are touched only through `outpost.ssh`** (`Host.run/write/put/get`, `Tunnel`), and a `Host`
   comes from the `AirGappedSystem` (`system.host(alias)`, `system.gitea_host`, `system.nodes(name)`).
   Only `ui` and `lab` make their own. Tests replace `outpost.system.Host` with `FakeHost`.
5. **Every setup step is idempotent.** Check, then act: versions are compared before an install, tokens
   are checked against the server before use, files are rewritten whole or merged by a marker. Running a
   command twice changes nothing the second time, and `tests/` proves it for each new step.
6. **The seal is the product.** Nothing may weaken it: REJECT in `filter`, DROP again in `security`, the
   boot unit before Docker and k3s, and runtimes installed *after* the seal so a successful setup proves the
   box was complete. The only exception is the proxy user's owner match on the proxy host. Changing the
   text of `outpost-egress` keeps the "egress script is the current one" verification true. Every runtime
   needs an egress test from inside a container or pod, not only from the host.
7. **Verify the server side, and both halves.** Probe with the request the client will make (GET, not
   HEAD); every "only X" verification also proves "at least one X"; in shell, a pipeline's status is its
   last command's, so check the tool's own exit code. Verifications only read.
8. **Secrets stay secret.** Tokens and passwords never go on a command line (`ps` shows it): send them on
   stdin, in a here-document or an environment variable. Never in `state/`, logs, error messages or the
   report. `secrets/` is mode 600. Never commit `secrets/` or `backups/`.
9. **Files are the state.** The workspace is the database: `servers.yml` and `mirrors.yml` are the config
   (Outpost never rewrites them, except the dashboard on the user's request and `lab up`, which writes the lab's servers.yml), `state/*.json` is what was
   done last. The dashboard runs the CLI and can never do what the CLI cannot.
10. **Errors say what to do.** An error names the server or file, what went wrong and the fix:
    `[dev-1] could not detect an IP address; set it in servers.yml`. Expected errors are `ConfigError`,
    `RuntimeError`, `SshError`, `HttpError` or `ValueError` and end as one line and exit 1.
11. **Design before code.** A change to a CLI command or flag, `servers.yml` / `mirrors.yml` / needs
    schema, the workspace layout, a state file's shape, what lands on a server, the seal, a new kind,
    infrastructure type or distro family, or a dependency starts as `design/changes/NNNN-<name>.md` with
    status `proposed`, and the maintainer accepts it first. Small choices go into `design/decisions.md`.
12. **No backward-compat aliases.** A rename updates every caller, test and doc in the same change. (The
    CLI, the workspace on disk and the files on sealed servers stay compatible unless a change record
    says how to migrate.)
13. **Docs move with the code.** User docs (`docs/`), the course (`docs/learn/`), the design and the
    CHANGELOG are updated in the same change; the `sync-docs` skill has the table. Every relative link
    resolves (`tests/test_docs.py`).
14. **Tests stay offline.** The unit suite needs no network, ssh or Docker: `FakeHost` and `FakeGitea`.
    Real servers only in `tests/integration` (marker `integration`, `OUTPOST_INTEGRATION=1`).
15. **Git.** Work on a branch (`<type>/<slug>`), never on `main`. Commit messages are lowercase
    `area: what changed` (`ssh: split ssh.py into a package`); AI-written commits end with a
    `Co-Authored-By:` line. Push, open a pull request, tag or release only when the user says so; never
    push to `main`.
