---
name: add-distro
description: Support a new Linux distro or release in Outpost (a Debian/Ubuntu codename, an Alpine branch, an rpm family) - names, the fetch container and repos, client files, verifications and upgrades. Use when a node or image runs a distro Outpost does not know yet.
---

# Add a distro

A new release of a known family (a new Ubuntu codename, Alpine branch or Fedora major) is a small
change; a new family (`os_family` returns something new) is a design change (`plan-change`).

1. **Names** (`outpost/distros.py`): `DEBIAN`/`UBUNTU` codenames, `RPM_IMAGES`/`RPM_OS_IDS` for an rpm
   family, `os_family` for a new family. Alpine branches are parsed (`v3.20`), not listed.
2. **Fetch**: `fetch/apt.py` `image_for`/`sources_for`, `fetch/rpm.py` `REPOSITORIES` (mirror key and
   repo paths), `fetch/apk.py`; a mirror default in `config/mirrors.py`.
3. **Clients**: `client_config/paths.py` `STOCK_RPM_REPOS` (the image's stock repo files, blanked in the
   config image).
4. **Nodes and verify**: `infra/node/os_packages.py` and the `by_family` patterns in `infra/verify.py`
   and `infra/upgrade.py` (`. /etc/os-release` `ID`/`ID_LIKE`), `distro_of_host`.
5. **Dashboard**: `ui/projects/dockerfiles.py` `distro_for_image` (which distro an image is built on).
6. **Egress proxy**: `needs/pinned.py` `proxy_package_need` (tinyproxy per distro; Alpine is refused).
7. **Tests**: `tests/test_distros.py`, `test_fetch.py`, `test_infra.py`; an integration run on the real
   distro (the lab image is Ubuntu: test other distros with their image, see `integration-tests`).
8. `sync-docs`: `docs/reference/needs.md` (the distro names), `design/current.md` §10.
