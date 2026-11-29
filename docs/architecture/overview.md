# Architecture overview

Outpost is about 13,000 lines of Python (with docstrings) with one dependency, PyYAML. It is a control tool, not a
service: nothing of it runs on the servers. The servers get shell scripts, static binaries and
small config files, all of which you can read in `outpost/infra/`, `outpost/egress.py`,
`outpost/client_config/` and `outpost/gitea/`.

## The pieces

```mermaid
flowchart TB
    subgraph laptop["Laptop: the workspace"]
        direction LR
        cfg["servers.yml<br/>needs/*.yml"]
        box["box/"]
        pki["pki/ + secrets/"]
        state["state/*.json"]
    end
    subgraph gitea["Gitea server (sealed)"]
        direction LR
        reg["package registries<br/>pypi · npm · debian · alpine · rpm · container · generic"]
        git["git repositories"]
        act["Actions (CI)"]
    end
    subgraph node["Each node (sealed)"]
        direction LR
        clients["pip.conf · npmrc · apt, apk or dnf · daemon.json<br/>registries.yaml"]
        dns["CoreDNS"]
        rt["Docker / Swarm / k3s"]
        runner["Actions runner"]
    end
    laptop -- "ssh + tunnel" --> gitea
    laptop -- "ssh" --> node
    node -- "https 443" --> gitea
    runner -. "polls jobs" .-> act
```

| piece | lives in | job |
|---|---|---|
| CLI (`outpost/cli/`) | laptop | one file per command, in the order you use them |
| workspace, config, system (`outpost/workspace.py`, `outpost/config/`, `outpost/system.py`) | laptop | the folder, `servers.yml` and `mirrors.yml`, and `AirGappedSystem`, the one object every command gets |
| needs + fetch (`outpost/needs`, `outpost/fetch`) | laptop | lockfiles in, box out |
| box (`outpost/box.py`, `outpost/oci/`) | laptop | manifest, OCI layouts, pack, sign |
| ssh, http (`outpost/ssh/`, `outpost/http.py`) | laptop | `Host.run / write / put / get` and `Tunnel`, the only way servers are touched; a small urllib client for registries, mirrors and Gitea |
| versions, distros, pki (`outpost/versions.py`, `outpost/distros.py`, `outpost/pki.py`) | laptop | the pinned versions and download URLs; distro names and families; the CA, Gitea's certificate and the box signing key |
| endpoints (`outpost/endpoints.py`) | laptop | how nodes reach Gitea and the egress proxy: names, addresses, registry URLs |
| Gitea client + setup + upload (`outpost/gitea`) | laptop | install over SSH, speak the registry APIs through the tunnel |
| seal, names, client files (`outpost/egress.py`, `outpost/hostsfile.py`, `outpost/client_config/`) | laptop, writes to servers | the `outpost-egress` script, `/etc/hosts`, the pip, npm, apt, apk, dnf and Docker files |
| infra (`outpost/infra`) | laptop, writes to nodes | `node/` (the steps every node shares), compose, swarm, k3s, runner, verify, upgrade, `proxy/` |
| hosts, report (`outpost/hosts`, `outpost/report`) | laptop | what each server runs, cached in `state/hosts/`; the proof report |
| checks, demo (`outpost/checks`, `outpost/demo`) | laptop | smoke tests and the demo pipeline |
| dashboard (`outpost/ui`) | laptop, localhost only | reads the workspace, runs the CLI |
| lab (`outpost/lab.py`) | laptop | throwaway servers in Docker |

The modules sit in five layers, and each one imports only from its own layer or the ones below:
the base (`ssh`, `http`, `versions`, `workspace`, `config`, `distros`), the system and what it is
made of (`system`, `needs`, `fetch`, `box`, `oci`, `pki`, `egress`, `client_config`, ...), `gitea`,
then `infra`, `checks` and `demo`, and on top what people run (`cli`, `ui`, `report`, `lab`). The
[code map](code-map.md) places every module. Every command loads one `AirGappedSystem` and passes
it down; every server is reached through a `Host` that it hands out.

## The data flow

1. **Needs** are read from `needs/*.yml` and the lockfiles they point at, merged with the
   pinned downloads (Gitea, Docker, k3s, CoreDNS, the runner).
2. **Fetch** downloads into `box/` and writes `manifest.json`. The box is a plain folder and
   can be moved by any means.
3. **Gitea setup** installs Gitea over SSH from the binary in the box, issues certificates from
   the laptop's private CA, creates the admin user, token and organisation, then seals the host.
4. **Upload** verifies the box against its manifest and pushes each kind into the matching
   registry through an SSH tunnel, then builds and pushes the config image.
5. **Infra setup** prepares each node (names, client files, trust, OS package sources, seal, DNS),
   installs the runtime and the runner from Gitea, records `state/infra-<name>.json`, and verifies
   (`state/verify-<name>.json`).
6. **Check** and **demo** use the nodes as a team would: builds, deployments, a pipeline.

Every step is idempotent: run it again and it checks before acting. Every step leaves a small
JSON file in `state/`, which is how the dashboard knows what is in sync.

## Trust boundaries

- **The laptop is trusted.** It holds the CA key, the Gitea admin token and the box signing
  key, all under `secrets/`. Whoever controls the workspace controls the air-gapped system.
- **Gitea is the only server nodes trust.** They trust it through a private CA you own, over
  HTTPS, by a name you chose. Nothing else is reachable, which is enforced below the clients,
  in the kernel's firewall, not by configuration the clients could ignore.
- **Nodes trust each other only as much as their runtime needs.** Swarm and k3s traffic is
  allowed between the nodes of one infrastructure; the allow list is explicit in the egress script.
- **The internet is not trusted and not reachable** from any server after setup. The laptop
  reaches it only during `fetch`, through whatever mirrors you configure.

## Why these choices

- **SSH only.** Every team already has SSH to its servers, and nothing else needs to be
  installed or kept running. Outpost's API access to Gitea is tunnelled over SSH for the same
  reason: it works wherever `ssh gitea-1` works.
- **Gitea for everything.** One binary, one SQLite file, seven registries, git and CI. The
  alternatives (aptly, devpi, Verdaccio, Harbor, a git server, a CI server) each work, and
  together they are a project of their own.
- **Files as state.** The workspace is readable, diffable and committable. There is no
  database, no daemon, no lock. The dashboard is a viewer and a button panel over the same files.
- **Lockfiles as the source of truth.** The versions your project tested with are already
  written down; Outpost reads them rather than inventing another list.
- **Reject, do not drop.** A sealed node answers a forbidden connection with an ICMP
  "administratively prohibited" at once, so failures are immediate and name the host.

The [decisions page](../../design/decisions.md) records these and the ones we revised, and
[design/](../../design/README.md) holds the design as a whole.

## Reading further

- [Walkthrough](walkthrough.md): `outpost fetch`, `outpost gitea setup` and `outpost infra setup dev`
  followed through the code, function by function, down to what goes over ssh.
- [Code map](code-map.md): every package and module in one line, its layer, and where to start
  reading for a task.
- One page per part: [the box](box.md), [Gitea](gitea.md), [what a node runs](nodes.md),
  [the seal](egress.md), [named exceptions](proxy.md), [CI on sealed nodes](ci.md), and
  [what it proves](security.md).
