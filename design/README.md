# Why Outpost exists

This folder explains the design of Outpost: the problem it solves, the ideas it is built on, how it
works today and how the design got here. The user documentation is in [`docs/`](../docs/index.md);
the course that teaches the subjects behind it is in [`docs/learn/`](../docs/learn/README.md).

## The problem

Some teams must run servers that never reach the internet: a factory floor, a lab with export
rules, a bank's back office, a customer site that forbids outbound traffic. The software on those
servers still needs what every build needs: Python wheels, npm packages, OS packages, container
images, a git server and CI.

Every build depends on public registries, and nothing writes that down. `pip install` talks to
pypi.org, `npm install` to npmjs.org, `apt-get` to deb.debian.org, `FROM python:3.12` to Docker Hub.
When those are blocked, nothing ships, and nobody can say what the system really needed.

The usual answer is a pile of services, each with its own install, storage, upgrade path and
config:

- **aptly** or a similar tool for Debian packages, another for RPMs;
- **devpi** or a PyPI proxy for wheels;
- **Verdaccio** for npm;
- **Harbor** or a plain registry for images;
- a **git server** and a **CI server**.

Each one works. Together they are a project of their own, and the team must keep it running.

And the result is often less sealed than it looks. Clients are pointed at the mirrors with config
files: `pip.conf`, `.npmrc`, `sources.list`, `daemon.json`. A flag undoes each of them
(`pip install --index-url https://pypi.org/simple`), and so does a container that brings its own
config. Whether a server "is offline" then depends on every client being configured right, and
nobody can prove it.

## Why existing tools fall short

- **A stack of mirrors** (aptly, devpi, Verdaccio, a registry, a git server, CI) does the job,
  one service per package type. Five or six services to install, back up and upgrade, and none of
  them proves the servers cannot go around it.
- **Nexus and Artifactory** hold every package type in one product. They are built for large
  organisations: a JVM application, a database and storage planning. They are proxy caches: they
  keep whatever was asked for once, rather than a list someone wrote down. Isolation is not their
  job.
- **Proxy caches in general** (a pull-through registry, a caching PyPI proxy) need the internet
  while they work, which an air-gapped system does not have, and they never say what the system
  needs.
- **Configuration management** (Ansible, Salt, Puppet) can install all of the above, but it is a
  way to run the pile, not a smaller pile.
- **Gitea** already has package registries for PyPI, npm, Debian, Alpine, RPM, containers and
  plain files, plus git and Actions. It does not fetch anything, set up nodes, or seal anything.
  Outpost is the missing part around it.

None of them combines one server for everything, a written list of what is needed, and a firewall
rule on every server that proves nothing else is reachable.

## The core ideas

1. **One Gitea for everything.** Gitea's registries speak the native protocols, so `pip`, `npm`,
   `apt`, `apk`, `dnf`, `docker` and `curl` cannot tell it from the real thing. It also brings git
   and CI. One binary, one SQLite file, one server to back up.
2. **The laptop is the control machine; servers get ssh and nothing else.** No agent, no Python
   on the servers, no inbound port to Outpost. Everything that lands on a server is a shell
   script, a static binary or a small config file you can read in the source. The Gitea API is
   reached through an ssh tunnel.
3. **Seal in the kernel, with REJECT.** Client config is not a guarantee; an iptables rule below
   every client is. The `OUTPOST` chain in the `filter` table ends in REJECT, so a forbidden
   connection fails at once and names the server it tried to reach. The same chain is built again in the `security`
   table, ending in DROP, as a backstop: the kernel checks it after `filter`, and no runtime
   writes to it.
4. **Seal before installing.** CoreDNS, Docker, k3s and the Actions runner are downloaded from
   Gitea after the node is sealed. When setup succeeds, that alone proves the box was complete.
5. **Lockfiles are the input.** Projects already pin their dependencies. Outpost reads `uv.lock`,
   `poetry.lock`, `package-lock.json` and friends, instead of keeping a second list.
6. **Files are the state.** The workspace is the database: `servers.yml` and `mirrors.yml` are the
   config, `state/*.json` is what was done last, `secrets/` holds the keys. The dashboard reads the
   same files and runs the CLI; it can never do what the CLI cannot.
7. **A config image for builds.** A server's config does not reach into `docker build`. One image,
   `<gitea name>/<org>/config:latest`, carries the same client files every node gets; a Dockerfile
   names it as a stage and copies it in with `COPY --from=config / /`.
8. **CoreDNS on every node.** pip refuses HTTPS to a bare IP, and containers cannot see the node's
   `/etc/hosts`. A small DNS server on each node answers the Gitea name for containers and forwards
   the rest.
9. **Runners in host mode.** A Gitea Actions job is a shell script on a sealed node, under the same
   seal as everything else. No job images, no vendored actions, no Docker-in-Docker.
10. **Named exceptions through a forward proxy.** When a sealed application must call
    `api.twilio.com`, one tinyproxy lets through only the names listed in `servers.yml`. Programs
    opt in with `HTTPS_PROXY`; a program that does not is still sealed. The seal gets exactly one
    exception: the proxy's own user, TCP 443 and 80, on the proxy host only.
11. **The lab is the test rig.** `outpost lab up` makes throwaway servers in Docker (systemd, sshd,
    real iptables). The integration tests use the same lab, so what passes in CI is what a user
    sees.

## What it deliberately does not do

- It does not mirror the internet. Only what a needs file or lockfile lists is fetched.
- It does not vet content. If a lockfile pins a bad version, the box holds it. The gain is that
  the list is written down and can be reviewed.
- It does not run on the servers. There is no Outpost daemon; the laptop drives everything over ssh.
- It does not make Gitea highly available. There is one Gitea server; backups are a command.
- It does not touch inbound traffic. Ports are your provider's firewall.
- It does not stop root on a node from opening the seal. It logs every seal and open made through
  its script.
- It does not use your own Gitea. It installs and configures its own, so every later step can rely
  on the layout.
- It does not proxy anything transparently, or match names in the firewall. Named exceptions go
  through the egress proxy, by opt-in.
- It does not replace a large artifact server with fine-grained access control, replication and
  retention. It is for the case where the whole system should fit in one person's head.

## What is in this folder

| File | What it holds |
|---|---|
| [`current.md`](current.md) | the design as it stands today: the model, the commands, the files, what lands on each server, the seal, and the guarantees the tests check |
| [`decisions.md`](decisions.md) | the why behind the choices and the lessons learned, and the small implementation decisions (D-NNN) from now on |
| [`changes/0001-first-release.md`](changes/0001-first-release.md) | the design of the first release, 0.1.0 (implemented) |
| [`changes/0002-readability-cleanup.md`](changes/0002-readability-cleanup.md) | the cleanup refactor: workspace, `AirGappedSystem`, layers, packages (implemented) |
| [`changes/0003-agentic-environment.md`](changes/0003-agentic-environment.md) | the rules and tools for working in the repository, and the split of the docs (implemented) |
| [`changes/0004-seal-at-boot-and-ipv6.md`](changes/0004-seal-at-boot-and-ipv6.md) | the seal starts before the network at boot, the names unit has no boot cycle with cloud-init, and IPv6 is never left open (implemented) |
| [`changes/0005-secrets-and-file-modes.md`](changes/0005-secrets-and-file-modes.md) | private backups, files 600 from their creation, `put` installs owned by root, the registry token stays on its own `Http` and never follows a redirect, no laptop proxy for the tunnel (implemented) |
| [`changes/0006-gitea-upgrade-restore-and-rotation.md`](changes/0006-gitea-upgrade-restore-and-rotation.md) | setup never downgrades Gitea, restore checks the archive and puts the old data back on failure, `pki rotate` reaches the egress proxy (implemented) |
| [`changes/0007-node-config-stays-current.md`](changes/0007-node-config-stays-current.md) | `infra setup` applies a changed `daemon.json`, `registries.yaml` or k3s command line and restarts nothing otherwise; agents get `--node-ip`; an upload keeps the package sources Gitea serves (implemented) |
| [`changes/0008-verifications-and-report.md`](changes/0008-verifications-and-report.md) | verifications that prove what they say (exact matches, both halves, the daemon's version) and a stricter report verdict (implemented) |
| [`changes/0009-cli-errors-and-supply-chain.md`](changes/0009-cli-errors-and-supply-chain.md) | a box must list every file and, from elsewhere, be signed; hung ssh ends as an error; `--debug`; sha256 pins for every pinned download and a pinned k3s installer (implemented) |
| [`history/`](history/README.md) | documents kept as they were when written, such as the cleanup's target map |

A design change starts as a record in `changes/` with status `proposed`, and the maintainer accepts
it before code is written ([AGENTS.md](../AGENTS.md), rule 11). Small choices go into
[`decisions.md`](decisions.md#implementation-decisions).
