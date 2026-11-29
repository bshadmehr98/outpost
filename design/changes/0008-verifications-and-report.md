# 0008: Verifications that prove what they say, and a report verdict that says less

## Status

`implemented, unreleased` (asked for by the maintainer and merged in pull request #8, 2026-11-29).

## Context

`outpost infra verify` and `outpost report` are the proof Outpost exists to give
([current.md §9](../current.md#9-guarantees), G-9). A review of the verifications, the host facts and
the report's verdict found places where the proof is weaker than its name: a version read from the
Docker client instead of the daemon, a text match that accepts the wrong address, "only X" checks
with one half, probes that use HEAD where the client will GET, and a verdict that says "sealed and
verified" while a server was not reachable or runs another version. One more bug was found while
fixing them (7, below): the "no foreign apt source" half of `package sources are gitea only` passed
on every node Outpost set up.

Every verification name below stays as it is: the tests, the report and the dashboard read them.

## 1. Docker's version is read from the client

**Problem.** `hosts/inspect.py`'s facts script reads `docker --version`, the CLI.
`infra/node/docker.py` `install_docker` decides "already installed" from `docker --version` too.
After the binaries are replaced without a restart (a failed setup between the unpack and the
restart, or someone copying binaries by hand), the client is new and the daemon still runs the old
binary: exactly the lesson "`systemctl enable --now` does not restart a running daemon" in
[decisions.md](../decisions.md#what-we-learned). Scenario: dockerd 29.0.0 runs, `/usr/local/bin`
holds 29.9.2. `outpost hosts` says `docker=29.9.2`, no drift; `infra setup` says "docker 29.9.2
already installed" and never restarts; only the verification `docker at pinned version` (which
reads `docker info`) fails, and setting up again does not fix it.

**Options.**
1. Leave it. The verification catches it, but nothing fixes it and the dashboard says all is well.
2. Read the daemon's version (`docker info --format '{{.ServerVersion}}'`) for the fact, and in
   `install_docker` read both: binaries at the pinned version and a daemon at another version (or
   not answering) means restart, not reinstall.
3. Always restart Docker in setup. Simple, but restarts every container on every setup run (not
   idempotent, AGENTS.md rule 5).

**Decision.** Option 2. The facts script prints `docker=` (the daemon's version, empty when the
daemon does not answer) and a new fact `docker_client=` (the client's). `version_drift` reports a
binary whose daemon does not answer as `docker daemon not answering (client 29.9.2)`, so a stopped
daemon shows as something to fix instead of disappearing. `install_docker` reads both in one call:
both at the pinned version, nothing to do; client at the pinned version and daemon not, restart
(unit rewritten, `systemctl restart docker`); otherwise install as before.

## 2. "gitea in /etc/hosts" matches loosely

**Problem.** `getent hosts {name} | grep -q {ip}` is a regular expression on the whole line:
10.0.0.1 matches `10.0.0.10 gitea.internal`, and the dots match any character. The pipe into
`grep -q` can also fail with SIGPIPE under `pipefail` (the note on `output_contains`). Scenario:
Gitea moved from 10.0.0.10 to 10.0.0.1 and a node still has the old line: the verification passes,
and every client goes to the old address.

**Options.** 1. Leave it. 2. Compare the address field exactly: the first field of `getent hosts`
must equal the IP (`grep -qxF` on a here-string, no pipe into `grep -q`).

**Decision.** Option 2, with a detail that says what the name resolves to when it fails.

## 3. "npm points at gitea" has only one half

**Problem.** It greps `/etc/npmrc` for the Gitea URL. A second `registry=` line, a scoped
`@scope:registry=` line, or another registry in `/usr/local/etc/npmrc` (npm under `/usr/local`, as in
the node images) or `/root/.npmrc` passes. AGENTS.md rule 7: every "only X" proves both halves.

**Options.** 1. Leave it. 2. Both halves, like `gitea_only_sources_by_family`: both files Outpost
writes hold `registry=<Gitea npm registry>`, and no `registry` line in `/etc/npmrc`,
`/usr/local/etc/npmrc` or `/root/.npmrc` names anything else. 3. Ask npm (`npm config get
registry`): only one value, misses scoped registries, and needs npm on the node, which it usually is not.

**Decision.** Option 2. The name stays `npm points at gitea`.

## 4. The apk and rpm probes use HEAD

**Problem.** `configure_apk_sources` and `configure_rpm_sources` probe Gitea with `curl -fsI` (HEAD).
The apt probe moved to GET after Gitea's Debian registry answered HEAD with 405 and every apt node
got an empty source list. Gitea's Alpine and RPM registries answer HEAD today, but apk and dnf GET
those files; a Gitea version that routes them for GET only would empty the source list again, as
it did for apt. Lesson: probe with the request the client will make.

**Options.** 1. Leave it: it works on Gitea 28.2.0. 2. GET (`curl -fsS -o /dev/null`), like apt.
The files are small (an APKINDEX, a repomd.xml).

**Decision.** Option 2. The other HEAD requests in the code are `oci/registry.py`'s blob and
manifest probes, which are what Docker itself sends; they stay.

## 5. The report's verdict says OK too easily

**Problem.** `report/verdict.py` `verdict()` is `ok` when no reachable server is open, no
verification failed and one infrastructure passed. A server that was unreachable when last
inspected, or one that runs another version than the pinned one, still gives "Sealed and
verified"; `_why_not_proven` already knows "not reachable when last inspected" but is only shown
when `ok` is false. Scenario: a node of `prod` was down when `outpost hosts` ran; nobody knows if it
is sealed, and the report's first line says it is.

**Options.**
1. Leave it.
2. A warning line under a green verdict.
3. `ok` is false when a server was unreachable or has drift; the reasons go into "Not fully proven".

**Decision.** Option 3. `ok` means "sealed and verified, and nothing is known to be wrong". The keys
of the verdict stay the same (`unreachable` and `drift` were already there), so the dashboard reads
it as before; "Not fully proven" now names the drift too. The verdict counts only the servers
`servers.yml` names (all cached ones when it does not load): `state/hosts/` keeps the file of a
server taken out of `servers.yml`, and its last "unreachable" must not hold the verdict down
forever. `outpost report` keeps exiting 0: the
report is a document, and it is written whatever it says (current.md §4.2 says so already); a script
that wants a gate has `outpost infra verify`, which exits 1 on a failed verification.

## 6. Swarm misses the plugin verifications

**Problem.** Swarm nodes get the compose and buildx plugins (`install_docker`), but
`swarm.verifications` has no `compose plugin` or `buildx plugin` line; a missing buildx (the demo
builds with it) is found only when a job fails.

**Options.** 1. Leave it. 2. Add the two lines, with the names compose uses.

**Decision.** Option 2.

## 7. "package sources are gitea only" (apt) passed with a foreign source

Found while fixing 3. **Problem.** The apt half `! grep -rhs '^deb ' /etc/apt/sources.list
/etc/apt/sources.list.d/ | grep -v URL` runs under `set -o pipefail` (Host.run). On a node Outpost
set up, `/etc/apt/sources.list` has been moved aside, so the first grep exits 2 for the missing file;
pipefail makes the pipeline fail whatever the second grep found, and `!` turns that into a pass. A
`deb http://deb.debian.org/...` line in `/etc/apt/sources.list.d/other.list` passed (checked in bash).
The apk and rpm commands have the same shape but their first command does not fail that way; they
get the same fix so the next edit does not bring it back. The Gitea URL was also a regular
expression substring (`gitea.internal` matches `gitea-internal.example.com`).

**Options.** 1. Leave it. 2. A helper `no_line_other_than(lines, allowed)`: `! { lines || true; } |
grep -vF -- allowed`, so the listing command's status never decides; the allowed text is fixed
(`-F`) and ends in `/`.

**Decision.** Option 2, used for apt, apk, rpm and npm.

## Consequences

- `infra verify` can fail on servers where it passed before: a node with a foreign apt or npm
  registry line, a stale `/etc/hosts` address that happened to match, a swarm node without buildx.
  These were real problems that the verification hid.
- `infra setup` restarts Docker on a node whose daemon does not run the installed binaries (once).
- `outpost hosts`, the dashboard and the report show drift for a daemon at another version than its
  binaries, and for a stopped daemon.
- The report says "Not fully proven" while a server is unreachable or drifted. Refresh the machines
  (`outpost hosts`) and set up again to clear it.
- State: `state/hosts/<alias>.json` gains `docker_client`. Older files without it read as before.

## Migration and compatibility

- **Servers set up by the previous version** need nothing: the verifications only read, and the
  first `infra setup` with this version restarts a mismatched daemon. The probes write the same
  source files as before when Gitea answers GET, which it does.
- **Workspaces and state files**: unchanged in shape; `docker_client` is a new key the readers
  treat as optional. Cached facts written by the previous version hold the client's version under
  `docker` until the next `outpost hosts` refresh.
- **Names**: no verification is renamed; swarm gains `compose plugin` and `buildx plugin`.
- **CLI**: no change; `outpost report` exits 0 as before.

## Risks

- **The seal**: unchanged. Nothing new leaves a node; verify stays read-only (G-10).
- **Idempotence**: a second `infra setup` finds the daemon at the pinned version and restarts
  nothing. A daemon that is still starting when setup reads it (it answers nothing) is restarted
  once; harmless, and setup waits for it to answer.
- **Secrets**: none involved.
- **Air gap**: no new download; the probes ask Gitea only.
- **Compatibility**: above.
- **A smaller option**: each fix is the smallest that closes its hole; the one new helper replaces
  four hand-written copies of the same pipeline.

## Tests

- `tests/test_infra.py`: real bash runs (`run_like_host_run`) of `gitea in /etc/hosts` (exact
  address, not a prefix), `npm points at gitea` (foreign line in each file fails, Gitea-only passes,
  missing Gitea line fails), the apt sources half (a foreign `.list` file with `sources.list` parked
  fails); the apk and rpm probes are GETs; swarm has both plugin verifications.
- `tests/test_day_two.py`: the facts read the daemon's version and the client's; a stopped daemon
  shows as drift; `install_docker` restarts a daemon that runs another version than its binaries
  and does nothing when both are pinned; the verdict is not ok with an unreachable server or drift.
