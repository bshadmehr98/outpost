# 12 · How package managers work

## What you will learn

- What a package manager does: a repository, an index, a resolver, an installer, and trust
- pip: wheels and sdists, the tags in a wheel's file name, and how to resolve for another machine
- Lockfiles, and which ones Outpost reads
- npm: the registry protocol, packuments, tarballs and how `npm publish` sends one
- apt: `Release`, `InRelease` and `Packages`, suites and components, `sources.list.d` and `signed-by`
- apk: `APKINDEX`, its signature, and why the key's *file name* matters
- rpm and dnf: `repomd.xml`, `gpgcheck`, and why Outpost keeps one RPM group per distro
- Why Outpost runs the real resolver in a container instead of writing its own
- How Gitea's registries stand in for all of them, and what a HEAD request taught us

## Why Outpost needs it

`outpost fetch` must download, on a laptop, everything a server will later install with no
internet: Python wheels for its Python and CPU, npm tarballs, and Debian, Alpine and RPM packages
with their whole dependency tree. Then `outpost upload` must put them where each client will look,
in the format each client expects, and `infra setup` must point the clients there. Get one detail
wrong and the failure appears only later, on a sealed node, as "package not found". To get the
details right you have to know how each package manager finds, chooses and checks a package.

## The idea

### Five parts of every package manager

| part | what it does | pip | npm | apt | apk | dnf |
|---|---|---|---|---|---|---|
| repository | a server with package files | PyPI | registry.npmjs.org | deb.debian.org | dl-cdn.alpinelinux.org | a mirror |
| index | what exists, its version and dependencies | simple index pages | packument (JSON) | `Packages` | `APKINDEX` | `primary.xml` |
| resolver | picks one version of each package that fit together | pip's resolver | npm's tree builder | apt's solver | apk's solver | libsolv |
| installer | unpacks and runs hooks | wheel install | `node_modules/` | dpkg | apk | rpm |
| trust | proves the index and files are genuine | TLS, optional hashes | `integrity` | signed `InRelease` | signed `APKINDEX` | signed packages, signed `repomd.xml` |

Resolving is the hard part. Package A needs B at least 2.0; C needs B below 3; B 2.5 needs libc
2.36. The resolver searches for one set that satisfies everything, against the index of one
particular repository, for one particular machine. Change the machine (another CPU, another
distro release) and the right answer changes.

### pip: wheels and sdists

A Python package comes in two shapes:

- An **sdist** (source distribution, `name-1.0.tar.gz`) is the source. Installing it may build
  it, which may need a compiler and C headers on the target.
- A **wheel** (PEP 427, `.whl`) is built and ready: a zip that is unpacked into `site-packages`.

A wheel's file name says which machines it fits, in three **tags** (PEP 425):

```
cryptography-43.0.0-cp39-abi3-manylinux_2_28_x86_64.whl
  name        version  python  abi   platform
```

- **python tag**: `cp312` is CPython 3.12; `py3` is any Python 3.
- **abi tag**: the binary interface. `cp312` works with CPython 3.12 only; `abi3` is the stable
  ABI, for this version and later; `none` means no compiled code.
- **platform tag**: `any` for pure Python. For Linux, `manylinux_2_28_x86_64` (PEP 600) means
  "x86_64, and glibc 2.28 or newer". `manylinux2014` is an older name for `manylinux_2_17`.
  `musllinux_1_2` (PEP 656) is the same idea for musl libc, which Alpine uses.

pip computes the list of tags the *running* machine accepts and picks the best wheel. On a Mac,
that list has `macosx_...` tags. To fetch for a Linux server, you give pip the target's tags
instead: `--python-version`, `--implementation`, `--abi`, `--platform`. pip then insists on
`--only-binary=:all:`: it cannot build an sdist for a machine it is not running on, and an sdist's
dependencies are often known only after it is built. The one way out is `--no-deps`: fetch an
sdist alone and resolve nothing.

### Lockfiles

A project's **manifest** (`pyproject.toml`, `package.json`) says what it wants: `flask>=3`. A
**lockfile** records what the resolver chose: every package of the whole tree, at one exact
version, often with a hash and the URL it came from. Committing the lockfile makes installs
repeatable. For Outpost it is ideal input, because the resolution is done and was tested.

| ecosystem | lockfiles Outpost reads | what it takes |
|---|---|---|
| Python | `requirements*.txt` and `.in` (with `-r` includes), `poetry.lock`, `uv.lock`, `Pipfile.lock` | `name==version` per registry package |
| JavaScript | `package-lock.json` and `npm-shrinkwrap.json` (versions 1 to 3), `pnpm-lock.yaml`, `yarn.lock` (v1) | name, version, `resolved` URL, `integrity` |

Packages from git, a URL or a local path are left out: they are not in a registry, so Gitea's
registry cannot serve them (put such things under `files:`).

### npm: the registry protocol

The npm registry is plain HTTP and JSON:

- `GET /<name>` returns the **packument**: every version, each with its `package.json` and a
  `dist` block: `tarball` (the URL), `integrity` (`sha512-...`, [chapter 11](11-integrity.md)) and
  `shasum`. `GET /<name>/<version>` returns one version's document.
- The **tarball** is a `.tgz` whose files sit under a `package/` folder.
- `npm publish` sends `PUT /<name>` with a JSON document: the packument for the new version, plus
  `_attachments` holding the tarball as base64.

A scoped name, `@scope/pkg`, keeps its `@` in the URL path and encodes the `/` as `%2f`.

### apt: a signed tree of indexes

A Debian repository is a folder tree served over HTTP:

```
dists/bookworm/InRelease                          the Release file, signed inline (clearsigned)
dists/bookworm/Release, Release.gpg               the same, with a detached signature
dists/bookworm/main/binary-amd64/Packages(.xz)    one stanza per package
pool/main/c/curl/curl_7.88.1-10+deb12u8_amd64.deb the files
```

- A **suite** (or distribution) is a release: `bookworm`, `bookworm-updates`, `noble`.
- A **component** is a part of it: `main`, `contrib`, `non-free`, `non-free-firmware` on Debian;
  `main`, `restricted`, `universe`, `multiverse` on Ubuntu.
- `Release` lists the hash and size of every `Packages` file. A `Packages` stanza has `Package`,
  `Version`, `Depends`, `Filename` and `SHA256` for one `.deb`.

So one signature on `InRelease` covers everything: it pins the `Packages` hashes, which pin each
`.deb` ([chapter 11](11-integrity.md)'s manifest idea). A source is one line:

```
deb [signed-by=/etc/outpost/gitea-apt.asc] https://gitea.internal/api/packages/pkgs/debian bookworm main
    option                                  URI                                         suite    component
```

`signed-by` names the only key that may sign *this* repository. Without it apt accepts any key in
its global keyrings (`/etc/apt/trusted.gpg.d/`), so a key added for one repository would vouch for
all of them. Sources live in `/etc/apt/sources.list` and in files under `/etc/apt/sources.list.d/`
(`*.list` in this one-line form, or `*.sources` in the newer deb822 form, which Debian 12 and Ubuntu
24.04 images use).

### apk: the index names its key

Alpine's repository is `<mirror>/<branch>/<repository>/<arch>/`, for example
`.../v3.20/main/x86_64/`. `/etc/apk/repositories` has one line per repository, up to the
repository: the arch is added by apk. The index, `APKINDEX.tar.gz`, is a gzip of several parts,
and the first part is the signature, a file named `.SIGN.RSA.<key name>`. An index entry has
`P:` (name), `V:` (version), `D:` (dependencies, which can be `so:libc.musl-x86_64.so.1`, a shared
library rather than a package) and `C:` (a checksum of the package).

apk looks for the public key in `/etc/apk/keys/` **under the name written in the signature
file**. It does not try every key there. A key stored under any other name is not used, and apk
reports `UNTRUSTED signature`.

### rpm and dnf: repodata

An RPM repository has `repodata/repomd.xml`, which lists the other metadata files
(`primary.xml.gz` with names, versions and dependencies; `filelists`; `other`) with their
checksums. A `.repo` file in `/etc/yum.repos.d/` has one `[section]` per repository:

```
[outpost-rocky9]
name=Outpost rocky9 (Gitea)
baseurl=https://gitea.internal/api/packages/pkgs/rpm/rocky9
enabled=1
gpgcheck=1
repo_gpgcheck=0
gpgkey=file:///etc/outpost/gitea-rpm.asc
sslcacert=/etc/outpost/ca.crt
```

`gpgcheck=1` checks each package's own signature with the key in `gpgkey`; `repo_gpgcheck=0` does
not ask for a signature on `repomd.xml`; `sslcacert` is the CA for HTTPS. (A `.repo` file has no
comments at the end of a line: `#` starts a comment only at the start of one.)

RPM dependencies go beyond package names: files (`/usr/bin/python3`), capabilities a package
`Provides`, weak dependencies (`Recommends`), and on RHEL 8 and 9, modules that hide some versions.

### Why not resolve it yourself?

Every index above is a public file format, so the obvious plan is to download it and walk the
dependencies in Python. That plan means writing three resolvers (apt, apk, dnf), each with virtual
packages, version comparisons that differ per distro, alternatives (`a | b`), provides and weak
dependencies, and keeping them in step with the real ones forever. The real resolver of the real
distro is free, exact, and its bugs are everyone's bugs. It only needs to run on that distro, and a
container gives you that in seconds.

### Gitea as every repository at once

Gitea's package registries speak each client's protocol, so the clients stay stock:

| kind | Gitea registry | client points at |
|---|---|---|
| pypi | PyPI | `index-url = https://<gitea>/api/packages/<org>/pypi/simple` |
| npm | npm | `registry=https://<gitea>/api/packages/<org>/npm/` |
| apt | Debian | `deb [signed-by=...] https://<gitea>/api/packages/<org>/debian <suite> main` |
| apk | Alpine | `https://<gitea>/api/packages/<org>/alpine/<branch>/main` |
| rpm | RPM | `baseurl=https://<gitea>/api/packages/<org>/rpm/<group>` |
| files | generic | `https://<gitea>/api/packages/<org>/generic/<name>/<version>/<file>` |

Gitea builds and signs the indexes itself (Debian, Alpine, RPM) when a package is uploaded, with
its own keys. That is why each node fetches Gitea's key, not Debian's.

## Where it is in the code

### pip for another machine

[`fetch/pypi.py`](../../outpost/fetch/pypi.py):

```python
def wheel_flags(python: str, arch: str) -> list[str]:
    """pip flags that ask for binary wheels for CPython <python> on Linux, for the CPU type arch."""
    abi = "cp" + python.replace(".", "")
    flags = [
        "--python-version",
        python,
        "--implementation",
        "cp",
        "--abi",
        abi,
        "--abi",
        "abi3",
        "--abi",
        "none",
        "--only-binary=:all:",
    ]
    for platform in versions.arch_names(arch)["pip"]:
        flags += ["--platform", platform]
    return flags
```

The three `--abi` values accept wheels for exactly this CPython, for the stable ABI, and pure ones.
The platforms come from [`versions.py`](../../outpost/versions.py): for amd64, `manylinux2014_x86_64`,
`manylinux_2_28_x86_64`, `manylinux_2_17_x86_64` and `linux_x86_64`. There is no `musllinux` tag,
so the box holds glibc wheels; a `python:3.12-alpine` base would need sdists or musl wheels.

`fetch` first runs one `pip download -r .requirements-py3.12.txt` for the whole list. If that fails,
`_download_one` tries each spec alone, and for one with no fitting wheel falls back to its sdist:

```python
    sdist = _pip(run, download + [spec, "--no-deps", "--no-binary=:all:"])
```

This second command has no target flags, so pip would resolve the sdist's dependencies for the
laptop, not for the server; `--no-deps` stops that. The price: an sdist's own dependencies are not
fetched. From a lockfile that is fine, because every dependency is a line of its own.

### Lockfiles

[`needs/python_lockfiles.py`](../../outpost/needs/python_lockfiles.py) and
[`needs/js_lockfiles.py`](../../outpost/needs/js_lockfiles.py) have one small function per format.
`uv.lock` keeps only packages from a registry:

```python
    return [f"{p['name']}=={p['version']}" for p in data.get("package", []) if "registry" in p.get("source", {})]
```

The JavaScript readers return `NpmNeed(name, version, resolved, integrity)`, so `fetch/npm.py`
downloads the exact URL the lockfile names and checks its `integrity`. The [needs
reference](../reference/needs.md) has the formats from the user's side.

### npm: GET, and a publish by hand

[`fetch/npm.py`](../../outpost/fetch/npm.py) asks the registry only when no lockfile said where the
tarball is:

```python
    meta = http.get(f"{mirrors.npm}/{quote(need.name, safe='@')}/{need.version}", ok=(200,)).json()
    return meta["dist"]["tarball"], meta["dist"].get("integrity")
```

Upload does what `npm publish` does. `npm_package_json` in
[`gitea/upload_formats.py`](../../outpost/gitea/upload_formats.py) reads `package/package.json` out of
the tarball, and `npm_publish_body` builds the document with `dist-tags`, `versions` (with
`dist.integrity`, `dist.shasum` and a `tarball` URL on Gitea) and `_attachments`, streaming the base64
so a big tarball is never in memory whole. [`gitea/packages.py`](../../outpost/gitea/packages.py)
sends it with `PUT /api/packages/<org>/npm/<name>`.

### OS packages: the real resolver, in a container

[`fetch/in_container.py`](../../outpost/fetch/in_container.py) runs a script in
`docker run --rm --platform linux/<arch> -v <box>/<kind>/<distro>:/out <image>`. Each kind gives an
image and a script. For apt ([`fetch/apt.py`](../../outpost/fetch/apt.py)), after replacing the
image's sources with lines from `mirrors.yml`:

```python
        f"tree=$(apt-cache depends --recurse --no-recommends --no-suggests --no-conflicts --no-breaks --no-replaces --no-enhances {wanted} "
        "| grep -E '^[a-z0-9]' | sort -u)\n"
        "apt-get download -qq $tree\n"
```

`apt-cache depends --recurse` prints every package of the tree on a line of its own, with its
dependencies indented below it; the `grep` keeps the unindented names and drops virtual packages,
which apt prints in `<angle brackets>`. `apt-get download` fetches each `.deb` into the current
folder, `/out`, *whether or not the container has it installed already*. That is the point: a slim
image lacks libraries that a full image has, so the box must carry the whole tree down to libc.

[`fetch/apk.py`](../../outpost/fetch/apk.py) runs `apk fetch --recursive -o /out <packages>` in
`alpine:<version>`, and [`fetch/rpm.py`](../../outpost/fetch/rpm.py) runs
`dnf -q -y download --resolve --alldeps --destdir /out <packages>` in `rockylinux:9`, `almalinux:9`,
`fedora:40` or `quay.io/centos/centos:stream9` ([`distros.py`](../../outpost/distros.py) maps the
names). Same idea, three tools, no resolver of Outpost's own.

### Uploading into each registry

[`gitea/upload.py`](../../outpost/gitea/upload.py) has one uploader per kind in `KIND_UPLOADERS`.
The box folder carries what the registry needs to know: `apt/<distro>/` becomes the Debian suite,
`apk/<branch>/` the Alpine branch, `rpm/<distro>/` the RPM group. In
[`gitea/packages.py`](../../outpost/gitea/packages.py):

```python
        url = f"/api/packages/{owner or self.org}/debian/pool/{quote(distro)}/{quote(component)}/upload"
```

```python
        url = f"/api/packages/{owner or self.org}/rpm{_group_path(group)}/upload"
```

A 409 answer means Gitea has the file already, so uploading a box again is cheap
(`upload_outcome` in `upload_formats.py`).

### Pointing the node at Gitea

[`infra/node/os_packages.py`](../../outpost/infra/node/os_packages.py) does three things per family:
fetch Gitea's signing key, move the stock sources aside (to `/etc/apt/sources.disabled/`,
`/etc/apk/repositories.disabled`, `/etc/yum.repos.d.disabled/`), and write a source only for what
Gitea really serves. For apk, the key must keep Gitea's name:

```python
    # -J saves under the name in Content-Disposition, the one Gitea signed with; `key` means the header was missing
    fetch_key_under_gitea_name = (
        f"(cd {PATH_APK_KEYS} && curl --cacert {PATH_CA} -fsSL -J -O {shlex.quote(g.apk_repo + '/key')} && "
        f"{{ [ ! -f key ] || mv key {shlex.quote(g.org + '.rsa.pub')}; }}) || true"
    )
```

`curl -O` names the file after the URL (`key`); `-J` uses the name in the server's
`Content-Disposition` header instead. Build containers get the same files from the config image,
through `client_files` in [`client_config/package_sources.py`](../../outpost/client_config/package_sources.py),
where `AlpineKey(name, content)` carries the name next to the key. The config image also blanks
the stock sources (`disabled_apt_sources`, `disabled_os_sources`), because a single-layer image
copied over a base can overwrite a file but cannot move it aside.

## Try it

On the laptop, pip for another machine (works on a Mac too):

```
pip download -d /tmp/wheels --only-binary=:all: --python-version 3.12 --implementation cp \
  --abi cp312 --abi abi3 --abi none --platform manylinux2014_x86_64 cryptography
ls /tmp/wheels                                     # read the tags in each file name
pip download -d /tmp/wheels --python-version 3.12 --platform manylinux2014_x86_64 cryptography   # the error pip gives without --only-binary
```

The registry and apt's resolver, by hand:

```
curl -s https://registry.npmjs.org/chalk/5.3.0 | python -m json.tool | grep -A4 '"dist"'
docker run --rm debian:bookworm bash -c "apt-get update -qq && apt-cache depends --recurse --no-recommends \
  --no-suggests --no-conflicts --no-breaks --no-replaces --no-enhances curl | grep -E '^[a-z0-9]' | sort -u | wc -l"
```

In a workspace, `outpost needs` shows what fetch will ask for, and after `outpost fetch` the box has
`box/apt/bookworm/`, `box/apk/v3.20/` and `box/pypi/.requirements-py3.12.txt` (the demo's needs).

On the lab, after `outpost upload` and `outpost infra setup dev`:

```
ssh -F lab/ssh_config lab-node-1
cat /etc/apt/sources.list.d/outpost.list
ls /etc/apt/sources.disabled/
G=https://gitea.lab/api/packages/pkgs
curl -fsS --cacert /etc/outpost/ca.crt $G/debian/dists/bookworm/Release | head -12
curl -sS -o /dev/null -w '%{http_code}\n' --cacert /etc/outpost/ca.crt -I $G/debian/dists/bookworm/Release   # HEAD
curl -fsS --cacert /etc/outpost/ca.crt $G/alpine/v3.20/main/x86_64/APKINDEX.tar.gz | tar -tz   # .SIGN.RSA.pkgs@...
curl -sS -D - -o /dev/null --cacert /etc/outpost/ca.crt $G/alpine/key | grep -i disposition    # the same name
apt-cache policy curl                              # which source would install it
```

Compare the HEAD status with the GET above it, and the key name in the index with the one in the
header. (The node runs Ubuntu `noble`; its `outpost.list` names `bookworm` because that is the
suite in Gitea, and the node's own suite is added only when Gitea has it.)

## What went wrong here

**pip wants wheels for the target, not the host.** Resolving on the laptop gave wheels for the
laptop. The fix is the flag set in `wheel_flags`, from [design/decisions.md](../../design/decisions.md):
`--only-binary=:all: --python-version 3.12 --platform manylinux2014_x86_64 ...` resolves for the
server even on a Mac, and packages without wheels fall back to an sdist, fetched without
dependencies.

**Debian packages must be resolved by Debian, and Alpine and RPM the same way.** No host-side
tool reproduced apt's resolver reliably. When apk and rpm were added, parsing `APKINDEX` and
`repomd.xml` in Python was tempting; it would have meant three resolvers to keep right (virtual
packages, provides, `so:` dependencies, weak dependencies, modularity) instead of none. And
download the full tree, because a slim image lacks what a full image has. The price is Docker on
the laptop.

**apk's key file must carry the signer's name.** Gitea signs with `<owner>@<fingerprint>.rsa.pub`
and says the name only in the `Content-Disposition` of its key endpoint. Stored under another
name, the key is not consulted and `apk update` answers `UNTRUSTED signature`. So the name travels
with the key (`AlpineKey`), nodes fetch it with `curl -J -O`, and the key is written only when Gitea
holds an Alpine branch, because apk warns about every unknown file in its key folder.

**One RPM group per distro.** Gitea keeps one RPM repository per owner, or per group below it.
Rocky 9 and Fedora 40 packages in one repository would offer each other's `glibc`. With the distro
as the group, each `[outpost-<distro>]` section sees only its own.

**A check that only looks for what must not be there passes on nothing.** Setup wrote a suite into
`outpost.list` only if `curl -fsI` (a HEAD) found its `Release`. Gitea 28.2 routes the Debian
registry's `dists/` files for GET only, so every HEAD got 405 and every apt node got an *empty*
`outpost.list`. Nothing noticed: the verification looked for sources pointing elsewhere and found
none, and the index verification ran `apt-get update | tail -3`, whose status is `tail`'s. The
probe is now a GET, the sources verification needs at least one Gitea source per family, and the
index verification takes the tool's own status. Lessons: probe with the request the client will
make; every "only X" verification needs an "at least one X" half. The apk and rpm probes in
`os_packages.py` kept `curl -fsI` for a while, because Gitea's Alpine and RPM registries answer HEAD;
they GET too now (`curl -fsS -o /dev/null`), since apk and dnf GET those files and a registry is free
to route only what clients use ([design/changes/0008](../../design/changes/0008-verifications-and-report.md)).

## Exercises

1. Pick a package with compiled code (`numpy`, `pydantic-core`) and list its wheel names on PyPI.
   Which would `wheel_flags("3.12", "arm64")` accept, and which not?
2. Add `musllinux_1_2_x86_64` and `musllinux_1_2_aarch64` to the pip platforms in `versions.py`, so
   Alpine-based Python images get wheels. `test_pypi_command_flags` in `tests/test_fetch.py` counts
   the platforms from `versions.py`; add an assert that the musllinux tag is passed, and think about
   what else changes (does pip pick one wheel or both?).
3. `parse_requirements` skips `--hash=sha256:...` options. Keep them: return specs with their hashes
   and pass `--require-hashes` to pip when every spec has one. Test it in `tests/test_lockfiles.py`.
4. Make the apk and rpm probes in `os_packages.py` use GET, like the apt one, and check the script
   text in `tests/test_infra.py`.
5. Read `apt_source_line` and explain what would go wrong if `signed-by` were left out on a node
   that also had a third-party repository with its own key in `/etc/apt/trusted.gpg.d/`.
6. Run `docker run --rm alpine:3.20 sh -c "apk update -q && apk fetch --recursive --simulate curl"` and
   compare the list with `apk info -R curl` in the same container. Why does Outpost want the first?

## Further reading

- PEP 427 (wheels): https://peps.python.org/pep-0427/ ; PEP 425 (tags): https://peps.python.org/pep-0425/ ;
  PEP 600 (manylinux): https://peps.python.org/pep-0600/ ; PEP 656 (musllinux): https://peps.python.org/pep-0656/
- Python packaging, platform compatibility tags: https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/
- pip download, and its `--platform` rules: https://pip.pypa.io/en/stable/cli/pip_download/
- npm registry API: https://github.com/npm/registry/blob/main/docs/REGISTRY-API.md
- Debian repository format: https://wiki.debian.org/DebianRepository/Format ; `sources.list(5)`: https://manpages.debian.org/stable/apt/sources.list.5.en.html
- Alpine `apk` and repositories: https://wiki.alpinelinux.org/wiki/Alpine_Package_Keeper
- `dnf.conf(5)` and repository options: https://dnf.readthedocs.io/en/latest/conf_ref.html
- Gitea package registries: https://docs.gitea.com/usage/packages/overview
- In this repo: [the box](../architecture/box.md), [needs reference](../reference/needs.md),
  [Dockerfiles](../reference/dockerfiles.md), and [chapter 13](13-container-images.md) for images.
