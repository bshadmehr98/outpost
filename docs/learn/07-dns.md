# 07 · DNS: names to addresses

## What you will learn

- Why names exist, and the two places a Linux program finds them: `/etc/hosts` and DNS
- How a lookup really happens: the C library, `nsswitch.conf`, and `getent`
- `/etc/resolv.conf`: nameservers, `search`, `ndots`, and what a loopback nameserver means
- DNS itself: records, recursive resolvers, forwarders, caches, UDP and TCP port 53
- CoreDNS: a small DNS server configured by a few plugins
- Why a container or a pod sees other names than its node, and how Outpost hands them one name
- Why DNS stays open on a sealed server, and what that costs

## Why Outpost needs it

Everything on a node refers to Gitea by **name**: `https://gitea.lab/api/packages/pkgs/pypi/simple`,
`gitea.lab/pkgs/library/alpine:3.20`, the apt source line. Gitea's TLS certificate is made for that
name, and the config image built once must work on every node. An air-gapped system usually has no
DNS server of its own that knows the name, and Outpost does not want to depend on one ("CoreDNS on
every node" in [design/decisions.md](../../design/decisions.md)).

So Outpost has to make one name resolve to Gitea's address in three different worlds: on the node
itself, inside every Docker container, and inside every k3s pod. Each world looks names up in a
different way. That is what this chapter is about.

## The idea

### Names and addresses

Programs connect to addresses ([chapter 06](06-addresses-and-routes.md)). People and config files
use names, because names are stable and addresses change. **Resolving** a name means finding its
addresses. One name can have several: `pypi.org` has several IPv4 and several IPv6 addresses. One
address can have several names.

A Linux machine has two sources of names:

- **`/etc/hosts`**: a plain text file, one address and its names per line. Local to the machine, read
  on every lookup.
- **DNS**, the Domain Name System: a worldwide distributed database, queried over the network.

### The lookup: libc, `nsswitch.conf`, `getent`

Most programs do not read either source themselves. They call the C library (`getaddrinfo()` in
glibc or musl), and the library decides. On glibc, the order is set by a line of
`/etc/nsswitch.conf`:

```
hosts:          files dns
```

`files` is `/etc/hosts`, `dns` is the nameservers in `/etc/resolv.conf`, tried in that order. The
first that knows the name wins. (Desktop and some server images have more entries here, such as
`resolve` for systemd-resolved or `mymachines`; the lab's Ubuntu image has exactly the line above.)

To see what the library sees, use `getent`, which goes through the same path:

```
$ getent hosts gitea.lab
172.31.252.10   gitea.lab
$ getent ahostsv4 pypi.org
151.101.128.223 STREAM pypi.org
...
```

`getent hosts` asks for IPv6 first and falls back to IPv4, so for a dual-stack name it may show
only IPv6 addresses; `getent ahosts` (or `ahostsv4`) shows what `getaddrinfo` would return. `dig`
and `nslookup` are different: they speak DNS directly and skip `/etc/hosts` and `nsswitch.conf`
completely. When a name works in `dig` but not in `curl`, or the other way round, that difference is
usually why.

### `/etc/resolv.conf`

The `dns` source reads `/etc/resolv.conf`:

```
nameserver 127.0.0.11
search lan
options ndots:0
```

- `nameserver`: the DNS servers to ask, in order (glibc uses at most three).
- `search`: domains to try appending to a short name. With `search lan`, `gitea` is also tried as
  `gitea.lan`.
- `options ndots:N`: a name with fewer than N dots is tried with the search domains first.
  Kubernetes sets `ndots:5`, which is why a pod looking up `pypi.org` first asks for
  `pypi.org.default.svc.cluster.local` and friends.

Look at the address in that example: `127.0.0.11` is loopback. A loopback nameserver means "a DNS
server on this machine". On Ubuntu with systemd-resolved it is `127.0.0.53`; inside a Docker container
on a user-defined network it is `127.0.0.11`, Docker's embedded DNS. That is fine for the machine
that file belongs to. It is wrong the moment the file is copied somewhere with another loopback, such
as into a pod. Keep this in mind for k3s, below.

### DNS in five minutes

DNS is a tree of names. The root (`.`) delegates `org.` to some servers, `org.` delegates `pypi.org.`
to others, and those **authoritative** servers hold the **records** for the names below them:

| record | holds |
|---|---|
| `A` | an IPv4 address |
| `AAAA` | an IPv6 address |
| `CNAME` | "this name is an alias of that name" |
| `NS` | which servers are authoritative for a zone |
| `PTR` | the name for an address (reverse lookup) |

Your machine does not walk that tree. It sends one question to a **recursive resolver** (the
`nameserver` in `resolv.conf`, usually your provider's or a local one), which walks the tree, caches
the answer for the record's **TTL** (time to live), and answers. A server that just passes questions
on to another resolver, instead of walking the tree itself, is a **forwarder**.

```mermaid
sequenceDiagram
    participant P as curl on a node
    participant L as libc (nsswitch)
    participant R as resolver (resolv.conf)
    participant A as authoritative servers
    P->>L: getaddrinfo("pypi.org")
    L->>L: /etc/hosts: not there
    L->>R: A? AAAA? pypi.org (UDP port 53)
    R->>A: walks . → org. → pypi.org.
    A-->>R: A 151.101.128.223 ...
    R-->>L: answer (cached for its TTL)
    L-->>P: addresses
```

DNS uses **UDP port 53** for ordinary questions, and **TCP port 53** when an answer is too big for
one UDP packet (the server sets a "truncated" flag and the client asks again over TCP) and for zone
transfers. A firewall that allows DNS must allow both.

### CoreDNS

CoreDNS is a DNS server in one static binary, configured by a **Corefile**: a list of server blocks,
each a zone and a port, with **plugins** that handle each query in a fixed order. A plugin either
answers or passes the query on. Kubernetes uses CoreDNS for its cluster DNS; it is just as happy to
be a tiny resolver on one machine.

### Containers and pods see other names

A container has its own filesystem, so it has its own `/etc/hosts` and `/etc/resolv.conf`, written by
the runtime. A name in the node's `/etc/hosts` simply does not exist in there.
[Chapter 14](14-containers-and-docker.md) shows Docker's rules in detail. In short:

- On Docker's default bridge, a container's `resolv.conf` lists the daemon's `dns` servers (from
  `/etc/docker/daemon.json`), or the node's own, minus any loopback ones.
- On a user-defined network (every Compose project has one), it says `nameserver 127.0.0.11`: the
  embedded DNS server. It answers container names and forwards the rest to the same `dns` servers.
- A k3s pod asks the cluster DNS (a CoreDNS in a pod, at a service address such as `10.43.0.10`),
  which forwards outside names to the nameservers in *its* `resolv.conf`. That file comes from the
  kubelet's `--resolv-conf` setting, which defaults to the node's `/etc/resolv.conf`.

Two problems follow. The node's `/etc/hosts` is invisible to both. And a loopback nameserver in the
node's `resolv.conf` is useless inside a pod, which has its own loopback. k3s detects that case and
falls back to another file (the k3s documentation describes it), but a fallback that ends at a public
resolver does not know `gitea.lab` either.

### DNS and the seal

A sealed server can still resolve every public name. That is on purpose: the seal allows port 53 to
any address ([chapter 08](08-firewall.md)), because the node's normal resolver may be anywhere, and
CoreDNS forwards to it. A sealed node therefore knows that `pypi.org` is `151.101.128.223`; it just
cannot connect to it. The demo's probe tells these apart: "unresolvable" means no DNS at all,
"rejected" means DNS worked and the firewall said no.

The cost: DNS can carry data. A program on a sealed node can encode a secret into names it looks up,
and a resolver on the internet will pass the question to whoever owns that domain. The seal does not
stop this. [The egress proxy page](../architecture/proxy.md) says so under "Not covered", and
[chapter 20](20-security.md) comes back to it.

## Where it is in the code

### The name on the node: `/etc/hosts`

Step 1 of every node ([`infra/node/names.py`](../../outpost/infra/node/names.py)) writes the Gitea
name, and the egress proxy's name when it has its own server, into `/etc/hosts`:

```python
def write_hosts_entries(host: Host, ctx: NodeContext) -> None:
    """Write the names into /etc/hosts now, and install the unit that puts them back at every boot
    (cloud-init and Docker both rewrite /etc/hosts)."""
    entries = ctx.hosts_entries()
    host.run(hostsfile.rewrite_script(entries), raise_on_failure=True)
    hostsfile.keep_names(host, entries)
```

[`hostsfile.py`](../../outpost/hostsfile.py) has the two scripts. `rewrite_script` drops the old lines
for these names and adds new ones:

```python
    return (
        f"{{ grep -v {drop_old_lines} /etc/hosts; {print_new_lines}; }} > /etc/hosts.outpost"
        " && cat /etc/hosts.outpost > /etc/hosts && rm /etc/hosts.outpost"
    )
```

Note `cat ... > /etc/hosts` instead of `mv`. In a container, `/etc/hosts` is a bind mount: one file
mounted over another. You may write into it, but not replace it, because a rename would try to swap
the mount itself ([chapter 05](05-files-the-system-rewrites.md)). Writing in place works on a real
machine too.

`keep_names` installs `/usr/local/sbin/outpost-hosts` and a oneshot unit that runs it at every boot,
ordered so the name is back before anything needs it:

```
After=network.target cloud-init.service cloud-init-network.service
Before=outpost-dns.service docker.service k3s.service k3s-agent.service gitea.service
```

The boot script only adds a line when no line ends in ` gitea.lab`, so running it twice changes
nothing.

### The name for containers: CoreDNS

Step 6 ([`infra/node/dns.py`](../../outpost/infra/node/dns.py)) installs CoreDNS, downloaded from
Gitea after the node is sealed. Its Corefile comes from
[`client_config/node_files.py`](../../outpost/client_config/node_files.py):

```python
def corefile(node_ip: str) -> str:
    """CoreDNS's config: answer names from /etc/hosts, and forward the rest to the node's usual resolvers."""
    return (
        f".:53 {{\n"
        f"    bind {node_ip}\n"
        "    hosts /etc/hosts {\n        fallthrough\n    }\n"
        "    forward . /etc/resolv.conf\n"
        "    cache 30\n"
        "    reload\n"
        "    errors\n"
        "}\n"
    )
```

Line by line:

- `.:53`: one server block for the root zone `.`, which means every name, on port 53.
- `bind {node_ip}`: listen only on the node's address, not on every address.
- `hosts /etc/hosts { fallthrough }`: answer from the node's `/etc/hosts`. CoreDNS runs on the node,
  so it *can* read that file, and the `hosts` plugin notices when the file changes. `fallthrough`
  passes a name the file does not have on to the next plugin, instead of answering "no such name".
- `forward . /etc/resolv.conf`: send everything else to the nameservers the node itself uses. CoreDNS
  is a forwarder, not a recursive resolver.
- `cache 30`: keep answers up to 30 seconds. `reload`: re-read the Corefile when it changes.
  `errors`: log errors.

`node_files`, in the same file, puts the Corefile on the node together with the file that points
pods at it, and `docker_daemon_config` is the one for containers (the Docker step writes it, chapter
[14](14-containers-and-docker.md)):

```python
        PATH_NODE_RESOLV_CONF: f"nameserver {node_ip}\n",
```

```python
    return json.dumps({"dns": [node_ip]}, indent=2) + "\n"
```

`daemon.json`'s `dns` makes Docker hand the node's address to every container (directly on the
default bridge, through `127.0.0.11` on user-defined networks). `/etc/outpost/resolv.conf` is a
resolv.conf with one non-loopback nameserver, the node.

### The name for pods: `--resolv-conf`

[`infra/k3s.py`](../../outpost/infra/k3s.py) passes that file to k3s, on the server and on every agent:

```python
    server_args = f"server --node-ip {server_ip} --resolv-conf {PATH_NODE_RESOLV_CONF} {ctx.args}".strip()
```

```python
        agent_args = f"agent --node-ip {facts[host.alias]['ip']} --resolv-conf {PATH_NODE_RESOLV_CONF}"
```

The kubelet gives this file to pods that use the node's DNS, among them k3s's cluster CoreDNS. So a
pod's lookup goes: pod → cluster DNS → the node's CoreDNS (at the node's address, not loopback) →
the node's `/etc/hosts`. No guessing, and no dependency on whatever the node's own `resolv.conf`
says.

```mermaid
flowchart LR
    N[process on the node] -->|nsswitch: files| H[(/etc/hosts)]
    C1[container, default bridge] -->|nameserver node IP| D[CoreDNS on node IP:53]
    C2[container, Compose network] --> E[127.0.0.11 embedded DNS] --> D
    P[k3s pod] --> K[cluster CoreDNS] -->|"--resolv-conf"| D
    D -->|hosts plugin| H
    D -->|forward| R[node's resolvers]
```

### The order at boot

Three units must start in order: the names first, then CoreDNS, then the runtimes. The units say so
themselves. `outpost-hosts.service` is `Before=outpost-dns.service docker.service ...`, and
`DNS_UNIT` in `dns.py` is:

```
After=network-online.target
Wants=network-online.target
Before=docker.service k3s.service k3s-agent.service
```

[Chapter 03](03-systemd.md) explains `Before=` and `After=`.

### Proving it

[`infra/verify.py`](../../outpost/infra/verify.py) checks the name through the C library, the way
every program will see it, not by reading the file:

```python
        ("gitea in /etc/hosts", resolves_to(g.name, g.ip)),
        ("gitea name restored at boot", "systemctl is-enabled outpost-hosts.service"),
```

and that CoreDNS runs: `("node dns for containers running", "systemctl is-active outpost-dns")`.
`resolves_to` compares the address exactly:

```python
    return (
        f"addrs=$(getent hosts {shlex.quote(name)} | awk '{{print $1}}'); "
        f'if grep -qxF -- {shlex.quote(ip)} <<<"$addrs"; then echo {shlex.quote(f"{name} -> {ip}")}; '
        f'else echo "{found}"; false; fi'
    )
```

`awk '{print $1}'` keeps the address field; `grep -x` wants the whole line, `-F` a fixed string. The
first version was `getent hosts NAME | grep -q IP`: a regular expression on the whole line, so
`10.0.0.1` matched `10.0.0.10 gitea.lab` (and each `.` matched any character). After Gitea moved from
`.10` to `.1`, a node still sending everything to the old address passed
([design/changes/0008](../../design/changes/0008-verifications-and-report.md)).

## Try it

After `outpost upload` and `outpost infra setup dev` on the lab, log in to `lab-node-1`
(`ssh -F lab/ssh_config lab-node-1`). The lab image has `getent` but no `dig` or `nslookup`. The
Alpine image in Gitea has busybox's `nslookup`; `alpine:3.20` is in the workspace's demo needs
(`needs/demo.yml`), so it is there after the upload.

On the node:

```
cat /etc/nsswitch.conf | grep hosts     # files dns
cat /etc/resolv.conf                    # the lab node is a Docker container: nameserver 127.0.0.11
grep gitea /etc/hosts                   # 172.31.252.10 gitea.lab
getent hosts gitea.lab                  # through libc
getent ahostsv4 pypi.org                # resolves fine on a sealed node...
curl -sS --max-time 5 https://pypi.org/simple/ -o /dev/null   # ...but cannot connect
cat /etc/outpost/Corefile /etc/outpost/resolv.conf
ss -ulnp | grep ':53 '                  # CoreDNS on 172.31.252.21:53 only
```

From a container:

```
docker run --rm gitea.lab/pkgs/library/alpine:3.20 cat /etc/resolv.conf /etc/hosts
docker run --rm gitea.lab/pkgs/library/alpine:3.20 nslookup gitea.lab
docker run --rm gitea.lab/pkgs/library/alpine:3.20 nslookup gitea.lab 172.31.252.21
```

The first shows the node's address as nameserver and an `/etc/hosts` with no Gitea line. The second
and third find Gitea anyway, through CoreDNS.

Break it, then mend it:

```
systemctl stop outpost-dns
docker run --rm gitea.lab/pkgs/library/alpine:3.20 nslookup gitea.lab   # fails: no server answers
systemctl start outpost-dns

grep -v ' gitea.lab$' /etc/hosts > /tmp/hosts && cat /tmp/hosts > /etc/hosts   # what a reboot does
getent hosts gitea.lab                  # nothing
/usr/local/sbin/outpost-hosts           # what the boot unit runs
getent hosts gitea.lab                  # back
```

On `lab-k3s`, after `outpost infra setup k8s`, see what pods are given:

```
systemctl cat k3s | grep -A1 resolv-conf     # the flag the installer wrote into the unit
k3s kubectl -n kube-system get configmap coredns -o jsonpath='{.data.Corefile}'
```

## What went wrong here

**/etc/hosts is not yours.** The reboot test restarts a lab node, so systemd boots from scratch. The
node came back sealed, with CoreDNS, Docker and k3s up, and unable to resolve the Gitea name: Docker
had regenerated the container's `/etc/hosts`. cloud-init does the same at every boot on most cloud
images (`manage_etc_hosts`). The fix is the `outpost-hosts` unit, after cloud-init and before CoreDNS,
Docker, k3s and Gitea, and a verification that it is enabled. Lesson, from
[design/decisions.md](../../design/decisions.md): anything a node must have at boot needs a unit, not
a one-time edit, and the reboot test belongs in the suite.

**Containers cannot see the node's names.** This was not a bug that shipped, but a decision forced by
the subject: `--add-host` or `extra_hosts:` in every Compose file would have pushed the problem onto
every project. Using Gitea's bare address everywhere instead would tie every client file, the config
image and every image name (`gitea.lab/pkgs/...`) to one address, and pip refuses HTTPS to a bare
address anyway. One CoreDNS per node, answering from the file Outpost already keeps, solves it for
Docker, Compose, Swarm and k3s at once ("CoreDNS on every node" in the decisions).

**A health check that measured the internet.** The demo's `/healthz` probes public addresses on
purpose. Once pod packets were dropped instead of rejected (chapter 08), each probe waited out its
timeout, and Kubernetes' readiness probe, with a one-second timeout, marked every pod unready. The fix
was `timeoutSeconds: 5` in the demo's `k8s.yml`. It is not a DNS bug, but it is the same lesson you
learn with resolvers: when you change *how* something fails (an instant "no" versus silence), check
who was timing the failure. A dead nameserver in `resolv.conf` costs every lookup a timeout in just
the same way.

## Exercises

1. **Which source answered?** On `lab-node-1`, add `10.9.9.9 gitea.lab` as a *second* line at the
   top of `/etc/hosts`. What do `getent hosts gitea.lab` and the container `nslookup` say now? Do
   they agree, and why? Run `/usr/local/sbin/outpost-hosts`: does it fix it? (It does not; read `boot_script`
   in [`hostsfile.py`](../../outpost/hostsfile.py) to see why.) Then run `outpost infra setup dev`,
   whose `rewrite_script` does.
2. **A tab, not a space.** `boot_script` greps for ` gitea.lab$` with a space. Docker writes its own
   `/etc/hosts` lines with a tab. Write a test in [`tests/test_infra.py`](../../tests/test_infra.py)
   that runs `boot_script(...)` with bash against a temporary hosts file (replace `/etc/hosts` in the
   script's text with the temporary path) whose Gitea line uses a tab, and see whether a second line
   is added. Is that harmful? Decide, and fix or document it.
3. **A second name for CoreDNS.** Suppose containers should also resolve `registry.lab` to Gitea.
   Where would you add it so that the node, containers and pods all see it, and survive a reboot?
   (Hint: one function decides the lines, `NodeContext.hosts_entries` in
   [`infra/context.py`](../../outpost/infra/context.py).)
4. **ndots in a pod.** On `lab-k3s`, run a pod from `gitea.lab/pkgs/library/alpine:3.20` and print its
   `/etc/resolv.conf`. Which search domains and which `ndots` does it have? How many questions does
   one lookup of `pypi.org` cost before the real one?
5. **The DNS leak.** Read the "DNS" item in [the egress proxy page](../architecture/proxy.md). Sketch
   what it would take to close port 53 on a sealed node: which resolver would CoreDNS forward to, and
   which seal rule would change in [`egress.py`](../../outpost/egress.py)? What would break?

## Further reading

- [RFC 1034](https://www.rfc-editor.org/rfc/rfc1034) and [RFC 1035](https://www.rfc-editor.org/rfc/rfc1035):
  Domain Names, concepts, and implementation and specification
- [RFC 7766](https://www.rfc-editor.org/rfc/rfc7766): DNS Transport over TCP
- `man 5 resolv.conf`, `man 5 nsswitch.conf`, `man 5 hosts`, `man 1 getent`, also at
  [man7.org](https://man7.org/linux/man-pages/man5/resolv.conf.5.html)
- [CoreDNS manual](https://coredns.io/manual/toc/) and [plugins](https://coredns.io/plugins/) (`hosts`,
  `forward`, `cache`)
- [Docker: container networking](https://docs.docker.com/engine/network/), including DNS
- [Kubernetes: DNS for Services and Pods](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/)

**Next:** [08 · The kernel firewall](08-firewall.md)
