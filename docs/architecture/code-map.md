# Code map

Every package and module of `outpost/`, one line each, and where to start reading for a given task.
For how the pieces work together, read the [overview](overview.md) and then the
[walkthrough](walkthrough.md), which follows three commands through these files.

## Layers

The code is in five layers. A module imports only from its own layer or the ones below it, never
from above, and there are no lazy imports to get around that. (The same table is in
[AGENTS.md](../../AGENTS.md).)

| layer | what | modules |
|---|---|---|
| 0 | the base: no Outpost imports from above | `ssh/`, `versions.py`, `http.py`, `workspace.py`, `config/`, `distros.py` |
| 1 | the system and what it is made of | `system.py`, `endpoints.py`, `needs/`, `box.py`, `pki.py`, `oci/`, `fetch/`, `hosts/`, `egress.py`, `hostsfile.py`, `client_config/` |
| 2 | Gitea | `gitea/` |
| 3 | nodes, runtimes, proving it works | `infra/`, `checks/`, `demo/` |
| 4 | what people run | `report/`, `ui/`, `lab.py`, `rotate_ca.py`, `cli/` |

Each package's `__init__.py` starts with an overview, a short usage example and a map of its files,
and lists in `__all__` the only names code outside the package may use. Read that first.

## Every module

### Layer 0

| module | what it does |
|---|---|
| [`ssh/`](../../outpost/ssh/__init__.py) | run commands and copy files on a server, over ssh and scp; the model package for the style |
| `ssh/host.py` | `Host`: `run`, `write`, `put`, `get`, `ip`, `facts`; the only two places that start ssh and scp |
| `ssh/tunnel.py` | `Tunnel`: a local port that leads to a port on the server (`ssh -N -L`) |
| `ssh/markers.py` | the marker lines that tell "ssh failed" from "the command failed", and running as root (`sudo -n`) |
| `ssh/options.py` | `choose_config_file()`, and the options every ssh and scp call gets (`BatchMode=yes`, ...) |
| `ssh/commands.py` | the shell commands `Host` sends (facts, addresses, writing a file only when it differs), and `all_of` / `first_of` |
| `ssh/errors.py` | `Result`, and `SshError`, `Unreachable`, `CommandFailed` |
| `ssh/permissions.py` | a file's owner and permissions in words, for the logs |
| [`versions.py`](../../outpost/versions.py) | the pinned versions (Gitea, Docker, Compose, buildx, CoreDNS, k3s, runner), their download URLs and sha256 pins (`PINNED_SHA256`), the CPU type names |
| [`http.py`](../../outpost/http.py) | `Http`, a small client over urllib: private CA, `Host` header, auth, streamed bodies, retries for reads |
| [`workspace.py`](../../outpost/workspace.py) | `Workspace`: the folder's layout, state files, secrets (mode 600), the names of every file in it |
| [`config/`](../../outpost/config/__init__.py) | `servers.yml` and `mirrors.yml`, read and checked |
| `config/servers.py` | `Servers`, `GiteaConfig`, `InfraConfig`, `load_servers()`, `INFRA_TYPES` |
| `config/egress_proxy.py` | `ProxyConfig`: the `egress_proxy:` section |
| `config/mirrors.py` | `Mirrors`, `load_mirrors()`: where fetch downloads from; every key optional |
| `config/yaml_file.py` | read a YAML file whose top level must be a mapping |
| `config/errors.py` | `ConfigError` |
| [`distros.py`](../../outpost/distros.py) | distro names and families: `bookworm`, `v3.20`, `rocky9`; `os_family()` from `/etc/os-release` facts |

### Layer 1

| module | what it does |
|---|---|
| [`system.py`](../../outpost/system.py) | `AirGappedSystem`: one workspace's config, state, secrets, arch, ssh config and `Host`s, passed to every command |
| [`endpoints.py`](../../outpost/endpoints.py) | `GiteaEndpoint`, `ProxyEndpoint`: how nodes reach Gitea and the egress proxy (names, addresses, registry URLs) |
| [`needs/`](../../outpost/needs/__init__.py) | what the projects need, merged into one `Needs` |
| `needs/model.py` | `Needs`, `FileNeed`, `NpmNeed` |
| `needs/needs_file.py` | `load_needs()`, `read_needs_file()`: one reader per kind |
| `needs/pinned.py` | `all_needs()`: the needs files plus the pinned downloads plus tinyproxy for the egress proxy |
| `needs/python_lockfiles.py` | requirements, poetry, uv, Pipfile lockfiles to pip specs |
| `needs/js_lockfiles.py` | package-lock, pnpm, yarn lockfiles to `NpmNeed`s |
| [`box.py`](../../outpost/box.py) | the box: `KINDS`, `write_manifest`, `verify_manifest`, `pack`, `unpack`, `open_box`, `check_signature` |
| [`pki.py`](../../outpost/pki.py) | the CA, Gitea's certificate and the box signing key, with the openssl command line |
| [`oci/`](../../outpost/oci/__init__.py) | pull and push container images with nothing but HTTP |
| `oci/registry.py` | `Registry`: pull into an OCI layout, push a layout, token handling |
| `oci/refs.py` | `Ref`, `parse_ref()`, `gitea_ref()`: image names as people write them and as Gitea keeps them |
| `oci/layout.py` | the OCI layout on disk, and `build_layout()` for a small image made from files |
| `oci/media_types.py` | manifest and index media types, `REF_ANNOTATION` |
| [`fetch/`](../../outpost/fetch/__init__.py) | `fetch_into_box()`: one module per kind, writes `state/fetch.json` |
| `fetch/images.py` | container images, through `oci` |
| `fetch/pypi.py` | wheels and sdists with `pip download`, for the server's platform |
| `fetch/npm.py` | npm tarballs, checked against their `integrity` |
| `fetch/apt.py`, `apk.py`, `rpm.py` | OS packages, each with its distro's image, sources and download script |
| `fetch/in_container.py` | `fetch_os_packages()`, `run_in_container()`: the `docker run` the OS kinds share |
| `fetch/files.py` | plain downloads into `box/files/<name>/<version>/` |
| [`hosts/`](../../outpost/hosts/__init__.py) | what each server runs, one ssh round trip each, cached in `state/hosts/<alias>.json` |
| `hosts/inspect.py` | `inspect_server()`: one script, read back into a dict of facts |
| `hosts/cache.py` | `record_facts`, `cached_facts`, `inspect_and_record`, `refresh_facts` |
| `hosts/drift.py` | `version_drift()`: pieces running at another version than the pin |
| `hosts/roles.py` | `server_roles()`: what each server is for, in words |
| [`egress.py`](../../outpost/egress.py) | the seal: the `outpost-egress` script and its boot unit; `install_seal`, `seal_host`, `open_host`, `seal_status` |
| [`hostsfile.py`](../../outpost/hostsfile.py) | keep the Gitea name (and the egress proxy's) in `/etc/hosts` across reboots |
| [`client_config/`](../../outpost/client_config/__init__.py) | the files that point pip, npm, apt, apk, dnf and Docker at Gitea, as text |
| `client_config/package_sources.py` | `client_files()` and the apt, apk and rpm source lines, shared by nodes and the config image |
| `client_config/node_files.py` | the files only a node gets: Docker's CA, the Corefile, the shell profile; and `daemon.json`, which the Docker step writes |
| `client_config/config_image.py` | `config_image_files()`: the files of the `config` image |
| `client_config/proxy_settings.py` | the egress proxy's settings in every form programs read them |
| `client_config/paths.py` | `PATH_*` constants, `PRIVATE_NETS`, `RUNNER_HOME` |

### Layer 2

| module | what it does |
|---|---|
| [`gitea/`](../../outpost/gitea/__init__.py) | everything that talks to Gitea: install it, its API, its registries, backups |
| `gitea/setup/` | `outpost gitea setup` in seven steps: `server.py` (1, 2), `binary.py` (3), `service_config.py` (3, 4), `admin.py` (5, 6), `seal.py` (7), `files.py` (`APP_INI`, `UNIT`, `TOKEN_SCOPES`) |
| `gitea/service.py` | what Gitea commands share: `GITEA_CLI`, `wait_for_gitea`, `installed_version`, `token_works` |
| `gitea/connect.py` | `connect(system)`: a `GiteaClient` through an ssh tunnel to port 443 |
| `gitea/client.py` | `GiteaClient`: version, organisations, repositories, tokens, secrets, runners, workflow runs |
| `gitea/packages.py` | the registries: one `upload_<kind>` each (streamed from disk), signing keys, what Gitea has |
| `gitea/upload_formats.py` | the shapes the registries want an upload in, and `UPLOADED` / `EXISTS` |
| `gitea/upload.py` | `upload()`: a box into Gitea, kind by kind, then the `config` image; writes `state/upload.json` |
| `gitea/backup.py` | `backup()` and `restore()`: SQLite, repositories, packages and config |

### Layer 3

| module | what it does |
|---|---|
| [`infra/`](../../outpost/infra/__init__.py) | set up, verify and upgrade the nodes of an infrastructure, and the egress proxy |
| `infra/setup.py` | `set_up_infra`, `verify_infra`, `verifications_for`, `TYPES` |
| `infra/context.py` | `NodeContext`: what every node step needs, worked out once; `node_context`, `proxy_host_context` |
| `infra/node/` | `prepare_node()`: the steps every node goes through: `names.py` (1), `trust.py` (2, 3), `proxy_settings.py`, `os_packages.py` (4), `seal.py` (5), `dns.py` (6), plus `docker.py` and `download.py` |
| `infra/compose.py`, `swarm.py`, `k3s.py` | one infrastructure type each: `setup(ctx, hosts, log)` and `verifications(ctx)` |
| `infra/runner.py` | the Actions runner on the first node: install, register once, labels |
| `infra/verify.py` | the node verifications, the one script that runs them, and its parser |
| `infra/upgrade.py` | `upgrade_nodes()`: an OS upgrade answered by Gitea only (apt, apk or dnf) |
| `infra/proxy/` | the egress proxy: `setup.py` (six steps), `tinyproxy.py`, `allow_list.py`, `verify.py`, `recipe.py`, `diagnose.py` |
| [`checks/`](../../outpost/checks/__init__.py) | smoke checks: `check.py` (`Check`), `load.py` (`checks/*.yml`), `run.py` (run on the first node, results in `state/check-<infra>.json`) |
| [`demo/`](../../outpost/demo/__init__.py) | the demo project: `project.py` (files on the laptop), `workflow.py` (the Actions workflow), `push.py` (commit through the API), `status.py` (runs and what nodes serve) |

### Layer 4

| module | what it does |
|---|---|
| [`cli/`](../../outpost/cli/__init__.py) | the command line; `__init__.py` holds the `--help` text and `main` |
| `cli/main.py` | `COMMANDS`, `build_parser()`, `main()`: the parser, and errors turned into exit codes |
| `cli/output.py` | `say()` for a line of output, `say_error()` for `error: ...` on stderr; commands print through them; `show_debug_logs()` for `--debug` |
| `cli/<command>.py` | one file per command, each with `add_parser` and `run`: `init`, `needs`, `fetch`, `pack`, `gitea`, `upload`, `infra`, `check`, `demo`, `egress`, `proxy`, `ui`, `lab`, `hosts`, `report`, `pki` |
| [`report/`](../../outpost/report/__init__.py) | the proof report: `data.py` (from `state/`), `verdict.py`, `html.py` (one function per section), `style.py`, `write.py` |
| [`ui/`](../../outpost/ui/__init__.py) | the dashboard; it only edits files and runs CLI commands |
| `ui/server.py` | `Handler`, its routes, `serve()`; refuses requests from other sites |
| `ui/overview.py` | `overview()`: everything the pages show, as one JSON document |
| `ui/runs.py` | `start_run()`, `run_status()`, `past_run()`, `ALLOWED_COMMANDS` |
| `ui/files.py`, `ui/servers_form.py` | the files the page may edit; `servers.yml` from the form |
| `ui/reach.py` | ssh from the page: `reach_server()`, `server_status()`, `refresh_hosts()` |
| `ui/explain.py` | a failed run in words, a finished one in one line |
| `ui/status/` | read from files only: `box_status.py`, `sync.py` (which arrow from needs to nodes is stale), `preflight.py` (this laptop's tools and disk), `run_history.py`, `search.py` |
| `ui/projects/` | a project folder or a lockfile into a needs file: `scan.py`, `lockfiles.py`, `dockerfiles.py`, `write_needs.py` |
| `ui/index.html` | the page itself |
| [`lab.py`](../../outpost/lab.py) | throwaway servers in Docker (`outpost lab up`, `down`) |
| [`rotate_ca.py`](../../outpost/rotate_ca.py) | `outpost pki rotate`: a new CA and certificate, pushed everywhere the old one went |

### The package itself

| module | what it does |
|---|---|
| [`__init__.py`](../../outpost/__init__.py) | `__version__` |
| [`__main__.py`](../../outpost/__main__.py) | `python -m outpost`, the same as the `outpost` command |

### Not code

| path | what |
|---|---|
| `outpost/templates/workspace/` | what `outpost init` copies: `servers.yml`, `mirrors.yml`, `needs/`, `checks/`, `demo/`. The `.py` files in it (`app.py`, `probe.py`) run inside the demo's and checks' containers, not in Outpost |
| `outpost/templates/lab/Dockerfile` | the lab server image: systemd, sshd, iptables |
| `tests/` | unit tests; `conftest.py` has `FakeHost` and `FakeGitea` ([testing](../development/testing.md)) |
| `tests/integration/` | real Gitea, Docker Hub and the full flow on the lab |

## Where to start for a task

Each task below has a full checklist in `.claude/skills/<name>/SKILL.md`. They are written for AI
tools, and they are just as useful for people. A change to the CLI, a config schema, the workspace,
what lands on a server, the seal, a kind, an infrastructure type or a distro family starts as a
change record in `design/changes/` ([design/README.md](../../design/README.md)).

| you want to | start in | then |
|---|---|---|
| add a kind of thing to the box | `box.KINDS`, `needs/model.py`, a new `fetch/<kind>.py` | `gitea/packages.py` and `gitea/upload.py`, `client_config/package_sources.py`, `infra/node/os_packages.py` for an OS kind. Checklist: [add-kind](../../.claude/skills/add-kind/SKILL.md) |
| add a verification | `infra/verify.py` (every node), the type's `verifications(ctx)`, or `infra/proxy/verify.py` | the name is read by tests, the report and the dashboard: keep it stable. Checklist: [add-verification](../../.claude/skills/add-verification/SKILL.md) |
| add an infrastructure type | a new `infra/<type>.py` with `setup` and `verifications`, `TYPES` in `infra/setup.py`, `INFRA_TYPES` in `config/servers.py` | pinned files in `versions.py`, runner labels in `infra/runner.py`, a deploy job in `demo/workflow.py`, checks. Checklist: [add-infra-type](../../.claude/skills/add-infra-type/SKILL.md) |
| support a distro | `distros.py` | the fetch module of its family, `client_config/package_sources.py`, `infra/node/os_packages.py`, `infra/upgrade.py`. Checklist: [add-distro](../../.claude/skills/add-distro/SKILL.md) |
| add a CLI command or flag | a new `cli/<command>.py` with `add_parser` and `run`, its place in `COMMANDS` in `cli/main.py`, the help text in `cli/__init__.py` | `ALLOWED_COMMANDS` in `ui/runs.py` if the dashboard may run it, [the CLI reference](../reference/cli.md). Checklist: [add-command](../../.claude/skills/add-command/SKILL.md) |
| change a dashboard page | `ui/index.html` (the page and its pages' rendering), `ui/overview.py` (the data it shows) | `ui/server.py` for a new route; `ui/status/` for sync and box status. The dashboard only edits files and runs CLI commands. [Dashboard reference](../reference/dashboard.md) |
| add a smoke check | `outpost/templates/workspace/checks/<name>.yml` and its folder | `checks/` only if the format changes. Checklist: [add-check](../../.claude/skills/add-check/SKILL.md) |
| add a lockfile format | `needs/python_lockfiles.py` or `needs/js_lockfiles.py` | one line in `read_python_lockfile` or `read_js_lockfile`, and a test in `tests/test_lockfiles.py` |
| change what a node gets | `infra/node/` (the step) and `client_config/` (the file's text) | keep each step idempotent, and the seal before any install |
