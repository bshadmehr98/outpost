# 11 · Integrity: hashes, manifests and signatures

## What you will learn

- What a cryptographic hash function is, what it promises, and what "broken" means for one
- Why sha256 is everywhere, and how npm writes a sha512 as `sha512-<base64>`
- Content addressing: naming data by its hash, as container registries and the box do
- Manifests: one small file that vouches for thousands of big ones
- Ed25519 signatures, and why `openssl pkeyutl` needs `-rawin` for them
- What a signature proves, and the longer list of what it does not
- Verify before use, and write through a `.part` file so a half-done download never looks done
- How to think about a supply chain: where trust enters, where it is passed on, and where it stops

## Why Outpost needs it

The box travels. `outpost fetch` fills it on a laptop with internet; it may then go through a
GitHub release, a USB stick or another laptop before `outpost upload` puts it into Gitea, where
every node installs from it. On a sealed node nothing can be fetched again, so whatever is in the
box is what runs. Two questions follow, and this chapter is about both:

1. **Is it intact?** A file can be cut short by a dropped connection, damaged on a disk, or changed
   by someone on the way.
2. **Is it what was fetched?** A box that someone else built can look exactly like yours.

Hashes answer the first. Signatures, together with a key you hold, answer the second.

## The idea

### A hash is a fingerprint

A **hash function** turns any amount of data into a short value of fixed size, its **digest**.
SHA-256 makes 256 bits, written as 64 hex characters:

```
$ printf 'hello\n' | sha256sum
5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03  -
$ printf 'hellp\n' | sha256sum
bf8c83416f31143ee2fa5db7ebbbb54589626c4c2046a91d28545bc403e3cda6  -
```

A **cryptographic** hash promises three things, each "for any attacker in practice":

- **Preimage resistance**: given a digest, you cannot find data that has it.
- **Second-preimage resistance**: given some data, you cannot find *other* data with the same digest.
- **Collision resistance**: you cannot find *any* two inputs with the same digest.

A small change in the input changes about half the output bits, so a digest says nothing about
how close two inputs are. A hash is "broken" when one of these promises fails. MD5 and SHA-1 are
broken for collisions (a SHA-1 collision was published in 2017, "SHAttered"), so they must not be
used where an attacker could choose the input. SHA-256 and SHA-512 (the SHA-2 family) are not
broken. Plain checksums such as CRC32 catch accidents only: anyone can make a file with a chosen
CRC.

### A digest is only as good as where you got it

A file and its digest on the same web page protect you from a broken download, not from whoever
runs the page: they can change both. A digest proves something only when it reached you by a
path you trust more than the file's own path. That is the whole game of integrity: carry a small
trusted value (a digest, a public key) by a safe route, and use it to check large data that came
by an unsafe one.

### Content addressing: the name is the hash

If you name a piece of data by its digest, the name checks the data. Fetch
`sha256:5891b5...` from anywhere, from a mirror, a cache or a stranger, then hash it: if the
digests match, you have exactly the right bytes. This is **content addressing**. It also gives
two gifts for free: the same data always gets the same name, so it is stored once
(deduplication), and data under a name can never change (immutability).

Git names every object this way. So does the OCI image format ([chapter 13](13-container-images.md)):
every layer, config and manifest is a **blob** named `sha256:<hex>`, and a layout on disk keeps
them as `blobs/sha256/<hex>`.

### Manifests: one value vouches for many

The box holds thousands of files. Signing each one would work, but a simpler pattern is common to
apt, OCI and the box: write a **manifest**, a list of every file with its digest, and protect only
the manifest. Check the manifest once; then check each file against its line.

```mermaid
flowchart TB
    sig["manifest.sig<br/>Ed25519 signature"] -- signs --> m["manifest.json<br/>path, size, sha256 per file"]
    pub["pki/box.pub<br/>(carried safely, committed)"] -. checks .-> sig
    m -- sha256 --> f1["pypi/requests-2.31.0-py3-none-any.whl"]
    m -- sha256 --> f2["apt/bookworm/curl_7.88.1-10_amd64.deb"]
    m -- sha256 --> f3["images/python_3.12-slim/blobs/sha256/..."]
```

The same idea, stacked several levels deep (a hash of hashes of hashes), is a **Merkle tree**. An
OCI image is one: the manifest's digest covers the config's and each layer's digests, so one
digest pins a whole image.

### Signatures

A **digital signature** ([chapter 10](10-tls-and-pki.md) introduced key pairs) is made with a
private key over some bytes and checked with the matching public key. Unlike a digest, a signature
can travel with the data, by the unsafe route: no one without the private key can make a valid
one for different bytes.

**Ed25519** (RFC 8032) is a modern signature scheme: 32-byte keys, 64-byte signatures, fast, and
deterministic (the same key and message always give the same signature, so it does not depend on a
good random number at signing time). One detail matters for tools. Most schemes are used as
"hash the message, then sign the digest", and many tools hand them a digest. "Pure" Ed25519 signs
the message itself; it hashes internally with SHA-512 as part of the algorithm. So OpenSSL's
`pkeyutl`, which by default expects a small pre-hashed input, is told `-rawin` ("raw input") to
sign a whole file with Ed25519. OpenSSL 3.0 requires the flag for Ed25519; recent releases (3.6
here) assume it for such keys, and `pki.py` passes it so both work.

### What a signature proves, and what it does not

A valid signature on `manifest.json` by the key in `pki/box.pub` proves one thing: **someone who
held `secrets/box.key` signed exactly these bytes.** With the manifest's digests, that extends to
every file listed. It does *not* prove:

- **That the contents are good.** A malicious package fetched faithfully is signed faithfully. The
  [security page](../architecture/security.md) says it plainly: "Content is not vetted."
- **That it is recent.** An old box with a valid signature still verifies. Nothing stops a rollback
  to last month's box, with last month's vulnerable packages. Systems that care (apt's `Valid-Until`,
  TUF) add expiry dates inside the signed data.
- **Who fetched it, or from where.** Only who signed.
- **Anything about files the manifest does not list.**
- **Anything, once the private key leaks.** Then anyone can sign.

### Verify before use, and the `.part` file

Two habits turn hashes into safety:

1. **Check before you act on the data.** Check a download before it gets its real name; check a
   box before the first byte goes to Gitea. Checking after use is a report, not a defence.
2. **Never let a half-written file look finished.** Write to `name.part` and rename it to `name`
   only when it is complete and checked. A rename in one file system is atomic: other programs see
   the old state or the new one, never half. A crash leaves a `.part` file, which no later step
   mistakes for the real thing.

### Supply chains

A **supply chain** is the path from the author of a package to the machine that runs it: the
author, the registry, the mirror, the tool that downloads, the box, the USB stick, Gitea, the node.
At each link, ask three questions: *who could change the bytes here? what check would notice? where
did the checking value come from?* Trust is usually handed over at some link: Debian signs its
indexes, apt checks them, and then a new party (Gitea) signs again for the nodes. Every hand-over
is a place where one signature ends and the next begins, and the chain is only as strong as the
weakest link with no check.

## Where it is in the code

### Downloads: hash while streaming, rename when done

[`http.py`](../../outpost/http.py) `Http.download` streams to `<dest>.part`, hashing each chunk as
it is written (`_stream_to_file` keeps a `hashlib.sha256()`), and only then:

```python
        if sha256 and digest.hexdigest() != sha256:
            part.unlink(missing_ok=True)
            raise ValueError(f"{url}: sha256 mismatch (expected {sha256}, got {digest.hexdigest()})")
        part.replace(dest)
        return dest
```

`Path.replace` is a rename, atomic on one file system. A dropped connection deletes the `.part` and
retries from the start. `sha256_file`, in the same file, reads in 1 MB chunks so a 2 GB image
layer does not fill the memory; the manifest and the upload use it.

### Content addressing in images

[`oci/layout.py`](../../outpost/oci/layout.py):

```python
def digest_of(data: bytes) -> str:
    """sha256:<hex> of data, the way registries name blobs."""
    return "sha256:" + hashlib.sha256(data).hexdigest()
```

When an image is pulled, every blob is downloaded with its own digest as the expected value
(`Registry._fetch_blob` in [`oci/registry.py`](../../outpost/oci/registry.py)):

```python
        self.http.download(f"/v2/{repo}/blobs/{digest}", target, sha256=digest.removeprefix("sha256:"), quiet=True)
```

The name is the check: a registry, a CDN or a mirror cannot hand back a different layer.

### npm: integrity strings

A `package-lock.json` records, for each package, an `integrity` like `sha512-<base64 of the 64-byte
digest>`; the format is the W3C's Subresource Integrity. The lockfile readers in
[`needs/js_lockfiles.py`](../../outpost/needs/js_lockfiles.py) keep it, and
[`fetch/npm.py`](../../outpost/fetch/npm.py) checks each tarball after download:

```python
    algorithm, _, expected = integrity.partition("-")
    digest = hashlib.new(algorithm)
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    if base64.b64encode(digest.digest()).decode() != expected:
        raise ValueError(f"integrity mismatch ({algorithm})")
```

Here the trusted value came from your lockfile, in your repository, which you reviewed; the tarball
came from the internet. That is the "small trusted value, large untrusted data" pattern exactly.
On upload, [`gitea/upload_formats.py`](../../outpost/gitea/upload_formats.py) computes the same
`sha512-...` (and the old `shasum`, a sha1) for the `npm publish` document, so clients installing
from Gitea can check again.

### The box manifest

[`box.py`](../../outpost/box.py) `write_manifest` runs at the end of every fetch:

```python
    items = [
        {"path": str(path.relative_to(box)), "size": path.stat().st_size, "sha256": sha256_file(path)}
        for path in _files_of_every_kind(box)
    ]
```

and then removes any `manifest.sig`, because a signature of the old manifest is wrong for the new
one. `verify_manifest` hashes every listed file again and returns lines like `missing: ...` and
`corrupt: ...`; then it walks the kinds' folders the same way and returns `not in the manifest: ...`
for every file the manifest does not list. Both directions matter: upload sends every file it finds
in those folders, so a box must hold exactly what was listed and signed, no less and no more.

### Signing and checking

[`pki.py`](../../outpost/pki.py) makes the key once and signs with it:

```python
        _openssl("genpkey", "-algorithm", "ed25519", "-out", str(key))
```

```python
def sign_file(path: Path, key: Path) -> Path:
    """Sign a file with an ed25519 key; the signature goes next to it, as <name>.sig. Returns its path."""
    signature = path.with_suffix(".sig")
    _openssl("pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(path), "-out", str(signature))
    return signature
```

```python
def signature_is_valid(path: Path, signature: Path, public_key: Path) -> bool:
    """True when signature is path's signature by the key whose public half is public_key."""
    check = ["pkeyutl", "-verify", "-pubin", "-inkey", str(public_key), "-rawin", "-in", str(path)]
    return _run_openssl([*check, "-sigfile", str(signature)]).returncode == 0
```

- `genpkey -algorithm ed25519` makes the private key (PEM); `pkey -pubout` writes its public half
  to `pki/box.pub`.
- `pkeyutl -sign -rawin` signs the whole file; the result is 64 raw bytes.
- `pkeyutl -verify -pubin` checks with the public key; openssl's exit status is the answer.

`outpost pack` ([`cli/pack.py`](../../outpost/cli/pack.py)) signs the manifest while it writes one
`tar.xz` per kind. Unpacking is careful too: `box.unpack` refuses a tar member whose path would land
outside the target folder (`../../etc/...`, a classic attack on archive tools), and extracts with
`filter="data"`.

### Verify before upload

[`gitea/upload.py`](../../outpost/gitea/upload.py) checks in this order, before anything is sent:

1. `_check_signature`: `Signature OK`; or a refusal, `manifest.sig does not match pki/box.pub. The box
   was altered or signed with another key.` When there is no signature to check (no `manifest.sig`,
   or no `pki/box.pub`), it depends on where the box came from. The workspace's own `box/` never
   left the laptop, so that is fine. Any other box (`tar.xz` files, a folder from a USB stick) could
   have been swapped on the way, so it is refused, unless `--allow-unsigned` says you trust it.
2. `upload_box` → `verify_manifest`: any missing, corrupt or unlisted file stops the upload with
   `The box does not match its manifest`.

### Where the chain hands over, honestly

Walk Outpost's chain with the three questions, and you find strong links and weak ones:

| kind | what checks the bytes at fetch | the checking value came from |
|---|---|---|
| images | each blob's sha256 against its digest | the manifest, fetched by tag over TLS |
| npm | `integrity` (sha512) | your lockfile; for a bare `name@version`, the registry's metadata over TLS |
| pypi | pip, over TLS | nothing of yours: the lockfile's hashes are not passed on (see below) |
| apt | apt, inside `debian:<codename>` or `ubuntu:<codename>`: the signed `InRelease`, then each `.deb`'s hash | the distro's keys shipped in the image |
| apk | apk, inside `alpine:<version>`: the signed `APKINDEX` | Alpine's keys shipped in the image |
| rpm | TLS only: the fetch repo file says `gpgcheck=0` ([`fetch/rpm.py`](../../outpost/fetch/rpm.py)) | nothing |
| files | the sha256 pin of each pinned download, and a needs file's `sha256:` | `PINNED_SHA256` in [`versions.py`](../../outpost/versions.py), copied from each project's checksum file; TLS only for the Docker tgz and files without `sha256:` |

Then the chain hands over to Gitea: it re-signs the Debian, Alpine and RPM indexes with its own
keys, and nodes trust those keys and the CA. From Gitea onwards, the box's checks have been done
and the nodes trust whatever Gitea serves.

The weak links are plain to see:

- `versions.py` pins a sha256 for every download but one: Docker publishes no checksum for the
  static `docker-29.9.2.tgz`, so that file is checked by TLS only (`UNPINNED`). The pins were copied
  from the projects' own checksum files, which is only as good as the day they were copied: a pin
  says "the same bytes as then", not "good bytes".
- The k3s installer has no published checksum at all. Outpost fetches `install.sh` at the git tag of
  the pinned k3s and pins the sha256 of that file; before
  [design/changes/0009](../../design/changes/0009-cli-errors-and-supply-chain.md) it came from
  `https://get.k3s.io`, whatever that served on the day.
- The Python lockfile readers ([`needs/python_lockfiles.py`](../../outpost/needs/python_lockfiles.py))
  turn `uv.lock`, `poetry.lock` and `Pipfile.lock` into `name==version` and drop their hashes;
  `--hash=` options in a requirements file are skipped as pip options. pip's `--require-hashes`
  wants a hash for every requirement, dependencies included, which does not fit Outpost's
  per-package, per-platform downloads; the record above weighs it.

None of these is hidden. Exercise 4 is about the npm side.

## Try it

Hashes by hand, on your laptop:

```
printf 'hello\n' | sha256sum
printf 'hello\n' | openssl dgst -sha512 -binary | openssl base64 -A   # the npm integrity form, after "sha512-"
```

Ed25519 by hand, with the same commands `pki.py` runs:

```
cd /tmp && openssl genpkey -algorithm ed25519 -out play.key && openssl pkey -in play.key -pubout -out play.pub
echo "the manifest" > m.json
openssl pkeyutl -sign -inkey play.key -rawin -in m.json -out m.sig && wc -c m.sig     # 64 bytes
openssl pkeyutl -verify -pubin -inkey play.pub -rawin -in m.json -sigfile m.sig      # Signature Verified Successfully
echo "changed" >> m.json
openssl pkeyutl -verify -pubin -inkey play.pub -rawin -in m.json -sigfile m.sig      # Signature Verification Failure
```

In your workspace, after `outpost fetch`:

```
python -c "import json; m = json.load(open('box/manifest.json')); print(m['files'], m['bytes']); print(m['items'][0])"
python -c "from pathlib import Path; from outpost import box; print(box.verify_manifest(Path('box')))"   # []
outpost pack --out dist && ls dist                  # one tar.xz per kind, and box-manifest-<date>.tar.xz
tar -tJf dist/box-manifest-*.tar.xz                 # manifest.json, manifest.sig
```

Change one byte of a file in a copy of the box and run `verify_manifest` on the copy: it names the
file as `corrupt`. With the lab up and Gitea set up ([guide chapter 6](../guide/06-upload.md)),
`outpost upload dist/*.tar.xz` prints `Signature OK` first.

Then compare what a node gets with what the box listed. On the laptop:

```
python -c "import json; print([i['sha256'] for i in json.load(open('box/manifest.json'))['items'] if i['path'].startswith('files/gitea/')])"
ssh -F lab/ssh_config lab-node-1 "curl -fsSL --cacert /etc/outpost/ca.crt https://gitea.lab/api/packages/pkgs/generic/gitea/28.2.0/gitea | sha256sum"
```

The two digests are the same: the bytes went from the internet, through the box and Gitea, to the
node unchanged.

## What went wrong here

The first three are in the [CHANGELOG](../../CHANGELOG.md) and the commit or record that fixed
them; the last is from [design/decisions.md](../../design/decisions.md) and the security page.

**A fresh fetch kept a stale signature.** `outpost pack` signs `manifest.json` and leaves
`manifest.sig` in `box/`. A later `outpost fetch` wrote a new manifest but kept the old signature,
so the next `outpost upload` of `box/` refused the box as altered: the signature was correct for
bytes that no longer existed. Now `write_manifest` deletes `manifest.sig` whenever it writes a new
manifest, and the box counts as unsigned until the next pack
(`test_a_new_manifest_drops_the_signature_of_the_old_one` in `tests/test_box.py`). Lesson: a
signature belongs to exact bytes; anything that changes the bytes must drop or renew it.

**A path check by string prefix.** `unpack` first checked that each member's path started with the
target folder's path as text. Text prefixes lie about paths (`/tmp/out-evil` starts with `/tmp/out`).
It now uses `Path.is_relative_to` on resolved paths (`test_unpack_rejects_escaping_paths`). Lesson:
the same one as in chapter 10: compare structured things as structures.

**The box held more than it listed.** `verify_manifest` checked every file the manifest listed,
and the uploaders sent every file in each kind's folder. A wheel dropped into `box/pypi/`, or into
a `box-pypi-*.tar.xz`, passed the check and went up, even from a signed box: "Signature OK" covered
a list, not the folder. Now an unlisted file stops the upload
(`test_verify_names_files_the_manifest_does_not_list` in `tests/test_box.py`). Lesson: a check
must cover what the next step *uses*, not what the check happens to know about.

**The trust the box cannot give.** [design/decisions.md](../../design/decisions.md) says lockfiles
are the input because projects already pin there, and the security page says the box is only as
good as what they pin. Signing made the box tamper-evident on the way; it never made it safe. Keep
the two apart when you explain the system to someone.

## Exercises

1. Explain in two sentences why `npm/integrity` in a lockfile protects you from a compromised npm
   mirror, but a sha256 published next to a download on the same server does not.
2. `outpost upload` allows the workspace's own `box/` unsigned, but refuses any other unsigned box.
   Read `_check_signature` in `gitea/upload.py` and the tests `test_upload_*` in
   `tests/test_cli_commands.py`. What could an attacker who can write to your laptop's `box/` do
   that this rule does not stop? What would stop it?
3. When Docker is bumped to 29.10 or later, it publishes `docker-<v>.tgz.sha256`. Write down the
   steps to pin it: where the value comes from, what goes in `PINNED_SHA256`, what leaves
   `UNPINNED`, and which test then fails if you forget one arch (`tests/test_needs.py`).
4. `check_integrity` handles one hash. An SRI string may list several, separated by spaces
   (`sha512-... sha1-...`). Make it accept the string when the strongest listed hash matches, and
   test it in `tests/test_fetch.py`.
5. Add a file to a copy of a box after `write_manifest` and run `verify_manifest` on it: it says
   `not in the manifest`. Now add a file *outside* the kinds' folders (`box/README`). Why is that
   one not reported, and why is that safe? (Look at what `upload_box` sends.)
6. Pulling an image by tag follows an index to a per-platform manifest by digest. Does
   `Registry.pull` check the bytes of that manifest against the digest? Read `oci/registry.py` and
   add the check, with a test in `tests/test_oci.py`.

## Further reading

- FIPS 180-4, the SHA-2 family: https://csrc.nist.gov/pubs/fips/180-4/upd1/final
- RFC 8032, Ed25519: https://www.rfc-editor.org/rfc/rfc8032
- SHAttered, the first SHA-1 collision: https://shattered.io/
- W3C Subresource Integrity (npm's `integrity` format): https://www.w3.org/TR/SRI/
- OpenSSL `openssl-pkeyutl(1)` (see `-rawin`) and `openssl-genpkey(1)`: https://docs.openssl.org/master/man1/openssl-pkeyutl/
- The OCI image spec on descriptors and digests: https://github.com/opencontainers/image-spec/blob/main/descriptor.md
- The Update Framework (TUF), for rollback and freshness: https://theupdateframework.io/
- SLSA, a framework for supply-chain levels: https://slsa.dev/
- pip's secure installs (`--require-hashes`): https://pip.pypa.io/en/stable/topics/secure-installs/
- In this repo: [the box](../architecture/box.md), [mirrors and GitHub releases](../reference/distribution.md),
  and [chapter 20: Thinking about security](20-security.md).
