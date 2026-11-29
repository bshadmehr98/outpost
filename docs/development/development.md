# Development

```
git clone ... && cd outpost
python -m venv .venv && .venv/bin/pip install -e '.[dev]'   # or: uv venv && uv pip install -e '.[dev]' pip
scripts/check.sh                                            # every gate; green means it exits 0
OUTPOST_INTEGRATION=1 .venv/bin/python -m pytest -q tests/integration   # real Gitea, Docker Hub, the full flow
```

`scripts/check.sh` is the one gate. It runs, in the order CI runs them:

```
scripts/format.sh --check     # ruff format + import order; changes nothing
ruff check outpost tests      # lint; the rules are in pyproject.toml
pyright                       # types, outpost/ and tests/
python -m pytest -q           # unit tests, and tests/test_docs.py: every relative link resolves,
                              # every docs page is in mkdocs.yml
```

`scripts/check.sh --fix` formats the code first (`scripts/format.sh`), then checks. It uses the tools
in `.venv` when there is one. The unit tests take about half a minute and need no network, ssh or
Docker. The integration tests take 30 minutes or more and need Docker and the internet;
[testing](testing.md) describes both.

To run the format and the lint on each commit, install the git hook once in your clone:
`pip install pre-commit && pre-commit install` (rules in `.pre-commit-config.yaml`).

## Before you change something

- [CONTRIBUTING.md](../../CONTRIBUTING.md): how to propose and send a change.
- [AGENTS.md](../../AGENTS.md): the rules in one page (written for AI tools, and the same for people):
  the layers, the guarantees, what needs a design first.
- [design/](../../design/README.md): why Outpost looks like this. [decisions](../../design/decisions.md)
  records the choices and the lessons; a change to a command, a config schema, the workspace, what
  lands on a server or the seal starts as a change record in `design/changes/`.
- [style](style.md): how the code is written. [glossary](../glossary.md): the words it uses.
- [code map](../architecture/code-map.md) and [walkthrough](../architecture/walkthrough.md): where
  things are, and how a command runs through them.

## Layout

```
outpost/
  cli/            the commands: main.py (COMMANDS, the parser), one small file per command
  workspace.py    the workspace layout: Workspace, state, secrets
  config/         servers.yml and mirrors.yml
  system.py       AirGappedSystem: workspace, config, state, secrets and Hosts, in one object
  endpoints.py    how nodes reach Gitea and the egress proxy
  rotate_ca.py    `outpost pki rotate`
  versions.py     pinned Gitea, Docker, Compose, k3s versions and URLs, and the CPU type
  distros.py      distro names and families: bookworm, v3.20, rocky9; os_family from /etc/os-release
  needs/          needs files, lockfile readers, and what Outpost adds (pinned files, tinyproxy)
  fetch/          one module per kind: images, pypi, npm, apt, apk, rpm, files
  box.py          manifest, pack, unpack, signature check
  pki.py          CA, Gitea's certificate, box signing (openssl CLI)
  oci/            pull and push container images over HTTP: refs, registry, layout
  http.py         urllib wrapper: private CA, Host header, auth, downloads, retries for reads
  ssh/            Host.run / write / put / get and the Tunnel (one module per job; see its __init__.py)
  egress.py       the seal: the outpost-egress script and unit; install_seal, seal_host, open_host, seal_status
  hostsfile.py    keep the Gitea name (and the egress proxy's) in /etc/hosts across reboots
  client_config/  the files that point pip, npm, apt, apk, dnf and Docker at Gitea, on nodes and in the config image
  gitea/          setup/ (install over ssh, in seven named steps), upload (one uploader per kind), backup,
                  connect (the tunnel), client (API), packages (the registries), service
  infra/          setup and verify (set_up_infra, verify_infra), upgrade, context (NodeContext),
                  node/ (prepare_node: the steps every node goes through), compose, swarm, k3s, runner,
                  verify (the verifications and their script), proxy/ (the egress proxy: tinyproxy)
  demo/           the demo project: workflow generation, push through Gitea's API, status
  checks/         smoke checks: check, load, run
  hosts/          what each server runs: inspect_server, the state/hosts/ cache, roles, version drift
  report/         the proof report: data (from state/), verdict, html (one function per section)
  ui/             the dashboard: server.py (route tables, same-origin guard), overview.py, files.py,
                  servers_form.py, reach.py (ssh from the page), runs.py, status/, projects/ (folder scan),
                  explain.py, index.html
  lab.py          throwaway servers in Docker (`outpost lab`)
  templates/      what `outpost init` copies (incl. demo/), and the lab server's Dockerfile
tests/            unit tests with a fake SSH host and a fake Gitea speaking real HTTP; test_docs.py for the docs
tests/integration real Gitea container, Docker Hub, and the full flow on the lab
docs/             for people: quickstart, guide/, architecture/, reference/, learn/ (the course)
design/           why and how: decisions, change records, history
scripts/          check.sh (the one gate), format.sh
```

The modules sit in five layers and import only downward; the [code map](../architecture/code-map.md)
gives each module its layer.

## Adding a lockfile format

Write `parse_<format>(path)` in `outpost/needs/python_lockfiles.py` returning `["name==version", ...]`,
or in `outpost/needs/js_lockfiles.py` returning `[NpmNeed(...)]`, add one line to
`read_python_lockfile` or `read_js_lockfile`, add a test.

## Adding an infrastructure type

Create `outpost/infra/<type>.py` with `setup(ctx, hosts, log)` and `verifications(ctx)`, call
`node.prepare_node` for each host first, register it in `TYPES` in `outpost/infra/setup.py` and in
`config.INFRA_TYPES`, add a test with `FakeHost`. It is a design change: start with a change record.
The full checklist (pinned files, runner labels, the demo's deploy job, checks, docs) is in
[`.claude/skills/add-infra-type/SKILL.md`](../../.claude/skills/add-infra-type/SKILL.md); the
[code map](../architecture/code-map.md#where-to-start-for-a-task) lists the others.

## Principles

- Files are the state. The CLI and the dashboard read and write the same workspace.
- No framework. Functions and dataclasses; one idea per file.
- The standard library plus PyYAML. Servers get shell scripts, never Python.
- Every remote step is idempotent and logged. Verification is a separate command that only reads.
