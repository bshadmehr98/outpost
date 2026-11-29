# Limits

Things Outpost does not do, on purpose or not yet.

- **Nothing it was not told about.** There is no magic mirror of the internet. If a build
  needs something, it must be in a needs file. The upside is that every dependency is written down.
- **One architecture per workspace.** `arch: amd64` (default) or `arm64` in `servers.yml`
  selects every download; a mixed fleet needs two workspaces. arm64 is wired through every
  fetcher but has not been run against ARM servers yet.
- **One Gitea, no high availability.** `outpost gitea backup` makes the archive and `restore`
  puts it back, and an upgrade backs up first; scheduling the backup is yours (cron on the laptop,
  or a CI job).
- **OS security updates** are mirrored only for the packages you list in `needs/os-updates.yml`;
  `outpost infra upgrade` installs them (apt, apk or dnf, by the node's family). A full distro
  mirror is tens of gigabytes and out of scope.
- **Three OS package families.** apt for Debian and Ubuntu, apk for Alpine (`v3.x` branches, not
  `edge`), rpm for Rocky, Alma, Fedora and CentOS Stream (`rocky9`, `alma9`, `fedora40`,
  `stream9`). SUSE, Arch and the rest have no kind yet, so `zypper` or `pacman` in a build is
  rejected by the seal with nothing to answer it.
- **Every image is referenced by its Gitea name** in Dockerfiles and manifests:
  `gitea.internal/pkgs/library/python:3.12-slim`, `gitea.internal/pkgs/org/app:1.4`. There is no
  registry mirror on the nodes and nothing rewrites names, so a bare `FROM python:3.12` fails at
  once on a sealed node. One edited line per Dockerfile is the price of knowing where every
  image comes from.
- **IPv6** outbound is rejected entirely when sealed; Gitea is reached over IPv4. The egress
  proxy's exception is IPv4 only too. A server with IPv6 on needs `ip6tables` to be sealed; without
  it the seal step fails (IPv4 is sealed) until you install it or turn IPv6 off.
- **The cloud metadata service** (`169.254.169.254`) is not reachable from a sealed server, also at
  boot: the seal starts before the network. cloud-init's local stage, which most clouds use, runs
  before it; where a cloud needs the metadata service later, add the address to the server's `allow:`.
- **Named exceptions are HTTP and HTTPS only, and opt-in.** The [egress proxy](../architecture/proxy.md)
  lets programs that set `HTTPS_PROXY` reach the names in `egress_proxy.allow` over CONNECT to 443
  (or plain HTTP on 80). No SMTP, no other ports, no UDP; no transparent interception, so a program
  that ignores the variables stays sealed. The proxy host runs Debian, Ubuntu or the RHEL family,
  not Alpine. On Rocky, Alma and CentOS Stream tinyproxy is only in EPEL, which the rpm fetcher does
  not mirror (it reads BaseOS, AppStream and extras), so `fetch` fails to find it there; Fedora has it,
  and a Debian or Ubuntu proxy host works anywhere.
- **Ubuntu and Debian hosts** are what has been run. Node setup configures apk on an Alpine host
  and dnf on a RHEL-family host, and `infra upgrade` and `infra verify` follow the family, but
  neither has been run on a real Alpine or Rocky machine yet: only the generated scripts are
  tested. Alpine hosts have a further catch: Outpost's units (egress, DNS, Docker, the runner)
  are systemd units, and Alpine runs OpenRC, so an Alpine *host* is not a node yet; Alpine is
  supported as a *base image* for builds. RHEL-family hosts run systemd and should work.
- **Tested in containers, not yet on real virtual machines.** The lab and the integration suite
  run systemd in privileged Docker containers, including a container restart as the reboot test.
  A run on cloud VMs with a real kernel and a real reboot is the next step before calling it 1.0.
- **Port 53 on the node's IP** is taken by CoreDNS. A node that already runs a DNS server there
  needs it moved or the Corefile adjusted.
- **pip resolution for unpinned specs** happens on your laptop with wheels only. Packages
  without wheels fall back to an sdist and are fetched without their dependencies. Use lockfiles.
- **Gitea Actions runners** run in host mode only: jobs are shell steps on the node. Workflows
  cannot use `uses:` actions or job containers, since there is nothing to fetch them from.
- **The Actions runner runs jobs as root.** `outpost-runner.service` has no `User=`, so every
  `run:` step of a workflow runs as root on the first node of its infrastructure, and could open
  the seal there (`outpost-egress open`). Whoever can push a workflow into the organisation has
  root on those nodes. A separate runner user would not change that much: the deploy steps need
  `docker` (the docker group is root in all but name: a privileged container can do anything)
  and `k3s kubectl` (the k3s admin config, which can start a privileged pod). Give write access
  to the organisation's repositories only to people you would give root on the nodes, and protect
  their main branches in Gitea.
- **Runners belong to the organisation** in `servers.yml` (`pkgs` by default), so repositories
  in that organisation can use them. The token Outpost keeps has no admin scope; registering
  instance-wide runners would need one.
- **The Docker static tgz has no checksum pin.** Every other pinned download in
  `outpost/versions.py` is checked against its sha256; Docker publishes `.sha256` files only from
  29.10.0, and the pinned 29.9.2 has none, so `fetch` trusts the mirror's TLS for it. The box's
  manifest and signature cover it from then on.
- **Python lockfile hashes are not checked.** `uv.lock`, `poetry.lock`, `Pipfile.lock` and
  `--hash=` lines are read as `name==version`; pip downloads over TLS from the index. pip's
  `--require-hashes` needs a hash for every requirement, dependencies included, and does not fit
  the per-package, per-platform download (design/changes/0009).
- **The swarm join token is on a command line on the worker** while `docker swarm join --token`
  runs: Docker reads it from no other place. `ps` on that node shows it during the join.
- **Certificates expire silently.** Gitea's certificate is valid for 825 days and the CA for ten
  years; nothing warns before they run out. `outpost pki rotate` makes new ones.
