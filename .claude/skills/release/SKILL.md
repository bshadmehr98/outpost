---
name: release
description: Release a new version of Outpost - version bump, changelog, release PR, tag. Only when the maintainer asks for a release.
disable-model-invocation: true
argument-hint: "<version>"
---

# Release Outpost `$ARGUMENTS`

1. `main` is up to date and clean, and CI on `main` is green, integration job included
   (`gh run list --branch main --limit 3`).
2. `start-task` with `chore/release-<version>`.
3. The version is in `pyproject.toml` (`version`) and `outpost/__init__.py` (`__version__`): change
   both. SemVer; while on 0.x, a breaking change bumps the minor version.
4. `CHANGELOG.md`: the unreleased section becomes `## [<version>] - <YYYY-MM-DD>`; add an empty
   unreleased section above it. Change records built in this release: `implemented in <version>`.
   `design/current.md`'s title names the version.
5. `verify-before-done`, then `open-pr`. The maintainer merges.
6. After the merge, on `main`: `git tag -a v<version> -m "outpost <version>"`. **Ask the maintainer
   before** `git push origin v<version>`: the tag runs `.github/workflows/release.yml`, which publishes to PyPI (trusted publishing, environment `pypi`) and makes the GitHub release. Watch it:
   `gh run watch`.
