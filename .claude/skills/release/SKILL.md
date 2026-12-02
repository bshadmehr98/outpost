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
   both. Choose it by `design/versioning.md` (the `[Unreleased]` headings decide; before 1.0 a breaking
   change bumps the minor). Compare `main` with the last tag (the `[Unreleased]`
   entries, the commits, the public surface its part 2 lists) and propose the version to the maintainer.
4. `CHANGELOG.md`: the unreleased section becomes `## [<version>] - <YYYY-MM-DD>`; add an empty
   unreleased section above it. Change records built in this release: `implemented in <version>`.
   `design/current.md`'s title names the version.
5. `verify-before-done`, then `open-pr` titled `Release v<version>` (exactly: `tag.yml` acts only on that title). The maintainer merges.
6. Merging is the release: `.github/workflows/tag.yml` checks that the changelog, the version file and
   the title agree, tags the merge commit `v<version>` and starts `release.yml`, which runs CI, publishes
   to PyPI (trusted publishing, environment `pypi`) and creates the GitHub release with the changelog
   section as its notes. Never tag or push a tag by hand. Watch it: `gh run list --workflow tag.yml`,
   then `gh run watch`, and report what was published.
