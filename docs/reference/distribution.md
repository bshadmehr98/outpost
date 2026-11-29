# Mirrors and GitHub releases

## When the defaults are blocked

`mirrors.yml` changes where `outpost fetch` downloads from. Uploads to Gitea keep the normal names.
Every key is optional; an unknown key is an error. A missing file means the defaults.

```yaml
pypi: https://pypi.mirror.example/simple
npm: https://npm.mirror.example
docker: https://docker.mirror.example         # must speak the registry v2 API
debian: http://deb.mirror.example/debian
ubuntu: http://archive.mirror.example/ubuntu
github: https://gh.mirror.example             # rewrites github.com release links
```

| key | default | used for |
|---|---|---|
| `pypi` | `https://pypi.org/simple` | wheels and sdists |
| `npm` | `https://registry.npmjs.org` | npm tarballs |
| `docker` | `https://registry-1.docker.io` | Docker Hub images |
| `debian`, `debian_security` | `http://deb.debian.org/debian`, `http://security.debian.org/debian-security` | apt packages for Debian |
| `ubuntu` | `http://archive.ubuntu.com/ubuntu` | apt packages for Ubuntu |
| `alpine` | `https://dl-cdn.alpinelinux.org/alpine` | apk packages |
| `rocky`, `alma`, `fedora`, `centos_stream` | `https://dl.rockylinux.org/pub/rocky`, `https://repo.almalinux.org/almalinux`, `https://dl.fedoraproject.org/pub/fedora/linux`, `https://mirror.stream.centos.org` | rpm packages |
| `github` | `https://github.com` | `files:` links to github.com, CoreDNS, Docker Compose, buildx, k3s |
| `gitea_dl` | `https://dl.gitea.com/gitea` | the Gitea binary |
| `docker_static` | `https://download.docker.com/linux/static/stable` | the Docker binaries |
| `k3s_install` | empty: `<github>/k3s-io/k3s/raw/<k3s tag>/install.sh` | the k3s install script; set it only when your GitHub mirror does not serve `/raw/` paths |
| `gitea_runner_dl` | `https://gitea.com/gitea/runner/releases/download` | the Actions runner |

Every pinned download (Gitea, CoreDNS, the runner, Compose, buildx, k3s and its images and installer)
must match the sha256 in `outpost/versions.py`, whichever mirror serves it; `fetch` refuses one that
does not. Only the Docker static tgz is unpinned: Docker publishes no checksum for 29.9.2.

**From an older `mirrors.yml`:** `k3s_install: https://get.k3s.io` serves the newest installer, not
the one of the pinned k3s, so its fetch now fails with a sha256 mismatch. Remove the line.

## Boxes as GitHub releases

GitHub release assets stay forever and may be up to 2 GB each. `outpost pack` splits the box
by kind so no file is too large, and signs the manifest:

```
outpost pack --out dist
# dist/box-images-2026-10-26.tar.xz, box-pypi-..., box-npm-..., box-apt-..., box-apk-..., box-rpm-..., box-files-..., box-manifest-...
```

The workflow in `.github/workflows/fetch.yml` runs `fetch` and `pack` every Monday (or on demand)
in a fork of this repository that holds your workspace at `./platform`, and attaches the files to a
release named `box-<date>`.
Download them anywhere and upload:

```
outpost upload dist/*.tar.xz
```

`upload` verifies `manifest.sig` against `pki/box.pub`, and stops when they do not match. A box
from elsewhere (these `tar.xz` files, or any folder but the workspace's own `box/`) must be signed:
an unsigned one, or one with no `pki/box.pub` to check it with, is refused, unless you pass
`--allow-unsigned`, which uploads it with a `warning:` line. The workspace's own `box/` never left the
laptop and may be unsigned. `pack` makes the key pair the first time; copy `pki/box.pub` to every
workspace that uploads the boxes. Keep `secrets/box.key` in the workflow's secrets
(`BOX_SIGNING_KEY`), never in the repository.

## Moving a box by hand

The box is a folder. `scp -r box/ laptop2:` or a USB stick both work; `outpost upload` reads
whatever folder you point it at and checks every file against `manifest.json` first: each listed
file must be there with its sha256, and a file the manifest does not list stops the upload too.
Pack it first (`outpost pack`) so it is signed, or pass `--allow-unsigned`.
