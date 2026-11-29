# 06 · Addresses and routes

## What you will learn

- What an IPv4 address is, and how CIDR notation (`10.0.0.0/8`) names a whole network
- The private ranges of RFC 1918, loopback, link-local and the documentation ranges
- Interfaces, and how one machine has several addresses
- The routing table: longest prefix match, the default route, and the `local` table
- `ip route get`: asking the kernel how a packet would leave, and from which source address
- Local, forwarded and loopback traffic: the three paths a packet can take through a machine
- A little IPv6: `::1`, `fe80::/10`, and why it needs its own rules
- How Outpost finds a server's address, and why "the first address" is a guess

## Why Outpost needs it

The seal ([chapter 08](08-firewall.md)) is a list of addresses: Gitea's, the private networks, the
infrastructure's `allow:` list. Everything else is rejected. So Outpost has to know addresses, and
know them right:

- **Gitea's address** goes into every node's `/etc/hosts` line, every node's seal, and Gitea's own
  TLS certificate.
- **A node's address** is where its CoreDNS listens, what Docker hands to containers as their DNS
  server, what k3s announces (`--node-ip`) and what Swarm advertises (`--advertise-addr`).
- **The private networks** are always reachable from a sealed server, always bypass the egress proxy,
  and may always use it.
- **Loopback** is where the ssh tunnel to Gitea's API appears on the laptop.

A wrong address does not fail loudly. CoreDNS bound to the wrong address answers nobody. A node
told the wrong Gitea address is sealed away from it. That is why this chapter matters.

## The idea

### An address is a 32-bit number

An IPv4 address is 32 bits. We write it as four bytes in decimal, separated by dots:
`172.31.252.21` is the bytes 172, 31, 252 and 21. Each byte is 0 to 255.

Every network interface has one or more addresses. A packet carries two of them: the **source**
(who sent it) and the **destination** (who it is for).

### CIDR: a network is a prefix

Addresses are grouped into networks. A network is all the addresses that share their first *n* bits.
CIDR notation writes the first address and *n*: `172.31.252.0/24` means "the first 24 bits are
`172.31.252`, the last 8 bits are anything". That is 2⁸ = 256 addresses, `172.31.252.0` to
`172.31.252.255`.

| CIDR | fixed bits | addresses | range |
|---|---|---|---|
| `10.0.0.0/8` | 8 | 16,777,216 | `10.0.0.0` – `10.255.255.255` |
| `172.16.0.0/12` | 12 | 1,048,576 | `172.16.0.0` – `172.31.255.255` |
| `192.168.0.0/16` | 16 | 65,536 | `192.168.0.0` – `192.168.255.255` |
| `172.31.252.0/24` | 24 | 256 | `172.31.252.0` – `172.31.252.255` |
| `172.31.252.10/32` | 32 | 1 | just that address |

The `/12` is the one people get wrong. Twelve bits is the whole first byte (8 bits) and half of the
second (4 bits). The second byte's top four bits must be `0001`, which is 16 to 31. So
`172.31.1.1` is inside `172.16.0.0/12`, and `172.32.1.1` is not.

Python can check this for you, and it is good practice whenever you write a range by hand:

```
>>> import ipaddress
>>> ipaddress.ip_address("172.31.252.21") in ipaddress.ip_network("172.16.0.0/12")
True
>>> ipaddress.ip_address("172.32.0.1") in ipaddress.ip_network("172.16.0.0/12")
False
```

An older way to write the prefix is a **netmask**: `/24` is `255.255.255.0`, `/16` is
`255.255.0.0`. You still see it in some tools.

A rule that names a single address, like `-d 172.31.252.10`, means `/32`. iptables prints it that
way: `-d 172.31.252.10/32`.

### Ranges with a meaning

Some ranges are set aside by RFCs. You will meet all of these in Outpost:

| range | name | what it is for |
|---|---|---|
| `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` | private (RFC 1918) | networks inside an organisation; never routed on the public internet |
| `127.0.0.0/8` | loopback | the machine itself; packets never leave it |
| `169.254.0.0/16` | link-local (RFC 3927) | addresses a machine gives itself when nothing else does; cloud metadata services live at `169.254.169.254` |
| `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` | documentation (RFC 5737) | examples in docs and tests; never real |
| `100.64.0.0/10` | shared address space (RFC 6598) | carrier-grade NAT, and some overlay networks |

Private addresses are why one Gitea server and its nodes can talk to each other without any of them
having a public address. They are also why "allow the private networks" is a cheap, safe-looking rule
for a seal: no internet host has such an address. (It is not perfectly safe: a private address on
your network can still be a machine that has internet. [Chapter 20](20-security.md) comes back to
this.)

Outpost's tests use `203.0.113.9` as an "extra allowed address" for exactly the reason RFC 5737
exists: it can never be someone's real server.

### Interfaces

An **interface** is where packets enter and leave: a network card (`eth0`, `ens3`), a bridge Docker
made (`docker0`), a virtual pair into a container (`veth...`), a tunnel (`flannel.1`), and always
`lo`, the loopback. `ip addr` lists them:

```
1: lo: <LOOPBACK,UP,LOWER_UP> ...
    inet 127.0.0.1/8 scope host lo
2: eth0@if1290: <BROADCAST,MULTICAST,UP,LOWER_UP> ...
    inet 172.31.252.21/24 brd 172.31.252.255 scope global eth0
```

`inet 172.31.252.21/24` says two things at once: this interface has the address `172.31.252.21`,
and it is directly attached to the network `172.31.252.0/24`. A machine with Docker running has more:
`docker0` gets `172.17.0.1/16`. A k3s node gets `cni0` and `flannel.1`, in `10.42.0.0/16`. One
machine, several addresses, and only one of them is the one other servers should use.

### The routing table

When the kernel has a packet to send, it must decide which interface it goes out of, and to which
next machine. It looks in the **routing table**. `ip route` prints the main one:

```
default via 172.31.252.1 dev eth0
172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1
172.31.252.0/24 dev eth0 proto kernel scope link src 172.31.252.21
```

Read each line as "packets for this network go out of this device, maybe via this gateway":

- `172.31.252.0/24 dev eth0`: that network is directly attached to `eth0`. Send straight to the
  destination.
- `default via 172.31.252.1 dev eth0`: everything else goes to the **gateway** (router)
  `172.31.252.1`, which passes it on. `default` is short for `0.0.0.0/0`, the prefix that matches
  every address.

When several lines match, the **longest prefix** wins: the most specific network. A packet for
`172.31.252.10` matches both `default` (`/0`) and `172.31.252.0/24`; `/24` is longer, so it goes
straight out of `eth0`. A packet for `151.101.128.223` (pypi.org) matches only `default`, so it goes
to the gateway, and from there towards the internet.

Linux actually has several tables, chosen by rules (`ip rule`). The one checked first is `local`,
which holds the machine's own addresses (`ip route show table local`). A packet for one of them is
not routed anywhere: it is delivered locally. That is why talking to your own `eth0` address
works even with the network cable out.

### `ip route get`: ask the kernel

You rarely need to work the table out by hand. `ip route get ADDRESS` asks the kernel what it would
do with a packet for that address:

```
$ ip -4 route get 1.1.1.1
1.1.1.1 via 172.31.252.1 dev eth0 src 172.31.252.21 uid 0
$ ip -4 route get 172.31.252.10
172.31.252.10 dev eth0 src 172.31.252.21 uid 0
$ ip -4 route get 127.0.0.1
local 127.0.0.1 dev lo src 127.0.0.1 uid 0
```

Note the word `src`. It is the **source address** the kernel would put on the packet. When a program
connects without choosing a source address (almost every program), the kernel picks one: the
`src` hint on the matching route if there is one, else an address of the interface the packet leaves
from. The source address on the route to the internet is the address this machine "is" for the
rest of the world, at least before any NAT.

The second line has no `via`: the destination is on a directly attached network, so there is no
gateway. Keep that in mind. It is the cause of a bug in "What went wrong here".

### Three paths through a machine

From the point of view of one machine, every packet is one of three kinds:

```mermaid
flowchart LR
    P[a process on this machine] -->|"local out (OUTPUT)"| N((network))
    N -->|"local in (INPUT)"| P
    C[a container or pod<br/>behind a bridge] -->|"forwarded (FORWARD)"| N
    P -->|loopback lo| P
```

- **Local out**: a process here sends it. `curl` on the node, `apt-get` on the node.
- **Local in**: it arrives for one of this machine's addresses. ssh logins, a container asking the
  node's CoreDNS for a name (the node's address is local, so this is "in", not "forwarded").
- **Forwarded**: it arrives on one interface and the machine **routes** it out of another, because
  the destination is not one of its own addresses. A container's packet to the internet is like this:
  it comes in on `docker0` and leaves on `eth0`. To the node, a container is another machine behind it.
  Forwarding happens only when `net.ipv4.ip_forward` is 1; Docker and k3s turn it on.

That third kind is the single most important idea for the seal. The kernel's firewall looks at
local-out and forwarded packets in *different places*, and a rule for one does not see the other.
[Chapter 08](08-firewall.md) builds on this.

### Loopback

`lo` carries packets from the machine to itself. `127.0.0.1` (and all of `127.0.0.0/8`) is the
machine itself, whatever machine you are on. Two consequences:

- A service bound to `127.0.0.1` is reachable only from that machine. That is safe, and it is why
  an ssh tunnel ([chapter 01](01-ssh.md)) is useful: ssh, which is on the machine, can reach it.
- `127.0.0.1` means whichever machine you use it on. A container has its own network namespace
  (its own interfaces and routes), so its own loopback. A resolver at `127.0.0.53` (systemd-resolved
  on the host) or `127.0.0.11` (Docker's embedded DNS, inside a container) works where it is, and is
  wrong if you copy it somewhere else.
  [Chapter 07](07-dns.md) shows where that bites.

### A word on IPv6

IPv6 addresses are 128 bits, written in hexadecimal groups: `2a04:4e42::223`. The ideas are the
same (prefixes, routes, `ip -6 route`), the special ranges differ: `::1` is loopback, `fe80::/10` is
link-local (every interface has one), `fc00::/7` is the private-like "unique local" range (RFC 4193).

What matters for a seal: IPv6 is a separate protocol with separate firewall tables. A rule for IPv4
says nothing about IPv6. A machine with a public IPv6 address and no IPv6 rules is not sealed,
however good its IPv4 rules are.

## Where it is in the code

### Finding a server's address

[`ssh/commands.py`](../../outpost/ssh/commands.py) holds the two commands Outpost sends to learn a
server's address:

```python
# `hostname -I` prints all the server's addresses on one line, such as "10.0.0.5 172.17.0.1".
# `2>/dev/null` hides its error messages; `awk '{print $1}'` keeps only the first word.
FIRST_ADDRESS = "hostname -I 2>/dev/null | awk '{print $1}'"
```

`hostname -I` prints every address of every interface except loopback and IPv6 link-local. The
first one is taken. Its man page is blunt about the order: "Do not make any assumptions about the
order of the output." On a plain VPS with one network card that is fine. On a machine with a public
and a private card, or with Docker already running, the first address may not be the one the other
servers can reach. So the first address is a guess, and servers.yml lets you replace the guess: set
`gitea.ip`, and Outpost uses it instead.

The fallback, for systems without `hostname -I`, asks the routing table:

```python
ADDRESS_ON_DEFAULT_ROUTE = (
    "ip -4 route get 1 | awk '{for (i = 1; i < NF; i++) if ($i == \"src\") {print $(i + 1); exit}}'"
)
```

`ip -4 route get 1` is `ip route get` for the address `1`, which `ip` reads as `1.0.0.0`: an
internet address, so the answer is the route to the internet and its source address. The awk program
walks the words of the line and prints the one after `src`, wherever it is.

[`ssh/host.py`](../../outpost/ssh/host.py) joins them:

```python
        found = self.run(first_of([FIRST_ADDRESS, ADDRESS_ON_DEFAULT_ROUTE]), raise_on_failure=True).stdout.split()
        if not found:
            raise SshError(f"[{self.alias}] could not detect an IP address; set it in servers.yml")
        return found[0]
```

`first_of` joins the two with `||`. The fallback only runs if the first command *fails*. A pipeline's
status is normally its last command's (`awk`, which always succeeds), but `Host.run` turns on
`set -o pipefail`, so a missing `hostname` makes the whole pipeline fail and the fallback runs.

Not every caller goes through `ip()`. `host.facts()` records `ip=$(hostname -I ... )` alone
(`PRINT_FACTS`), and the Gitea setup takes `gitea.ip or facts.get("ip")` in
[`gitea/setup/server.py`](../../outpost/gitea/setup/server.py). For a node,
[`infra/node/__init__.py`](../../outpost/infra/node/__init__.py) keeps
`facts.get("ip") or host.ip()` in `facts["ip"]`. That one address then becomes CoreDNS's `bind`,
Docker's `dns`, and k3s's `--node-ip`, on the server and on every agent.

### The private networks

[`client_config/paths.py`](../../outpost/client_config/paths.py):

```python
# Reached directly, never through the egress proxy; the seal lets every server reach them.
PRIVATE_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
```

One tuple, used in three places, so the three can never disagree:

- the seal's allow list ([`egress.py`](../../outpost/egress.py), `seal_script`):
  `allowed = " ".join(list(PRIVATE_NETS) + [a for a in allow if a not in PRIVATE_NETS])`;
- `NO_PROXY`, the list of destinations a program must reach directly
  ([`endpoints.py`](../../outpost/endpoints.py), `make_proxy_endpoint`);
- tinyproxy's `Allow` lines, the clients that may use the egress proxy
  ([`infra/proxy/tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py), `conf`).

Because they are always allowed, a lot of Outpost needs no special rule at all. Docker's bridge
(`172.17.0.0/16`) and k3s's pod and service networks (`10.42.0.0/16` and `10.43.0.0/16` by default)
fall inside them. So does the whole lab.

### The other allowed addresses

A node's own allow list is built in [`infra/context.py`](../../outpost/infra/context.py),
`node_context`:

```python
    node_ips = [node.ip() for node in nodes] if len(nodes) > 1 else []
    proxy = proxy_endpoint(system, gitea)
    proxy_ip = [proxy.ip] if proxy and not proxy.on_gitea else []
```

and then `allow=list(dict.fromkeys(infra.allow + node_ips + proxy_ip))`: the user's `allow:`, the
other nodes of the infrastructure (so a Swarm or k3s cluster can talk even when its nodes have public
addresses), and the egress proxy's address when it has its own server. `dict.fromkeys` removes
repeats and keeps the order.

### Listening on one address

A server program **binds** to an address: it accepts connections sent to that address only.
`0.0.0.0` means "every address of this machine". Outpost chooses on purpose:

- Gitea: `HTTP_ADDR = 0.0.0.0` in its `app.ini`
  ([`gitea/setup/files.py`](../../outpost/gitea/setup/files.py)), so it answers on its private
  address and on `127.0.0.1` (which is what the tunnel reaches).
- CoreDNS: `bind {node_ip}` ([`client_config/node_files.py`](../../outpost/client_config/node_files.py)),
  only the node's address. Port 53 on the node's other addresses stays free, and nothing outside
  reaches a resolver it should not.
- tinyproxy: `Listen {listen_ip}`, the proxy host's private address, "not 0.0.0.0" as the docstring
  of [`tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py) says.

### Loopback on the laptop

[`ssh/tunnel.py`](../../outpost/ssh/tunnel.py) asks the laptop's kernel for a free port on loopback:

```python
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
```

Port 0 means "any free port". The tunnel then listens on `127.0.0.1:{port}` and forwards to
`127.0.0.1:443` *on the Gitea server*: the same address, two different machines.
[Chapter 09](09-http-and-proxies.md) follows the request through.

### The lab's network

[`lab.py`](../../outpost/lab.py) puts every lab server on one Docker network with fixed addresses:

```python
NETWORK, SUBNET = "outpost-lab", "172.31.252.0/24"
```

`lab-gitea` is `172.31.252.10`, the nodes `.21` and `.22`, `lab-k3s` `.30`. The subnet is inside
`172.16.0.0/12`, so the seal allows it like any office network: in the lab, every server may reach
every other one.

## Try it

Start the lab and set up the `dev` infrastructure as in the [guide](../guide/03-lab.md), then log in:

```
ssh -F lab/ssh_config lab-node-1
```

Addresses and the table:

```
ip -4 addr                       # eth0 172.31.252.21/24, docker0 172.17.0.1/16, lo
ip route                         # the default route, and one line per attached network
ip route show table local        # this machine's own addresses
hostname -I                      # every address; the first is what Outpost guesses
```

Ask the kernel:

```
ip -4 route get 1                # via the gateway, src 172.31.252.21
ip -4 route get 172.31.252.10    # Gitea: directly attached, no "via"
ip -4 route get 172.17.0.2       # a container: out of docker0
ip -4 route get 127.0.0.1        # "local ... dev lo"
```

Who listens where. On `lab-node-1`:

```
ss -tulnp | grep -E ':53 |:443 '   # CoreDNS on 172.31.252.21:53 only
```

And from the laptop, in another terminal (the ssh config is in the workspace, not on the node):

```
ssh -F lab/ssh_config lab-gitea 'ss -tlnp | grep :443'   # Gitea on every address: *:443
```

Check the ranges yourself in Python on the laptop with `ipaddress`, as above. Then try a few: is the
lab subnet inside a private range? Is `172.32.0.1`? Is `100.64.0.1`?

Last, see the two forms of the route line that the fallback must read. On `lab-node-1`:

```
ip -4 route get 1               # "... via 172.31.252.1 dev eth0 src ..."
ip -4 route get 172.31.252.10   # "... dev eth0 src ..."  (no via: the words shift)
```

## What went wrong here

**The seventh word.** The first version of the fallback was
`ip -4 route get 1 | awk '{print $7; exit}'`. Count the words of
`1.0.0.0 via 10.0.0.1 dev eth0 src 10.0.0.5 uid 0`: the seventh is the address. Its comment even
said "Known flaw: with no gateway, there is no `via 10.0.0.1`, so word 7 is the wrong word." On a
network with no gateway the line is `1.0.0.0 dev eth0 src 10.0.0.5 uid 0`, and word 7 is `0`. The fix
(commit "ssh: the address on the default route is the word after src") looks for `src` and takes the
next word, and [`tests/test_ssh.py`](../../tests/test_ssh.py) runs the real command against a fake
`ip` program with both lines. Lesson: parse output by its keywords, not by position, and test the
parser with every form the output can take.

**Pods were forwarded, not local.** The first seal hooked only the host's outgoing traffic and Docker's
own chain. k3s pods reached the internet while the host could not, because a pod's packets are
*forwarded* by the node, and the firewall sees forwarded packets elsewhere. It was found by the demo
page's live probe, not by any check on the host (see "k3s pods could reach the internet while the host
could not" in [design/decisions.md](../../design/decisions.md)). Lesson: know which of the three paths
your traffic takes; containers and pods are machines behind the node. [Chapter 08](08-firewall.md)
has the whole story.

**One name, many addresses.** The demo's first internet probe connected to every address a name
resolved to. pypi.org has several IPv4 and several IPv6 addresses; on a sealed node each one had to
fail, and a page took 10 to 17 seconds. Now it takes the first IPv4 address only, with a two-second
timeout, in parallel ("Probing many addresses is slow" in the decisions). Lesson: a name is not an
address; know how many addresses you are really trying.

## Exercises

1. **Ranges by hand.** Without a computer, say whether each is in `172.16.0.0/12`: `172.15.255.255`,
   `172.16.0.0`, `172.24.8.1`, `172.31.255.255`, `172.32.0.0`. Then check with `ipaddress`.
2. **Another route line.** A route from a policy table can read
   `1.0.0.0 via 10.0.0.1 dev eth0 table 100 src 10.0.0.5 uid 0`. Add it to the parametrize list in
   [`tests/test_ssh.py`](../../tests/test_ssh.py) and run `python -m pytest -q tests/test_ssh.py`.
   Does `ADDRESS_ON_DEFAULT_ROUTE` still print `10.0.0.5`? Why?
3. **A second address.** On `lab-node-1`, add an address with `ip addr add 10.99.0.5/24 dev eth0`.
   Run `hostname -I` and `ip -4 route get 1` again. Which one changed, and which would Outpost now
   take? Remove it with `ip addr del 10.99.0.5/24 dev eth0`.
4. **A stricter address check.** `tinyproxy.conf()` keeps only `allow:` entries that look like
   addresses, using the regex `_IP_OR_NET` in
   [`infra/proxy/tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py). Show that it accepts
   `999.1.1.1`. Rewrite the test with `ipaddress.ip_network(entry, strict=False)` and add a case to
   [`tests/test_proxy.py`](../../tests/test_proxy.py) proving that `999.1.1.1` is left out.
5. **What a fourth private range would cost.** Suppose your network uses `100.64.0.0/10`. Add it to
   `PRIVATE_NETS` on a scratch branch and run `python -m pytest -q`. Which tests fail, and what does
   each failure tell you about where the tuple is used? (Then put it back: the user's `allow:` list is
   the right place for such a range.)

## Further reading

- [RFC 1918](https://www.rfc-editor.org/rfc/rfc1918): Address Allocation for Private Internets
- [RFC 4632](https://www.rfc-editor.org/rfc/rfc4632): Classless Inter-domain Routing (CIDR)
- [RFC 6890](https://www.rfc-editor.org/rfc/rfc6890): Special-Purpose IP Address Registries
- [RFC 5737](https://www.rfc-editor.org/rfc/rfc5737): IPv4 Address Blocks Reserved for Documentation
- [RFC 4193](https://www.rfc-editor.org/rfc/rfc4193): Unique Local IPv6 Unicast Addresses
- `man 8 ip-route` and `man 8 ip-address` (iproute2), also at
  [man7.org](https://man7.org/linux/man-pages/man8/ip-route.8.html)
- `man 1 hostname`, for what `-I` prints, also at
  [man7.org](https://man7.org/linux/man-pages/man1/hostname.1.html)
- [Python's `ipaddress` module](https://docs.python.org/3/library/ipaddress.html)

**Next:** [07 · DNS: names to addresses](07-dns.md)
