---
name: add-infra-type
description: Add a new infrastructure type to Outpost (today compose, swarm, k3s) - its setup and verifications module, the pinned downloads, the runner labels, checks, the demo deploy job, the lab and the docs. Use when Outpost should run a new kind of runtime on the nodes.
---

# Add an infrastructure type

A design change (`plan-change` first). `swarm.py` (Docker on each node plus a cluster join) and
`k3s.py` (its own runtime, airgap images, a registry mirror file) are the two models.

1. **Config**: the name in `INFRA_TYPES` (`outpost/config/servers.py`).
2. **Module** `outpost/infra/<type>.py` with exactly two public functions:
   - `setup(ctx: NodeContext, hosts: list[Host], log=print) -> dict`: call `node.prepare_node(host, ctx,
     log)` on every node first (it seals the node), then install the runtime **from Gitea**
     (`node.download_from_gitea`, `ctx.gitea.generic(...)`); idempotent (compare the installed version
     first); returns `{"nodes": {alias: facts}, ...}` for `state/infra-<name>.json`.
   - `verifications(ctx) -> list[tuple[str, str]]`: read-only shell checks, including the pinned
     version (`output_contains`) and how containers or pods are kept inside the seal.
   Add it to `TYPES` in `outpost/infra/setup.py`.
3. **The seal still holds**: the runtime's traffic is routed (FORWARD) and its software may insert rules
   above ours; the `security` table copy must catch it. Add an egress test from inside a container or
   pod (a smoke check like `hello-k3s.yml` that expects the internet to fail). If its unit should start
   after the seal, check `egress.UNIT`'s `Before=`.
4. **Pinned downloads**: versions and URLs in `outpost/versions.py` (`pinned_files` for this type, per
   arch), so `fetch` brings them.
5. **Runner**: `runner.labels_for` (does the type give a `docker` label?).
6. **Checks and demo**: `infra:` lists in `outpost/templates/workspace/checks/*.yml`; the deploy job in
   `outpost/demo/workflow.py`; `demo/status.py` URLs.
7. **Hosts and lab**: `hosts/inspect.py` and `hosts/roles.py` (what the server runs), `lab.py`'s
   servers.yml if the lab should have one.
8. **Tests**: `tests/test_infra.py` with `FakeHost` (order: seal before the runtime; second run installs
   nothing); integration in `tests/integration/test_full_flow.py`.
9. `sync-docs`: `docs/architecture/nodes.md`, `docs/reference/servers.md`, the guide chapter 07,
   `docs/learn/15-orchestrators.md`, `design/current.md`.
