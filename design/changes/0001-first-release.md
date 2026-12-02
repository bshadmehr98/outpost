# 0001: The first release, 0.1.0

## Status

`implemented in 0.1.0` (finished 2026-10-26, commit `d7b5f1b`; first published, with the changes
0002 to 0009, on 2026-12-02). Written afterwards, on 2026-11-29,
as a record of the design the first release shipped with. The design today is
[current.md](../current.md).

## Context

Outpost grew out of scripts that set up Gitea next to aptly and nginx on servers without internet.
The next steps on that road were a PyPI proxy, an npm proxy, a registry and a CI server: five or
six services, each with its own install and upgrade, and still no proof that a server could not go
around them. The first release set out to replace that with one small tool and one server, and to
make "the servers are offline" something a table can show.

## The problem

- Builds depend on public registries, and nothing writes down which.
- The usual air-gapped stack is a project of its own.
- Client configuration does not seal anything: a flag undoes it.
- A setup that worked once on one machine says nothing about the next one.

## Decision

The first release was built on these choices (the reasons are in
[decisions.md](../decisions.md#decisions)):

1. **One Gitea for everything.** Its PyPI, npm, Debian, container and generic registries, git and
   Actions replace the stack.
2. **The laptop is the control machine; servers get ssh only.** No agent, no Python on the servers;
   the Gitea API through an ssh tunnel.
3. **Standard library plus PyYAML.** HTTP is `urllib`, certificates the `openssl` program, images a
   small OCI client.
4. **Files are the state.** A platform folder (now the workspace) with `servers.yml`, `needs/`,
   `box/`, `pki/`, `secrets/`, `state/`.
5. **Lockfiles are the input.** `uv.lock`, `poetry.lock`, `Pipfile.lock`, `requirements*.txt`,
   `package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`.
6. **Seal in the kernel.** One chain, `OUTPOST`, in the `filter` table with REJECT and again in the
   `security` table with DROP, hooked into `OUTPUT`, `FORWARD` and `DOCKER-USER`, restored at boot
   before Docker and k3s.
7. **Seal before installing.** CoreDNS, Docker, k3s and the runner come from Gitea after the seal.
8. **A config image** for builds, made from the same files every node gets.
9. **CoreDNS on every node**, so containers resolve the Gitea name.
10. **Runners in host mode** on the first node of each infrastructure.
11. **The lab is the test rig**: Ubuntu containers with systemd and sshd, used by the integration
    tests too.

## The shape of 0.1.0

From the [CHANGELOG](../../CHANGELOG.md):

- `fetch` downloaded PyPI wheels, npm tarballs, apt packages with their dependency trees, container
  images and plain files into the box, plus the pinned Gitea, Docker, Compose, buildx, CoreDNS, k3s
  and Actions runner.
- `gitea setup` installed a single-binary Gitea over ssh with a private CA, an admin, a scoped
  token and an organisation, then sealed the server.
- `upload` pushed the box into Gitea's PyPI, npm, Debian, generic and container registries and
  built the `config` image.
- `infra setup` prepared Compose, Swarm or k3s nodes (trust, client configuration, seal, then
  CoreDNS, Docker or k3s and the runner from Gitea); `infra verify` proved it with a table.
- `check` ran smoke scenarios; `demo push` deployed a real application through Gitea Actions on the
  sealed nodes, with a build-time and a live internet probe.
- `lab up` gave four throwaway servers in Docker.
- Day two: `hosts`, `gitea backup` and `restore`, a backup before a Gitea upgrade, `infra upgrade`,
  `pki rotate`, `report`.
- `outpost ui`: the dashboard.
- `arch: amd64` (default) or `arm64` selected every download.

Pinned: Gitea 28.2.0, Docker 29.9.2, Compose 5.6.1, buildx 0.38.1, CoreDNS 1.15.0,
k3s v1.37.1+k3s1, runner 5.2.2. Tested on Ubuntu 24.04 containers in the lab.

## What changed after the release

Before the cleanup ([0002](0002-readability-cleanup.md)), the Unreleased section of the CHANGELOG
gained, without change records of their own (this process did not exist yet):

- the `apk` and `rpm` kinds, and nodes configured by family (apt, apk or dnf);
- images under the one organisation as `pkgs/<owner>/<image>`, referenced by their Gitea name, with
  no registry mirror on the nodes (the first cut, `owner--image`, was refused by real Gitea);
- named exceptions to the seal: the egress proxy, with its one owner exception on the proxy host;
- fixes found by the integration suite: the apt probe is a GET (Gitea's Debian `dists/` refuses
  HEAD), the sources verification needs at least one Gitea source, the config image puts the CA
  where OpenSSL looks it up, tinyproxy uses its package's own paths (AppArmor).

Each is described in [decisions.md](../decisions.md#what-we-learned) and in
[current.md](../current.md).

## Consequences

- The seal and the verification table became the product: every later change is judged by whether
  it keeps them ([AGENTS.md](../../AGENTS.md), rule 6).
- The lessons of the first months (k3s pods past the `FORWARD` hook, tokens that outlive servers,
  `/etc/hosts` rewritten at boot, a check that passes on nothing) became rules and tests.
- The code had grown fast. Long functions marked `noqa: C901`, an 800-line `cli.py` and imports
  that dodged cycles led to the cleanup in [0002](0002-readability-cleanup.md).

## Migration

None: this was the first release.
