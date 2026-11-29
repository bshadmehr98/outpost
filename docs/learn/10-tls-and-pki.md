# 10 · TLS and your own certificate authority

## What you will learn

- What a key pair is, and the two things it can do: hide a message and sign one
- What TLS promises, and how a client decides that it reached the right server
- What is inside an X.509 certificate, field by field, and why the name lives in the SAN, not the CN
- What a certificate authority (CA) is, and how a chain of trust is checked
- Where each Linux family and each program keeps its list of trusted CAs
- How OpenSSL finds a CA in a folder by its subject hash
- Why server certificates have a maximum lifetime, and why Outpost picks 825 days
- Every `openssl` command in [`pki.py`](../../outpost/pki.py), one by one
- How `outpost pki rotate` replaces a CA, and why turning off the hostname check through the ssh
  tunnel is safe

## Why Outpost needs it

Every node talks to Gitea over HTTPS: pip, npm, apt, apk, dnf, Docker, containerd and curl. HTTPS
needs a certificate that the client trusts. A public CA such as Let's Encrypt will not do: it must
reach your server from the internet to check that you own the name, and `gitea.internal` is not a
public name. So Outpost runs its own small CA. It makes the CA once on your laptop, signs a
certificate for Gitea with it, and teaches every node and every build container to trust it.

The alternative, `--insecure` or `trusted-host` flags everywhere, would make every client accept
any server. Then anyone who can answer on Gitea's address could serve your nodes their packages.
The [security page](../architecture/security.md) lists "Nodes only trust Gitea, over TLS; no
insecure flags anywhere" as a guarantee. This chapter is how that guarantee is built.

## The idea

### Two keys that belong together

Public-key cryptography uses a **key pair**: a private key that you keep secret, and a public key
that you give to anyone. They are made together, and they are linked by mathematics: what one
key does, only the other can undo or check. Working out the private key from the public one is
too hard to do in practice.

A pair can do two different jobs:

- **Encryption.** Anyone can lock a message with your public key; only your private key opens it.
- **Signing.** You compute a signature over a message with your private key; anyone with the
  public key can check that this exact message was signed by that key. Change one byte of the
  message and the check fails.

Outpost uses signing far more than encryption. A certificate is a signed statement, and the box
manifest is a signed file ([chapter 11](11-integrity.md)). The common algorithms are RSA (old,
big keys, everywhere), ECDSA and Ed25519 (small keys, fast). Outpost's CA and Gitea's key are RSA,
because every client in every distro accepts RSA; the box key is Ed25519.

### What TLS does

TLS (Transport Layer Security; HTTPS is HTTP inside TLS) makes three promises about a connection:

1. **Private:** nobody on the path can read it.
2. **Intact:** nobody on the path can change it without being noticed.
3. **Authenticated:** the server is the one whose name you asked for.

The first two come from keys agreed during the handshake. The third is the hard one, and it is
the one this chapter is about. A simplified TLS 1.3 handshake:

```mermaid
sequenceDiagram
    participant C as client (pip on a node)
    participant S as server (Gitea)
    C->>S: ClientHello: versions, ciphers, key share, SNI "gitea.internal"
    S->>C: ServerHello: key share (both sides now have a shared secret)
    S->>C: Certificate: gitea.crt
    S->>C: CertificateVerify: a signature over the handshake, made with gitea.key
    S->>C: Finished
    Note over C: 1. is gitea.crt signed by a CA I trust?<br/>2. is it valid today?<br/>3. does it name gitea.internal?<br/>4. does the signature check with the key in gitea.crt?
    C->>S: Finished, then encrypted HTTP
```

The server proves it holds the private key that matches the certificate (step 4). The
certificate ties that key to a name (step 3), and a CA you trust vouches for the tie (step 1).
If any check fails, a correct client stops. `curl` says `SSL certificate problem: unable to get
local issuer certificate` for step 1, and `no alternative certificate subject name matches` for
step 3.

### What is inside a certificate

A certificate is a small structured document in the X.509 format (RFC 5280), encoded in DER
(binary) and usually stored as PEM: base64 between `-----BEGIN CERTIFICATE-----` lines. The fields
that matter:

| field | what it says | Gitea's certificate |
|---|---|---|
| Serial Number | a number unique per CA | random the first time, then one more each time (`pki/ca.srl`) |
| Issuer | who signed it | `CN=Outpost CA` |
| Validity | Not Before, Not After | 825 days from issue |
| Subject | who it is about | `CN=gitea.internal` |
| Subject Public Key Info | the public key | RSA 2048 |
| Subject Alternative Name (SAN) | the names and addresses it is valid for | `DNS:gitea.internal, IP Address:10.0.0.5` |
| Basic Constraints | may it sign other certificates? | `CA:FALSE` |
| Key Usage / Extended Key Usage | what the key may be used for | `TLS Web Server Authentication` |
| Signature | the issuer's signature over all of the above | made with `secrets/ca.key` |

The SAN, Basic Constraints and the key usage rows are **extensions**, added in version 3 of X.509.
An extension can be marked *critical*: a client that does not understand it must reject the
certificate.

### The name lives in the SAN

Old certificates put the server's name in the Subject's Common Name (CN). That is ambiguous (the
CN is free text, and a certificate can need several names), so the rules changed: the name is
checked against the SAN extension. RFC 6125 (2011) said a client must not look at the CN when a
SAN is present; RFC 9525, which replaced it in 2023, drops the CN fallback altogether. Browsers and
Go look only at the SAN, and so do most other modern clients. Outpost still writes `/CN=<name>`,
which is harmless and makes the certificate readable.

The SAN has typed entries. `DNS:gitea.internal` matches the name; it does not match the address
`10.0.0.5`. A client that connects to `https://10.0.0.5/` needs an `IP:10.0.0.5` entry. That is
why Outpost puts both in, and why a changed `gitea.ip` in `servers.yml` needs a new certificate.

### Authorities and chains

Who signs a certificate? A **certificate authority**: a key pair whose own certificate says
`CA:TRUE`. A **root** CA's certificate is signed by itself (Issuer equals Subject). Nothing
vouches for a root: a client trusts it because the root is in its list of trusted certificates,
its **trust store**. Public CAs usually sign through **intermediate** CAs, so the chain has three
links. Outpost's has two:

```mermaid
flowchart LR
    root["pki/ca.crt<br/>Subject: CN=Outpost CA<br/>Issuer: CN=Outpost CA<br/>CA:TRUE, keyCertSign"]
    leaf["pki/gitea.crt<br/>Subject: CN=gitea.internal<br/>Issuer: CN=Outpost CA<br/>CA:FALSE, serverAuth"]
    store["trust store on every node"]
    root -- signs --> leaf
    store -- contains --> root
```

To check a chain, the client starts at the server's certificate, finds a certificate whose
Subject equals the Issuer, checks the signature with that certificate's public key, and repeats
until it reaches one in its trust store. On the way it checks dates, `CA:TRUE` and key usage on
every issuer, and the name on the leaf.

The CA's private key is the crown jewel. Whoever has `secrets/ca.key` can issue a certificate
for `gitea.internal` that every node accepts. That is why it is mode 600, never committed, and
why rotation exists.

### Trust stores: the system's, and each program's own

A Linux system keeps its trusted roots in files, and each family has its own layout and tool:

| family | you put your CA in | then run | which rebuilds |
|---|---|---|---|
| Debian, Ubuntu | `/usr/local/share/ca-certificates/<name>.crt` | `update-ca-certificates` | `/etc/ssl/certs/ca-certificates.crt` and the links in `/etc/ssl/certs/` |
| Alpine | the same folder (from the `ca-certificates` package) | `update-ca-certificates` | the same files |
| RHEL, Rocky, Alma, Fedora | `/etc/pki/ca-trust/source/anchors/<name>.crt` | `update-ca-trust` | the bundles under `/etc/pki/ca-trust/extracted/` |

Many programs do not read the system store at all, or not by default:

- **pip** ships its own CA bundle (from the `certifi` package). Recent versions (24.2 and later,
  on Python 3.10+) also read the system store, through `truststore`; older ones do not. The `cert`
  setting in `pip.conf`, or `PIP_CERT`, names a CA file explicitly either way.
- **npm**, through Node.js, uses the Mozilla list compiled into Node. `cafile` in `.npmrc` sets it.
- **Docker** reads a CA per registry from `/etc/docker/certs.d/<registry name>/ca.crt`.
- **containerd** (inside k3s) reads `ca_file` from `registries.yaml`.
- **apt** has `Acquire::https::CaInfo`, **dnf** has `sslcacert=` per repository.
- **curl** uses the system bundle, unless `--cacert <file>` names another one for that call.
- **Python's `ssl`**: `ssl.create_default_context()` loads the system's roots, and
  `load_verify_locations()` adds more.

So there are two styles. An **explicit CA** (`--cacert`, `cert =`, `cafile=`) trusts exactly one
file for one program: precise, but every program must be told. The **system store** reaches every
program that reads it, in one step, but it also trusts all the public roots. Outpost does both,
because neither alone reaches every client.

### Finding a CA by its subject hash

OpenSSL can also read a *folder* of certificates (its `CApath`; the default on most systems is
`/etc/ssl/certs`). It does not open every file. It computes a short hash of the Issuer name it is
looking for and opens `<hash>.0`, then `<hash>.1` if two CAs share a hash, and so on.
`openssl x509 -noout -subject_hash` prints that hash; `openssl rehash` (once `c_rehash`) makes the
links for a whole folder, and `update-ca-certificates` runs it for you. A file under any other
name is invisible to this lookup. Hold on to that; it matters for Alpine builds.

### How long a certificate may live

A certificate cannot be taken back easily. Revocation (CRLs, OCSP) exists but is patchy, and a
private CA like Outpost's publishes none. So the main limit on a leaked key is the expiry date.
Rules have grown around that:

- Publicly trusted server certificates are limited by the CA/Browser Forum: 398 days since 2020,
  and shrinking further in steps from 2026 onwards.
- Apple's platforms apply a rule to *every* TLS server certificate, private CAs included: since
  2019 one must have a SAN, an Extended Key Usage with `serverAuth`, an RSA key of at least 2048
  bits, a SHA-2 signature, and at most **825 days** of validity. Otherwise macOS and iOS reject it.
- A root CA is not a server certificate. Ten or twenty years is common.

Outpost's Gitea certificate meets Apple's list exactly: SAN, `serverAuth`, RSA 2048, SHA-256, 825
days. The CA gets 3650 days.

### Rotation

To **rotate** is to replace a key and its certificate before it expires or after it may have
leaked. A new server certificate from the same CA is easy: nothing else changes. A new *CA* is
hard: every place that trusts the old one must learn the new one, and anything that copied the
old one into itself (a built container image) keeps the old one until it is rebuilt.

## Where it is in the code

### pki.py: the CA and Gitea's certificate

[`pki.py`](../../outpost/pki.py) makes everything with the `openssl` command line, so Outpost needs
no crypto library. Its docstring lists the files:

```
    pki/ca.crt            your private CA; every node trusts it           (commit this)
    secrets/ca.key        the CA's private key                            (never commit)
    pki/gitea.crt         Gitea's server certificate, signed by the CA    (commit this)
    secrets/gitea.key     Gitea's private key                             (never commit)
```

`ensure_ca` makes the root in one command:

```python
    _openssl(
        "req",
        "-x509",
        "-newkey",
        "rsa:3072",
        "-nodes",
        "-days",
        str(CA_DAYS),
        "-sha256",
        "-subj",
        f"/CN={name}",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-keyout",
        str(key),
        "-out",
        str(cert),
    )
```

- `req` makes certificate requests; `-x509` makes it write a self-signed certificate instead.
- `-newkey rsa:3072` makes a new 3072-bit RSA key pair at the same time.
- `-nodes` ("no DES") leaves the private key unencrypted, so Outpost can use it without a prompt.
  The file's mode, 600 (`key.chmod(0o600)`), protects it instead.
- `-days 3650 -sha256`: ten years, signed with SHA-256.
- `-subj /CN=Outpost CA` sets Subject (and, being self-signed, Issuer) without questions.
- The two `-addext` lines are what make it a CA: `CA:TRUE`, and a key that may sign certificates
  (`keyCertSign`) and revocation lists (`cRLSign`). Both are critical.

`ensure_gitea_cert` makes Gitea's certificate in two commands, the way a real CA works: a request,
then a signature. The extensions go in a small file first:

```python
        extensions.write_text(
            f"subjectAltName={','.join(sorted(wanted))}\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n"
        )
        _openssl(
            "req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={name}",
            "-keyout", str(key), "-out", str(request),
        )  # fmt: skip
        _openssl(
            "x509", "-req", "-in", str(request), "-CA", str(workspace.ca_cert), "-CAkey", str(workspace.ca_key),
            "-CAcreateserial", "-days", str(days), "-sha256", "-extfile", str(extensions), "-out", str(cert),
        )  # fmt: skip
```

- `req -new` writes a **certificate signing request** (CSR): the new public key and the subject,
  signed with the new private key, so the CA knows the requester holds that key.
- `x509 -req -in req.csr -CA ca.crt -CAkey ca.key` is the CA's act: it reads the request and
  signs a certificate with the CA's key. The Issuer is copied from `ca.crt`.
- `-CAcreateserial` keeps a serial-number file next to the CA (you will find `pki/ca.srl`).
- `-extfile` adds the extensions from the file: the SAN entries, `serverAuth`, and `CA:FALSE`, so
  this certificate can never sign another one.

The function keeps an existing certificate only when its SAN is exactly what `servers.yml` asks
for. `_subject_alt_names` builds the wanted set, and `_names_in_certificate` reads the real one
back with `openssl x509 -noout -ext subjectAltName`, which prints a line like
`DNS:gitea.internal, IP Address:10.0.0.5`. Note that `ipaddress.ip_address()` normalises both
sides, so two spellings of one address compare equal.

`subject_hash` asks OpenSSL for the hash of a certificate's subject:

```python
def subject_hash(pem: str) -> str:
    """OpenSSL's subject hash of a certificate, the name it looks for in a CA folder: `<hash>.0`."""
    return _openssl("x509", "-noout", "-subject_hash", input=pem.encode()).decode().strip()
```

Gitea gets the certificate and key in `/etc/gitea/` and serves HTTPS itself on port 443
(`PROTOCOL = https`, `CERT_FILE`, `KEY_FILE` in
[`gitea/setup/files.py`](../../outpost/gitea/setup/files.py)).

### Teaching every client to trust the CA

The CA reaches a node as `/etc/outpost/ca.crt` (`PATH_CA` in
[`client_config/paths.py`](../../outpost/client_config/paths.py)). Then each program is told,
in the style it understands. The system store, in
[`infra/node/trust.py`](../../outpost/infra/node/trust.py):

```python
# Debian and Alpine both ship update-ca-certificates reading /usr/local/share/ca-certificates (Alpine's
# comes with the ca-certificates package); the RHEL family has update-ca-trust and its anchors folder.
ADD_CA_TO_TRUST_STORE = (
    "if command -v update-ca-certificates >/dev/null; then "
    f"  cp {PATH_CA} /usr/local/share/ca-certificates/outpost-ca.crt && update-ca-certificates >/dev/null; "
    "elif command -v update-ca-trust >/dev/null; then "
    f"  cp {PATH_CA} /etc/pki/ca-trust/source/anchors/outpost-ca.crt && update-ca-trust; fi"
)
```

The script asks which tool exists instead of which distro it is on: the tool is what matters.
Each program's own setting is written by
[`client_config/package_sources.py`](../../outpost/client_config/package_sources.py) and
[`node_files.py`](../../outpost/client_config/node_files.py):

| program | file | setting |
|---|---|---|
| pip | `/etc/pip.conf` | `cert = /etc/outpost/ca.crt` |
| npm | `/etc/npmrc`, `/usr/local/etc/npmrc` | `cafile=/etc/outpost/ca.crt` |
| apt | `/etc/apt/apt.conf.d/99outpost` | `Acquire::https::CaInfo "/etc/outpost/ca.crt";` |
| dnf | `/etc/yum.repos.d/outpost.repo` | `sslcacert=/etc/outpost/ca.crt` |
| Docker | `/etc/docker/certs.d/<gitea name>/ca.crt` | the CA itself |
| k3s | `/etc/rancher/k3s/registries.yaml` | `ca_file: /etc/outpost/ca.crt` ([`k3s.py`](../../outpost/infra/k3s.py)) |
| Outpost's setup and verify scripts | shell | `curl --cacert /etc/outpost/ca.crt` |

Then `check_reaches_gitea` in `trust.py` proves it: `curl --cacert /etc/outpost/ca.crt -fsS
https://<gitea>/api/v1/version`, and `infra verify` repeats that as the verification `gitea
reachable with trusted TLS`.

Build containers are the hard case. They do not see the node's files; they get the
[config image](../reference/dockerfiles.md) instead (`COPY --from=... / /`), which carries the same
client files. apk, Alpine's package manager, has no CA option, and an Alpine base image may have
no `update-ca-certificates`. So [`config_image.py`](../../outpost/client_config/config_image.py)
uses the hash lookup:

```python
    if ca_hash:
        merged[f"{PATH_CA_DIR}/{ca_hash}.0"] = ca_pem
```

`PATH_CA_DIR` is `/etc/ssl/certs`, OpenSSL's default folder, so any OpenSSL-based client in the
build (apk, busybox `wget`, Python) finds the CA there by name, with nothing to run.
[`gitea/upload.py`](../../outpost/gitea/upload.py) passes `ca_hash=pki.subject_hash(ca_pem)`.

### The laptop, through the tunnel

The laptop reaches Gitea's API through an ssh tunnel ([chapter 09](09-http-and-proxies.md)). In
[`gitea/connect.py`](../../outpost/gitea/connect.py):

```python
        http = Http(
            f"https://127.0.0.1:{tunnel.port}",
            ca_file=system.workspace.ca_cert,
            verify_hostname=False,  # the tunnel already reached the right server
            host_header=gitea.name,
            basic=(gitea.user, token),
        )
```

and in [`http.py`](../../outpost/http.py):

```python
        ctx = ssl.create_default_context()
        if ca_file:
            ctx.load_verify_locations(str(ca_file))
        if not verify_hostname:
            ctx.check_hostname = False  # the ssh tunnel already authenticated the server
```

The URL is `127.0.0.1`, and the certificate names `gitea.internal` and Gitea's address, so a
hostname check would always fail. Turning it off is safe here for three reasons:

1. **The chain is still checked.** `check_hostname = False` leaves `verify_mode` at
   `CERT_REQUIRED`; Python still rejects a certificate that does not chain to `pki/ca.crt` (or a
   system root). Only the name comparison is skipped.
2. **ssh already said which machine this is.** The tunnel's far end is the Gitea server, whose ssh
   host key your `known_hosts` checks. Bytes sent to `127.0.0.1:<port>` arrive at that server's
   port 443 and nowhere else. (The lab's `lab/ssh_config` turns host key checking off, because its
   servers are remade often; on the lab this reason does not hold, and it does not need to.)
3. **The name is not lost.** `host_header` still sends `Host: gitea.internal`, so Gitea answers
   as itself.

The one thing that this setting does not prove is which program on the Gitea server holds port
443. Root there could replace it, but root there could also read Gitea's data.

### rotate_ca.py: a new CA, pushed everywhere

[`rotate_ca.py`](../../outpost/rotate_ca.py) is three steps, four when the egress proxy was set
up:

1. `_archive_old_ca` moves `ca.crt`, `gitea.crt`, `ca.key` and `gitea.key` to
   `pki/archive/<stamp>/` and `secrets/archive/<stamp>/`. Then `gitea.setup` runs; it finds no CA,
   so `ensure_ca` makes a new one and `ensure_gitea_cert` a new certificate, and Gitea restarts
   with it.
2. `_push_config_image` builds the config image again with the new CA (and its hash file).
3. Only when `state/proxy.json` exists: `_set_up_proxy_again` runs `proxy setup` and `proxy verify`
   again, because `proxy setup` wrote the CA to the proxy host (`/etc/outpost/ca.crt`, and the
   system store when the proxy has its own host). A proxy host that is no node of an
   infrastructure is reached by no other step.
4. `_set_up_infras_again` runs `infra setup` for each infrastructure, which rewrites
   `/etc/outpost/ca.crt` and every file in the table above and refreshes the system store, then
   restarts the runner.

The order matters. After step 1, nodes that still trust the old CA cannot reach Gitea until the
last step reaches them. That is the price of a single root with no overlap period. And the list
matters: a rotation must reach every place the CA was written. The proxy host was once missed
([design/changes/0006](../../design/changes/0006-gitea-upgrade-restore-and-rotation.md)): after a
rotation its apt and its own probes no longer trusted Gitea.

## Try it

In your workspace, after `outpost gitea setup` (or on a throwaway one, see the last block):

```
openssl x509 -in pki/ca.crt -noout -text                 # Issuer = Subject, CA:TRUE, 10 years
openssl x509 -in pki/gitea.crt -noout -subject -issuer -dates -ext subjectAltName,extendedKeyUsage
openssl verify -CAfile pki/ca.crt pki/gitea.crt          # pki/gitea.crt: OK
openssl x509 -in pki/gitea.crt -noout -checkend $((60*60*24*30)) && echo "still valid in 30 days"
openssl x509 -in pki/ca.crt -noout -subject_hash         # the name of the .0 file in the config image
```

A CA of your own, in a scratch folder, with Outpost's code (no workspace needed; run it with
Outpost's virtualenv active, so `python` can import `outpost`):

```
mkdir /tmp/ca-play && cd /tmp/ca-play
python -c "
from pathlib import Path
from outpost import pki
from outpost.workspace import Workspace
w = Workspace(Path('.'))
print(pki.ensure_gitea_cert(w, 'gitea.internal', '10.0.0.5'))
print(pki.subject_hash(w.ca_cert.read_text()))"
openssl x509 -in pki/gitea.crt -noout -ext subjectAltName
```

On the lab, after [guide chapter 7](../guide/07-nodes.md) (`outpost infra setup dev`):

```
ssh -F lab/ssh_config lab-node-1
ls -l /etc/ssl/certs | grep outpost                      # update-ca-certificates linked it in
curl -sS https://gitea.lab/api/v1/version                # the system store: no --cacert needed now
curl -sS --cacert /etc/outpost/ca.crt https://172.31.252.10/api/v1/version   # the IP SAN entry
curl -sS --resolve other.name:443:172.31.252.10 https://other.name/          # name not in the SAN: refused
openssl s_client -connect gitea.lab:443 -servername gitea.lab -CAfile /etc/outpost/ca.crt </dev/null 2>/dev/null | grep -E 'subject=|issuer=|Verify return'
grep -h cert /etc/pip.conf; cat /etc/apt/apt.conf.d/99outpost
```

The `--resolve` line shows the name check alone: same server, same certificate, a trusted chain,
and still `SSL: no alternative certificate subject name matches target host name`.

## What went wrong here

The first two are in the [CHANGELOG](../../CHANGELOG.md) ("Fixed"); the third is from
[design/decisions.md](../../design/decisions.md).

**The certificate was kept when the address changed.** The first `ensure_gitea_cert` decided
whether to make a new certificate by looking for the name as a *substring* of the SAN text, and
ignored the IP. `gitea` matched `gitea.internal`, and a changed `gitea.ip` kept the old
certificate, so clients that used the address were refused. It now compares the exact set of
entries (`_names_in_certificate(cert) == wanted`), and
`test_a_changed_gitea_name_or_ip_gets_a_new_certificate` in `tests/test_box.py` holds it. Lesson:
compare structured values as structures, not as text.

**apk did not trust Gitea inside a build.** The `hello-alpine` check failed at `apk add` with
`certificate verify failed`. The config image had the CA at `/etc/outpost/ca.crt`, but apk has no
option to name a CA file. It uses OpenSSL's default paths, and an Alpine base image has no
`update-ca-certificates` to run. A local test had passed only because it spoke plain HTTP. The
fix was the `<subject_hash>.0` file in `/etc/ssl/certs`, which OpenSSL finds by itself; it was
checked by hand with apk and busybox `wget` on `alpine:3.20` and Python on `python:3.12-slim`.
Lesson: learn how each client *finds* its CAs, and test over the protocol you will really use.

**pip refuses HTTPS to a bare IP.** This is one reason, in
[design/decisions.md](../../design/decisions.md) ("CoreDNS on every node"), that everything refers to
Gitea by name, and why each node runs a small DNS server: containers cannot see `/etc/hosts`.
Certificates and names are tied together; you cannot design one without the other.

## Exercises

1. Read `pki/gitea.crt` with `openssl x509 -text` and find each row of the field table above.
   Which extension says it cannot sign other certificates?
2. Make the certificate lifetime 900 days in a scratch workspace by calling
   `pki.ensure_gitea_cert(w, name, ip, days=900)`. Why would macOS refuse it? Then add a test to
   `tests/test_box.py` that checks the default lifetime with `openssl x509 -enddate`.
3. `ensure_gitea_cert` keeps a certificate whose names match, even when it has expired. Change it
   to issue a new one when `openssl x509 -checkend <seconds>` says it expires within 30 days. Add a
   test in `tests/test_box.py` (make an expiring certificate with `days=1`).
4. On a lab node, run `openssl x509 -in /etc/outpost/ca.crt -noout -subject_hash` and find that
   file name in `/etc/ssl/certs`. Then explain why the old and the new CA after a rotation have
   the same hash (hint: what does the hash cover?).
5. Instead of `verify_hostname=False`, Python can check a name that differs from the URL: wrap the
   socket with `server_hostname=gitea.name`. Sketch what `Http` would need to change, and what it
   would add in safety.
6. Write the trust store table for your own laptop: where does your OS keep its roots, and which
   of your tools (pip, Node, curl) read them?

## Further reading

- RFC 5280, the X.509 profile for the internet: https://www.rfc-editor.org/rfc/rfc5280
- RFC 9525, service identity in TLS (names, SAN, and why not CN): https://www.rfc-editor.org/rfc/rfc9525
- RFC 8446, TLS 1.3, sections 2 and 4.4 for the handshake and certificates: https://www.rfc-editor.org/rfc/rfc8446
- OpenSSL manual pages: `openssl-req(1)`, `openssl-x509(1)`, `openssl-verify(1)`, `openssl-rehash(1)`,
  `x509v3_config(5)`: https://docs.openssl.org/master/man1/
- Apple, requirements for trusted certificates in iOS 13 and macOS 10.15: https://support.apple.com/en-us/103769
- CA/Browser Forum Baseline Requirements: https://cabforum.org/working-groups/server/baseline-requirements/
- Python `ssl` module, "Certificate handling" and `SSLContext.check_hostname`: https://docs.python.org/3/library/ssl.html
- Debian `update-ca-certificates(8)`, and Red Hat `update-ca-trust(8)`
- In this repo: [the security page](../architecture/security.md),
  [maintenance: rotating the CA](../reference/maintenance.md), and
  [chapter 19: Day two](19-day-two.md) for when to rotate.
