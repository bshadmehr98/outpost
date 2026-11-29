---
name: add-kind
description: Add a new kind of thing to the box (like images, pypi, npm, apt, apk, rpm, files) - its needs key, fetch module, box folder, Gitea registry upload, client file, node source, verification and docs. Use when Outpost should carry a new package format into the air-gapped system.
---

# Add a kind

A kind is a design change (`plan-change` first): it adds a needs key, a box folder, a registry and a
client file. Follow an existing kind end to end; `apk` (added after the first release) is the closest
model for an OS package kind, `npm` for a language registry. Grep for it: `grep -rn apk outpost tests`.

1. **Needs** (`outpost/needs/`): a field on `Needs` in `model.py` and its count in `summary()`; a reader
   in `needs_file.py`; a lockfile parser in its own module if the format has lockfiles.
2. **Fetch** (`outpost/fetch/<kind>.py`): `fetch(needs, box, mirrors, [arch,] log=print[, run=...])`
   returning counts and a `failed` list; one failing item never stops the rest. OS packages: an
   `OsPackageRecipe` for `in_container.fetch_os_packages` (the distro's own resolver, in a container).
   Add it to the `plan` in `fetch/__init__.py`, and its mirror to `config/mirrors.py`.
3. **Box** (`outpost/box.py`): the folder name in `KINDS` (it decides the manifest and `pack`).
4. **Gitea** (`outpost/gitea/packages.py`): `upload_<kind>()` returning `UPLOADED`/`EXISTS` via
   `upload_outcome`, streaming the file (never read whole); a `<kind>_key()` and `<kind>_has_...()` probe
   if clients need a key. Then `_upload_<kind>` in `gitea/upload.py` and its line in `KIND_UPLOADERS`;
   test against `FakeGitea` and, in `tests/integration/test_real_gitea.py`, against real Gitea (the
   registry decides what it accepts, not the spec: the NAME_INVALID story in `design/decisions.md`).
5. **Clients** (`outpost/client_config/`): the source line and key file in `package_sources.py`, the
   paths in `paths.py`, the stock sources blanked in the config image (`disabled_os_sources`).
6. **Nodes** (`outpost/infra/node/os_packages.py` for OS kinds): probe Gitea with a GET, park the stock
   sources, write only sources Gitea has.
7. **Verify** (`add-verification`): "sources are gitea only" needs both halves (none elsewhere, at least
   one at Gitea); index update with the tool's own exit code.
8. **Dashboard**: `ui/status/box_status.py`, `ui/status/search.py`, `ui/projects/` if a project file
   declares it, `ui/overview.py`.
9. **Tests**: `tests/test_needs.py`, `test_fetch.py`, `test_box.py`, `test_gitea_client.py`,
   `test_infra.py`; integration for the real registry.
10. `sync-docs`: `docs/reference/needs.md`, `docs/architecture/box.md` and `gitea.md`, the glossary's
    **kind** and **registry**, `docs/learn/12-package-managers.md`, the README feature list.
