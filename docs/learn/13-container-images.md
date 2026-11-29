# 13 · Container images and registries

## What you will learn

- What a container image really is: layers that are tar files, a config, and a manifest that ties
  them together by digest
- Indexes (multi-arch images), media types, and the difference between a layer's digest and its
  `diff_id`
- The OCI image layout: an image as a plain folder on disk
- The registry API: getting manifests and blobs, `Accept`, `HEAD`, and pushing with `POST` then `PUT`
- Token authentication: the `WWW-Authenticate: Bearer` challenge and the token endpoint
- How to build a small, reproducible image with no Docker at all
- How image names are parsed, and why a name that is valid by the spec can still be refused

## Why Outpost needs it

Images are the biggest part of most boxes, and the laptop that runs `outpost fetch` may have no
Docker daemon you want to use for this, or one for another CPU. Docker is also not needed to move
an image: an image is files and JSON, and a registry is an HTTP server. So Outpost has its own
small client, [`outpost/oci/`](../../outpost/oci/__init__.py), about 400 lines, which its
docstring calls "a tiny, readable skopeo". It pulls each image straight from its registry into the
box, pushes it into Gitea's container registry, and builds the `config` image from text files.
Reading it is the fastest way to learn how images work underneath Docker.

## The idea

### An image is a few files

Think of what a container needs to start: a filesystem, and some settings (the command, the
environment, the user). An image stores exactly that:

- **Layers.** Each layer is a tar archive of files, usually gzip-compressed. Unpacked one on top
  of the other, in order, they make the container's root filesystem. A later layer can add or
  replace files; to *delete* one it holds a marker file named `.wh.<name>` (a "whiteout").
- **The config.** A JSON document: CPU architecture and OS, environment, entrypoint, working
  folder, history, and `rootfs.diff_ids`, the sha256 of each layer *uncompressed*.
- **The manifest.** A JSON document that lists the config and the layers, each by a
  **descriptor**: media type, digest and size.

```mermaid
flowchart TB
    tag["tag 3.12-slim"] --> idx["index (manifest list)<br/>application/vnd.oci.image.index.v1+json"]
    idx -- "platform linux/amd64" --> m1["manifest<br/>...manifest.v1+json"]
    idx -- "platform linux/arm64" --> m2["manifest"]
    m1 --> cfg["config<br/>...config.v1+json<br/>arch, env, cmd, diff_ids"]
    m1 --> l1["layer 1<br/>...layer.v1.tar+gzip"]
    m1 --> l2["layer 2"]
```

Every box in that picture is a **blob**, stored and fetched by its digest (`sha256:<hex>`, see
[chapter 11](11-integrity.md)). The manifest's digest therefore pins the whole image: change one
byte of one layer and its digest changes, so the manifest's bytes change, so its digest changes.
A **tag** such as `3.12-slim` is the only mutable thing: a name that points at a manifest today
and may point at another one tomorrow.

Two digests describe each layer. The manifest names the **compressed** blob (that is what is
stored and sent). The config's `diff_ids` name the **uncompressed** tar (that is what the files
are). The same files compressed twice may give different blobs; their `diff_id` is the same.

### Indexes: one name, many machines

`python:3.12-slim` exists for amd64, arm64 and more. Its tag points at an **index** (Docker calls
it a *manifest list*): a list of manifests, each with a `platform` (`os`, `architecture`, maybe a
`variant`). A client picks the one for its machine and ignores the rest.

### Media types

Each JSON document says what it is in `mediaType`, and HTTP says it in `Content-Type`. Two
families exist, Docker's (older) and OCI's (the open standard, with the same structure):

| what | OCI | Docker |
|---|---|---|
| manifest | `application/vnd.oci.image.manifest.v1+json` | `application/vnd.docker.distribution.manifest.v2+json` |
| index | `application/vnd.oci.image.index.v1+json` | `application/vnd.docker.distribution.manifest.list.v2+json` |
| config | `application/vnd.oci.image.config.v1+json` | `application/vnd.docker.container.image.v1+json` |
| layer | `application/vnd.oci.image.layer.v1.tar+gzip` | `application/vnd.docker.image.rootfs.diff.tar.gzip` |

### The OCI layout: an image as a folder

The OCI image spec also says how to keep images on disk, so tools can share them:

```
python_3.12-slim/
  oci-layout            {"imageLayoutVersion": "1.0.0"}
  index.json            an index: which manifests this folder holds, with annotations
  blobs/sha256/<hex>    every blob, by digest: manifests, configs, layers
```

The annotation `org.opencontainers.image.ref.name` in `index.json` can record a name for each
manifest. skopeo, crane, containerd and podman read this layout.

### The registry API

A registry speaks the OCI distribution spec, a small HTTP API under `/v2/`. `<name>` is the
repository (`library/python`), `<reference>` a tag or a digest:

| request | does |
|---|---|
| `GET /v2/` | "do you speak v2?" (200, or 401 if you must log in) |
| `GET /v2/<name>/manifests/<reference>` | the manifest or index; send `Accept:` with the media types you understand |
| `HEAD /v2/<name>/manifests/<reference>` | the same headers, no body; `Docker-Content-Digest` says the digest |
| `GET /v2/<name>/blobs/<digest>` | a blob; often a `307` redirect to object storage |
| `HEAD /v2/<name>/blobs/<digest>` | 200 if the registry has it |
| `POST /v2/<name>/blobs/uploads/` | start an upload: `202` with a `Location` to send it to |
| `PUT <location>?digest=<digest>` | send the whole blob and finish (a "monolithic" upload) |
| `PATCH <location>` | send one chunk (a "chunked" upload, finished by a `PUT` with the digest) |
| `PUT /v2/<name>/manifests/<tag>` | store a manifest and point the tag at it |

`Accept` matters: a registry that is not told a client understands indexes may convert or refuse.
A push goes **blobs first, manifest last**: the registry refuses a manifest that names blobs it
does not have. The registry checks each blob against the digest given in the final `PUT`.

### Token authentication

Most registries do not take a password on every request. The flow, from the distribution spec's
token auth (Docker's design):

```mermaid
sequenceDiagram
    participant C as client
    participant R as registry
    participant A as token service (realm)
    C->>R: GET /v2/library/alpine/manifests/3.20
    R->>C: 401, WWW-Authenticate: Bearer realm="https://auth.docker.io/token",<br/>service="registry.docker.io",scope="repository:library/alpine:pull"
    C->>A: GET realm?service=registry.docker.io&scope=repository:library/alpine:pull<br/>(Basic auth with user and password, or none for public images)
    A->>C: {"token": "eyJ..."}
    C->>R: GET ... with Authorization: Bearer eyJ...
    R->>C: 200, the manifest
```

The **scope** says what the token is for: one repository, and the actions (`pull`, `push`). A
token for one repository is not good for another, so a client keeps one per scope.

### Building an image without Docker

Since an image is files, you can write one directly: make a tar of your files, gzip it, write the
config with the tar's sha256 in `diff_ids`, write the manifest with the descriptors, store each blob
under its digest. If you want the same input to give the same digest every time (a
**reproducible** build), remove everything that varies between runs: sort the tar entries, set every
timestamp to 0, use fixed owners, set the gzip header's time to 0, and write the JSON with sorted
keys. Then the image's digest becomes a function of its content alone, and pushing it again
changes nothing.

### Names

An image reference is `[registry/]path[:tag][@digest]`. The first part is a registry only if it
looks like a host: it contains a `.` or a `:`, or is `localhost`. Otherwise the registry is Docker
Hub, and a one-part name gets `library/` in front. So `python:3.12-slim` is
`docker.io/library/python:3.12-slim`, and Docker Hub's API host is `registry-1.docker.io`. The
spec's grammar for each path part allows separators `.`, `_`, `__` and runs of `-` between
lowercase letters and digits. A registry may be stricter, as the last section shows.

## Where it is in the code

### Names: refs.py

[`oci/refs.py`](../../outpost/oci/refs.py) `parse_ref` implements the rule above:

```python
    name, tag = ref.rsplit(":", 1) if ":" in ref.rsplit("/", 1)[-1] else (ref, "latest")
    parts = name.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, repo = parts[0], "/".join(parts[1:])
    else:
        registry, repo = "docker.io", name
    if registry == "docker.io" and "/" not in repo:
        repo = f"library/{repo}"
```

The tag is split from the *last* path part only, so `localhost:5000/app` keeps its port. A digest
reference (`@sha256:...`) is refused: the needs list tags. `gitea_ref` gives the name an image has
once uploaded: `python:3.12-slim` becomes `gitea.internal/pkgs/library/python:3.12-slim`, the
original path below the one organisation.

### Pulling: registry.py

[`oci/registry.py`](../../outpost/oci/registry.py) `Registry.pull`:

```python
        manifest_bytes, media_type = self._get_manifest(ref, ref.tag)
        manifest = json.loads(manifest_bytes)
        if media_type in INDEX_TYPES or "manifests" in manifest:
            chosen = _pick_arch(ref, manifest, arch)
            manifest_bytes, media_type = self._get_manifest(ref, chosen["digest"])
            manifest = json.loads(manifest_bytes)
            media_type = manifest.get("mediaType") or chosen["mediaType"]
        blob_path(dest, digest_of(manifest_bytes)).write_bytes(manifest_bytes)
        self._fetch_blobs(ref.repo, manifest, dest)
        write_index(dest, manifest_bytes, media_type, ref.short)
```

- `_get_manifest` sends `Accept: ` with all four manifest and index types (`ACCEPT` in
  [`media_types.py`](../../outpost/oci/media_types.py)).
- For an index, `_pick_arch` finds the entry with `os == "linux"` and the box's architecture, and
  the manifest is fetched again *by digest*.
- The layout keeps only that one manifest. The box, and so Gitea, holds a single-architecture image:
  one workspace is one CPU type (`arch:` in `servers.yml`).
- `_fetch_blobs` gets the config and each layer with `http.download(..., sha256=<digest>)`, so every
  blob is checked against its name as it is written. A blob already there at the right size is kept,
  which makes an interrupted fetch cheap to resume.
- `write_index` records the original name (`ref.short`) in the `ref.name` annotation; upload reads
  it back with `layout_ref`.

Where each image comes from is decided in [`fetch/images.py`](../../outpost/fetch/images.py):
Docker Hub images from the `docker` mirror of `mirrors.yml`, any other from `https://<its registry>`.

### Tokens

`Registry.call` sends a request, and on 401 reads the challenge and tries once more:

```python
        resp = self.http.request(method, path, data=data, headers=headers)
        if resp.status == 401:
            challenge = next((v for k, v in resp.headers.items() if k.lower() == "www-authenticate"), "")
            if self._authorize(challenge, repo):
                resp = self.http.request(method, path, data=data, headers=headers)
        return resp
```

`_authorize` parses `realm`, `service` and `scope` out of the header with a regular expression,
asks the token service (with Basic auth, if the `Http` has it, and never with an old Bearer token),
keeps the token per scope in `self._tokens`, and sets it as `http.bearer`. Docker Hub's answer has
`token`; some services say `access_token`; both are read.

For Gitea, [`gitea/packages.py`](../../outpost/gitea/packages.py) passes `token_url`:

```python
        return oci.Registry(copy.copy(self.http), token_url=f"{self.http.base}/v2/token")
```

Gitea's challenge names a realm at Gitea's public URL, `https://gitea.internal/v2/token`. The laptop
reaches Gitea only through the ssh tunnel, at `https://127.0.0.1:<port>`, and may not resolve the
public name at all ([chapter 09](09-http-and-proxies.md)). So the token is fetched from the tunnel's
address instead of the realm.

The registry gets a *copy* of the client's `Http`: same URL, CA, Host header and Basic auth, but its
own `bearer`. Sharing one `Http` meant the registry token, once set, went with every later API call of
the client too, because a bearer token wins over Basic auth
(`test_api_calls_after_an_image_push_keep_basic_auth` in
[`tests/test_gitea_client.py`](../../tests/test_gitea_client.py)).

### Pushing

`Registry.push` and `_push_blob` follow the API table:

```python
        if self.call("HEAD", f"/v2/{repo}/blobs/{digest}", repo).status == 200:
            return False
        start = self.call("POST", f"/v2/{repo}/blobs/uploads/", repo, data=b"")
        if start.status != 202:
            raise HttpError(start.status, start.text, f"start upload {repo}")
        location = start.headers.get("Location")
```

then a monolithic `PUT` to `location` with `digest=` added (`&` if the location already has a
query, `?` if not), and the blob streamed from its file (`data=path`). After the blobs, the
manifest. `_tag_points_at` does a `HEAD` on the manifest and compares `Docker-Content-Digest` with
the local digest: when no blob was new and the tag already points at this manifest, nothing is sent
and `push` returns `Pushed(digest, uploaded=False)`, which upload counts as "already there".

### Building the config image: layout.py

[`oci/layout.py`](../../outpost/oci/layout.py) `build_layout` makes a one-layer image from
`{path: (content, mode)}`:

```python
    layer_tar = _tar_of(files)
    layer_gz = gzip.compress(layer_tar, mtime=0)
    config = json.dumps(_image_config(digest_of(layer_tar), arch), sort_keys=True).encode()
```

and `_tar_of` writes the entries sorted, each with `info.mtime = 0`. Note the two digests: the
config's `diff_ids` gets `digest_of(layer_tar)` (uncompressed), and the manifest's layer descriptor
gets `digest_of(layer_gz)`. The manifest is written with `sort_keys=True` too. The same client
files therefore always give the same image digest, and a second `outpost upload` sends nothing new.

The files come from [`client_config/config_image.py`](../../outpost/client_config/config_image.py),
the same function family that writes the nodes' files. Because the image is one layer copied over
any base with `COPY --from=<gitea>/pkgs/config / /`, it cannot delete or move a base image's file
(that would need a whiteout, and a whiteout only works between layers of one image). So the stock
package sources are *overwritten* with comment-only files instead (`disabled_os_sources`).

### The name check before upload

[`gitea/upload.py`](../../outpost/gitea/upload.py) `_upload_images` checks every name before pushing:

```python
        ref = oci.parse_ref(oci.layout_ref(layout))
        if not oci.GITEA_IMAGE_NAME.match(ref.mirror_name):
            raise ValueError(f"{ref.short}: Gitea does not accept {ref.mirror_name!r} as an image name")
```

with Gitea's own rule, copied into `refs.py`:

```python
GITEA_IMAGE_NAME = re.compile(r"\A[a-z0-9]+([._-][a-z0-9]+)*(/[a-z0-9]+([._-][a-z0-9]+)*)*\Z")
```

## Try it

On the laptop, a reproducible image from text, with no Docker:

```
python -c "
from pathlib import Path
from outpost import oci
files = {'/etc/hello.txt': (b'hello\n', 0o644)}
for d in ('/tmp/img-a', '/tmp/img-b'):
    oci.build_layout(files, Path(d), 'demo/hello:1', 'amd64')
"
diff /tmp/img-a/index.json /tmp/img-b/index.json && echo "same digest"
ls /tmp/img-a/blobs/sha256/
python -m json.tool /tmp/img-a/blobs/sha256/<the manifest's digest, from index.json>
tar -tzvf /tmp/img-a/blobs/sha256/<the layer's digest>       # etc/hello.txt, dated 1970
```

Pull a real image with Outpost's client (needs internet):

```
python -c "
from pathlib import Path
from outpost import oci
from outpost.http import Http
ref = oci.parse_ref('alpine:3.20'); print(ref, ref.mirror_name)
oci.Registry(Http('https://registry-1.docker.io')).pull(ref, Path('/tmp/alpine-oci'), 'amd64')"
cat /tmp/alpine-oci/index.json
```

And the token dance by hand, against Docker Hub:

```
curl -sI https://registry-1.docker.io/v2/library/alpine/manifests/3.20 | grep -i www-authenticate
TOKEN=$(curl -s "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/alpine:pull" \
  | python -c "import json,sys; print(json.load(sys.stdin)['token'])")
curl -s -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  https://registry-1.docker.io/v2/library/alpine/manifests/3.20 | python -m json.tool | head -30
```

On the lab, after `outpost upload` and `outpost infra setup dev`
([guide chapter 6](../guide/06-upload.md)):

```
ssh -F lab/ssh_config lab-node-1
curl -sS -D - -o /dev/null --cacert /etc/outpost/ca.crt https://gitea.lab/v2/ | grep -i -E '^HTTP|www-auth'
docker pull gitea.lab/pkgs/config:latest
docker image inspect gitea.lab/pkgs/config:latest --format '{{.Architecture}} {{.RootFS.Layers}}'
docker pull gitea.lab/pkgs/library/alpine:3.20       # from Gitea
docker pull alpine:3.20                              # Docker Hub: refused by the seal
```

The `RootFS.Layers` value is the layer's `diff_id`: the sha256 of the *uncompressed* tar, the same
number `build_layout` writes into the config as `digest_of(layer_tar)`. The layer's digest in the
image's manifest is a different number, because it names the compressed blob. You saw both in the
`/tmp/img-a` image you built above: the `diff_ids` in its config blob, and the layer digest in its
manifest.

## What went wrong here

**All images under one organisation, referenced explicitly.** The first version kept images
under their original owner (`library/python`, `grafana/grafana`) and pointed Docker's
`registry-mirrors` and containerd's `docker.io` mirror at Gitea, so `FROM python:3.12-slim` kept
working unchanged. The mirror covered only Docker Hub names, each owner became a Gitea organisation
of its own, and a Dockerfile that said `python:3.12-slim` looked like it reached Docker Hub. Now
every image lives under the one organisation, written in full as
`gitea.internal/pkgs/library/python:3.12-slim`, and a bare Docker Hub name fails at once on a sealed
node. The cost is one edited line per Dockerfile, and it is the line that tells the truth.

**Valid by the spec, refused by the registry.** The first cut joined owner and image as
`pkgs/library--python`. `--` is valid in the OCI distribution spec, and the unit tests checked names
against the spec. Real Gitea rejected it with `NAME_INVALID` at the first push: its rule is the one
in `GITEA_IMAGE_NAME`, one separator between alphanumerics. Pushed against Gitea 28.2.0,
`library--python` and `library__python` are rejected, and `library_python`, `library.python`,
`library-python` and `library/python` are accepted. A joined `_` would be ambiguous for quay.io,
GitLab or Harbor, whose owners may contain `_`; the nested path needs no separator at all, so it
won. Lesson, from [design/decisions.md](../../design/decisions.md): check a name against the
registry that will store it, not the spec it claims to follow. The integration suite now pushes
the generated names into a real Gitea, and `test_giteas_rule_rejects_what_real_gitea_rejected` in
`tests/test_oci.py` keeps the evidence.

## Exercises

1. Pull `python:3.12-slim` into `/tmp` as above, then find in its config blob the `Env`, the `Cmd`
   and the number of `diff_ids`. Does it match the number of layers in the manifest?
2. Add a file whose content changes on every call (a timestamp) to a `build_layout` call. How many
   blobs change, and why does the manifest's digest change too?
3. `Registry.pull` fetches the platform manifest by digest but does not check its bytes against
   that digest. Add the check, and a test in `tests/test_oci.py` with the `fake_gitea` fixture
   (see `test_pull_with_token_and_multiarch_index`).
4. `_pick_arch` ignores `platform.variant`. For arm64 images the variant is usually `v8`. When would
   two entries match, and what should happen? Write the case as a test in `tests/test_oci.py`.
5. Replace the monolithic upload in `_push_blob` with a chunked one (`PATCH` per 5 MB, then `PUT`
   with the digest). Which test in `tests/test_oci.py` proves the round trip still works?
6. Explain why the config image's stock repo files are overwritten rather than deleted, using the
   words *layer* and *whiteout*.

## Further reading

- OCI image spec (manifest, index, config, layer, layout): https://github.com/opencontainers/image-spec/blob/main/spec.md
- OCI distribution spec (the registry API): https://github.com/opencontainers/distribution-spec/blob/main/spec.md
- Docker registry token authentication: https://distribution.github.io/distribution/spec/auth/token/
- Gitea container registry: https://docs.gitea.com/usage/packages/container
- skopeo and crane, two complete tools of the same kind: https://github.com/containers/skopeo,
  https://github.com/google/go-containerregistry/tree/main/cmd/crane
- Reproducible builds, why and how: https://reproducible-builds.org/docs/
- In this repo: [the box](../architecture/box.md), [Dockerfiles](../reference/dockerfiles.md), and
  [chapter 14: Containers and Docker](14-containers-and-docker.md) for what runs the image.
