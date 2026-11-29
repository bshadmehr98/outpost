# Dockerfiles that build offline

Two changes: name the base image by its Gitea copy, and copy the config image in before
anything installs packages.

```dockerfile
ARG GITEA
ARG ORG=pkgs
FROM ${GITEA}/${ORG}/config:latest AS config

FROM ${GITEA}/${ORG}/library/python:3.12-slim     # the Gitea copy of python:3.12-slim
COPY --from=config / /

RUN apt-get update && apt-get install -y --no-install-recommends libpq-dev
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
```

Build with `docker build --build-arg GITEA=gitea.internal .`, or put `ARG GITEA=gitea.internal`
with a default. In Compose, stack and Kubernetes files the same rule applies to every `image:`:

```yaml
services:
  api:
    build:
      context: .
      args: {GITEA: gitea.internal}
  db:
    image: gitea.internal/pkgs/library/postgres:16     # the Gitea copy of postgres:16
```

The same two lines work on an Alpine base, where `apk add` is answered by Gitea's Alpine registry
(the config image carries `/etc/apk/repositories`, Gitea's signing key under `/etc/apk/keys/`, and the
CA as `/etc/ssl/certs/<hash>.0`, where apk's OpenSSL looks it up, since apk has no CA option of its own):

```dockerfile
ARG GITEA
ARG ORG=pkgs
FROM ${GITEA}/${ORG}/config:latest AS config
FROM ${GITEA}/${ORG}/library/alpine:3.20                 # needs: images [alpine:3.20], apk {branch: v3.20, packages: [curl]}
COPY --from=config / /
RUN apk add --no-cache curl
```

and on a RHEL-family base, where `dnf install` reads `/etc/yum.repos.d/outpost.repo` (the stock
`rocky.repo`, `almalinux-*.repo`, `fedora*.repo` and `centos*.repo` files are overwritten with a
comment in the config image, so a build cannot even try the public mirrors):

```dockerfile
ARG GITEA
ARG ORG=pkgs
FROM ${GITEA}/${ORG}/config:latest AS config
FROM ${GITEA}/${ORG}/library/rockylinux:9                # needs: images [rockylinux:9], rpm {distro: rocky9, packages: [git]}
COPY --from=config / /
RUN dnf install -y git && dnf clean all
```

## Where an image lives in Gitea

`outpost upload` pushes every image into the one organisation, next to the wheels and packages,
under the name `<owner>/<image>`, where the owner is the original registry owner and `library`
for official Docker Hub images:

| in `needs/` | in Gitea, and in your Dockerfile |
|---|---|
| `python:3.12-slim` | `gitea.internal/pkgs/library/python:3.12-slim` |
| `bitnami/redis:7` | `gitea.internal/pkgs/bitnami/redis:7` |
| `ghcr.io/org/app:1.4` | `gitea.internal/pkgs/org/app:1.4` |

The owner stays in the path because `library/redis` and `bitnami/redis` are different images
and must not collide. The path below `pkgs` is the original one, unchanged (`ghcr.io/org/team/app`
becomes `pkgs/org/team/app`); Gitea accepts nested names and lists each as one package. Only the
registry is not kept, so two images with the same path on different registries share one name.

## Why this works

- `FROM gitea.internal/pkgs/library/python:3.12-slim` is an ordinary pull from a registry Docker
  trusts: setup put the CA in `/etc/docker/certs.d/gitea.internal/` (and gave containerd the same
  CA in `registries.yaml` on k3s). There is no registry mirror and nothing rewrites names, so what
  the file says is what gets pulled.
- The config image carries the CA, `/etc/pip.conf` and `/etc/npmrc` (also `/usr/local/etc/npmrc`, where
  node images look) always, and the apt source list, `/etc/apk/repositories`,
  `/etc/yum.repos.d/outpost.repo` and their signing keys only when Gitea holds packages of that
  kind. The stock apt sources are blanked. With an egress proxy it also carries
  `/etc/outpost/proxy.env` and `/etc/profile.d/outpost.sh`. Every tool inside the container finds Gitea on its own. See
  [Gitea's registries](../architecture/gitea.md#the-registries-and-their-urls).
- The container resolves `gitea.internal` because Docker hands it the node's own small DNS
  server. See [DNS for containers](../architecture/nodes.md#dns-for-containers).

## Images from other registries

No special case. `ghcr.io/org/app:1.4` is listed in `needs/` under that name, fetched from
ghcr.io, and referenced as `gitea.internal/pkgs/org/app:1.4`, exactly like a Docker Hub image.

## Things that will not work, and what to do

| Pattern | Why it fails | Do this instead |
|---|---|---|
| `FROM python:3.12` or `image: postgres:16` | that is Docker Hub, which a sealed node rejects; nothing rewrites it | `FROM ${GITEA}/pkgs/library/python:3.12`, `image: gitea.internal/pkgs/library/postgres:16` |
| `curl https://github.com/.../tool` in a `RUN` | internet is rejected | list it under `files:`, then `curl https://gitea.internal/api/packages/pkgs/generic/tool/1.0/tool` |
| `pip install git+https://...` | same | build a wheel, list it, or vendor it |
| `apk add` on an Alpine base with no `apk:` block in needs | the config image blanks `/etc/apk/repositories` when Gitea has no Alpine branch | add `apk: {branch: v3.20, packages: [...]}`, fetch, upload |
| `dnf install` from a repo file you add yourself (EPEL, a vendor repo) | its mirror is rejected by the seal | list the packages under `rpm:`; Gitea serves them from `outpost.repo` |
| `apk add` from a branch other than the image's (`v3.19` packages on `alpine:3.20`) | apk refuses the mismatch, or installs an older libc | the `branch:` must match the base image's `/etc/alpine-release` |
| `npm install` without a lockfile | nothing tells Outpost what to fetch | commit `package-lock.json` and point `needs` at it |
| a tool that downloads at first run (browsers, models) | same | download on your laptop, list the file, copy it in |
| a `RUN` step that must call a third-party API (a licence check, a webhook) | the seal rejects it | add the name to `egress_proxy.allow` and run `outpost proxy setup`: on a node with the proxy, `docker build` passes `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` as build arguments (the Docker client config), so a step that uses them (`curl`, pip, Python's urllib, requests) goes through the proxy. Prefer doing it at run time; a build that depends on the internet is less reproducible |

The failure is always immediate and names the host it tried to reach. That is your to-do list.
The dashboard's project scan reads the Gitea names back into needs (`library/python:3.12-slim`
is proposed as `python:3.12-slim`), so a converted Dockerfile still produces the right needs file.
