# The box

The box is the folder `outpost fetch` fills. It is the unit of transfer between the internet
and the sealed network: a plain directory with a manifest, which can be uploaded, copied to a
USB stick, or published as a release.

```
box/
  manifest.json              every file: path, size, sha256
  manifest.sig               ed25519 signature of the manifest, made by `outpost pack`
  images/<safe name>/        one OCI image layout per image
    oci-layout
    index.json               points at the manifest; remembers the original reference
    blobs/sha256/<digest>    manifest, config and compressed layers, verbatim
  pypi/                      wheels (and sdists when no wheel exists)
    .requirements-py<version>.txt   the specs asked for, per Python version (upload skips it)
  npm/                       tarballs, named <name>-<version>.tgz
  apt/<distro>/              .deb files, the whole dependency tree
  apk/<branch>/              .apk files, the whole dependency tree (branch v3.20 for alpine:3.20)
  rpm/<distro>/              .rpm files, the whole dependency tree (rocky9, alma9, fedora40, stream9)
  files/<name>/<version>/<filename>
```

## Images without Docker

`outpost/oci/` is a small, readable skopeo: it speaks the registry HTTP API directly.

- **Pull:** GET the manifest with the standard `Accept` headers; when it is a multi-arch index,
  pick `linux/<arch>`, the CPU type from `arch:` in `servers.yml` (default `amd64`); then GET every
  blob by digest and store it under `blobs/sha256/`. On a 401 the registry says where to obtain a
  token; Outpost fetches one and retries. Docker Hub images come from the `docker` mirror in
  `mirrors.yml`, others from their own registry. An image already in the box is skipped.
- **Store:** the OCI image layout, which `docker`, `skopeo`, `crane` and containerd all read.
  The original reference (`python:3.12-slim`) is kept as an annotation in `index.json`.
- **Push:** HEAD each blob on the target; for each missing one, POST to start an upload, then
  send the whole blob, streamed from disk, in one PUT with its digest; PUT the manifest last.
  When no blob was new and the tag already points at this manifest, the manifest is not sent
  again. Gitea's container registry is a standard registry, so this is the same code path for
  any target.

Images need no Docker on the laptop: a `fetch --only images` can run in a CI job or on a
machine where Docker is not allowed, and images are stored by content digest, so a re-fetch
costs nothing. Only OS packages (below) need Docker.

## Wheels for another machine

`fetch` runs `pip download` against the `pypi` mirror of `mirrors.yml`, with
`--only-binary=:all:`, the Python version from the needs file and the manylinux platform tags for
the CPU type, so the laptop's own Python and OS do not matter. pip resolves dependencies against
those constraints and downloads the whole set. When that fails, each spec is tried alone. A
package with no wheel falls back to an sdist (built on the node at install time), fetched without
its dependencies, so the lockfile stays the honest source of what gets installed.

## OS packages inside a container

Debian packages can only be resolved by the distro's own apt against the distro's own index.
So `fetch` starts a `debian:bookworm` (or `ubuntu:noble`) container with `docker run --rm` and
the box folder mounted at `/out`, writes `sources.list` from `mirrors.yml` (the release, its
`-updates` and its `-security` archive), runs `apt-get update`,
walks the dependency tree with `apt-cache depends` recursively, and `apt-get download`s every
package in it, including the ones the container already has. The result installs on a slim
image, a full image or a host, because nothing is assumed to be present.

Alpine and the RHEL family work the same way with their own tools: an `alpine:3.20` container
writes `/etc/apk/repositories` (`main` and `community`) from `mirrors.yml`, runs `apk update`
and `apk fetch --recursive -o /out`; a `rockylinux:9` (`almalinux:9`, `fedora:40`, `quay.io/centos/centos:stream9`)
container gets a repo file built from `mirrors.yml` (in place of its stock ones), installs
`dnf-plugins-core` (where `dnf download` is a plugin) and runs
`dnf download --resolve --alldeps --destdir /out`. All three use `--platform linux/<arch>` from
`arch:` in `servers.yml`, so an arm64 system fetches aarch64 packages on an amd64 laptop.

Gitea's Debian registry re-indexes uploaded packages per suite (`bookworm`) and component
(`main`), and signs the index with its own key, which nodes fetch at setup. Its Alpine registry
does the same per branch (`v3.20`) and repository (`main`), signing `APKINDEX.tar.gz` with an RSA
key whose name apk must find under `/etc/apk/keys/`; its RPM registry keeps one repository per
group, and Outpost uses the distro as the group, so `rocky9` and `fedora40` metadata stay apart.

## Manifest, pack and signature

`manifest.json` is written at the end of fetch and checked at the start of upload: a box
whose files do not match is refused before anything is sent. "Match" goes both ways: every listed
file must be there with its sha256, and every file in a kind's folder must be listed (upload sends
every file of those folders, so an unlisted one would go up unchecked). Writing a new manifest removes
an old `manifest.sig`, which signed the old one. `outpost pack` writes the manifest again and
creates one `box-<kind>-<date>.tar.xz` per kind in `dist/` (`--out` picks another folder), so
each file stays under the 2 GB limit of GitHub release assets, plus `box-manifest-<date>.tar.xz`
with `manifest.json` and `manifest.sig`. It signs the manifest with an ed25519 key, made with
`openssl` on the first pack:

```
pki/box.pub          public key, committed; upload verifies with it
secrets/box.key      private key, never committed; the fetch workflow gets it as a secret
```

`outpost upload dist/*.tar.xz` unpacks into a temporary folder (a path that would land outside
it is refused), checks the signature, verifies the manifest, and uploads. `upload` also takes the
box folder itself. A signature that does not match `pki/box.pub` stops the upload. The
workspace's own `box/`, fetched on this laptop, may be unsigned. Any other box (`tar.xz` files or
another folder) must be signed and checked: without `manifest.sig`, or without `pki/box.pub` to
check it, it is refused unless `--allow-unsigned` is given, which uploads it with a warning. The
[distribution reference](../reference/distribution.md) shows the GitHub workflow that produces
a signed release every week.
