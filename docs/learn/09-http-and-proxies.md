# 09 · HTTP, tunnels and proxies

## What you will learn

- What an HTTP request and response really are, typed by hand
- HTTPS: the same HTTP inside TLS, and the name the client checks
- The `Host` header, and why a request to `127.0.0.1` can still be "for" `gitea.lab`
- ssh tunnels (`ssh -L`) as a way to reach a service you cannot route to
- Forward proxies: absolute-form requests, and `CONNECT` for HTTPS
- The `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` conventions, their two casings, and how programs disagree
- Filtering by name in a proxy (tinyproxy), and why that works for HTTPS without breaking TLS
- A real apt quirk when a proxy and its destination share a name
- Why Outpost does not intercept traffic transparently

## Why Outpost needs it

Two separate problems in Outpost are solved with HTTP tricks.

**The laptop must talk to Gitea's API**, to upload the box, make tokens, create the organisation.
Outpost never assumes the laptop can resolve `gitea.lab` or route to Gitea's address. It *can* ssh
to the Gitea server, because everything else depends on that. So the API rides on ssh: a tunnel to
port 443, and HTTP requests that say they are for `gitea.lab` while going to `127.0.0.1`.

**A sealed workload sometimes must call one service by name**, such as `api.twilio.com`. The seal
([chapter 08](08-firewall.md)) matches addresses, and the addresses behind a CDN change and are
shared with thousands of other sites. A forward proxy is told the *name* by the client, and can
decide on exactly that. That is the egress proxy: one tinyproxy, an allow list of names, and programs
that opt in with `HTTPS_PROXY`.

## The idea

### HTTP is text over a connection

HTTP/1.1 is a text protocol over a TCP connection. A request is a request line, header lines, an
empty line, and maybe a body:

```
GET /api/v1/version HTTP/1.1
Host: gitea.lab
User-Agent: outpost
Accept: application/json

```

- The **request line**: a method (`GET`, `HEAD`, `PUT`, `POST`, ...), a **target** (here the path),
  and the version.
- **Headers**: `Name: value`, one per line. Each line ends in CR LF (`\r\n`).
- An empty line ends the headers. A body follows if `Content-Length` (or chunked encoding) says so.

The response has the same shape, with a **status line** first:

```
HTTP/1.1 200 OK
Content-Type: application/json;charset=utf-8

{"version":"..."}
```

The status code's first digit is its class: 2xx success, 3xx redirect, 4xx the client's fault (401
not logged in, 403 refused, 404 not found, 405 method not allowed), 5xx the server's fault. Outpost
retries reads on 429 and some 5xx, and never retries writes (`RETRY_STATUS` in
[`http.py`](../../outpost/http.py)), because a failed `PUT` may still have landed.

### HTTPS: the same thing inside TLS

HTTPS is HTTP sent inside a TLS session. The client opens TCP to port 443, does a TLS handshake, and
then sends exactly the text above, encrypted. In the handshake the client usually says which name it
wants (**SNI**, Server Name Indication), the server shows its certificate, and the client checks two
things: the certificate chains to a CA it trusts, and the certificate is for the name in the URL.
[Chapter 10](10-tls-and-pki.md) explains both. Keep them apart: "is it signed by my CA" and "is it
for this name" are separate checks, and a program can turn off one without the other.

### The `Host` header

One address can serve many sites. The TCP connection only says "address and port"; the `Host` header
says which site the request is for. That is why HTTP/1.1 makes it required (RFC 9110, section 7.2).
A client fills it from the URL: `https://gitea.lab/...` sends `Host: gitea.lab`,
`https://127.0.0.1:54321/...` sends `Host: 127.0.0.1:54321`.

Nothing stops a client from connecting to one place and putting another name in `Host`. That is the
trick behind tunnels, below, and behind `curl --resolve`.

### ssh tunnels

`ssh -L 127.0.0.1:8443:127.0.0.1:443 lab-gitea` opens port 8443 on the laptop. Each connection to it
is carried inside the ssh connection, and sshd on `lab-gitea` opens a connection to `127.0.0.1:443`
*there* ([chapter 01](01-ssh.md)). The two `127.0.0.1` are two different machines. To the program on
the laptop it looks like Gitea is local; to Gitea it looks like a local client.

```mermaid
sequenceDiagram
    participant O as outpost (laptop)
    participant S as ssh -N -L (laptop)
    participant D as sshd (Gitea server)
    participant G as Gitea :443
    O->>S: TCP 127.0.0.1:54321
    S->>D: inside the ssh connection
    D->>G: TCP 127.0.0.1:443
    O->>G: TLS handshake (end to end, through the tunnel)
    O->>G: GET /api/v1/version, Host: gitea.lab
    G-->>O: 200 {"version": ...}
```

Two problems remain, both about names. The URL now says `127.0.0.1`, so the certificate (made for
`gitea.lab` and Gitea's own address) does not match it. And the `Host` header says `127.0.0.1:54321`,
not the site Gitea was told it is.

### Forward proxies

A **forward proxy** is a server that makes requests on behalf of clients. (A **reverse** proxy is the
opposite: it sits in front of servers, like nginx in front of an app.) The client connects to the
proxy, not to the destination, and tells it where to go.

For plain HTTP, the client puts the full URL in the request line (the **absolute form**):

```
GET http://example.com/page HTTP/1.1
Host: example.com
```

The proxy reads the name, connects to `example.com:80`, forwards the request, and sends the answer
back. It sees everything: URL, headers, body.

For HTTPS the client must not let the proxy see the content, so it asks for a raw tunnel with
**`CONNECT`** (the **authority form**: just host and port):

```
CONNECT api.twilio.com:443 HTTP/1.1
Host: api.twilio.com:443

```

The proxy connects to `api.twilio.com:443`, answers `HTTP/1.0 200 Connection established` (tinyproxy
answers in HTTP/1.0), and from then on copies bytes both ways without reading them. The client then
does its TLS handshake *through* the tunnel, with the real server, and checks the real certificate.
The proxy sees one thing: the name and port in the `CONNECT` line, and how many bytes go each way.
That is enough to filter by name, and not enough to read or change anything.

```mermaid
sequenceDiagram
    participant C as container (HTTPS_PROXY set)
    participant P as tinyproxy :3128
    participant T as api.twilio.com:443
    C->>P: CONNECT api.twilio.com:443
    Note over P: on the allow list?<br/>no: HTTP/1.0 403 Filtered
    P->>T: TCP connect
    P-->>C: HTTP/1.0 200 Connection established
    C->>T: TLS handshake, request, response (P copies bytes)
```

### `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY`

How does a program know to use a proxy? By convention, not by standard: environment variables.

- `HTTPS_PROXY`: the proxy for `https://` URLs. `HTTP_PROXY`: for `http://` URLs. Both are URLs
  themselves, such as `http://172.31.252.10:3128` (the proxy speaks plain HTTP even when it tunnels
  HTTPS).
- `NO_PROXY`: a comma-separated list of destinations to reach directly.
- Each exists in **two casings**, and programs disagree on which they read. curl reads `http_proxy`
  only in lower case: an upper-case `HTTP_PROXY` can be set by a web server from a request header in
  CGI programs (the "httpoxy" problem), so curl ignores it. busybox reads only the lower-case names.
  Python's `urllib` reads both. The only safe thing is to set all six.

`NO_PROXY` is worse. There is no standard for its entries:

| entry | curl | Python `urllib` |
|---|---|---|
| `gitea.lab` | that name and names under it | the same |
| `.lab` | `lab` and names under it | the same |
| `10.0.0.0/8` | addresses in that network (curl 7.86 and later) | not understood |
| `*` | everything | everything |

Go programs understand networks too; others vary. So a `NO_PROXY` list should hold names and
addresses exactly as clients will use them, and networks only as a help.

And some programs ignore all of it: Java needs `-Dhttps.proxyHost`, a Go program that builds its own
`http.Transport` reads the variables only if it sets `Proxy: http.ProxyFromEnvironment` (Go's default
client does), and busybox `wget` sends `https://` URLs
to a proxy as plain `GET`s instead of `CONNECT`. A proxy that relies on these variables is **opt-in**.

### Filtering by name, and why not transparently

A proxy can filter because it is told the name. A firewall can only see addresses. Could a firewall
just redirect all outgoing port 443 to the proxy, so programs that ignore the variables are caught
too? That is **transparent interception**, and for HTTPS it does not work cleanly. The redirected
client sends a TLS handshake, not a `CONNECT`, so the proxy must either read the name from the SNI in
the handshake (which Encrypted ClientHello hides, and which a client can set to anything), or end the
TLS session itself with its own CA, which every client must trust and which lets the proxy read
every request.

## Where it is in the code

### The tunnel to Gitea's API

[`gitea/connect.py`](../../outpost/gitea/connect.py):

```python
    with Tunnel(gitea.host, 443, config_file=system.ssh_config) as tunnel:
        http = Http(
            f"https://127.0.0.1:{tunnel.port}",
            ca_file=system.workspace.ca_cert,
            verify_hostname=False,  # the tunnel already reached the right server
            host_header=gitea.name,
            basic=(gitea.user, token),
        )
        yield GiteaClient(http, gitea.org, public_url=gitea.url)
```

Each argument fixes one of the problems above:

- `Tunnel(gitea.host, 443)` ([`ssh/tunnel.py`](../../outpost/ssh/tunnel.py)) runs
  `ssh -N -o ExitOnForwardFailure=yes ... -L 127.0.0.1:{port}:127.0.0.1:443 <alias>` and waits until
  the local port answers. `-N`: no command, only the forward. `ExitOnForwardFailure=yes`: fail instead
  of staying up without a forward.
- `ca_file`: the chain is still checked against Outpost's CA, so the TLS session is still with a
  server holding a key the CA signed.
- `verify_hostname=False`: only the *name* check is off. In [`http.py`](../../outpost/http.py) it is
  one line: `ctx.check_hostname = False  # the ssh tunnel already authenticated the server`. ssh
  already checked which machine is at the other end.
- `host_header=gitea.name`: every request says `Host: gitea.lab`, so to Gitea it looks exactly like a
  request a node makes. `_build_request` sets it with
  `request.add_unredirected_header("Host", self.host_header)`; urllib then does not add its own, and
  an "unredirected" header is not copied onto a redirect to another URL.
- `public_url=gitea.url`: URLs Outpost writes for others (npm's tarball links) use the real name,
  not the tunnel's.

The same problem appears once more, in container uploads. A registry answers `401` with a header that
names a token URL, the "realm", built from Gitea's `ROOT_URL`: `https://gitea.lab/v2/token`. The laptop
cannot reach that. So [`gitea/packages.py`](../../outpost/gitea/packages.py) gives the registry client
the tunnel's own address instead: `oci.Registry(self.http, token_url=f"{self.http.base}/v2/token")`.

### Where the proxy is

[`endpoints.py`](../../outpost/endpoints.py), `make_proxy_endpoint`, decides the proxy's URL and the
`NO_PROXY` list:

```python
    on_gitea = proxy.host == gitea_host
    name = gitea.name if on_gitea else proxy.name
    address = gitea.ip if on_gitea else ip
    if not address:
        raise RuntimeError(f"the egress proxy host {proxy.host} has no known address; run `outpost proxy setup`")
    no_proxy = [gitea.name, gitea.ip, "localhost", "127.0.0.1", *PRIVATE_NETS] + ([] if on_gitea else [name, address])
    return ProxyEndpoint(
        url=f"http://{address if on_gitea else name}:{proxy.port}",
```

On the Gitea server (the default) the URL is `http://<gitea address>:3128`: an address every node may
already reach. On another server it is `http://proxy.internal:3128`, and that name goes into every
node's `/etc/hosts` ([chapter 07](07-dns.md)). `NO_PROXY` keeps Gitea, loopback and the private
networks off the proxy, by name and by address, because clients disagree on networks.
`dict.fromkeys` removes repeats in order.

`ProxyEndpoint.env()` gives all six variables, both casings:

```python
        return {
            "HTTPS_PROXY": self.url,
            "HTTP_PROXY": self.url,
            "NO_PROXY": self.no_proxy,
            "https_proxy": self.url,
            "http_proxy": self.url,
            "no_proxy": self.no_proxy,
        }
```

[`client_config/proxy_settings.py`](../../outpost/client_config/proxy_settings.py) writes them where
programs look: `/etc/outpost/proxy.env` (`env_file:` for Compose and Swarm), `/etc/profile.d/outpost.sh`
(shells), `/etc/environment` (ssh sessions), and `proxies.default` in `~/.docker/config.json`, which
the Docker CLI copies into every container it creates and every build. k3s pods get a ConfigMap
(`configmap_yaml` in [`infra/k3s.py`](../../outpost/infra/k3s.py)) and opt in with `envFrom`. Nothing
is set on the Docker daemon or on k3s itself: they pull images, and image pulls must go to Gitea
only.

### tinyproxy: filtering by name

[`infra/proxy/allow_list.py`](../../outpost/infra/proxy/allow_list.py) turns each `allow:` entry into an
anchored extended regular expression:

```python
def allow_regex(entry: str) -> str:
    """The anchored extended regex for one allow-list entry. Names only hold [a-z0-9.-], so escaping
    the dots is all the escaping needed."""
    if entry.startswith("*."):
        return "(^|\\.)" + entry[2:].replace(".", "\\.") + "$"
    return "^" + entry.replace(".", "\\.") + "$"
```

`api.twilio.com` becomes `^api\.twilio\.com$`. `*.sendgrid.net` becomes `(^|\.)sendgrid\.net$`: the
domain and every name under it, but not `evilsendgrid.net`. Without the anchors, `api.twilio.com`
would also match `api.twilio.com.attacker.example`. Without escaping, the `.` would match any
character.

[`infra/proxy/tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py), `conf`, writes the rest. The
lines that make it a filter:

```
# CONNECT (HTTPS tunnels) only to the web ports, the same two the firewall exception opens
ConnectPort 443
ConnectPort 80

# The allow list: refuse every host name the filter file does not match; match names, not URLs
Filter "{ALLOW_PATH}"
FilterURLs Off
{filter_type_line(tinyproxy_version)}
FilterDefaultDeny Yes
```

`FilterDefaultDeny Yes` turns the list from "block these" into "allow only these". `FilterURLs Off`
matches the host name only, which is all a `CONNECT` has. `ConnectPort` keeps tunnels to the two
ports the seal's exception opens. `Listen` is the proxy host's private address, and the `Allow` lines
(127.0.0.1, the private networks, the infrastructures' extra addresses) say which clients may use it.
The Gitea name is always on the allow list, so a client that ignores `NO_PROXY` still reaches Gitea.

On the proxy host itself, tinyproxy runs as the user `outpost-proxy`, which the seal lets out to
TCP 443 and 80 and nothing else ([chapter 08](08-firewall.md), `OUTPOST-OUT`).

### Proving it, with `CONNECT`

[`infra/proxy/verify.py`](../../outpost/infra/proxy/verify.py), `proxy_verifications`, runs on every
node. The key is curl's `%{http_connect}`: the status *the proxy* gave to the `CONNECT`, separate from
the status the far server gave:

```python
            f"code=$(curl -x {url} -sS --max-time 15 -o /dev/null -w '%{{http_connect}}' https://{other}/ 2>/dev/null); "
```

For a name not on the list (`example.com`, a documentation domain), the verification passes only when
that code is `403`: the proxy refused it, rather than the name merely being unreachable. For an
allowed name it wants `200` from the proxy and any HTTP status from the far end.

## Try it

**HTTP by hand.** On `lab-node-1` (`ssh -F lab/ssh_config lab-node-1`), type a request into a TLS
connection with `openssl s_client`:

```
printf 'GET /api/v1/version HTTP/1.1\r\nHost: gitea.lab\r\nConnection: close\r\n\r\n' |
  openssl s_client -quiet -connect gitea.lab:443 -CAfile /etc/outpost/ca.crt
curl -v --max-time 5 https://gitea.lab/api/v1/version 2>&1 | grep -E '^[<>]'
```

`curl -v` prints the request lines (`>`) and response lines (`<`) it sent and got.

**A tunnel by hand.** On the laptop, in the workspace:

```
ssh -F lab/ssh_config -N -L 127.0.0.1:8443:127.0.0.1:443 lab-gitea &
curl --cacert pki/ca.crt https://127.0.0.1:8443/api/v1/version                       # name check fails
curl -k https://127.0.0.1:8443/api/v1/version                                       # -k turns off every check
curl --cacert pki/ca.crt --resolve gitea.lab:8443:127.0.0.1 https://gitea.lab:8443/api/v1/version
kill %1
```

The first fails because the certificate is not for `127.0.0.1`. The last works the way a browser
would: the URL says `gitea.lab`, so SNI and the name check use `gitea.lab`, the `Host` header says
`gitea.lab:8443`, and `--resolve` sends the connection to the tunnel. Outpost's `Http` gets the same effect another way:
it keeps `127.0.0.1` in the URL, checks the chain but not the name, and sets `Host` itself.

**The egress proxy.** Add an egress proxy to the lab's `servers.yml`, as the
[architecture page](../architecture/proxy.md) shows (`egress_proxy:` with `allow: [api.github.com]`,
for example), then run `outpost fetch --only apt`, `outpost upload` and `outpost proxy setup`. On
`lab-node-1`:

```
cat /etc/outpost/proxy.env
curl -x http://172.31.252.10:3128 -sS -o /dev/null -w '%{http_connect} %{http_code}\n' https://api.github.com/
curl -x http://172.31.252.10:3128 -sS -o /dev/null -w '%{http_connect}\n' https://example.com/   # 403
curl -v -x http://172.31.252.10:3128 -sS -o /dev/null https://api.github.com/ 2>&1 | grep -iE 'CONNECT|HTTP/1'
curl --noproxy '*' -sS --max-time 5 https://api.github.com/ -o /dev/null   # direct: still sealed
```

On `lab-gitea`, read what the proxy saw, and prove the rest:

```
tail /var/log/tinyproxy/tinyproxy.log          # CONNECT lines and "Proxying refused" lines
cat /usr/share/tinyproxy/outpost.allow
iptables -S OUTPOST-OUT
```

and from the laptop, `outpost proxy verify` and `outpost check hello-proxy --infra dev`.

## What went wrong here

**A proxy named like its destination.** With the proxy on the Gitea server, its URL was first
`http://gitea.lab:3128`, and `NO_PROXY` started with `gitea.lab`. In CI, the demo's build failed at
`apt-get update` with `Reading from proxy failed ... [IP: <gitea> 443]`. apt's https method reads
`https_proxy`, then clears it when `no_proxy` matches, but the way it clears it (`URI::CopyFrom("")`)
empties the scheme and keeps the host. apt connects directly, as it should, and then, because the
destination's host equals the proxy's host and the connection is TLS, wraps it in a `CONNECT` sent to
Gitea's own HTTPS port, which hangs up. curl, pip and Python got it right, so every other check passed.
The URL is now the Gitea *address*; Gitea is always reached by *name*, so the two can never be equal
(the long docstring of `make_proxy_endpoint` tells the story). Lesson, from
[design/decisions.md](../../design/decisions.md): a proxy's name and the names on `NO_PROXY` should not
overlap, however harmless it looks.

**Opt-in, on purpose.** Not a bug but a decision you should be able to defend: "Opt-in, no
transparent interception" in the decisions. Redirecting all port 443 to the proxy would catch programs
that ignore `HTTPS_PROXY`, but to filter by name it would have to read SNI (which Encrypted ClientHello
hides) or end TLS with its own CA (which every client must trust, and which would let the proxy read
every request). Opt-in keeps TLS end to end and fails closed: a program that does not opt in has no
internet, exactly as before. The demo's build-time probe uses raw TCP connects for this reason, so the
proxy variables a build receives cannot make it pass.

**A program can be confined by path.** tinyproxy, reading a configuration that its own user could
read, still said "Could not open config file", in CI only. The kernel log showed an AppArmor profile
named `tinyproxy` that allows only the package's own paths. The fix was to use those paths
(`/etc/tinyproxy/tinyproxy.conf`, `/usr/share/tinyproxy/`, `/var/log/tinyproxy/`), as the docstring of
`tinyproxy.py` explains. [Chapter 04](04-users-and-permissions.md) covers AppArmor.

## Exercises

1. **Write `CONNECT` yourself.** On `lab-node-1`, with the egress proxy set up, send a `CONNECT` with
   bash alone: `exec 3<>/dev/tcp/172.31.252.10/3128; printf 'CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n' >&3; head -1 <&3`.
   What is the status line? Try an allowed name. Try port 22 of an allowed name: which tinyproxy
   directive refuses it?
2. **Anchors matter.** Add a test to [`tests/test_proxy.py`](../../tests/test_proxy.py) that checks
   `allowed_by(["api.twilio.com"], "api.twilio.com.evil.example")` and
   `allowed_by(["*.sendgrid.net"], "evilsendgrid.net")` are both false, and that
   `allowed_by(["*.sendgrid.net"], "sendgrid.net")` is true. Then remove the `$` from `allow_regex`
   and watch the test fail.
3. **The laptop's own proxy.** urllib's default `ProxyHandler` reads the laptop's `HTTPS_PROXY`. With
   `HTTPS_PROXY=http://10.9.9.9:3128` set and no `NO_PROXY`, what does
   `urllib.request.proxy_bypass("127.0.0.1:5000")` say, and where would a request to the ssh tunnel
   go? Read how `Http` answers that in `_is_this_machine` in [`http.py`](../../outpost/http.py) and in
   [design/changes/0005](../../design/changes/0005-secrets-and-file-modes.md), then run
   `test_the_tunnel_on_this_machine_never_goes_through_the_laptops_proxy` and
   `test_mirrors_go_through_the_laptops_proxy` in [`tests/test_http.py`](../../tests/test_http.py).
   Why must `fetch` keep using the proxy? What would `[::1]` as the base do?
4. **`NO_PROXY` and networks.** In Python, check
   `urllib.request.proxy_bypass_environment("10.1.2.3", {"no": "10.0.0.0/8"})`. Then read
   `make_proxy_endpoint`: which entries make sure a Python program on a node still reaches Gitea
   directly, even though it does not understand `10.0.0.0/8`?
5. **Six variables.** Remove the lower-case names from `ProxyEndpoint.env()` on a scratch branch and
   run `python -m pytest -q tests/test_proxy.py`. Which tests catch it? Which real program on a node
   would then miss the proxy?

## Further reading

- RFC 9110, HTTP Semantics (methods, status codes, `Host` in section 7.2, `CONNECT` in section 9.3.6):
  https://www.rfc-editor.org/rfc/rfc9110
- RFC 9112, HTTP/1.1 (message syntax, request target forms): https://www.rfc-editor.org/rfc/rfc9112
- `man 1 curl`, for `-x`, `--noproxy`, `--resolve` and `-w '%{http_connect}'`: https://curl.se/docs/manpage.html
- curl's notes on proxy environment variables: https://everything.curl.dev/usingcurl/proxies/env.html
- "We need to talk: Can we standardize NO_PROXY?", GitLab's survey of how programs differ:
  https://about.gitlab.com/blog/2021/01/27/we-need-to-talk-no-proxy/
- httpoxy, why upper-case `HTTP_PROXY` is dangerous in CGI: https://httpoxy.org/
- tinyproxy and `tinyproxy.conf(5)`: https://tinyproxy.github.io/
- `man 1 ssh`, the `-L` and `-N` options: https://man.openbsd.org/ssh
- Python `urllib.request` (`ProxyHandler`, `getproxies`): https://docs.python.org/3/library/urllib.request.html
- Outpost's [named exceptions](../architecture/proxy.md) page, and [the seal](../architecture/egress.md)
- Previous: [08 · The kernel firewall](08-firewall.md). Next: [10 · TLS and your own certificate authority](10-tls-and-pki.md)
