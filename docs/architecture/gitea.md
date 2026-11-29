# Gitea as the local internet

Gitea is a git forge, like a self-hosted GitHub. Three of its features make it enough on its own:

1. **Package registries.** Gitea serves PyPI, npm, Debian, Alpine, RPM, container (OCI) and
   generic registries, each with the protocol the normal client speaks. `pip`, `npm`, `apt`,
   `apk`, `dnf`, `docker` and `curl` do not know they are talking to Gitea.
2. **Git hosting with HTTPS and SSH.** Your code lives next to its dependencies.
3. **Actions.** A GitHub-Actions-compatible CI with external runners, which Outpost installs on
   the nodes.

## How it is installed

See [the guide's Gitea chapter](../guide/05-gitea.md) for the step-by-step. `outpost gitea setup`
runs seven steps, logged as `==> [n/7]`: connect (and check the CPU type), certificates, binary,
configuration and service, admin user and token, organisation, seal. What ends up on the server:

| path | what |
|---|---|
| `/usr/local/bin/gitea` | the static binary, version pinned in `outpost/versions.py`, copied from the box; an older version is backed up into `backups/` before it is replaced |
| `git` | installed with the server's apt or dnf when it is missing; Gitea needs it |
| `/etc/gitea/app.ini` | written once, with its secrets generated on the server; HTTPS 443, SQLite, packages (no size limits), Actions and LFS on, registration off, `OFFLINE_MODE`, SSH on 2222 |
| `/etc/gitea/gitea.crt`, `gitea.key` | server certificate signed by your CA, valid for the name and the IP |
| `/var/lib/gitea/` | database, repositories, packages, logs; the only directory to back up |
| `/etc/systemd/system/gitea.service` | runs as user `git` with `CAP_NET_BIND_SERVICE` only; written on every setup |
| `/etc/hosts`, `/usr/local/sbin/outpost-hosts`, `outpost-hosts.service` | the Gitea name for the server's own address, put back at every boot |
| `/usr/local/sbin/outpost-egress`, `outpost-egress.service` | the seal, applied last ([egress](egress.md)); it allows `gitea.allow` from `servers.yml` |

With an [egress proxy](proxy.md) on the Gitea server (the default), `outpost proxy setup` adds:

- tinyproxy, from Gitea's own Debian or RPM registry. The Gitea server gets the same apt or dnf
  source that nodes have, pointing at itself, with the CA in `/etc/outpost/ca.crt`, and its stock
  sources are parked;
- `/etc/tinyproxy/tinyproxy.conf`, `/usr/share/tinyproxy/outpost.allow`, and
  `outpost-proxy.service` running as user `outpost-proxy`, which logs to
  `/var/log/tinyproxy/tinyproxy.log`;
- the one exception in the seal: that user may open TCP 443 and 80.

`gitea setup` keeps the exception when `state/proxy.json` says the proxy runs here.

On the laptop: `pki/ca.crt` and `pki/gitea.crt` (public), `secrets/ca.key`, `secrets/gitea.key`,
`secrets/gitea-admin-password`, `secrets/gitea-token` (private), `state/gitea.json`.

## Certificates

```mermaid
flowchart LR
    ca["pki/ca.crt<br/>secrets/ca.key<br/>(laptop, openssl)"] -- signs --> srv["gitea.crt<br/>CN gitea.lab<br/>SAN gitea.lab, 172.31.252.10"]
    ca -- "trusted by" --> nodes["every node<br/>system store, pip, npm, apt, docker certs.d"]
    ca -- "trusted by" --> cfg["config image<br/>/etc/outpost/ca.crt"]
    ca -- "trusted by" --> laptop["laptop<br/>through the ssh tunnel"]
```

A private CA means every client can verify Gitea the normal way, with no `--trusted-host`,
`NODE_TLS_REJECT_UNAUTHORIZED` or `insecure-registries` anywhere. pip in particular refuses
to speak HTTPS to a bare IP address, which is why Gitea has a name and every node runs a
small DNS server for its containers ([nodes](nodes.md)).

## The registries and their URLs

With the organisation `pkgs` and the name `gitea.lab`:

| client | configured with | URL |
|---|---|---|
| pip | `/etc/pip.conf` `index-url` | `https://gitea.lab/api/packages/pkgs/pypi/simple` |
| npm | `/etc/npmrc` `registry` | `https://gitea.lab/api/packages/pkgs/npm/` |
| apt | `sources.list.d/outpost.list` | `deb [signed-by=/etc/outpost/gitea-apt.asc] https://gitea.lab/api/packages/pkgs/debian bookworm main` |
| apk | `/etc/apk/repositories`; key in `/etc/apk/keys/pkgs@<fingerprint>.rsa.pub`; the CA as `/etc/ssl/certs/<subject hash>.0` in the config image | `https://gitea.lab/api/packages/pkgs/alpine/v3.20/main` |
| dnf / yum | `/etc/yum.repos.d/outpost.repo`, one `[outpost-<distro>]` per distro; key `/etc/outpost/gitea-rpm.asc` | `baseurl=https://gitea.lab/api/packages/pkgs/rpm/rocky9` |
| docker | `certs.d/gitea.lab/ca.crt`; the image name itself | `gitea.lab/pkgs/<owner>/<image>:<tag>`, e.g. `gitea.lab/pkgs/library/python:3.12-slim` |
| k3s / containerd | `registries.yaml` with the CA for `gitea.lab`; the image name itself | the same `gitea.lab/pkgs/<owner>/<image>:<tag>` |
| curl, scripts | generic registry | `https://gitea.lab/api/packages/pkgs/generic/<name>/<version>/<file>` |

Container images are no exception to "everything under `pkgs`". Upload pushes each one as
`pkgs/<owner>/<image>`, where the owner is the original one and `library` for official Docker
Hub images: `python:3.12-slim` becomes `pkgs/library/python:3.12-slim`, `bitnami/redis:7` becomes
`pkgs/bitnami/redis:7`, `ghcr.io/org/app:1.4` becomes `pkgs/org/app:1.4`. The owner stays in
the name so that `library/redis` and `bitnami/redis` cannot collide. Dockerfiles, Compose,
stack and Kubernetes files reference that name explicitly; there is no registry mirror on the
nodes, so a bare Docker Hub name is rejected by the seal like any other reach for the internet.
Only one organisation exists in Gitea.

## Tokens

| token | made by | scope | used for |
|---|---|---|---|
| `secrets/gitea-token` | `gitea setup`, with the Gitea CLI | `write:organization`, `write:repository`, `write:package`, `read:user`, `read:misc` (no admin) | everything Outpost does through the API: uploads, repositories, runners |
| `secrets/gitea-package-token` | `demo push`, with the admin password | `write:package`, `read:repository` | the Actions secret `PACKAGE_TOKEN`, so a job can `docker push` into Gitea |
| automatic `GITEA_TOKEN` in jobs | Gitea, per job | the repository | fetching the source archive in workflows |
| runner registration token | `infra setup`, the organisation's runner API | the organisation | registering a runner for the organisation |

Both stored tokens are checked against the server when used: if Gitea does not know them
(reinstalled server, recreated lab), new ones are made and the files replaced. On the Gitea
server, `secrets/gitea-token` is checked with a `curl` that reads its header on stdin, so the
token never shows in `ps`.

The admin password stays out of `ps` too. On the first setup, `gitea admin user create
--random-password` makes it and prints it, and Outpost saves it in `secrets/gitea-admin-password`.
When that file already holds a password (the server was reinstalled), it is set back through
Gitea's admin API by a `curl` that reads its whole request on stdin.

## Signing keys

Gitea signs what it serves with keys it makes per owner, and the clients need the public half:

| registry | key URL | where it goes | detail |
|---|---|---|---|
| Debian | `/api/packages/pkgs/debian/repository.key` | `/etc/outpost/gitea-apt.asc`, named in the `deb [signed-by=...]` line | PGP |
| Alpine | `/api/packages/pkgs/alpine/key` | `/etc/apk/keys/pkgs@<fingerprint>.rsa.pub` | RSA; apk only trusts an `APKINDEX` whose signature is named after a file in `/etc/apk/keys/`, and Gitea signs with `<owner>@<fingerprint>.rsa.pub`. The name comes in the `Content-Disposition` of the key URL; Outpost keeps it with the key content, and nodes fetch it with `curl -J -O` |
| RPM | `/api/packages/pkgs/rpm/repository.key` | `/etc/outpost/gitea-rpm.asc`, named as `gpgkey=file://...` in `outpost.repo` | PGP; Gitea signs the repository metadata and the packages it serves, so `gpgcheck=1` holds |

The upload step fetches each key only when the box holds packages of that kind, and the config
image carries only those keys: an Alpine image with an unknown file in `/etc/apk/keys/` would
otherwise warn on every `apk` call.

## Reaching the API from the laptop

`outpost/gitea/connect.py` opens an SSH tunnel to the Gitea server's port 443 and sends HTTPS
requests to `127.0.0.1:<port>` with `Host: gitea.lab`, Basic auth with `secrets/gitea-token`, and
the CA from `pki/`. The chain is checked against the CA; the host name is not, because the tunnel
already reached the right server. Nothing on the laptop needs to resolve or route to the Gitea
name; wherever `ssh gitea-1` works, the API works. The client (`outpost/gitea/client.py`) is a
thin wrapper over `Http` (`outpost/http.py`, itself over `urllib`): one method per API call.
The registries are `client.packages` (`outpost/gitea/packages.py`): `upload_pypi`, `upload_npm`,
`upload_debian`, `upload_alpine`, `upload_rpm` and `upload_generic` each return whether the file
was uploaded or already existed, and `push_image` says whether Gitea got anything new (a blob, or a
tag that moved). Every upload streams its file from disk (`outpost/http.py`), none reads it into
memory whole: a generic, Debian, Alpine or RPM upload sends the file itself, a PyPI upload a
multipart form around it (as twine does), and an npm upload the `npm publish` JSON document with
the tarball in base64. The endpoints are the ones in Gitea's documentation
(`PUT /api/packages/{owner}/debian/pool/{distro}/{component}/upload`,
`PUT /api/packages/{owner}/alpine/{branch}/{repository}`,
`PUT /api/packages/{owner}/rpm/{group}/upload`), with 409 meaning "already there".

Upload sends the kinds in this order: files, pypi, npm, apt, apk, rpm, images. Then it builds the
config image, one layer of text files from `outpost/client_config/`, and pushes it as
`gitea.lab/pkgs/config:latest`; Dockerfiles copy from it with `COPY --from=gitea.lab/pkgs/config / /`.
`state/upload.json` records which apt distros, Alpine branches and RPM distros the image was built
for, and node setup reads it. Those are the ones Gitea serves: the candidates are the last record
and the box, and each one is kept only when Gitea answers its probe (`dists/<suite>/Release`,
`APKINDEX.tar.gz`, `repodata/repomd.xml`). Uploading a smaller box later, such as only new images,
keeps the sources already there.
