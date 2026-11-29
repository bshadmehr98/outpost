---
name: add-check
description: Add a smoke check to Outpost's workspace template (checks/<name>.yml and its folder) - steps that build and run something on an infrastructure's first node and expect output, including expected failures for egress. Use when a scenario should be proven offline on real nodes.
---

# Add a smoke check

Checks are YAML files in `outpost/templates/workspace/checks/` (copied by `outpost init`), read by
`outpost/checks/load.py` and run by `checks/run.py` on the first node of an infrastructure. The schema
is in the `outpost/checks/__init__.py` docstring and `docs/reference/checks.md`.

1. `checks/<name>.yml`: `name`, `description`, `infra:` (the types it applies to), optional
   `requires: [proxy]`, `steps:` with `run:` and optional `expect:`. A folder `checks/<name>/` with the
   same name is copied to the node first.
2. Steps run as root in the copied folder with `$GITEA` and `$ORG` (and the proxy variables when it is
   required). Images are named by their Gitea name (`$GITEA/$ORG/library/python:3.12-slim`); a bare
   Docker Hub name fails on a sealed node, as it should.
3. Prove the seal from inside the workload: a step that reaches the internet and expects to fail
   (`hello-k3s.yml` does it for pods).
4. Whatever the check uses must be in the box: add it to the template's needs
   (`outpost/templates/workspace/needs/`) or document it.
5. Package data: `pyproject.toml` `[tool.setuptools.package-data]` covers `templates/workspace/checks/*`
   and one folder level; deeper folders need a line.
6. Tests: `tests/test_checks.py` (loads, applies to the right types); run it on the lab
   (`outpost check --infra <infra> <name>`).
7. `sync-docs`: `docs/reference/checks.md`.
