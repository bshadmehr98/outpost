# 0002: The readability cleanup

## Status

`implemented in 0.1.0` (merged in pull request #2, merge commit `3783690`, 2026-10-29; 45 commits from
`b529b8c` to `ca57bfb`, 2026-10-28 and 2026-10-29). Unreleased: the CHANGELOG has one entry for it.
Written afterwards, on 2026-11-29. The plan it followed is kept as written in
[history/0001-cleanup-target-map.md](../history/0001-cleanup-target-map.md).

## Context

After 0.1.0 ([0001](0001-first-release.md)) and the features that followed it (apk and rpm, images
under one organisation, the egress proxy), the code worked but was hard to read:

- `cli.py` was about 800 lines: every command, and helpers that belonged elsewhere
  (`_proxy_info`, `_node_context`, `_infra_setup`, `UPGRADE_SCRIPT`).
- Eight functions were marked `noqa: C901` (too complex), among them `gitea.setup`, `upload_box`,
  the needs reader, the report's `render` and the dashboard's `do_GET`.
- Modules held two ideas each (`ssh.py`, `oci.py`, `config.py`, `demo.py`, `hosts.py`, `report.py`,
  `infra/proxy.py`, `infra/common.py`, `gitea/client.py`).
- Lazy imports dodged import cycles (`cli._proxy_info`, `verify.proxy_checks`, `proxy.host_checks`),
  and `gitea` imported `infra`.
- Functions took `(platform, servers)` and read secrets and state by hand; the CPU type and the ssh
  config file were process-wide globals (`versions.ARCH`, `ssh.use_config`).
- The same idea had several words: platform folder, platform, workspace; check for a smoke check, a
  line of verify and an ssh test.

## Problem

Make the code something a newcomer can read top-down, without changing what Outpost does: the CLI
commands, flags and output, the workspace on disk, the file formats, the `servers.yml` schema and
what lands on the servers stay the same.

## Options

1. **Leave it**, and clean up as features touch it. Cheapest now; the cycles and the long functions
   would stay, and every feature would pay for them.
2. **A rewrite.** Clean, but it would lose the fixes the integration suite had paid for.
3. **A planned refactor in work packages**, each one green on its own, against a written target
   map, with the outputs compared old against new.

## Decision

Option 3. First the rules (`f804ec8`): the style guide ([docs/development/style.md](../../docs/development/style.md),
with `outpost/ssh/` as the model), the glossary ([docs/glossary.md](../../docs/glossary.md)) and
`CLAUDE.md`. Then the tools: ruff format, ruff lint (E, F, W, I, B, UP, SIM, N, C901) and pyright.
Then the target map, and four work packages in order: A (foundation), B (getting things in),
C (Gitea, checks, demo), D1 and D2 (infrastructure, servers, report, dashboard, lab), and a final
pass over docs and leftovers.

The main decisions:

- **The word is "workspace".** `Platform` in `paths.py` became `Workspace` in
  [workspace.py](../../outpost/workspace.py); `templates/platform` became `templates/workspace`;
  help, messages, the report and the dashboard say workspace. Every name in the layout is a constant
  joined to the root by a property.
- **One context object, `AirGappedSystem`** ([system.py](../../outpost/system.py)). Commands load it
  and pass it on, instead of `(platform, servers)` and secrets one by one. It holds and reads; it
  decides nothing. State and secrets are read from disk on every call, the config once. It makes
  every `Host`, so tests replace one name, `outpost.system.Host`. Later it also took over the CPU
  type and the ssh config file (`b1caad5`), so there are no globals. Only `report`, `ui` and `lab`
  take a `Workspace`, because they must work while `servers.yml` is missing or broken.
- **Endpoints are worked out, not held.** [endpoints.py](../../outpost/endpoints.py) says how nodes
  reach Gitea and the proxy (`GiteaEndpoint`, `ProxyEndpoint`), which takes rules and maybe an ssh
  call.
- **Layers.** Five layers, each importing only from itself and below (design §3). `egress.py`,
  `hostsfile.py` and `client_config/` moved out of `infra/` to layer 1, so `gitea` no longer
  imports `infra` (a test checks it). No lazy imports are left.
- **Packages with a map.** A module with two ideas became a package whose `__init__.py` has an
  overview, a usage example, a map of its files and `__all__`. Code outside imports only what it
  exports. `cli.py` became `cli/`, one module per command with `add_parser` and `run`, and
  `COMMANDS` in `main.py`. Every `noqa: C901` function became named steps; none is left.
- **No backward-compat aliases.** A rename updated every caller, test and doc in the same step
  (for example `versions.platform_files` to `pinned_files`, `infra.common` to `infra.node`,
  `egress.seal` to `seal_host`). The CLI, the workspace and the files on servers stayed compatible.
- **`raise_on_failure`.** `Host.run(script, check=True)` became `Host.run(script,
  raise_on_failure=False)`: a failing script comes back as a `Result` unless the caller asks for the
  raise, and every caller that relied on it asks (`caf31a7`). `SshError` got two subclasses,
  `Unreachable` and `CommandFailed`, told apart by marker lines.
- **Compare, do not trust.** After each package the `--help` output was compared with the one saved
  before; what lands on servers was compared byte for byte for every script and file of every step
  (FakeHost, all families, with and without a proxy); the report page and `/api/overview` were
  compared old against new.

## Consequences

- 258 files changed (16,614 lines added, 7,310 removed, docs and tests included). No function is
  marked too complex; ruff, the format check and pyright run in CI, and pyright checks `tests/` too.
- Bugs found on the way were fixed in the same work (the CHANGELOG lists them): backups landed in
  the current directory; `${ID_LIKE}` under `set -u` failed on Debian and Alpine; k3s `args:` were
  quoted with `repr`; the egress `--reason` was unquoted; images were counted as uploaded when Gitea
  had them; the backup's sha256 read the whole archive; uploads read whole files into memory; the
  coredns version verification died of SIGPIPE; `lab up` kept the old servers' facts; the dashboard
  took POSTs from any web page.
- Three secrets left the command line on the servers: the API token (stdin), the admin password
  (`--random-password`, then the API from stdin) and the runner's registration token (an environment
  variable).
- Runner jobs running as root was written down as a known limit instead of being changed.
- The one breaking change for library users: `Host.run(check=...)` is gone.
- The target map's layer table, rules and names became the base of design §3 and the rules in
  [AGENTS.md](../../AGENTS.md).

## Migration

Nothing for users: commands, flags, the workspace on disk and the files on servers are unchanged.
Code that imported Outpost's modules must use the new names (the table in section 3 of the
[target map](../history/0001-cleanup-target-map.md)); there are no aliases.
