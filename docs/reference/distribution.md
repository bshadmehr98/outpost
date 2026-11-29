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
| `k3s_install` | `https://get.k3s.io` | the k3s install script |
| `gitea_runner_dl` | `https://gitea.com/gitea/runner/releases/download` | the Actions runner |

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

`upload` verifies `manifest.sig` against `pki/box.pub` when both exist, and stops when they do not
match; an unsigned box, or no `pki/box.pub`, is only a warning. `pack` makes the key pair the first
time. Keep `secrets/box.key` in the workflow's secrets (`BOX_SIGNING_KEY`), never in the repository.

## Moving a box by hand

The box is a folder. `scp -r box/ laptop2:` or a USB stick both work; `outpost upload` reads
whatever folder you point it at and checks every file against `manifest.json` first.
