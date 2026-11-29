# Outpost: the design today (0.1.0 and the Unreleased changes)

This is the design as it stands: what Outpost does, the model it is built on, every command, every
file it reads and writes, what lands on each server, the seal, and the behaviour it guarantees. It
covers version 0.1.0 and everything under "Unreleased" in the [CHANGELOG](../CHANGELOG.md). Why it
looks like this is in [`README.md`](README.md), [`decisions.md`](decisions.md) and
[`changes/`](changes/0001-first-release.md). The user documentation in [`docs/`](../docs/index.md)
explains the same things with examples.

This file is the single source of truth for behaviour. When the code and this file disagree, one
of them has a bug. Section numbers are stable: other docs refer to them (for example "design §3" or "G-6").

## 1. What Outpost does

Outpost is a Python command-line tool (standard library plus PyYAML, Python 3.11 or later) that
builds and looks after one **air-gapped system** from a **laptop**:

1. `fetch` downloads what the projects need (images, wheels, npm tarballs, apt, apk and rpm
   packages, plain files) into the **box**, a folder with a manifest;
2. `gitea setup` installs one Gitea server over ssh and **seals** it;
3. `upload` pushes the box into Gitea's registries through an ssh tunnel, and builds the
   **config image**;
4. `infra setup` prepares the **nodes** of an **infrastructure** (compose, swarm or k3s): names,
   client files, trust, package sources, seal, CoreDNS, the runtime and an Actions runner, all from
   Gitea, after the seal;
5. `infra verify`, `check`, `demo` and `report` prove it works with no internet.

Nothing of Outpost runs on the servers. They get shell scripts, static binaries and small config
files over ssh.

### Goals

- After setup, a server needs nothing from outside Gitea, and cannot get anything from outside
  Gitea (§8, §9).
- One Gitea server holds every package kind, git and CI.
- What the system needs is written down: needs files and the lockfiles they name.
- Every setup step is idempotent; running a command again changes nothing (G-1).
- The proof is readable: a verification table per node, an egress log, a report page.
- The laptop needs Python, `ssh` and `openssl` (and Docker for OS packages and the lab). The servers
  need `sshd` and a login that is root or may use `sudo` without a password.

### Non-goals

- Mirroring the internet, vetting content, high availability for Gitea, inbound firewalling,
  stopping root on a node, using an existing Gitea, transparent proxying. See
  [README.md](README.md#what-it-deliberately-does-not-do) and §11.

## 2. The model

### 2.1 The air-gapped system and the workspace

One **air-gapped system** is a set of servers: one **Gitea server**, the **nodes** of one or more
**infrastructures**, and maybe an **egress proxy** (on the Gitea server by default, or on another
server, the **proxy host**). One **workspace**, the folder `outpost init` makes, describes and
records one air-gapped system. Words are as in the [glossary](../docs/glossary.md).

### 2.2 Config, state and secrets

| | what | where | who writes it |
|---|---|---|---|
| **config** | what the user writes by hand | `servers.yml`, `mirrors.yml`, `needs/*.yml`, `checks/*.yml` | the user; the dashboard on request; `lab up` writes `servers.yml` for the lab |
| **state** | what Outpost did last, one JSON file per step | `state/*.json`, `state/hosts/<alias>.json`, `state/runs/` | Outpost (§6); safe to commit |
| **secrets** | private keys, passwords, tokens | `secrets/`, each file mode 600 | Outpost; never committed |
| **pki** | public certificates and the box's public key | `pki/` | Outpost; safe to commit |
| **box** | everything fetch downloaded | `box/` | `fetch` |

The workspace is the database. There is no other store, no daemon and no lock.

### 2.3 Workspace and AirGappedSystem

- `Workspace` ([../outpost/workspace.py](../outpost/workspace.py)) is the folder. Every name in the
  layout is a constant there, joined to the root by a property (`workspace.box_dir`). It reads and
  writes state (`read_state`, `write_state`: sorted, indented JSON) and secrets (`read_secret`,
  `write_secret`: mode 600 from the file's creation). `Workspace.open(root)` needs a `servers.yml`;
  `Workspace.create(target)` copies the template and keeps files that are already there.
- `AirGappedSystem` ([../outpost/system.py](../outpost/system.py)) is the one context object every
  command gets. It holds and reads; it decides nothing.

| member | what | when it is read |
|---|---|---|
| `workspace` | the `Workspace` | `load()` |
| `servers` | `servers.yml`, as `Servers` | once, in `load()` |
| `mirrors` | `mirrors.yml`, as `Mirrors` (defaults when missing) | on first use, so a broken `mirrors.yml` stops only the commands that read it |
| `ssh_config` | the ssh config file every `Host` and the tunnel use | in `load()`, by `ssh.choose_config_file` |
| `arch` | `amd64` or `arm64`, from `servers.yml` | with `servers` |
| `state(name)`, `secret(name)`, `ca_pem()` | one state file, one secret, `pki/ca.crt` | from disk on every call |
| `host(alias)`, `gitea_host`, `proxy_host`, `nodes(name)` | a `Host`, made once per alias | on first use |
| `infra(name)`, `set_up_infras()`, `gitea_is_set_up()` | an infrastructure; those with a `state/infra-<name>.json`; whether `state/gitea.json` exists | on call |

Servers are touched only through `outpost.ssh` (`Host.run`, `write`, `put`, `get`, `Tunnel`), and a
`Host` comes from the system. Only the dashboard makes its own (a shorter connect timeout,
[../outpost/ui/reach.py](../outpost/ui/reach.py)). Tests replace `outpost.system.Host` with
`FakeHost`.

How nodes reach Gitea and the egress proxy takes rules (and maybe an ssh call), so it is worked out
in [../outpost/endpoints.py](../outpost/endpoints.py), not held by the system: `GiteaEndpoint`
(name, address, organisation, every registry URL) and `ProxyEndpoint` (URL, `NO_PROXY`, address,
name, allow list).

### 2.4 The box and the kinds

A **kind** is one type of thing in the needs and in the box. Each kind has one needs key, one fetch
module, one box folder and one Gitea registry.

| kind | needs key | fetched with | box folder | Gitea registry |
|---|---|---|---|---|
| `images` | `images:` | the OCI client in [../outpost/oci/](../outpost/oci/__init__.py), over HTTP | `images/<safe name>/` (OCI layout) | container, as `<org>/<owner>/<image>` |
| `pypi` | `pypi:` | `pip download --only-binary=:all:` for the server's Python and platform | `pypi/` | PyPI |
| `npm` | `npm:` | the npm registry's metadata and tarballs | `npm/` | npm |
| `apt` | `apt: {distro, packages}` | `apt-get download` of the whole tree, in a `debian:`/`ubuntu:` container | `apt/<distro>/` | Debian, one suite per distro |
| `apk` | `apk: {branch, packages}` | `apk fetch --recursive`, in an `alpine:` container | `apk/<branch>/` | Alpine, one branch each, repository `main` |
| `rpm` | `rpm: {distro, packages}` | `dnf download --resolve --alldeps`, in a container of the distro | `rpm/<distro>/` | RPM, one group per distro |
| `files` | `files:` | a plain HTTPS download | `files/<name>/<version>/<filename>` | generic |

The box's `manifest.json` lists every file with its size and sha256 ([../outpost/box.py](../outpost/box.py)).
`outpost pack` signs it with an ed25519 key (`manifest.sig`). The OS package containers run with
`--platform linux/<arch>`. Details: [docs/architecture/box.md](../docs/architecture/box.md).

### 2.5 Infrastructure types

| type | module | what setup does |
|---|---|---|
| `compose` | [../outpost/infra/compose.py](../outpost/infra/compose.py) | every node: prepare, then Docker with the Compose and buildx plugins; nodes are independent |
| `swarm` | [../outpost/infra/swarm.py](../outpost/infra/swarm.py) | as compose; the first node runs `docker swarm init`, the others join as workers |
| `k3s` | [../outpost/infra/k3s.py](../outpost/infra/k3s.py) | the first node is the k3s server, the others join as agents |

The first node of each infrastructure also gets a Gitea Actions runner
([../outpost/infra/runner.py](../outpost/infra/runner.py)). One server can be a node of several
infrastructures.

## 3. Layers and packages

A module imports only from its own layer or the layers below it. There are no lazy imports to dodge
a cycle.

| layer | packages and modules |
|---|---|
| 0 | `ssh/`, `versions.py`, `http.py`, `workspace.py`, `config/`, `distros.py` |
| 1 | `system.py`, `endpoints.py`, `needs/`, `box.py`, `pki.py`, `oci/`, `fetch/`, `hosts/`, `egress.py`, `hostsfile.py`, `client_config/` |
| 2 | `gitea/` |
| 3 | `infra/`, `checks/`, `demo/` |
| 4 | `report/`, `ui/`, `lab.py`, `rotate_ca.py`, `cli/` |

One line per package or module. Each package's `__init__.py` has an overview, an example and a map
of its files, and (all but `fetch/`) an `__all__`; code outside a package imports only what it
exports.

| | what it does |
|---|---|
| [ssh/](../outpost/ssh/__init__.py) | `Host.run/write/put/get` and `Tunnel`, over the `ssh` and `scp` programs; the ssh config file choice; `SshError`, `Unreachable`, `CommandFailed` |
| [versions.py](../outpost/versions.py) | the pinned versions, their download URLs per CPU type, `check_server_arch` |
| [http.py](../outpost/http.py) | `urllib` with the private CA; retries only GET and HEAD; streams a file body; `HttpError` |
| [workspace.py](../outpost/workspace.py) | the workspace folder: layout names, state, secrets |
| [config/](../outpost/config/__init__.py) | `servers.yml` and `mirrors.yml`, read and checked; `ConfigError` |
| [distros.py](../outpost/distros.py) | distro names and families: `os_family`, `distro_of_host`, `split_rpm_distro`, ... |
| [system.py](../outpost/system.py) | `AirGappedSystem` (§2.3) |
| [endpoints.py](../outpost/endpoints.py) | `GiteaEndpoint`, `ProxyEndpoint`, and the rules that make them |
| [needs/](../outpost/needs/__init__.py) | needs files and lockfiles, merged into one `Needs`, plus the pinned downloads and tinyproxy |
| [box.py](../outpost/box.py) | the manifest, `pack`, `unpack`, `check_signature` |
| [pki.py](../outpost/pki.py) | the CA, Gitea's certificate, the box signing key, with the `openssl` program |
| [oci/](../outpost/oci/__init__.py) | image references, pull and push over the registry API, OCI layouts |
| [fetch/](../outpost/fetch/__init__.py) | one fetcher per kind; `fetch_into_box` writes `state/fetch.json` |
| [hosts/](../outpost/hosts/__init__.py) | one ssh round trip per server: versions, seal, workloads, cached in `state/hosts/` |
| [egress.py](../outpost/egress.py) | the seal script, its boot unit, `install_seal`, `seal_host`, `open_host`, `seal_status` |
| [hostsfile.py](../outpost/hostsfile.py) | the Gitea name (and the proxy's) in `/etc/hosts`, kept at every boot |
| [client_config/](../outpost/client_config/__init__.py) | the pip, npm, apt, apk, dnf, Docker and proxy files that point at Gitea; the config image's files |
| [gitea/](../outpost/gitea/__init__.py) | `setup/` (seven steps), `upload`, `backup`, `restore`, `connect` (the tunnel), the API client and the registries |
| [infra/](../outpost/infra/__init__.py) | `node/` (the steps every node shares), `context.py` (`NodeContext`, what each step gets), compose, swarm, k3s, runner, verify, setup, upgrade, `proxy/` |
| [checks/](../outpost/checks/__init__.py) | smoke checks: read `checks/*.yml`, run them on the first node |
| [demo/](../outpost/demo/__init__.py) | the demo project, its workflow, `push` and `status` |
| [report/](../outpost/report/__init__.py) | the proof report, one HTML page from `state/` |
| [ui/](../outpost/ui/__init__.py) | the dashboard: HTTP routes, overview, files, forms, runs, status, project scan, failure explanations |
| [lab.py](../outpost/lab.py) | throwaway servers in Docker |
| [rotate_ca.py](../outpost/rotate_ca.py) | `pki rotate` |
| [cli/](../outpost/cli/__init__.py) | one module per command, `main.py` with `COMMANDS`, `output.py` (`say`, `say_error`: how commands print) |

## 4. The commands

`outpost [--dir DIR] [--version] [--debug] <command>`. `--dir` is the workspace (default: the
current directory). `--debug`, or `OUTPOST_DEBUG=1`, sends the DEBUG lines every module logs (each
ssh, scp, HTTP, openssl and docker call, with its outcome and time) to stderr, as
`<time> <logger> <message>`; they hold no secret (G-14). Each command is one module in [../outpost/cli/](../outpost/cli/__init__.py) with
`add_parser()` and `run(args) -> exit code`.

### 4.1 Exit codes and errors

From [../outpost/cli/main.py](../outpost/cli/main.py):

| code | when |
|---|---|
| 0 | the command did what it said |
| 1 | it failed. An expected error (`ConfigError`, `RuntimeError`, `SshError`, `HttpError`, `ValueError`) is printed as one line, `error: <message>`, on stderr; or the output says what failed (a verification, a check, a fetch) |
| 2 | the command line was wrong (argparse), or `infra setup/verify/upgrade` without a name |
| 130 | Ctrl-C |

An error message names the server or file, what went wrong and what to do:
`[dev-1] cannot reach https://gitea.internal: ... Check servers.yml gitea.ip and firewalls (port 443).`

### 4.2 Every command

"Loads" says how the command opens the workspace: the system (`AirGappedSystem.load`, needs a
valid `servers.yml`) or only the workspace (needs a `servers.yml`, but works while it is broken).

| command | loads | what it does | writes | exits 1 when |
|---|---|---|---|---|
| `init [folder]` | nothing | copies the template workspace (`servers.yml`, `mirrors.yml`, `needs/`, `checks/`, `demo/`, `README.md`, `.gitignore`); nothing when a `servers.yml` is there | the workspace | never (0 when one exists) |
| `needs` | system | prints the merged needs, with the pinned downloads and tinyproxy | nothing | a needs file, `mirrors.yml` or the egress proxy's distro is wrong |
| `fetch [--only kinds]` | system | downloads every kind (or only those) into `box/`, then writes the manifest | `box/`, `state/fetch.json` | anything could not be fetched (listed at the end) |
| `pack [--out dist]` | workspace | one `tar.xz` per kind and one with the signed manifest, in `--out` (relative to the current directory) | `dist/`, `secrets/box.key` and `pki/box.pub` (once) | |
| `gitea setup` | system | installs or upgrades Gitea and seals its server (§4.3) | §4.3 | a step failed |
| `gitea info` | system | prints `state/gitea.json` and the server's seal status | nothing | Gitea was never set up |
| `gitea backup [--out DIR] [--keep-on-server]` | system | stops Gitea, archives `/var/lib/gitea/data` and `/etc/gitea`, starts it, copies the archive to the laptop | `backups/gitea-<name>-<stamp>.tar.gz`, `state/backup.json` | Gitea is not installed |
| `gitea restore <archive>` | system | checks the archive (its sha256 against `state/backup.json` for the same file name, then `tar -tzf` on the server), copies it up, keeps the current data and `/etc/gitea` aside, extracts, puts the laptop's certificate back, starts Gitea, checks the token; puts the data and config from before back when a step after that fails | `state/gitea.json` (`restored_from`, `restored_at`) | the archive is missing, differs from the recorded sha256 or cannot be read; Gitea is not installed; or the extraction or the start failed (the old data is then back) |
| `upload [source ...]` | system | checks the box, pushes every kind, builds and pushes the config image (§4.4) | `state/upload.json` | a source is missing, the signature or manifest does not match |

| `gitea restore <archive>` | system | copies the archive up, moves the current data aside, extracts, puts the laptop's certificate back, starts Gitea, checks the token | `state/gitea.json` (`restored_from`, `restored_at`) | the archive is missing, or Gitea is not installed |
| `upload [source ...] [--allow-unsigned]` | system | checks the box, pushes every kind, builds and pushes the config image (§4.4) | `state/upload.json` | a source is missing, the signature or manifest does not match, or a box from elsewhere is unsigned or cannot be checked (without `--allow-unsigned`) |
| `infra setup <name>` | system | every node: prepare, runtime; the runner on the first node; then verify (§4.5) | `state/infra-<name>.json`, `state/verify-<name>.json`, `state/hosts/` | a step failed, or a verification failed |
| `infra verify <name>` | system | runs the verifications on every node; changes nothing on them | `state/verify-<name>.json`, `state/hosts/` | a verification failed |
| `infra upgrade <name>` | system | `apt-get upgrade`, `apk upgrade` or `dnf upgrade` on each node, from Gitea, sealed throughout | `state/hosts/` | the upgrade failed on a node |
| `infra list` | system | each infrastructure, its type, nodes and last verify result | nothing | |
| `check [name] --infra <name>` | system | runs the smoke checks for the type on the first node (§5.4) | `state/check-<infra>.json` | no check applies, or one failed |
| `demo push` | system | commits what changed in `demo/` plus a workflow for the set-up infrastructures, through the API; sets the `PACKAGE_TOKEN` secret | `state/demo.json`, `secrets/gitea-package-token`, `demo/.gitea/workflows/deploy.yml` | no infrastructure is set up, or the admin password is missing |
| `demo status` | system | the workflow runs and jobs, and what each node serves (`/healthz`) | `state/demo-status.json` | |
| `egress <target> seal\|open\|status [--reason]` | system | on `gitea`, every node of an infrastructure, or one ssh alias | the server's egress log | ssh failed |
| `proxy setup` | system | installs and seals the egress proxy, updates the nodes already set up, then verifies (§8.4) | `state/proxy.json`, `state/hosts/` | no `egress_proxy` section, a step failed, or a verification failed |
| `proxy verify` | system | the proxy host's verifications | `state/proxy.json` (`verify`), `state/hosts/` | no `egress_proxy` section, or a verification failed |
| `ui [--port 8484]` | workspace | the dashboard on `127.0.0.1` | `state/runs/`, and the config files the user edits | |
| `lab up [--small]` / `lab down` | workspace | starts (from scratch) or removes the lab containers; `up` writes `lab/` and `servers.yml` and forgets the old servers' state, token and password | `lab/`, `servers.yml` | Docker failed |
| `hosts [--refresh]` | system | prints the cached facts, or asks every server again; names servers not at the pinned versions | `state/hosts/<alias>.json` (with `--refresh`, or when there is no cache) | |
| `report [--out FILE]` | workspace | the proof report, one HTML page, from `state/` and `servers.yml` if it loads | `state/report.html` | never because of the verdict; it prints it |
| `pki rotate` | system | moves the CA and Gitea's certificate to `pki/archive/<stamp>` and `secrets/archive/<stamp>`, runs `gitea setup`, pushes the config image, runs `proxy setup` and `proxy verify` again when `state/proxy.json` exists, sets up every set-up infrastructure again; `==> [n/4]` with the proxy, `[n/3]` without | as those steps | Gitea was never set up, or an infrastructure or the proxy did not verify |

The help text (`outpost --help`) is the docstring of [../outpost/cli/__init__.py](../outpost/cli/__init__.py)
and lists the flow in this order. The full reference is [docs/reference/cli.md](../docs/reference/cli.md).

### 4.3 `gitea setup`, step by step

[../outpost/gitea/setup/](../outpost/gitea/setup/__init__.py). Each step is logged as
`==> [n/7]`; the dashboard shows them as progress.

1. **connect**: read the server's facts; its IP is `gitea.ip` from `servers.yml`, else the one it
   reports; refuse a server of another CPU type.
2. **certificates**: make the CA (once) and Gitea's certificate for its name and IP; a certificate
   whose names differ from the wanted ones is made again.
3. **binary**: the pinned Gitea from `box/files/gitea/<version>/gitea`. Versions compare as numbers
   (`28.2.0+dev` is `28.2.0`). When an older version runs, take a backup first (§4.2), then replace
   the binary; when a newer one runs, stop with an error and change nothing (Gitea cannot run an
   older binary on a migrated database). Install `git` if it is missing. Make the user
   `git` and its folders, write the certificate, keep the Gitea name in `/etc/hosts`.
4. **configuration and service**: write `app.ini` once (its secrets are made on the server by
   `gitea generate secret`); write the unit on every run; restart; wait until
   `https://127.0.0.1/api/v1/version` answers.
5. **admin user and token**: create the admin user (`gitea.user`) if Gitea has none by that name;
   the password comes from `--random-password`, and a password already in
   `secrets/gitea-admin-password` is set back through the admin API. Make `secrets/gitea-token` with
   the scopes in §4.3.1, unless the server accepts the one there. Write `state/gitea.json`.
6. **organisation**: create `gitea.org` through the API if it is missing.
7. **seal**: install the seal (§8) and turn it on, keeping the proxy's exception when `state/proxy.json`
   says the egress proxy runs on this server. Then record the server's facts.

#### 4.3.1 The tokens

| token | made by | scopes | stored |
|---|---|---|---|
| API token | `gitea setup`, with the Gitea CLI on the server | `write:organization,write:repository,write:package,read:user,read:misc` ([../outpost/gitea/setup/files.py](../outpost/gitea/setup/files.py)) | `secrets/gitea-token` |
| package token | `demo push`, with the admin password | `write:package`, `read:repository` | `secrets/gitea-package-token`, and the repository secret `PACKAGE_TOKEN` |
| runner registration token | `infra setup`, from the organisation's API (`/api/v1/orgs/<org>/actions/runners/registration-token`) | one registration | not stored |

Both stored tokens are checked against the server before use, and made again when it does not know
them. Runners belong to the organisation, which is why the API token needs no admin scope.

### 4.4 `upload`, step by step

[../outpost/gitea/upload.py](../outpost/gitea/upload.py).

1. Every source must exist. A folder is used as it is; `tar.xz` files are unpacked into a temporary
   folder (paths that would land outside it are refused).
2. **Signature**: valid goes on; invalid stops with an error; no `manifest.sig`, or no
   `pki/box.pub`, prints a `warning:` line and goes on.
3. Work out the Gitea and proxy endpoints; open the ssh tunnel to the Gitea server's port 443. Calls
   to the tunnel (on 127.0.0.1) never use the laptop's `HTTP(S)_PROXY`; `fetch` does. The API client
   sends Basic auth with the API token; the container registry works on its own copy of that `Http`,
   so its bearer token never reaches an API call.
4. **Manifest**: every file listed must be there with its sha256, before anything is sent.

2. **Signature**: valid goes on; invalid stops with an error. No `manifest.sig`, or no
   `pki/box.pub` to check it: for the workspace's own `box/` (no source, or that folder) one line
   says so and it goes on; any other box stops with what to do, unless `--allow-unsigned`, which
   prints a `warning:` line and goes on.
3. Work out the Gitea and proxy endpoints; open the ssh tunnel to the Gitea server's port 443.
4. **Manifest**: every file listed must be there with its sha256, and every file under a kind's
   folder must be listed (the uploaders send every file of those folders), before anything is sent.
5. Upload the kinds in this order: files, pypi, npm, apt, apk, rpm, images. Gitea answers 409 for a
   file it has; that counts as "already there". An image counts as uploaded only when Gitea got a new
   blob or the tag moved, and no manifest is sent when the tag already names it.
6. **Config image**: built on the laptop from the client files (§7.4) for the apt suites, Alpine
   branches and RPM groups Gitea serves: the candidates are those `state/upload.json` recorded and
   those in the box, and each stays only when Gitea answers its probe (`dists/<suite>/Release`,
   `<branch>/main/<arch>/APKINDEX.tar.gz`, `repodata/repomd.xml`), so a smaller box keeps what is
   there. Each registry's key only when Gitea holds that kind; pushed as
   `<gitea name>/<org>/config:latest`.
7. Write `state/upload.json`.

### 4.5 `infra setup`, step by step

[../outpost/infra/setup.py](../outpost/infra/setup.py) and [../outpost/infra/node/](../outpost/infra/node/__init__.py).
Gitea must be set up first (its address and the CA are needed). For each node, `prepare_node`:

1. read the facts; refuse a node of another CPU type;
2. **names**: the Gitea line (and the proxy's, when it runs on its own server) in `/etc/hosts`, and
   the boot unit that keeps them;
3. **client files**: pip, npm, apt CA, Docker's CA, CoreDNS config, profile, proxy settings;
4. **trust**: the CA in the system trust store (`update-ca-certificates` or `update-ca-trust`);
5. **reach**: `curl --cacert` Gitea's `/api/v1/version`, or stop with a clear error;
6. **OS packages**, by family from `/etc/os-release` (`ID`, `ID_LIKE`; unknown is apt): fetch Gitea's
   key, move the stock sources aside, write a source for each distro or branch Gitea serves (the
   node's own one is tried too). Each probe is a GET, the request the client will make: of
   `dists/<suite>/Release` (apt), `APKINDEX.tar.gz` (apk), `repodata/repomd.xml` (rpm);
7. **seal** (§8);
8. **node DNS**: CoreDNS from Gitea, and its unit.

Then the type's setup installs the runtime from Gitea (Docker, `daemon.json` and the plugins, or
k3s with `registries.yaml`; each restarted only when what it reads at start changed, G-1), the runner
is installed on the first node and registered once, `state/infra-<name>.json` is written, and every
node is verified (§9, G-9).

## 5. Files the user writes

### 5.1 `servers.yml`

[../outpost/config/servers.py](../outpost/config/servers.py), [../outpost/config/egress_proxy.py](../outpost/config/egress_proxy.py).
Reference: [docs/reference/servers.md](../docs/reference/servers.md).

| key | required | default | meaning |
|---|---|---|---|
| `gitea.host` | yes | | ssh alias of the Gitea server |
| `gitea.name` | yes | | the DNS name every node uses (lower-cased) |
| `gitea.ip` | no | the server's address, asked over ssh | Gitea's address |
| `gitea.org` | no | `pkgs` | the one organisation that holds every package |
| `gitea.user` | no | `outpost` | the admin user Outpost creates |
| `gitea.allow` | no | `[]` | extra addresses the sealed Gitea server may reach |
| `infrastructures.<name>.type` | yes | | `compose`, `swarm` or `k3s` |
| `infrastructures.<name>.nodes` | yes | | ssh aliases, at least one; the first leads |
| `infrastructures.<name>.allow` | no | `[]` | extra addresses the nodes may reach |
| `infrastructures.<name>.args` | no | `""` | extra flags for `docker swarm init` or `k3s server` |
| `ssh_config` | no | `OUTPOST_SSH_CONFIG`, else `~/.ssh/config` | an ssh config file, relative to the workspace |
| `arch` | no | `amd64` | `amd64` or `arm64` (`x86_64`, `aarch64` are accepted) |
| `egress_proxy.allow` | yes, with the section | | host names or `*.domain` wildcards |
| `egress_proxy.host` | no | `gitea.host` | ssh alias of the proxy host |
| `egress_proxy.port` | no | `3128` | 1 to 65535 |
| `egress_proxy.distro` | no | what `outpost hosts` saw | the proxy host's apt codename or rpm distro, so fetch gets its tinyproxy |
| `egress_proxy.name` | no | `proxy.internal` | the name nodes use when the proxy is not on the Gitea server |

`ConfigError` (exit 1) for: a missing file; not YAML or not a mapping; no `gitea:` with `host` and
`name`; an infrastructure that is not a mapping, has an unknown type or no nodes; an unknown arch;
an unknown key under `egress_proxy`; an allow entry with a scheme, port or path, an address, a
whole top-level domain (`*.com`) or a bad name; a bad port or name; an empty allow list. An ssh
config file that does not exist, or `ssh_config:` and `OUTPOST_SSH_CONFIG` naming two different
files, is an `SshError` when the system loads.

### 5.2 `mirrors.yml`

[../outpost/config/mirrors.py](../outpost/config/mirrors.py). Optional; every key is optional; an
unknown key is a `ConfigError`. Trailing slashes are dropped.

| key | default |
|---|---|
| `pypi` | `https://pypi.org/simple` |
| `npm` | `https://registry.npmjs.org` |
| `docker` | `https://registry-1.docker.io` (Docker Hub images only) |
| `debian`, `debian_security`, `ubuntu` | `http://deb.debian.org/debian`, `http://security.debian.org/debian-security`, `http://archive.ubuntu.com/ubuntu` |
| `alpine` | `https://dl-cdn.alpinelinux.org/alpine` |
| `rocky`, `alma`, `fedora`, `centos_stream` | `https://dl.rockylinux.org/pub/rocky`, `https://repo.almalinux.org/almalinux`, `https://dl.fedoraproject.org/pub/fedora/linux`, `https://mirror.stream.centos.org` |
| `github` | `https://github.com` (also used for `github.com` links in `files:`) |
| `gitea_dl`, `docker_static`, `gitea_runner_dl` | `https://dl.gitea.com/gitea`, `https://download.docker.com/linux/static/stable`, `https://gitea.com/gitea/runner/releases/download` |
| `k3s_install` | empty: `<github>/k3s-io/k3s/raw/<K3S tag>/install.sh`. A URL set here must serve that same file: it is checked against the pin (§10) |

### 5.3 Needs files

[../outpost/needs/needs_file.py](../outpost/needs/needs_file.py). One YAML file per project in
`needs/` (`*.yml`, then `*.yaml`, each in name order), merged without duplicates. Reference:
[docs/reference/needs.md](../docs/reference/needs.md).

| key | form | notes |
|---|---|---|
| `python` | text, default `"3.12"` | which Python the wheels are for. An unquoted `3.10` (read as 3.1) is an error that says to quote it |
| `images` | list of references | `python:3.12-slim`, `ghcr.io/org/app:1.4` |
| `pypi` | list of pip specs or `{file: <lockfile>}` | `requirements*.txt`, `poetry.lock`, `uv.lock`, `Pipfile.lock`, read by [python_lockfiles.py](../outpost/needs/python_lockfiles.py) |
| `npm` | list of `name@version` or `{file: <lockfile>}` | `package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, read by [js_lockfiles.py](../outpost/needs/js_lockfiles.py); a plain entry's dependencies are not followed |
| `apt` | `{distro, packages}` or a list of them | a Debian or Ubuntu codename |
| `apk` | `{branch, packages}` or a list | an Alpine branch, `v3.20` (not `edge`) |
| `rpm` | `{distro, packages}` or a list | `rocky9`, `alma9`, `fedora40`, `stream9` |
| `files` | list of `{url, name, version, filename, sha256}` | `version` defaults to `latest`, `filename` to the last part of the URL; `sha256` (64 hex digits, optional) is checked by fetch |

Outpost adds to the needs ([../outpost/needs/pinned.py](../outpost/needs/pinned.py)): Gitea always;
CoreDNS and the runner when there is any infrastructure; Docker, Compose and buildx for compose or
swarm; k3s, its airgap images and its installer for k3s (§10); and, with an `egress_proxy`,
`tinyproxy` under `apt` or `rpm` for the proxy host's distro (from `egress_proxy.distro`, else the
cached facts; Alpine and an unknown distro are a `ConfigError`).

### 5.4 Checks

[../outpost/checks/](../outpost/checks/__init__.py). `checks/<name>.yml`, and an optional folder
`checks/<name>/` copied to the node. Reference: [docs/reference/checks.md](../docs/reference/checks.md).

| key | meaning |
|---|---|
| `name` | default: the file name |
| `description` | printed before it runs |
| `infra` | the infrastructure types it applies to; empty means all |
| `requires` | only `proxy`: skipped, with a message, unless the egress proxy is set up |
| `steps` | required: a command, or `{run, expect}` |

Steps run as root on the first node, in `/tmp/outpost-checks/<name>`, with `GITEA` and `ORG` set
(and `PROXY_URL`, `PROXY_ALLOWED`, `PROXY_REFUSED` with a proxy). A step passes when it exits 0 and
its output contains `expect`. The first failing step stops the check. The template ships
`hello-python`, `hello-alpine`, `hello-k3s`, `hello-proxy` and `hello-proxy-k3s`.

## 6. The workspace layout and state files

```text
<workspace>/
  servers.yml  mirrors.yml       config (§5)
  needs/  checks/  demo/         config, and the demo project
  box/                           what fetch downloaded (§2.4)
  pki/                           ca.crt, gitea.crt, box.pub; archive/<stamp>/ after pki rotate
  secrets/                       ca.key, gitea.key, box.key, gitea-token, gitea-admin-password,
                                 gitea-package-token (mode 600); archive/<stamp>/ after pki rotate
  state/                         one JSON file per step, below
    hosts/<alias>.json           what each server ran when last asked
    runs/<id>.log                commands started from the dashboard
    report.html                  outpost report
  backups/                       Gitea backups (they hold Gitea's keys: never commit)
  lab/                           the lab's ssh key and config
```

Every state file is written whole, sorted and indented ([../outpost/workspace.py](../outpost/workspace.py)).
No state file holds a token, password or key.

| file | written by | keys |
|---|---|---|
| `fetch.json` | `fetch` ([fetch/__init__.py](../outpost/fetch/__init__.py)) | one key per kind fetched: `images` `{pulled, skipped, failed}`, `pypi` `{files, failed}`, `npm` and `files` `{downloaded, skipped, failed}`, `apt`/`apk`/`rpm` `{<distro>: file count}`, or `{error}` for a kind that failed whole; `manifest` `{files, bytes}` |
| `gitea.json` | `gitea setup` (step 5), `gitea restore` | `name`, `ip`, `org`, `user`, `version`, `host`; after a restore also `restored_from`, `restored_at` |
| `backup.json` | `gitea backup` | `file`, `bytes`, `sha256`, `when`, `gitea`, `host` |
| `upload.json` | `upload` | `distros`, `apk_branches`, `rpm_distros` (what Gitea serves, out of the last record and the box: what the config image was built for, and what nodes get sources for), `stats` (`{kind: {uploaded, exists}}` and `config_image`), `source` |
| `infra-<name>.json` | `infra setup` | `type`, `nodes` (`{alias: facts}`), `manager` (swarm) or `server` (k3s), `runner` `{node, labels}` |
| `verify-<name>.json` | `infra setup`, `infra verify` | `result` (`ok` or `problems`), `nodes` (`{alias: [{name, ok, detail}]}`) |
| `check-<infra>.json` | `check` | `results`: `[{name, node, ok, steps: [{run, ok, output}]}]` (output: the last 2000 characters) |
| `proxy.json` | `proxy setup`, `proxy verify` | `host`, `ip`, `port`, `name`, `url`, `on_gitea`, `allow`, `tinyproxy` (version), `family`, `distro`, `when`; `verify` `{result, checks, when}` |
| `demo.json` | `demo push` | `commit`, `repo`, `actions_url`, `infras` (`{name: {type, node, ip, port, url, set_up}}`) |
| `demo-status.json` | `demo status` | `repo`, `actions_url`, `runs` (`[{id, sha, status, conclusion, url, when, jobs}]`), `serving` (`{name: {..., health}}`) |
| `hosts/<alias>.json` | every setup, verify and upgrade, `hosts --refresh` ([hosts/](../outpost/hosts/__init__.py)) | `alias`, `seen`, `reachable` (and `error`), the os-release fields (`id`, `id_like`, `version_id`, `codename`, `pretty`), `hostname`, `ip`, `arch`, `kernel`, `uptime`, `booted`, disk, memory, load, `cpus`, `egress`, `egress_boot`, `egress_last`, `installed` (gitea, docker, compose, buildx, k3s, coredns, runner, tinyproxy; docker is the daemon's version, empty when it does not answer), `docker_client` (the binary's), `services`, `workloads`, `gitea_repos`, `gitea_packages_mb`, `proxy_log_tail` |

The dashboard and the report read these files; neither needs a server to show them.

## 7. What lands on each server

Every file is written whole by `Host.write` (root-owned, mode 0644 unless said) or by a short
script; nothing is a daemon of Outpost's own. `Host.write` leaves a file that already holds the
same content alone (its mtime too) and returns whether it changed.

### 7.1 The Gitea server

From [../outpost/gitea/setup/](../outpost/gitea/setup/__init__.py), [../outpost/hostsfile.py](../outpost/hostsfile.py)
and [../outpost/egress.py](../outpost/egress.py).

| path | what |
|---|---|
| `/usr/local/bin/gitea` | the pinned binary, from the box (0755, `root:root`) |
| `/etc/gitea/app.ini` | written once (0640, `git:git`): HTTPS on 443 with the certificate below, `OFFLINE_MODE`, SQLite at `/var/lib/gitea/data/gitea.db`, packages and Actions on (no size limits), registration off, built-in ssh on 2222, LFS on |
| `/etc/gitea/gitea.crt`, `/etc/gitea/gitea.key` | Gitea's certificate and key (the key 0640, `root:git`) |
| `/var/lib/gitea/{custom,data,log}` | the data; the user `git` owns it |
| `/etc/systemd/system/gitea.service` | runs `gitea web` as `git`, with `CAP_NET_BIND_SERVICE` only, `NoNewPrivileges` |
| `/usr/local/sbin/outpost-hosts`, `outpost-hosts.service` | keeps `<ip> <gitea name>` in `/etc/hosts` at every boot |
| `/usr/local/sbin/outpost-egress`, `outpost-egress.service`, `/var/log/outpost-egress.log` | the seal (§8) |
| the `git` package | installed with apt or dnf when missing |
| `/var/tmp/outpost-backups/` | backup and restore archives, removed after the copy (unless `--keep-on-server`); the folder 0700 and owned by the ssh user, each archive 0600 |
| `/var/lib/gitea/data.before-restore-<stamp>` | the data a restore replaced |

| `/var/tmp/outpost-backups/` | backup and restore archives, removed after the copy (unless `--keep-on-server`) |
| `/var/lib/gitea/data.before-restore-<stamp>`, `/etc/gitea.before-restore-<stamp>` | the data and config a restore replaced (the config copied with `cp -a`, so its modes stay); put back by the restore itself when it fails |

With the egress proxy on the Gitea server, also §7.3.

### 7.2 A node

From [../outpost/infra/node/](../outpost/infra/node/__init__.py), [../outpost/client_config/](../outpost/client_config/__init__.py)
and the type modules. Reference: [docs/architecture/nodes.md](../docs/architecture/nodes.md).

| path | what | when |
|---|---|---|
| `/etc/hosts`; `/usr/local/sbin/outpost-hosts`, `outpost-hosts.service` | `<ip> <gitea name>` (and `<ip> <proxy name>` for a proxy on its own server), rewritten in place, and kept at every boot | always |
| `/etc/outpost/ca.crt`; `/usr/local/share/ca-certificates/outpost-ca.crt` or `/etc/pki/ca-trust/source/anchors/outpost-ca.crt` | the CA, and in the system trust store | always |
| `/etc/pip.conf` | `index-url` and `cert` (exactly three lines) | always |
| `/etc/npmrc`, `/usr/local/etc/npmrc` | `registry` and `cafile` | always |
| `/etc/apt/apt.conf.d/99outpost` | `Acquire::https::CaInfo` | always |
| `/etc/docker/daemon.json` | `{"dns": [<node ip>]}`; no `registry-mirrors`; written by the Docker step | compose, swarm |
| `/etc/docker/certs.d/<gitea name>/ca.crt` | the CA for Docker's registry client | always |
| `/etc/outpost/Corefile`, `/etc/outpost/resolv.conf` | CoreDNS's config (bind the node's IP, answer from `/etc/hosts`, forward the rest); `nameserver <node ip>` for k3s | always |
| `/etc/profile.d/outpost.sh` | `PIP_INDEX_URL`, `PIP_CERT`, `NPM_CONFIG_REGISTRY`, `NPM_CONFIG_CAFILE`, and the proxy variables | always |
| `/etc/outpost/proxy.env` | the proxy variables; a comment only without a proxy, so `env_file:` can always name it | always |
| `/etc/environment` | the proxy variables as `KEY=value`, replaced in place | with a proxy (removed without) |
| `/root/.docker/config.json`, `/var/lib/outpost-runner/.docker/config.json` | `proxies.default`, merged (mode 0600); other keys stay | with a proxy (only ours removed without) |
| apt: `/etc/outpost/gitea-apt.asc`, `/etc/apt/sources.list.d/outpost.list`, `/etc/apt/sources.disabled/` | Gitea's key, one `deb [signed-by=...]` line per suite Gitea serves, the stock sources moved aside | Debian, Ubuntu, unknown |
| apk: `/etc/apk/keys/<org>@<fingerprint>.rsa.pub`, `/etc/apk/repositories` (stock one parked as `repositories.disabled`) | the key under the name Gitea signs with; one line per branch Gitea serves | Alpine |
| rpm: `/etc/outpost/gitea-rpm.asc`, `/etc/yum.repos.d/outpost.repo`, `/etc/yum.repos.d.disabled/` | the key; one `[outpost-<distro>]` section per group (`gpgcheck=1`, `sslcacert`); the stock `*.repo` files moved aside | RHEL family |
| `/usr/local/sbin/outpost-egress`, `outpost-egress.service`, `/var/log/outpost-egress.log` | the seal (§8) | always |
| `/usr/local/bin/coredns`, `/etc/systemd/system/outpost-dns.service` | CoreDNS from Gitea | always, after the seal |
| `/usr/local/bin/docker*`, `/etc/systemd/system/docker.service`, `/usr/local/lib/docker/cli-plugins/docker-{compose,buildx}`, group `docker` | Docker's static binaries and the plugins, from Gitea; the daemon is restarted when the binaries were replaced or `daemon.json` or the unit changed, and only then | compose, swarm |
| `/etc/rancher/k3s/registries.yaml`, `/var/lib/rancher/k3s/agent/images/k3s-airgap-images.tar.gz`, `/usr/local/bin/k3s`, the installer's `k3s.service` or `k3s-agent.service` | k3s from Gitea, installed with `INSTALL_K3S_SKIP_DOWNLOAD=true` and `--node-ip <the node's ip>` on the server and every agent; containerd trusts the CA for the Gitea name; no `docker.io` entry. `registries.yaml` is written on every setup and k3s restarted when it changed | k3s |
| `/etc/rancher/k3s/outpost-install-exec` | the `INSTALL_K3S_EXEC` k3s was last installed with (mode 0600, never the token), written after the installer succeeds; the installer runs again when it differs | k3s |

| `/usr/local/bin/docker*`, `/etc/systemd/system/docker.service`, `/usr/local/lib/docker/cli-plugins/docker-{compose,buildx}`, group `docker` | Docker's static binaries and the plugins, from Gitea; the daemon is restarted on a version change, and when it runs another version than the binaries | compose, swarm |
| `/etc/rancher/k3s/registries.yaml`, `/var/lib/rancher/k3s/agent/images/k3s-airgap-images.tar.gz`, `/usr/local/bin/k3s`, the installer's `k3s.service` or `k3s-agent.service` | k3s from Gitea, installed with `INSTALL_K3S_SKIP_DOWNLOAD=true`; containerd trusts the CA for the Gitea name; no `docker.io` entry | k3s |
| ConfigMap `default/outpost-proxy` | the proxy variables for pods (`envFrom`, optional) | k3s server, with a proxy (deleted without) |
| `/usr/local/bin/gitea-runner`, `/etc/outpost/runner.yaml`, `/var/lib/outpost-runner/{.runner,work}`, `outpost-runner.service` | the Actions runner in host mode: capacity 1, no cache, labels `<infra>:host` (and `docker:host`) on its command line | first node of each infrastructure |
| `/tmp/outpost-checks/<name>/` | a smoke check's folder, removed after the check | during `check` |

### 7.3 The proxy host

From [../outpost/infra/proxy/](../outpost/infra/proxy/__init__.py). Reference:
[docs/architecture/proxy.md](../docs/architecture/proxy.md). On a server that is not the Gitea
server, the proxy setup first prepares it like a node (§7.2, without a runtime). On the Gitea
server it only gets `/etc/outpost/ca.crt`, apt's `99outpost` and a package source pointing at Gitea.

| path | what |
|---|---|
| the distro's `tinyproxy` package | installed from Gitea (apt or dnf); the stock `tinyproxy.service` is masked |
| user and group `outpost-proxy` | a system user, no home, no shell |
| `/etc/tinyproxy/tinyproxy.conf` | the configuration (§8.4) |
| `/usr/share/tinyproxy/outpost.allow` | one anchored extended regex per allowed name, the Gitea name first |
| `/var/log/tinyproxy/tinyproxy.log` | every request line and every refusal |
| `/etc/logrotate.d/tinyproxy` | weekly, 8 kept, compressed; replaces the package's |
| `/etc/systemd/system/outpost-proxy.service` | `tinyproxy -d -c /etc/tinyproxy/tinyproxy.conf` as `outpost-proxy`; hands the log folder back to that user before each start |
| `/usr/local/sbin/outpost-egress` | the seal with the one exception (§8.3) |

`proxy setup` removes `/etc/outpost/proxy.conf`, `/etc/outpost/proxy.allow` and
`/etc/logrotate.d/outpost-proxy`, left by an earlier version.

### 7.4 The config image

[../outpost/client_config/config_image.py](../outpost/client_config/config_image.py). One layer of
text files (mode 0644). A Dockerfile names it as a stage (`FROM <gitea name>/<org>/config:latest AS
config`) and copies it onto any base with `COPY --from=config / /`:

- the stock apt sources (`/etc/apt/sources.list`, `debian.sources`, `ubuntu.sources`) and the stock
  RHEL-family `*.repo` files overwritten with a comment; `/etc/apk/repositories` blanked unless Gitea
  has Alpine branches;
- the client files of §7.2 (CA, `pip.conf`, `npmrc`, `99outpost`, the package sources and keys for
  what Gitea holds);
- the CA again as `/etc/ssl/certs/<subject hash>.0`, where OpenSSL (and so apk) looks it up;
- with a proxy, `/etc/outpost/proxy.env` and the profile exports (for shells and `env_file:`; a
  `RUN` step gets the variables from the node's Docker client config).

## 8. The seal and the egress proxy

Reference: [docs/architecture/egress.md](../docs/architecture/egress.md). Code:
[../outpost/egress.py](../outpost/egress.py).

### 8.1 The script

`/usr/local/sbin/outpost-egress seal|open|status [reason]`, mode 0755, `set -e`.

- `seal` builds the chain `OUTPOST` in the `filter` table (ending in REJECT) and again in the
  `security` table (ending in DROP), for `iptables` and, when present, `ip6tables`; then hooks it.
  When there is no `ip6tables` and IPv6 is on (some interface other than `lo` has
  `disable_ipv6` = 0), it does all of that for IPv4, then logs it, says what to do on stderr and
  exits 1, so IPv4 is sealed and the seal step fails ([0004](changes/0004-seal-at-boot-and-ipv6.md)).
- `open` removes every hook; the chains stay, inert.
- `status` prints `sealed` when, for `iptables` and (when present) `ip6tables`, `OUTPUT` (to the
  chain, or to `OUTPOST-OUT`) and `FORWARD` jump to it in both `filter` and `security`, and IPv6 is
  not left open as above; `open` when no IPv4 `OUTPUT` hook is there; else `partly sealed`.
- `seal` and `open` append `<date -Is> <SUDO_USER or root> seal|open <reason>` to
  `/var/log/outpost-egress.log`. Outpost passes the reason as one quoted argument.

### 8.2 The chain

IPv4 `OUTPOST`, in this order (every allowed line is `-j RETURN`):

1. `-o lo`
2. `-m conntrack --ctstate ESTABLISHED,RELATED` (replies, so inbound ssh and HTTP keep working)
3. UDP and TCP port 53 (to any resolver)
4. `-d <Gitea's IP>`
5. `-d` each of `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, then each extra allow entry
6. last: `REJECT --reject-with icmp-admin-prohibited` in `filter`, `DROP` in `security`

IPv6 `OUTPOST`: `-o lo`, replies, `fe80::/10`, then `REJECT --reject-with icmp6-adm-prohibited` or
`DROP`. Gitea is reached over IPv4.

The extra allow entries are: on the Gitea server, `gitea.allow`; on a node, the infrastructure's
`allow:`, the addresses of the other nodes when it has more than one (Swarm and k3s traffic), and
the proxy host's address when the proxy runs on its own server.

Hooks, each inserted at position 1 once (`hook` checks with `-C` first):

| table | chains hooked | ends in |
|---|---|---|
| `filter` | `OUTPUT`, `FORWARD`, `DOCKER-USER` (created if missing) | REJECT |
| `security` | `OUTPUT`, `FORWARD` | DROP |

The kernel checks `security` after `filter`, and an ACCEPT in `filter` does not skip it, so rules
Docker, kube-proxy, kube-router or flannel put at the top of `filter FORWARD` cannot let traffic
out. The verification "egress script is the current one" greps the script for `ipv6_left_open`, a
line only the current version has; a server running an older script fails it until setup runs again.

### 8.3 The one exception: the proxy host

Only on the proxy host, and only after `proxy setup` (or a `gitea setup` that finds the proxy
recorded on its server), the script gets a second chain, `OUTPOST-OUT`, in both tables, hooked
from `OUTPUT` instead of `OUTPOST`:

```text
-A OUTPOST-OUT -m owner --uid-owner outpost-proxy -p tcp --dport 443 -j RETURN
-A OUTPOST-OUT -m owner --uid-owner outpost-proxy -p tcp --dport 80 -j RETURN
-A OUTPOST-OUT -j OUTPOST
```

The owner rules are IPv4 only, and only when the user exists (a missing user would fail the rule
and, under `set -e`, leave the server unsealed at boot). A direct `OUTPUT -> OUTPOST` hook is removed
when sealing. `FORWARD` and `DOCKER-USER` still jump to `OUTPOST`: the kernel accepts `-m owner` only
in chains reached from `OUTPUT` and `POSTROUTING`, and forwarded packets have no local owner. On
every other server the script is exactly the plain one; `install_seal` without the exception also
removes an `OUTPOST-OUT` left from an earlier proxy setup, sealing `OUTPUT` directly first.

### 8.4 The egress proxy

[../outpost/infra/proxy/](../outpost/infra/proxy/__init__.py), [../outpost/endpoints.py](../outpost/endpoints.py).
`proxy setup` runs six steps, logged `==> [n/6]`: connect and check the proxy host (Alpine is refused),
package sources from Gitea, tinyproxy from Gitea, user and configuration, the service, the seal
with the exception. Then it writes `state/proxy.json` and brings every set-up infrastructure up to
date (names, `proxy.env`, profile, `/etc/environment`, Docker client config, and the seal when the
proxy's address is new to the node; the k3s ConfigMap).

`/etc/tinyproxy/tinyproxy.conf` sets: `User`/`Group outpost-proxy`, `Port <port>`, `Listen <proxy
address>`, `Timeout 600`, `MaxClients 100`, `LogFile`, `LogLevel Connect`, `Allow` 127.0.0.1, the
private networks and the infrastructures' and Gitea's `allow:` addresses, `ConnectPort 443` and
`80`, `Filter` the allow list, `FilterURLs Off`, `FilterType ere` (or `FilterExtended On` before
tinyproxy 1.11.1), `FilterDefaultDeny Yes`, `DisableViaHeader Yes`.

The allow list: `api.twilio.com` becomes `^api\.twilio\.com$`; `*.sendgrid.net` becomes
`(^|\.)sendgrid\.net$`. Matching is case-insensitive, on the host name only.

Where the nodes find it:

| | value |
|---|---|
| URL | on the Gitea server `http://<gitea address>:<port>` (not the name, because of apt; [decisions](decisions.md)); elsewhere `http://<egress_proxy.name>:<port>` |
| variables | `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY`, the same in lower case, and `OUTPOST_PROXY_ALLOWED` (informational) |
| `NO_PROXY` | the Gitea name and address, `localhost`, `127.0.0.1`, the private networks; and the proxy's name and address when it is on its own server |
| shells, scripts | `/etc/profile.d/outpost.sh`, `/etc/environment`, `/etc/outpost/proxy.env` |
| `docker run`, `docker build`, CI jobs | `proxies.default` in root's and the runner's Docker client config |
| Compose and Swarm services | `env_file: /etc/outpost/proxy.env` |
| k3s pods | `envFrom: [{configMapRef: {name: outpost-proxy, optional: true}}]` |

Nothing is set on the Docker daemon or the k3s unit: image pulls keep going to Gitea only.

### 8.5 Boot order

| unit | ordering |
|---|---|
| `outpost-egress.service` (oneshot, `seal boot`) | `DefaultDependencies=no`; after `local-fs.target`, `systemd-modules-load.service`, `cloud-init-local.service` and the firewall loaders (`firewalld`, `ufw`, `netfilter-persistent`, `iptables`, `ip6tables`, `nftables`); before `network-pre.target` (which it wants), `shutdown.target`, `docker`, `k3s`, `k3s-agent` |
| `outpost-hosts.service` (oneshot) | after `network.target`, `cloud-init.service`, `cloud-init-network.service` (cloud-init's init stage, which runs `update_etc_hosts`); before `outpost-dns`, `docker`, `k3s`, `k3s-agent`, `gitea` |
| `outpost-dns.service` | after `network-online.target`; before `docker`, `k3s`, `k3s-agent` |
| `docker.service` (Outpost's) | after `network-online.target`, `outpost-egress.service` |
| `outpost-runner.service` | after `network-online.target`, `outpost-egress`, `docker`, `k3s` |
| `outpost-proxy.service` | after `network-online.target`, `outpost-egress.service` |

So the seal is in place before any network interface is configured, as Debian's
`netfilter-persistent.service` is, and the `security` table keeps it effective whatever the
runtimes add later. `outpost-hosts` is not ordered after `cloud-final.service`: that one is after
`multi-user.target`, which wants `outpost-hosts`, and the cycle made systemd drop a start job
([0004](changes/0004-seal-at-boot-and-ipv6.md)).

## 9. Guarantees

Each guarantee is a behaviour the code promises. The tests named after it check it; `tests/x.py::name`
is a unit test, `tests/integration/...` needs Docker and the internet. "No test yet" is said where
it is true.

**G-1. Every setup step is idempotent.** Running `gitea setup`, `infra setup`, `proxy setup` or
`upload` again changes nothing that is already right: versions are compared before an install,
tokens are checked against the server, `app.ini` is written once, a swarm is not initialised twice,
a runner Gitea knows is not registered again, a file Gitea has is answered 409 and counted as
"already there", and an image blob or tag Gitea has is not sent again. A file that already holds
the same content is not rewritten, and a runtime is restarted only when what it reads at start
changed: Docker when its binaries, `daemon.json` or unit changed; k3s when `registries.yaml`
changed, and reinstalled when its version or command line changed. The other half holds too: a
changed input (a new node address, Gitea name or CA, `args:`) reaches the running runtime on the
next run ([0007](changes/0007-node-config-stays-current.md)).
Tests: `tests/test_gitea_setup.py::test_setup_is_idempotent`;
`tests/test_ssh.py::test_a_write_replaces_the_file_only_when_its_content_differs`;
`tests/test_infra.py::test_compose_setup_skips_installed_docker`, `test_swarm_init_and_join`,
`test_docker_restarts_only_when_its_config_changed`,
`test_k3s_second_run_restarts_nothing_and_a_new_gitea_name_restarts_k3s`,
`test_k3s_runs_the_installer_again_when_its_command_line_changed`;
`tests/test_gitea_client.py::test_an_image_gitea_already_has_counts_as_already_there`,
`test_generic_upload_and_exists`. No test runs a whole `infra setup` or `proxy setup` twice yet.

**G-2. Runtimes are installed after the seal.** On every node, CoreDNS, Docker (and its plugins),
k3s and the runner are downloaded from Gitea after `outpost-egress seal`; on the Gitea server, the
seal is the last step. A setup that finishes proves the box held what was needed.
Tests: `tests/test_infra.py::test_compose_setup_configures_node_then_installs_docker_from_gitea`
(seal before DNS before Docker); `tests/test_gitea_setup.py::test_setup_installs_everything_in_order`
(the seal comes after Gitea is up). For k3s the order is checked only by
`tests/integration/test_full_flow.py::test_8_k3s`.

**G-3. The seal rejects in `filter` and drops again in `security`.** The chain allows exactly the
lines of §8.2, ends in REJECT in `filter` and DROP in `security`, and is hooked into `OUTPUT`,
`FORWARD` and `DOCKER-USER` (filter) and `OUTPUT` and `FORWARD` (security).
Tests: `tests/test_infra.py::test_egress_script`;
`tests/integration/test_full_flow.py::test_4_infra_setup_and_verify`, `test_6_egress_toggle`.

**G-4. The seal comes back at boot before the network, and the Gitea name before Docker and k3s,
with no ordering cycle.**
Tests: `tests/test_egress.py::test_seal_unit_starts_before_the_network`,
`tests/test_infra.py::test_egress_script` (`Before=docker.service`),
`test_hosts_unit_runs_after_the_stage_that_rewrites_etc_hosts`,
`test_compose_setup_configures_node_then_installs_docker_from_gitea` (`outpost-hosts`);
`tests/integration/test_full_flow.py::test_10_reboot_keeps_the_seal_and_the_apps`. No test boots
a cloud image, so the absence of a cycle with cloud-init is checked by reading the units.

**G-5. Containers and pods are sealed too, not only the server itself.** Every runtime has an egress test
from inside a container or pod.
Tests: `tests/integration/test_full_flow.py::test_5_check` (`hello-python`, `hello-alpine`),
`test_8_k3s` (`hello-k3s`), `test_9_demo_through_gitea_actions` (the demo's build-time and live
probes). No unit test can check this.

**G-6. The only exception to the seal is the proxy user on the proxy host.** Without an egress
proxy, the script is the plain one, byte for byte. With one, only the proxy host gets `OUTPOST-OUT`
with two owner rules (TCP 443, 80) in both tables; a server that stops being the proxy host loses
it; `gitea setup` keeps it on the Gitea server when the proxy runs there.
Tests: `tests/test_proxy.py::test_seal_without_a_proxy_is_unchanged`,
`test_seal_on_the_proxy_host_exempts_its_user_in_both_tables`,
`test_installing_the_plain_seal_removes_an_old_exception`,
`test_host_checks_cover_the_exception_and_the_log`;
`tests/test_gitea_setup.py::test_setup_again_keeps_the_proxy_exception_on_the_gitea_host`.

**G-7. The egress proxy lets through only its names, and only for programs that opt in.** The
allow list is anchored; a wildcard covers the domain and its subdomains, not look-alikes; the
configuration uses only documented directives; nothing is set on the Docker daemon or the k3s unit.
Tests: `tests/test_proxy.py::test_allow_file_is_anchored_and_wildcards_cover_the_domain`,
`test_conf_uses_documented_directives_only`, `test_client_files_with_and_without_a_proxy`,
`test_prepare_node_without_a_proxy_writes_no_proxy_settings`;
`tests/integration/test_full_flow.py::test_6b_proxy`.

**G-8. Every seal and open made through the script is logged, with who and why.** The reason is
one quoted argument and reaches the log as typed.
Tests: `tests/test_infra.py::test_a_reason_with_quotes_reaches_the_egress_log_as_typed`;
`tests/integration/test_full_flow.py::test_6_egress_toggle`.

**G-9. Verifications prove both halves, and their names are stable.** Each "only X" verification
also needs at least one X (`package sources are gitea only` fails on an empty source list,
`npm points at gitea` needs Gitea's registry in both npmrc files and no other registry line); a
"none other" half cannot pass because its listing command failed (`no_line_other_than`, under
`pipefail` as on the server); a shell pipeline's status is the tool's own (`package index updates
offline`); text is compared exactly, not as a pattern (`gitea in /etc/hosts` wants the address
field to equal Gitea's IP); no version verification pipes a tool's output into `grep -q`
(`output_contains` reads it whole); Docker's version is the daemon's; every type that gets the
compose and buildx plugins verifies both; the commands pick apt, apk or dnf on the node; the
`CHECK|name|OK|detail` lines and the names are read by the tests, the report and the dashboard.
Tests: `tests/test_infra.py::test_sources_check_fails_without_a_gitea_source`,
`test_npm_check_needs_gitea_and_nothing_else`, `test_gitea_in_etc_hosts_needs_the_exact_address`,
`test_swarm_verifies_the_plugins_it_installs_like_compose`,
`test_index_update_check_takes_the_tools_exit_status`, `test_no_verification_pipes_into_grep_q`,
`test_a_version_verification_survives_a_tool_that_writes_after_the_match`,
`test_verify_checks_pick_the_command_by_family_on_the_node`, `test_verify_script_and_parse`.

**G-10. Verifications only read.** `infra verify` and `proxy verify` change nothing on a server.
No test yet (the commands are read-only by inspection).

**G-11. The stored API token cannot administer Gitea.** Its scopes are exactly those of §4.3.1; the
package token has `write:package` and `read:repository`.
Tests: `tests/test_gitea_setup.py::test_setup_installs_everything_in_order` (the scopes, never
`all`); `tests/integration/test_full_flow.py::test_2_gitea_setup` (403 from the admin API);
`tests/test_demo.py::test_push_commits_only_changes_and_makes_one_package_token`.

**G-12. Anything stored about a server is checked against the server before use.** A token Gitea
does not know is replaced; a runner Gitea does not know is registered again; a certificate whose
name or IP changed is made again.
Tests: `tests/test_gitea_setup.py::test_setup_replaces_a_token_this_gitea_does_not_accept`;
`tests/test_demo.py::test_push_replaces_a_package_token_gitea_does_not_know`,
`test_runner_labels_and_install`; `tests/test_box.py::test_a_changed_gitea_name_or_ip_gets_a_new_certificate`.

**G-13. Secrets never go on a command line on a server.** The API token reaches `curl` on stdin,
the admin password through Gitea's random password and a `curl -K -` here-document, the runner's
registration token in `GITEA_RUNNER_REGISTRATION_TOKEN`; scripts go to `bash -s` on stdin. One
exception, a known limit (§11): the swarm join token is on `docker swarm join --token`'s command line
on the joining worker, since Docker reads it nowhere else.
Tests: `tests/test_gitea_setup.py::test_the_token_is_never_on_a_command_line`,
`test_token_works_hands_curl_the_header_on_stdin`, `test_admin_password_never_on_a_command_line`;
`tests/test_demo.py::test_runner_labels_and_install` (no `--token`).

**G-14. Secrets stay in `secrets/`, mode 600 from their creation.** A secret file is never more open
than 600, not even before its value is written. No state file, log line, error message or report
holds a token, password or key.
Tests: `tests/test_workspace.py::test_state_and_secrets` (mode 600),
`test_a_secret_is_600_before_its_value_is_written`; `tests/test_box.py::test_signing`
(the box key is 600). That no state file, log or report holds a secret: no test yet.

**G-14. Secrets stay in `secrets/`, mode 600.** No state file, log line, error message or report
holds a token, password or key. The debug logs (`--debug`) name a script by its first line, and no
script that carries a secret has it there; HTTP lines drop the query and never show headers.
Tests: `tests/test_workspace.py::test_state_and_secrets` (mode 600); `tests/test_box.py::test_signing`
(the box key is 600); `tests/test_infra.py::test_no_script_that_carries_a_secret_shows_it_in_its_label`.
That no state file or report holds a secret: no test yet.

**G-15. A box is checked before anything is uploaded.** Every file under a kind's folder must be
listed in the manifest with its sha256 (none missing, none changed, none extra); a `manifest.sig`
that does not match `pki/box.pub` stops the upload; a box from elsewhere (not the workspace's own
`box/`) must carry a valid signature unless `--allow-unsigned`, which says so with a `warning:` line;
a new manifest drops an old signature; an archive cannot write outside its folder.
Tests: `tests/test_box.py::test_manifest_write_and_verify`, `test_verify_names_files_the_manifest_does_not_list`,
`test_a_fetched_pypi_folder_lists_its_requirements_files`, `test_signing`,
`test_a_new_manifest_drops_the_signature_of_the_old_one`, `test_unpack_rejects_escaping_paths`;
`tests/test_gitea_client.py::test_upload_box_refuses_a_file_the_manifest_does_not_list` (nothing is
sent); `tests/test_cli_commands.py::test_upload_of_the_own_box_goes_on_unsigned`,
`test_upload_refuses_an_unsigned_box_from_elsewhere`, `test_upload_refuses_a_box_it_cannot_check`,
`test_allow_unsigned_uploads_with_a_warning`. That `upload` stops on an invalid signature: no test
yet.

**G-16. Nodes use Gitea only, over TLS they verify.** Every client points at Gitea and trusts the
private CA; no insecure flag is written anywhere; stock package sources are moved aside (on nodes)
or overwritten (in the config image); a source is written only for what Gitea serves, and an
upload keeps the sources Gitea serves even when its box holds fewer.
Tests: `tests/test_gitea_client.py::test_a_smaller_box_keeps_the_package_sources_gitea_has`,
`test_upload_records_what_gitea_serves_after_a_smaller_box`;
`tests/test_infra.py::test_client_files_point_everything_at_gitea`,
`test_client_files_for_apk_and_rpm_point_at_gitea_only`,
`test_prepare_node_on_alpine_configures_apk_and_parks_the_stock_repositories`,
`test_prepare_node_on_rocky_configures_dnf_and_parks_the_stock_repo_files`,
`test_config_image_blanks_stock_os_sources_and_stays_text_only`,
`test_config_image_puts_the_ca_where_openssl_looks_it_up`;
`tests/integration/test_real_gitea.py::test_config_image_is_usable_in_a_build`.

**G-17. Every image lives under the one organisation, by a name Gitea accepts.** `python:3.12-slim`
is `<org>/library/python:3.12-slim`; nothing on a node rewrites names, and there is no registry
mirror.
Tests: `tests/test_oci.py::test_every_image_lives_under_the_organisation`,
`test_every_generated_name_passes_giteas_rule`, `test_giteas_rule_rejects_what_real_gitea_rejected`;
`tests/test_gitea_client.py::test_upload_puts_every_image_under_the_organisation`;
`tests/integration/test_real_gitea.py::test_generated_image_names_are_accepted_by_gitea`,
`test_docker_daemon_pulls_by_gitea_name`.

**G-18. One CPU type per workspace.** `arch:` names every download; a server of another type is
refused before anything is installed.
Tests: `tests/test_day_two.py::test_arm64_changes_every_download_name`,
`test_setup_refuses_a_node_of_the_wrong_architecture`, `test_servers_yml_arch_key`.

**G-19. A Gitea upgrade takes a backup first and never downgrades; backups land in the workspace
and are hashed; a restore checks the archive before it stops Gitea, and puts the old data back when
it fails.**
Tests: `tests/test_day_two.py::test_gitea_setup_backs_up_before_upgrading`,
`test_backup_pauses_gitea_archives_and_copies_home`,
`test_backup_hashes_the_archive_in_chunks_whatever_its_size`,
`test_restore_moves_current_data_aside_and_checks_the_token`,
`test_restore_refuses_an_archive_tar_cannot_read`,
`test_restore_refuses_an_archive_whose_sha256_differs_from_the_backup`,
`test_restore_puts_the_old_data_back_when_gitea_does_not_start`,
`test_restore_says_the_old_data_is_back_when_extracting_fails`,
`test_restore_swap_puts_the_old_data_back_when_extracting_fails`;
`tests/test_gitea_setup.py::test_setup_refuses_to_downgrade_a_newer_gitea`,
`test_setup_leaves_the_same_version_with_a_build_suffix`, `test_gitea_versions_compare_as_numbers`;
`tests/test_cli_commands.py::test_gitea_backup_goes_to_the_workspace_backups_by_default`;
`tests/integration/test_full_flow.py::test_2b_backup_and_restore`.

**G-20. The dashboard can do nothing the CLI cannot, and only for this laptop.** It listens on
127.0.0.1, runs only the commands in `ALLOWED_COMMANDS`, and refuses (403) a non-GET request with a
foreign `Origin`, a POST or JSON PUT without `Content-Type: application/json`, and a `Host` that is
not 127.0.0.1, localhost or `[::1]`.
Tests: `tests/test_ui.py::test_a_foreign_web_page_cannot_run_commands`,
`test_run_command_and_poll`, `test_the_page_sends_json_bodies_as_json`,
`test_file_edit_is_restricted_and_validated`, `test_proxy_commands_are_allowed_from_the_page`.

**G-21. Expected errors end as one line and exit 1; a missing infrastructure name exits 2.**
Tests: `tests/test_cli.py::test_missing_platform_is_explained`, `test_infra_needs_name`,
`test_check_without_gitea_state`, `test_upload_explains_what_is_missing`.

**G-22. Fetch keeps going.** A kind that fails does not stop the others; one image or file that
fails does not stop the rest of its kind; the command lists what failed and exits 1.
Tests: `tests/test_fetch.py::test_fetch_all_runs_every_kind`,
`test_one_file_or_image_that_fails_does_not_stop_the_others`, `test_pypi_falls_back_per_package`.

**G-23. HTTP writes are never retried, and uploads stream from disk.** GET and HEAD are retried
on a server error; PUT and POST are not, since the request may have landed. No upload reads a whole
file into memory.
Tests: `tests/test_http.py::test_writes_are_not_retried_because_the_first_one_may_have_landed`,
`test_reads_are_retried_on_a_busy_server`, `test_a_file_body_is_streamed_with_its_length`;
`tests/test_gitea_client.py::test_file_uploads_stream_from_disk`,
`test_pypi_and_npm_uploads_stream_the_file_and_send_it_whole`,
`test_streamed_body_sends_its_size_and_base64_in_chunks`.

**G-24. Values from `servers.yml` and the user are quoted for the shell, and scripts work under
`set -u`.** k3s `args:`, the egress reason and the runner's name and labels are `shlex.quote`d;
scripts read optional os-release fields as `${ID_LIKE:-}`.
Tests: `tests/test_infra.py::test_k3s_args_reach_the_installer_exactly`,
`test_by_family_works_without_id_like_under_set_u`,
`test_upgrade_script_works_without_id_like_under_set_u`,
`test_facts_script_works_without_pretty_name_under_set_u`.

**G-25. State and secrets are read from disk on every call; the config once.**
Tests: `tests/test_workspace.py::test_state_secrets_and_the_ca_are_read_on_every_call`,
`test_a_broken_mirrors_yml_only_matters_when_mirrors_are_read`,
`test_hosts_are_made_once_and_come_from_one_name`.

**G-26. Layers import only downward (§3).** Tests:
`tests/test_infra.py::test_gitea_and_the_layer_below_do_not_load_infra` checks that `gitea` loads
nothing of `infra`. No test checks the whole table yet.

**G-27. Every relative link in the Markdown resolves, and every page of `docs/` is in the site's
navigation.** Tests: `tests/test_docs.py::test_relative_links_resolve`,
`test_every_docs_page_is_in_the_navigation`.

**G-28. IPv6 is sealed or off.** A server never reports `sealed` while IPv6 can carry traffic and
has no rules: without `ip6tables` and with IPv6 on, `seal` fails after sealing IPv4, and `status`
says `partly sealed`. The verification "ipv6 sealed too" proves it from the kernel's rules.
Tests: `tests/test_egress.py::test_seal_without_ip6tables_fails_when_ipv6_is_on_and_keeps_ipv4_sealed`,
`test_seal_without_ip6tables_is_sealed_when_ipv6_is_off`, `test_status_needs_every_hook`,
`test_ipv6_verification_passes_only_when_ipv6_is_sealed_or_off`.

**G-29. Files with secrets on a server are only for root and the ssh user, from their first byte;
a token goes only where it belongs.** `Host.write` makes a new file 600 before its content (then
`chmod`s it to the mode asked); `Host.put` stages in a fresh `mktemp -d` folder of the ssh user and
installs the file `root:root` with its mode before it is moved into place; Gitea's backup folder is
0700 for the ssh user and its archives 0600 (and 0600 on the laptop). The registry's bearer token
stays on the registry's own `Http` and never follows a redirect to another host, and calls to the tunnel on 127.0.0.1 never go through the
laptop's proxy.
Tests: `tests/test_ssh.py::test_write_never_creates_the_file_more_open_than_600`,
`test_put_stages_in_a_private_folder_and_installs_owned_by_root`,
`test_put_removes_the_staging_folder_when_scp_fails`;
`tests/test_day_two.py::test_backup_folder_and_archive_are_private_to_the_ssh_user`,
`test_restore_moves_current_data_aside_and_checks_the_token`;
`tests/test_gitea_client.py::test_api_calls_after_an_image_push_keep_basic_auth`;
`tests/test_http.py::test_the_tunnel_on_this_machine_never_goes_through_the_laptops_proxy`,
`test_mirrors_go_through_the_laptops_proxy`, `test_the_token_is_not_sent_on_to_where_a_redirect_points`.

**G-30. `pki rotate` reaches every server that holds the CA**: Gitea, the nodes of every set-up
infrastructure, and the egress proxy host when `proxy setup` has run.
Tests: `tests/test_day_two.py::test_rotate_sets_up_a_proxy_on_its_own_host_again`,
`test_rotate_without_a_proxy_has_three_steps`.

**G-31. The report says "Sealed and verified" only when nothing is known to be wrong.** Every
server in `servers.yml` answered when last inspected and is sealed, none runs another version than
the pinned one (Docker's is the daemon's; a daemon that does not answer is drift), every
verification passed, the demo reports no internet, and one infrastructure was verified. A server
no longer in `servers.yml` does not count. `outpost report` exits 0 whatever the verdict.
Tests: `tests/test_day_two.py::test_report_says_what_is_proven`,
`test_report_is_not_proven_with_an_unreachable_server_or_drift`,
`test_facts_read_dockers_daemon_and_a_silent_daemon_is_drift`. Setup restarts a daemon behind its
binaries: `test_docker_install_restarts_a_daemon_that_runs_other_binaries`.

**G-32. Pinned downloads are checked against a known sha256.** Every file in `versions.py`, but the
Docker static tgz (`UNPINNED`: Docker publishes no checksum for 29.9.2), has a sha256 in
`PINNED_SHA256`, and `fetch` refuses a download that does not match it, whichever mirror served it;
a file already in the box that does not match is fetched again. A needs file's `sha256:` is checked
the same way. A version bump without its checksums fails a test.
Tests: `tests/test_needs.py::test_every_pinned_download_has_a_sha256_but_the_named_ones`,
`test_the_k3s_installer_is_the_one_of_the_pinned_tag`, `test_files_entries_take_an_optional_sha256`;
`tests/test_fetch.py::test_pinned_files_are_checked_against_their_sha256`,
`test_a_file_in_the_box_that_does_not_match_its_pin_is_fetched_again`.

## 10. Pinned versions and supported platforms

[../outpost/versions.py](../outpost/versions.py). Bump a version there, with its sha256 for each CPU
type in `PINNED_SHA256` (from the project's published checksum file), then `fetch`, `upload` and set
up again. Every file below has a sha256 pin but the Docker tgz (G-28).

| piece | version | fetched when | from (default mirror) |
|---|---|---|---|
| Gitea | 28.2.0 | always | `dl.gitea.com/gitea/<v>/gitea-<v>-linux-<arch>` |
| CoreDNS | 1.15.0 | any infrastructure | GitHub release `coredns_<v>_linux_<arch>.tgz` |
| Gitea runner | 5.2.2 | any infrastructure | `gitea.com/gitea/runner/releases/download/v<v>/` |
| Docker (static) | 29.9.2 | compose or swarm | `download.docker.com/linux/static/stable/<x86_64\|aarch64>/` (no sha256 published, so not pinned) |
| Docker Compose | 5.6.1 | compose or swarm | GitHub release |
| buildx | 0.38.1 | compose or swarm | GitHub release |
| k3s, its airgap images | v1.37.1+k3s1 | k3s | GitHub release |
| k3s installer | the k3s tag | k3s | `install.sh` at the tag: `github.com/k3s-io/k3s/raw/<tag>/install.sh` (its sha256 pinned by Outpost: k3s publishes none) |
| tinyproxy | the distro's package | with an egress proxy | the distro's archive, through the apt or rpm fetcher |

CPU types ([../outpost/versions.py](../outpost/versions.py) `ARCHES`): `amd64` (default, tested) and
`arm64` (wired through every download name, pip's platform tags, the OS package containers and the
image manifest choice; not yet run on ARM servers).

Distros ([../outpost/distros.py](../outpost/distros.py)):

| family | names | as a node | as a base image |
|---|---|---|---|
| apt | Debian `bullseye`, `bookworm`, `trixie`, `forky`, `sid`; Ubuntu `focal`, `jammy`, `noble`, `oracular`, `plucky`, `questing` | yes; Ubuntu is what has been run | yes |
| apk | Alpine `v3.x` branches | no: Outpost's units are systemd, Alpine runs OpenRC | yes |
| rpm | `rocky<N>`, `alma<N>`, `fedora<N>`, `stream<N>` | the scripts are generated and tested, not yet run on a real server | yes |

The proxy host runs Debian, Ubuntu or the RHEL family, not Alpine. The laptop needs Python 3.11 or
later, `ssh`, `scp`, `openssl`, and Docker for the OS package kinds and the lab.

## 11. Known limits

The full list is [docs/reference/limits.md](../docs/reference/limits.md); the security side is
[docs/architecture/security.md](../docs/architecture/security.md). The ones that matter most for the
design:

- **The Docker static tgz has no sha256 pin.** Docker publishes no checksum for 29.9.2; every other
  pinned download is checked (G-28). Python lockfile hashes are read as `name==version` and not
  checked (design/changes/0009, 4c).
- **The swarm join token is on a command line** on the joining worker while `docker swarm join` runs
  (G-13).
- **No certificate expiry monitoring.** Gitea's certificate is valid 825 days and the CA 3650 days
  ([../outpost/pki.py](../outpost/pki.py)). Nothing warns before they expire; `pki rotate` replaces
  both.
- **Runner jobs run as root.** `outpost-runner.service` has no `User=`, so whoever can push a
  workflow into the organisation can open the seal on the first node of an infrastructure. A runner
  user would still need Docker or the k3s admin config, which are root-equivalent.
- **Root on a server can open the seal.** The log shows it when the script is used.
- **One Gitea, no HA**; backups are a command, scheduling them is yours.
- **DNS (port 53) is open to any resolver**, and private ranges are allowed; IPv6 outbound is
  rejected entirely, and a server with IPv6 on needs `ip6tables` (or IPv6 off) to be sealed.
- **The cloud metadata service (`169.254.169.254`) is not allowed.** The seal starts before the
  network at boot, so cloud-init's network stage cannot reach it after the first boot; most clouds
  are found in the local stage, which runs first. Add it to a server's `allow:` where a cloud needs it.
- **Named exceptions are HTTP and HTTPS only, by opt-in**; an allowed name is allowed for every
  workload that opts in. On Rocky, Alma and CentOS Stream tinyproxy is in EPEL, which the rpm
  fetcher does not mirror.
- **Tested in containers, not yet on real virtual machines.** The lab runs systemd in privileged
  Docker containers; a container restart stands in for a reboot.
- **OS package kinds fail per distro.** apt, apk and rpm resolve a whole distro in one container
  run, so one missing package fails that distro's fetch (other kinds go on).
