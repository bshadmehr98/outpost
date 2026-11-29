# Learn: systems engineering, by reading Outpost

Outpost is small (about 13,000 lines of Python with one dependency), and to do its one job, running
servers that never touch the internet, it has to get a great many things right: ssh, shell, systemd,
Linux permissions, IP routing, DNS, the kernel firewall, HTTP proxies, TLS and certificate authorities,
signatures, five package managers, container images, Docker, Kubernetes, CI runners. Each of those is
used here for a real reason, in code short enough to read in one sitting.

This course uses that. Each chapter takes one subject, explains it from the ground up in plain words,
shows exactly where and why Outpost relies on it, lets you poke at it on throwaway servers, and ends
with exercises. No earlier knowledge of the subject is assumed; some Python and a terminal are.

The [user guide](../guide/01-the-problem.md) shows what Outpost does. Read at least its first three
chapters before this course: it is much easier to understand a piece of code when you know what it is
for.

## How each chapter works

- **What you will learn**: the list, up front.
- **Why Outpost needs it**: the problem in this project that the subject solves.
- **The idea**: the subject itself, from zero, with diagrams where a picture helps.
- **Where it is in the code**: the files, linked, and the lines that matter, explained.
- **Try it**: commands to run on the lab (`outpost lab up`), so you see it for real.
- **What went wrong here**: the real mistakes made while building Outpost, and the lesson in each. These
  come from [design/decisions.md](../../design/decisions.md); they are the most instructive part.
- **Exercises**: small, real changes or experiments. The unit tests tell you when you broke something.
- **Further reading**: the primary sources (man pages, RFCs, specs).

Every chapter can be read on its own; within a part they build on each other.

## The chapters

**Part 1. Linux, from the command line down**

| | Chapter | You learn |
|---|---|---|
| 01 | [ssh: running things on other machines](01-ssh.md) | keys, `~/.ssh/config`, `BatchMode`, sudo without a prompt, exit codes, port forwarding, `scp` |
| 02 | [Shell scripts that run on servers](02-shell-scripts.md) | `set -euo pipefail`, quoting, here-documents, scripts on stdin, pipelines and their exit status, idempotent scripts |
| 03 | [systemd: services and the boot](03-systemd.md) | units, `oneshot`, `RemainAfterExit`, ordering with `Before=`/`After=`, enable vs restart, the journal |
| 04 | [Users, permissions and confinement](04-users-and-permissions.md) | modes in octal, system users, `runuser`, capabilities, `NoNewPrivileges`, AppArmor |
| 05 | [Files the system rewrites](05-files-the-system-rewrites.md) | `/etc/hosts`, cloud-init, bind mounts, writing in place, `/etc/environment`, profile.d |

**Part 2. Networks**

| | Chapter | You learn |
|---|---|---|
| 06 | [Addresses and routes](06-addresses-and-routes.md) | IPv4, CIDR, private ranges, interfaces, the routing table, `ip route get`, source addresses, loopback |
| 07 | [DNS: names to addresses](07-dns.md) | resolvers, `/etc/hosts`, `nsswitch` and `getent`, `resolv.conf`, CoreDNS, why containers see other names |
| 08 | [The kernel firewall](08-firewall.md) | netfilter, tables, chains and hooks, `filter` vs `security`, REJECT vs DROP, conntrack, owner match, the FORWARD path |
| 09 | [HTTP, tunnels and proxies](09-http-and-proxies.md) | HTTP requests by hand, ssh tunnels, forward proxies, `CONNECT`, `HTTPS_PROXY`/`NO_PROXY`, filtering by name |

**Part 3. Trust**

| | Chapter | You learn |
|---|---|---|
| 10 | [TLS and your own certificate authority](10-tls-and-pki.md) | public keys, certificates, SANs, chains of trust, trust stores, `openssl` by hand |
| 11 | [Integrity: hashes, manifests and signatures](11-integrity.md) | sha256, content addressing, manifests, ed25519, verifying before use, supply chain |

**Part 4. Packages and images**

| | Chapter | You learn |
|---|---|---|
| 12 | [How package managers work](12-package-managers.md) | pip wheels and platform tags, lockfiles, npm, apt repositories and `signed-by`, apk keys, rpm repos, why the real resolver must run |
| 13 | [Container images and registries](13-container-images.md) | the OCI layout, manifests and indexes, layers, digests, the registry API, token auth, pushing |

**Part 5. Running workloads**

| | Chapter | You learn |
|---|---|---|
| 14 | [Containers and Docker](14-containers-and-docker.md) | namespaces and cgroups, daemon and client, static binaries, Docker's networks and iptables rules, container DNS |
| 15 | [Orchestrators: Swarm and k3s](15-orchestrators.md) | clusters, managers and agents, Kubernetes in one binary, CNI and flannel, airgap images, containerd mirrors |
| 16 | [CI/CD with Gitea Actions](16-ci-cd.md) | git servers, Actions, runners and labels, host mode, secrets, token scopes |

**Part 6. Building and running a tool like this**

| | Chapter | You learn |
|---|---|---|
| 17 | [Python for systems tools](17-python-for-systems-tools.md) | `subprocess`, `urllib` and `ssl`, streaming, retries and idempotency, no dependencies, dataclasses |
| 18 | [Testing infrastructure code](18-testing-infrastructure-code.md) | fakes over mocks, a fake HTTP server, containers that boot systemd, integration tests |
| 19 | [Day two: backups, upgrades and rotation](19-day-two.md) | consistent backups of SQLite, upgrades, pinned versions and drift, rotating a CA |
| 20 | [Thinking about security](20-security.md) | air gaps, threat models, trust boundaries, least privilege, what the seal does not do |

## How to study with this

- Keep the code open next to the chapter, and read the linked files, not only the excerpts.
- Run things. `outpost lab up` gives you a Gitea server and nodes in Docker on your laptop
  ([guide chapter 3](../guide/03-lab.md)); every "Try it" assumes it.
- Break things on purpose. Open the seal, delete a line from `/etc/hosts`, reboot a lab node: then see
  what fails and how the error reads.
- Do the exercises. Reading teaches recognition; changing code teaches understanding.
