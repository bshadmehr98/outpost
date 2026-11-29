# 0007: Node config stays current, and an upload keeps the package sources Gitea has

## Status

`implemented, unreleased` (asked for by the maintainer and merged in pull request #7, 2026-11-29).

## Context

`infra setup` is meant to be run again: after `pki rotate`, after a node gets a new address, after
the Gitea name changes in `servers.yml`, and after an Outpost upgrade. [AGENTS.md](../../AGENTS.md)
rule 5 says a second run changes nothing, and the reverse is just as important: a run with a
changed input must bring the node up to date. Three places did not, and one of them is not about
nodes but about what `upload` records for them.

All three were confirmed by reading the code at 5582531; the unit tests added with this record fail
on that commit.

## 1. registries.yaml and daemon.json are not applied on a re-run

### Problem

- [`outpost/infra/k3s.py`](../../outpost/infra/k3s.py) `_install` wrote
  `/etc/rancher/k3s/registries.yaml` only when it installed k3s, and returned early when k3s was at
  the pinned version. A changed Gitea name, address or CA never reached containerd. Scenario: the
  Gitea name changes from `gitea.lab` to `gitea.internal` in `servers.yml`; `infra setup` rewrites
  `/etc/hosts` and the CA, but containerd still maps `gitea.lab`, so every pod pulling
  `gitea.internal/pkgs/...` fails with an unknown-authority error.
- [`outpost/infra/node/docker.py`](../../outpost/infra/node/docker.py) restarted Docker only when it
  installed new binaries. `/etc/docker/daemon.json` (`{"dns": [<node ip>]}`) was written on every
  run by `trust.write_client_files`, but dockerd reads it only at start. Scenario: a node's address
  changes from 10.0.0.11 to 10.0.0.12; CoreDNS now binds 10.0.0.12, `daemon.json` says 10.0.0.12,
  and the running daemon still hands 10.0.0.11 to every new container, which can then resolve
  nothing.
- `/etc/docker/certs.d/<gitea>/ca.crt` also changes after `pki rotate`, but Docker reads `certs.d`
  on every pull, so it needs no restart. Not a bug.

### Options

1. **Leave it.** The user restarts Docker or k3s by hand after such a change. Nothing says so, and
   `infra verify` does not notice (it reads the file, not the running daemon).
2. **Restart Docker and k3s on every `infra setup`.** Simple, but every re-run restarts the runtime
   and with it every container (dockerd) or the kubelet: against rule 5.
3. **Write each file on every run, and restart only when its content changed.** Needs a cheap,
   idempotent "did it change" answer.

### Decision

Option 3. `Host.write` now answers whether the file changed: the content goes to a temporary file
first, and replaces the file only when its sha256 differs (or the file is missing); it returns
`True` when it wrote, `False` when the file already held exactly that. This lives in `outpost.ssh`
because it is a property of writing a file, not of Docker or k3s, and every caller can use it.
`cat new > file` keeps the file's inode (a bind-mounted `/etc/hosts` in a container keeps working),
and an unchanged file keeps its mtime. `FakeHost.write` answers the same way from its `files`.

- **Docker**: `daemon.json` moves from `client_config.node_files` to the Docker step
  (`client_config.docker_daemon_config(node_ip)`, written by `install_docker`), so the step that
  restarts Docker is the one that knows whether its config changed. `install_docker` also writes
  `docker.service` on every run. It restarts Docker when the binaries were replaced, `daemon.json`
  changed, or the unit changed; otherwise it does not. `install_docker` takes the node's address.
- **k3s**: `registries.yaml` is written on every setup. When k3s needs no (re)install (see §3), and
  `registries.yaml` changed, `systemctl restart k3s` (server) or `k3s-agent` (agent) applies it.
  Restarting k3s leaves running pods alone (their containerd shims keep running).

## 2. A smaller upload drops package sources

### Problem

[`outpost/gitea/upload.py`](../../outpost/gitea/upload.py) built the config image, and recorded
`distros`, `apk_branches` and `rpm_distros` in `state/upload.json`, from `boxmod.distros_in(box)`:
what the box being uploaded holds, not what Gitea holds. `NodeContext` reads those lists for
`infra setup`. Scenario: the first box had `apt/bookworm` and `apk/v3.20`; a second box carries
only a new image. After its upload the config image has no apt or apk source (a Dockerfile's
`apt-get install` then finds nothing), and `state/upload.json` says `distros: []`, so a later
`infra setup` only tries each node's own distro.

### Options

1. **Leave it.** Upload the full box every time. A box from another workspace, or a box of only
   new images, silently breaks builds.
2. **The union of what `state/upload.json` recorded and what this box adds.** Cheap; but it trusts
   the state file, which may be gone (a new laptop, a restored Gitea) or name what Gitea no longer
   has.
3. **Ask Gitea.** Truthful, but Gitea has no "list the Debian suites" call; the probes
   (`debian_has_distro`, `alpine_has_branch`, `rpm_has_group`) need a name to ask about.

### Decision

Options 2 and 3 together: the candidates are the union of `state/upload.json` and the box, and a
candidate stays only when Gitea confirms it with its probe (`dists/<suite>/Release`,
`<branch>/main/<arch>/APKINDEX.tar.gz`, `rpm/<group>/repodata/repomd.xml`). The config image and
`state/upload.json` then hold what Gitea serves, which is what §7.4 and G-16 already promise.
`upload_box` takes the previous record as `recorded=`; `upload` passes `system.state("upload")`.
It costs one GET per candidate, a handful per upload.

## 3. k3s agents get no --node-ip

### Problem

`k3s.setup` started the server with `--node-ip <server ip>` and agents with only `agent
--resolv-conf ...`. On an agent with several interfaces k3s takes the address on the default route,
which may not be the one the other nodes reach: flannel and the kubelet then use the wrong address
and pod traffic between nodes breaks. Scenario: an agent with `eth0` (NAT, default route) and
`eth1` (10.0.0.32, the cluster network); the agent registers as the NAT address.

And k3s was (re)installed only on a version change, so a changed `INSTALL_K3S_EXEC` (this fix, or a
change to `args:` in `servers.yml`) never reached a node that already ran k3s.

### Options

1. **Leave it.** Users with several interfaces add `--node-ip` themselves, but `args:` goes to the
   server only, and a change of it is not applied either.
2. **Pass `--node-ip` to agents, only for new installs.** Existing agents keep the wrong address.
3. **Pass `--node-ip <agent ip>` (from the agent's facts, as for the server), and run the installer
   again when the k3s command line changed.**

### Decision

Option 3. The agent's command line is `agent --node-ip <its ip> --resolv-conf ...`. Outpost keeps the
command line it last installed with in `/etc/rancher/k3s/outpost-install-exec` (mode 0600; the
`INSTALL_K3S_EXEC` text only, never `K3S_TOKEN`), written after the installer succeeds. The installer
runs when k3s is not at the pinned version or that file differs from the command line it would use
now; the installer rewrites the unit and restarts the service, which also applies `registries.yaml`.
A failed install writes no file, so the next run tries again.

## Consequences

- A re-run of `infra setup` with nothing changed writes the same files and restarts nothing: no
  Docker, k3s or k3s-agent restart. A run after a change restarts exactly the runtime whose config
  changed.
- `Host.write` returns a bool; existing callers ignore it. Unchanged files keep their mtime.
- k3s-only nodes and the proxy host no longer get `/etc/docker/daemon.json` (they run no Docker); a
  file left there by an older version is harmless and stays.
- A change to `args:` for a k3s infrastructure now reaches the server on the next `infra setup`.
- An upload of a smaller box keeps every source Gitea serves; a source Gitea no longer serves is
  dropped from the config image and `state/upload.json`.

## Risks

- **The seal**: unchanged. No new traffic; the restarts happen after the seal, as the installs did.
- **Idempotence**: the point of this record. Second runs are tested with `FakeHost` (whose files
  persist between runs).
- **Secrets**: the k3s file holds the command line, not the join token. `Host.write`'s temporary
  file is made by `mktemp` (mode 0600) and removed.
- **Air gap**: nothing new is needed on a node; `sha256sum` and `mktemp` are in coreutils and
  BusyBox.
- **A smaller option**: "restart every time" is smaller, and breaks rule 5.

## Migration and compatibility

- **Servers set up by the previous version**: on the next `infra setup`, Docker nodes see the same
  `daemon.json` and unit and are not restarted (unless the address really changed). Every k3s node
  has no `outpost-install-exec` yet, so the installer runs once and restarts k3s once on each node;
  agents get `--node-ip` then. After that, re-runs restart nothing.
- **Workspaces and state files**: `state/upload.json` keeps its shape; its lists now mean "what
  Gitea serves". An older record that lost sources is healed by the next upload (or by uploading
  the old box again, which costs only 409s).
- **CLI and config**: unchanged.

## Tests

- `tests/test_ssh.py::test_a_write_replaces_the_file_only_when_its_content_differs`: the write
  script, run with bash, says `changed` for a new or different file and `unchanged` for the same
  content, and writes in place.
- `tests/test_infra.py::test_docker_restarts_only_when_its_config_changed`: no restart on a second
  compose setup, a restart when the node's address changed.
- `tests/test_infra.py::test_k3s_second_run_restarts_nothing_and_a_new_gitea_name_restarts_k3s`, and
  `test_k3s_runs_the_installer_again_when_its_command_line_changed` (an agent set up by the previous
  version is reinstalled once, with `--node-ip`, and not again); `test_k3s_server_and_agent` checks
  the agent's `--node-ip`.
- `tests/test_gitea_client.py::test_a_smaller_box_keeps_the_package_sources_gitea_has` (and drops a
  recorded suite Gitea does not serve), `test_upload_records_what_gitea_serves_after_a_smaller_box`
  (`upload` passes the previous `state/upload.json`).
- Integration: `tests/integration/test_full_flow.py` runs `infra setup` on the lab as before; no
  new integration test.
