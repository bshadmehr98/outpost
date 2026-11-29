# 08 · The kernel firewall

## What you will learn

- What netfilter is, and what `iptables` really does
- Hooks, tables and chains, and the exact order the kernel walks them
- The path of a packet a process sends, and of one the machine forwards for a container
- Rules, matches and targets: `ACCEPT`, `DROP`, `REJECT`, `RETURN`, jumps to your own chains
- Why an `ACCEPT` in one table does not end the story, and why the `security` table is a backstop
- `REJECT` versus `DROP`, and what `icmp-admin-prohibited` looks like to a program
- Connection tracking: `NEW`, `ESTABLISHED`, `RELATED`
- The owner match, and why it only works for packets that start on the machine
- Docker's `DOCKER-USER` chain, and why rule order in a chain other software edits cannot be relied on
- IPv6 and `ip6tables`
- The seal, `/usr/local/sbin/outpost-egress`, line by line

## Why Outpost needs it

The seal is the product. Pointing pip, npm, apt and Docker at Gitea is configuration, and
configuration can be undone by one flag (`pip install --index-url https://pypi.org/simple ...`). The
guarantee Outpost gives is stronger: a sealed node *cannot* reach anything but Gitea, the private
networks and DNS, whatever a program is told. That guarantee lives in the kernel, below every
program, in a few dozen firewall rules ("Seal with REJECT in the kernel, not with client
configuration" in [design/decisions.md](../../design/decisions.md)).

Those rules must hold for the node itself, for every Docker container and every k3s pod on it, at
every boot, while Docker and k3s add rules of their own. Getting that right took two real leaks. To
understand the seal you need to understand netfilter properly, so this is the longest chapter of the
course.

## The idea

### netfilter and iptables

**netfilter** is the packet-filtering framework inside the Linux kernel. It offers **hooks**: fixed
points on a packet's way through the network stack where code can look at the packet and decide its
fate. Firewalls, NAT and connection tracking are all built on these hooks.

**iptables** is the classic user-space tool for writing rules into netfilter. It does not filter
anything itself; it loads rules into the kernel and exits. `ip6tables` is the same for IPv6. Modern
distributions ship `iptables` built on **nf_tables** (the newer kernel engine, also driven by the
`nft` tool), with the old command syntax kept:

```
$ iptables --version
iptables v1.8.10 (nf_tables)
```

That is what the lab's Ubuntu 24.04 image has. The rules, tables and chains in this chapter behave
the same with either backend. (One trap: if two programs on a machine use different backends, both
sets of rules apply, but each tool shows only its own.)

### The five hooks

There are five hooks for IP packets:

| hook | when |
|---|---|
| `PREROUTING` | a packet has just arrived, before the routing decision |
| `INPUT` | the packet is for this machine (one of its addresses) |
| `FORWARD` | the packet is for someone else, and this machine routes it on |
| `OUTPUT` | a process on this machine has just sent the packet |
| `POSTROUTING` | the packet is about to leave, after routing |

Every packet passes through some of them, depending on its path ([chapter 06](06-addresses-and-routes.md)
named the three paths):

```mermaid
flowchart LR
    IN([packet arrives<br/>on an interface]) --> PRE[PREROUTING<br/>raw · conntrack · mangle · nat DNAT]
    PRE --> RD{routing decision:<br/>for this machine?}
    RD -->|yes| INP[INPUT<br/>mangle · filter · security · nat SNAT]
    INP --> PROC[[a process<br/>on this machine]]
    RD -->|"no: route it on"| FWD[FORWARD<br/>mangle · <b>filter</b> · <b>security</b>]
    PROC --> RO[routing decision] --> OUT[OUTPUT<br/>raw · conntrack · mangle · nat DNAT · <b>filter</b> · <b>security</b>]
    OUT --> POST[POSTROUTING<br/>mangle · nat SNAT]
    FWD --> POST
    POST --> WIRE([packet leaves])
```

Read the two paths that matter for the seal:

- **A process on the node** (`curl`, `apt-get`, the Actions runner) sends a packet: routing, then
  `OUTPUT`, then `POSTROUTING`, then the wire. It never passes `FORWARD`.
- **A container or a pod** sends a packet. To the node it arrives on a bridge (`docker0`, `cni0`) like
  a packet from another machine: `PREROUTING`, routing ("not for me"), `FORWARD`, `POSTROUTING`
  (where Docker or flannel rewrite the source address to the node's: masquerading), the wire. It never
  passes the node's `OUTPUT`.

So a rule in `OUTPUT` does nothing for containers, and a rule in `FORWARD` does nothing for the node.
A seal needs both.

### Tables, and their order at each hook

Rules are grouped in **tables**, by purpose. Each table registers at some hooks with a **priority**;
at one hook, lower priorities run first. These numbers are from the kernel's
`include/uapi/linux/netfilter_ipv4.h`:

| priority | table | hooks | purpose |
|---|---|---|---|
| -300 | `raw` | PREROUTING, OUTPUT | exempt packets from connection tracking |
| -200 | (conntrack) | PREROUTING, OUTPUT | the kernel's connection tracker, not a table |
| -150 | `mangle` | all five | change packet fields and marks |
| -100 | `nat` (destination) | PREROUTING, OUTPUT | rewrite destination addresses (port publishing) |
| 0 | `filter` | INPUT, FORWARD, OUTPUT | the firewall: let through or not |
| 50 | `security` | INPUT, FORWARD, OUTPUT | mandatory access control rules (SECMARK) |
| 100 | `nat` (source) | INPUT, POSTROUTING | rewrite source addresses (masquerade) |

`iptables -t TABLE` picks the table; without `-t` it is `filter`. The man page says of `security`:
"The security table is called after the filter table, allowing any Discretionary Access Control (DAC) rules in the
filter table to take effect before MAC rules." That sentence is the whole reason the seal has a
second copy.

### Chains, rules, targets

Inside a table, the rules for one hook are in a **built-in chain** of the same name: `filter` has
`INPUT`, `FORWARD` and `OUTPUT`. A chain is an ordered list of **rules**. Each rule has **matches**
(conditions) and a **target** (what to do when they all hold):

```
iptables -A OUTPUT -p tcp --dport 443 -d 10.0.0.5 -j ACCEPT
#        |append   |protocol and port  |destination  |target
```

The kernel walks the chain from the top. The first rule whose matches all hold decides, through its
target:

- `ACCEPT`: stop walking *this table at this hook* (the chain, and any chain that jumped to it); the
  packet goes on.
- `DROP`: throw the packet away, silently. Final.
- `REJECT`: throw it away and tell the sender (below). Final.
- `RETURN`: leave the current chain, and carry on in the chain that jumped here, after the jump.
- `-j MYCHAIN`: **jump** to a user-defined chain (made with `-N MYCHAIN`), walk it, come back on
  `RETURN` or at its end.

A packet that reaches the end of a built-in chain gets the chain's **policy** (`-P`), usually
`ACCEPT`.

A user-defined chain is how you write a list once and use it from several places. The seal's chain
`OUTPOST` is a list of `RETURN`s for what is allowed, and a final `REJECT` for everything else. Hooked
with a jump at the top of `OUTPUT`, an allowed packet `RETURN`s and goes on through the rest of
`OUTPUT`; anything else never comes back.

Commands you will use:

```
iptables -N CHAIN               # new chain            iptables -F CHAIN    # flush (empty) it
iptables -A CHAIN rule          # append               iptables -I CHAIN 1 rule   # insert at position 1
iptables -C CHAIN rule          # check: exit 0 if this exact rule exists
iptables -D CHAIN rule          # delete it            iptables -X CHAIN    # delete the empty chain
iptables -S [CHAIN]             # print rules as commands
iptables -L CHAIN -v -n         # list with packet counters, no name lookups
```

### `ACCEPT` is not the end

This is the subtle part, and the seal depends on it. `ACCEPT` ends the walk of one table at one hook.
The packet then continues to the next table at the same hook, and on to the next hooks. Only `DROP`
and `REJECT` are final.

So when something puts `-j ACCEPT` at the top of `filter FORWARD`, the packet skips the rest of
`filter FORWARD`, and then meets `security FORWARD` (priority 50). A `DROP` there still drops it. An
`ACCEPT` in `filter` cannot overrule a `DROP` in `security`; a `DROP` in `filter` cannot be overruled
by anything later.

### `REJECT` versus `DROP`

`DROP` throws a packet away and says nothing. The sender does not know whether the packet was lost,
the server is down, or a firewall ate it. A TCP client waits and sends its SYN again, and again: with
Linux defaults (`net.ipv4.tcp_syn_retries = 6`) about two minutes, unless the program has a shorter
timeout of its own.

`REJECT` throws it away and sends back an error. For IPv4 the default is an ICMP "port unreachable";
`--reject-with` picks another. `icmp-admin-prohibited` is ICMP type 3, code 13: "communication
administratively prohibited", which says exactly what happened. Linux turns it into the error
`EHOSTUNREACH` for the program, and the connection fails at once:

```
$ bash -c 'exec 3<>/dev/tcp/1.1.1.1/80'
bash: connect: No route to host
$ curl -sS --max-time 5 https://pypi.org/simple/
curl: (7) Failed to connect to pypi.org port 443 after 203 ms: Couldn't connect to server
```

For IPv6 the same is `icmp6-adm-prohibited` (ICMPv6 type 1, code 1). `--reject-with tcp-reset` would
answer TCP with a reset instead, which programs report as "connection refused".

Why reject? Because the seal's other job is to be a teacher. A build on a sealed node that reaches for
the internet fails in a second with the name it tried, instead of hanging for two minutes: "REJECT
rather than DROP so failures are immediate and name the host, which turns the firewall into a to-do
list generator" (the decisions).

One limit: the kernel only lets you use `REJECT` in the `filter` table. Try it in `security` and the
rule is refused:

```
$ iptables -t security -A OUTPUT -j REJECT
iptables v1.8.10 (nf_tables):  RULE_APPEND failed (Invalid argument): rule in chain OUTPUT
```

So a backstop in `security` can only `DROP`.

### Connection tracking

A firewall that blocks outgoing packets must still let out the *replies* to connections that came
in, or nobody could ssh to the server. That needs memory: which packets belong to which connection.
The kernel's **connection tracker** (conntrack) keeps it. At priority -200 in `PREROUTING` and
`OUTPUT` it looks at every packet and gives it a **state**:

| state | meaning |
|---|---|
| `NEW` | the first packet of a connection |
| `ESTABLISHED` | part of a connection that has seen packets both ways |
| `RELATED` | a new connection that belongs to an existing one: an ICMP error about it, an FTP data channel |
| `INVALID` | belongs to nothing the tracker understands |

`-m conntrack --ctstate ESTABLISHED,RELATED` matches the second and third. In an outbound chain it
means "replies to anything, and errors about it". Your ssh session's packets leave through `OUTPUT`
as `ESTABLISHED`, because the connection was opened by the laptop. You can read the table in
`/proc/net/nf_conntrack`.

One consequence is easy to miss: a connection that was already open when the rules went in is
`ESTABLISHED`, and stays allowed. A seal stops new connections, not ones in progress.

### The owner match

`-m owner --uid-owner USER` matches packets by the user that sent them. It works by looking at the
**socket** the packet came from, so it only makes sense for packets generated on this machine. The
man page: "This match is only valid in the OUTPUT and POSTROUTING chains. Forwarded packets do not
have any socket associated with them."

The kernel enforces this when you add the rule, and not only for the built-in chain you name: a
user-defined chain inherits the hooks of every chain that jumps to it. Put an owner rule in a chain
that `FORWARD` jumps to, and it is refused:

```
$ iptables -N O; iptables -A FORWARD -j O
$ iptables -A O -m owner --uid-owner 0 -j RETURN
iptables v1.8.10 (nf_tables):  RULE_APPEND failed (Invalid argument): rule in chain O
```

The same rule in a chain only `OUTPUT` jumps to is accepted.

### Chains other software edits

You are rarely alone in the firewall. Docker adds chains and rules to `filter FORWARD` and `nat`
when it starts, so containers can reach the outside and published ports work. k3s's components do the
same: flannel (the pod network), kube-proxy (service addresses) and kube-router (network policies)
each insert rules at the **top** of `filter FORWARD` when they start, and some of them are `ACCEPT`.
Whoever inserted last is first.

Docker offers one fixed point: the chain **`DOCKER-USER`** in `filter`. Docker jumps to it from
`FORWARD` ahead of its own rules, and never changes what is in it, so rules you put there are
consulted before Docker's own `ACCEPT`s ("Packet filtering and firewalls" in Docker's docs). k3s has
no such chain.

The lesson took Outpost two leaks to learn, and it generalises: in a chain that other software edits,
you cannot rely on the order of rules. You can only rely on a hook that nobody else uses. Nobody else
uses `security`.

### IPv6

IPv6 has its own tables, written with `ip6tables`. An IPv4 rule says nothing about IPv6 packets. A
machine with IPv6 connectivity and IPv4 rules only is open over IPv6. A seal must cover both, or
make sure IPv6 has nowhere to go.

## Where it is in the code

### The module

[`egress.py`](../../outpost/egress.py) writes one script and one systemd unit to each server, and runs
the script. Its docstring is the summary of this chapter:

```
One chain, OUTPOST, built twice. In the `filter` table it ends in REJECT and is hooked into OUTPUT
(the server itself), FORWARD (everything the server routes: Docker containers, k3s pods) and DOCKER-USER,
so a connection fails instantly and a build that tries to reach PyPI tells you within a second.
In the `security` table, which the kernel consults after `filter`, it ends in DROP and is hooked into
OUTPUT and FORWARD again.
```

The public functions are small:

```python
def install_seal(host: Host, gitea_ip: str, allow: list[str], proxy_user: str | None = None) -> None:
    ...
    host.write(SCRIPT_PATH, seal_script(gitea_ip, allow, proxy_user), mode="0755")
    host.write(UNIT_PATH, UNIT)
    host.run(ENABLE_AT_BOOT, raise_on_failure=True)
    if not proxy_user:
        host.run(REMOVE_PROXY_EXCEPTION_IF_ANY, raise_on_failure=True)
```

and `seal_host`, `open_host` and `seal_status` run `/usr/local/sbin/outpost-egress seal|open|status`.
Every node gets the seal in step 5 of its setup ([`infra/node/seal.py`](../../outpost/infra/node/seal.py)),
*before* CoreDNS, Docker, k3s and the runner are installed: those come from Gitea, so the setup
succeeding is itself proof that the node needs nothing else. The Gitea server is sealed as the last
step of `outpost gitea setup`.

### The script, line by line

This is the script `seal_script("172.31.252.10", [])` writes for a lab node of the `dev`
infrastructure. After the header comments:

```bash
set -e
GITEA_IP="172.31.252.10"
ALLOW="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16"
LOG=/var/log/outpost-egress.log
CHAIN=OUTPOST
TOOLS=iptables
command -v ip6tables >/dev/null 2>&1 && TOOLS="iptables ip6tables"
IPV6_CONF=/proc/sys/net/ipv6/conf
```

`set -e`: stop at the first failing command. `ALLOW` is `PRIVATE_NETS` followed by the
infrastructure's `allow:` list, the addresses of its nodes (when it has more than one) and the egress
proxy's address (when it has its own server), with repeats removed (chapter 06). `TOOLS` is
IPv4 always, plus IPv6 when `ip6tables` exists. `IPV6_CONF` is where the kernel keeps a folder per
interface with its IPv6 settings; the script reads it below to tell whether IPv6 is on.

```bash
log() { echo "$(date -Is) ${SUDO_USER:-root} $*" >> "$LOG"; }
```

One line per seal and open, with the time, who, and the reason. `outpost egress dev open --reason
"debugging"` ends up there.

Then the chain, built the same way four times (two tables, two IP versions):

```bash
build_chain() {  # <iptables|ip6tables> <table> <REJECT|DROP>
  local ipt=$1 t=$2 last=$3
  $ipt -t $t -N $CHAIN 2>/dev/null || true
  $ipt -t $t -F $CHAIN
```

Create `OUTPOST` (or, if it exists, ignore the error), then flush it. Building from empty every time
makes the script idempotent: running it twice gives the same rules, never duplicates.

```bash
  $ipt -t $t -A $CHAIN -o lo -j RETURN
  $ipt -t $t -A $CHAIN -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
```

Allowed one: anything leaving by the loopback interface, the machine talking to itself. Allowed two:
replies and related errors. This is what keeps ssh logins, Gitea serving HTTPS, Swarm and k3s
sessions working, because all of those are connections that came *in*.

```bash
  if [ $ipt = iptables ]; then
    $ipt -t $t -A $CHAIN -p udp --dport 53 -j RETURN
    $ipt -t $t -A $CHAIN -p tcp --dport 53 -j RETURN
```

DNS, to any address, UDP and TCP ([chapter 07](07-dns.md)). Any address, because the node's resolver
may be anywhere. This is also the seal's known hole: DNS can carry data out.

```bash
    $ipt -t $t -A $CHAIN -d "$GITEA_IP" -j RETURN
    for net in $ALLOW; do $ipt -t $t -A $CHAIN -d "$net" -j RETURN; done
```

Gitea, every port. Then each allowed address or network. For a forwarded packet `-d` is the original
destination: the container's address is rewritten to the node's only later, in `POSTROUTING`.

```bash
    if [ $last = REJECT ]; then $ipt -t $t -A $CHAIN -j REJECT --reject-with icmp-admin-prohibited; else $ipt -t $t -A $CHAIN -j DROP; fi
```

Everything else: `REJECT` in `filter`, `DROP` in `security` (where `REJECT` is not allowed).

```bash
  else
    $ipt -t $t -A $CHAIN -d fe80::/10 -j RETURN
    if [ $last = REJECT ]; then $ipt -t $t -A $CHAIN -j REJECT --reject-with icmp6-adm-prohibited; else $ipt -t $t -A $CHAIN -j DROP; fi
  fi
}
```

The IPv6 chain is stricter: loopback, replies, link-local (`fe80::/10`, which IPv6 needs to find its
neighbours and routers), and nothing else. No DNS and no Gitea over IPv6; Gitea is reached over IPv4.

```bash
hook() { $1 -t $2 -C "$3" -j $CHAIN 2>/dev/null || $1 -t $2 -I "$3" 1 -j $CHAIN; }
unhook() { while $1 -t $2 -C "$3" -j $CHAIN 2>/dev/null; do $1 -t $2 -D "$3" -j $CHAIN; done; }
```

`hook`: if the jump to `OUTPOST` is already in the chain (`-C`), do nothing; else insert it at
position 1. `unhook`: delete the jump as long as one exists. Both are safe to run again. Note what
`hook` does *not* do: if Docker or k3s have since inserted rules above the jump, a second `seal`
leaves the jump where it is. With the `security` copy, its place in `filter` no longer matters.

```bash
output_hooked() { $1 -t $2 -C OUTPUT -j $CHAIN 2>/dev/null; }

ipv6_left_open() {  # IPv6 is on (on an interface other than lo) and there is no ip6tables to seal it
  [ "$TOOLS" = iptables ] || return 1
  local f
  for f in $IPV6_CONF/*/disable_ipv6; do
    case $f in */lo/*) continue ;; esac
    if [ -e "$f" ] && [ "$(cat "$f")" = 0 ]; then return 0; fi
  done
  return 1
}

sealed_everywhere() {  # every hook "seal" puts in is there, and IPv6 is sealed or off
  local ipt t
  for ipt in $TOOLS; do
    for t in filter security; do
      output_hooked $ipt $t && $ipt -t $t -C FORWARD -j $CHAIN 2>/dev/null || return 1
    done
  done
  ! ipv6_left_open
}

hooked_anywhere() {  # any hook "seal" puts in is there, for either protocol: the seal is not off
  local ipt t
  for ipt in $TOOLS; do
    for t in filter security; do
      output_hooked $ipt $t && return 0
      $ipt -t $t -C FORWARD -j $CHAIN 2>/dev/null && return 0
    done
    $ipt -t filter -C DOCKER-USER -j $CHAIN 2>/dev/null && return 0
  done
  return 1
}
```

Four questions the rest of the script asks. `output_hooked`: does `OUTPUT` jump to the chain, in one
table? `ipv6_left_open`: is IPv6 on, with no `ip6tables` to seal it? An interface has IPv6 on when
its `disable_ipv6` is 0; `lo` does not count (it never leaves the machine), and `all` and `default`
(what new interfaces such as Docker's bridges get) do. A kernel without IPv6 has no such files, the
glob matches nothing, and `[ -e "$f" ]` skips the pattern itself. `sealed_everywhere`: is every hook
`seal` puts in there, in both tables, for every protocol, with IPv6 not left open? `hooked_anywhere`:
is any of those hooks there at all? Only when none is does `status` say `open`.

```bash
case "${1:-status}" in
  seal)
    for ipt in $TOOLS; do
      build_chain $ipt filter REJECT
      build_chain $ipt security DROP
      $ipt -N DOCKER-USER 2>/dev/null || true
      hook $ipt filter OUTPUT; hook $ipt filter FORWARD; hook $ipt filter DOCKER-USER
      hook $ipt security OUTPUT; hook $ipt security FORWARD
    done
    if ipv6_left_open; then  # after the IPv4 rules: a refusal never leaves the host less sealed
      log "seal ${*:2}: IPv4 sealed; IPv6 is on but ip6tables is missing, so IPv6 is not"
      echo "IPv6 is on but ip6tables is missing, so IPv6 traffic is not sealed. Install ip6tables (part of the iptables package on Debian, Ubuntu and the RHEL family), or turn IPv6 off (net.ipv6.conf.all.disable_ipv6=1 and net.ipv6.conf.default.disable_ipv6=1), then seal again." >&2
      exit 1
    fi
    log "seal ${*:2}"
    echo "sealed"
    ;;
```

Seal: build both copies, then hook them. `DOCKER-USER` is created if Docker has not made it yet, so
the jump is in place before Docker's first start; Docker keeps what it finds there. On a re-seal,
note the order: the `filter` chain is flushed and rebuilt while the `security` copy, still complete,
holds the line, and the other way round.

Then the IPv6 question. On a server with IPv6 on and no `ip6tables`, the script used to stop here and
say `sealed` with IPv6 wide open. Now it refuses, but only *after* the IPv4 rules are in: under
`set -e` and at boot, a refusal must never leave the host less sealed than going on would. The exit
status 1 fails the setup step that ran it, and the boot unit shows as failed.

The hooks, as a picture:

```mermaid
flowchart LR
    subgraph OUT["a process on the node: OUTPUT hook"]
        O1["filter OUTPUT<br/>→ OUTPOST (… REJECT)"] --> O2["security OUTPUT<br/>→ OUTPOST (… DROP)"]
    end
    subgraph FWD["a container or pod: FORWARD hook"]
        F0["filter FORWARD<br/>Docker, flannel, kube-router rules,<br/>→ OUTPOST, → DOCKER-USER → OUTPOST<br/>(order not guaranteed)"] --> F2["security FORWARD<br/>→ OUTPOST (… DROP)"]
    end
    O2 --> W([wire])
    F2 --> W
```

```bash
  open)
    for ipt in $TOOLS; do
      unhook $ipt filter OUTPUT; unhook $ipt filter FORWARD; unhook $ipt filter DOCKER-USER
      unhook $ipt security OUTPUT; unhook $ipt security FORWARD
    done
    log "open ${*:2}"
    echo "open"
    ;;
  status)
    if sealed_everywhere; then echo "sealed"
    elif hooked_anywhere; then echo "partly sealed"
    else echo "open"; fi
    ;;
```

Open removes the jumps; the chains stay, unused. Status has three answers: `sealed` only when every
hook is there, `open` only when no hook is left anywhere (`hooked_anywhere`: `OUTPUT`, `FORWARD` or
`DOCKER-USER`, either table, IPv4 or IPv6), and `partly sealed` for anything in between: a single
IPv6 hook left behind is not "open". Report and dashboard read anything that does not start with `sealed` as not
sealed.

### At every boot

The rules live in kernel memory and vanish at reboot. `UNIT` in `egress.py` puts them back:

```
[Unit]
Description=Outpost egress seal (block outbound internet at boot)
DefaultDependencies=no
Wants=network-pre.target local-fs.target systemd-modules-load.service
After=local-fs.target systemd-modules-load.service
After=cloud-init-local.service firewalld.service ufw.service netfilter-persistent.service iptables.service ip6tables.service nftables.service
Before=network-pre.target shutdown.target
Before=docker.service k3s.service k3s-agent.service
Conflicts=shutdown.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/outpost-egress seal boot
RemainAfterExit=yes
```

`Before=network-pre.target`: the seal is in place before any network interface is configured, so no
process can connect out first ([chapter 03](03-systemd.md) explains each line, copied from Debian's
`netfilter-persistent.service`). `After=` the other firewall loaders, because one of them may flush
every rule. Docker and k3s come later still and insert their rules above the seal's in
`filter FORWARD`, which is exactly the situation the `security` copy exists for.

### The one exception: the proxy host

On the server that runs the egress proxy ([chapter 09](09-http-and-proxies.md)), tinyproxy itself
must reach the internet. That exception is the owner match, for one user, two ports. It cannot go
into `OUTPOST`, because `FORWARD` and `DOCKER-USER` jump to `OUTPOST`, and the kernel refuses an
owner match there. So `_proxy_host_parts` adds a second chain, `OUTPOST-OUT`, that only `OUTPUT`
jumps to:

```bash
build_out_chain() {  # <iptables|ip6tables> <table>: hooked into OUTPUT only
  local ipt=$1 t=$2
  $ipt -t $t -N $OUT_CHAIN 2>/dev/null || true
  $ipt -t $t -F $OUT_CHAIN
  # Only for IPv4 and only when the user exists: a rule naming a missing user fails, and with `set -e`
  # a failed rule at boot would leave the host unsealed.
  if [ $ipt = iptables ] && id -u "$PROXY_USER" >/dev/null 2>&1; then
    $ipt -t $t -A $OUT_CHAIN -m owner --uid-owner "$PROXY_USER" -p tcp --dport 443 -j RETURN
    $ipt -t $t -A $OUT_CHAIN -m owner --uid-owner "$PROXY_USER" -p tcp --dport 80 -j RETURN
  fi
  $ipt -t $t -A $OUT_CHAIN -j $CHAIN
}
```

The proxy user's packets to TCP 443 and 80 `RETURN` before `OUTPOST` is ever consulted. Everything
else falls through to `-j OUTPOST`, the usual chain. `OUTPUT` then jumps to `OUTPOST-OUT` instead of
`OUTPOST` (`hook $ipt filter OUTPUT $OUT_CHAIN`), in both tables, and a direct `OUTPUT -> OUTPOST`
jump left from before is removed, because it would come first and reject the proxy's packets.
Containers on the proxy host are forwarded, have no owner, and get no exception.

Look at the comment about `set -e`: an `iptables` rule naming a user that does not exist fails, and a
failing command stops the script. At boot that would mean "no seal at all". A security tool has to
think about how it fails as much as how it works.

When a server stops being the proxy host, `REMOVE_PROXY_EXCEPTION_IF_ANY` runs `DROP_OUT_CHAIN`. It
first inserts the direct `OUTPUT -> OUTPOST` jump, then removes the `OUTPOST-OUT` jump and chain, "so
there is no moment without a seal".

### Proving it

[`infra/verify.py`](../../outpost/infra/verify.py) has the seal's verifications:

```python
        ("egress sealed", 'test "$(/usr/local/sbin/outpost-egress status)" = sealed'),
        ("public internet rejected", "! curl --noproxy '*' -sS --max-time 5 https://pypi.org/simple/ >/dev/null 2>&1"),
        ("egress seal survives reboot", "systemctl is-enabled outpost-egress.service"),
        (
            "routed traffic sealed too (containers, pods)",
            "iptables -C FORWARD -j OUTPOST && iptables -t security -C FORWARD -j OUTPOST",
        ),
        # ipv6_left_open came with the seal that starts before the network (design/changes/0004)
        ("egress script is the current one", f"grep -q ipv6_left_open {egress.SCRIPT_PATH}"),
        (
            "egress seal starts before the network",
            output_contains("systemctl show -p Before --value outpost-egress.service", "network-pre.target"),
        ),
        ("ipv6 sealed too", IPV6_SEALED_OR_OFF),
```

`--noproxy '*'` makes curl ignore any proxy variables, so the check measures the direct path even on a
node with an egress proxy. "egress script is the current one" greps for `ipv6_left_open`, a line only
the current script has, so a server still running an older one fails until setup runs again; "egress
seal starts before the network" asks systemd for the unit it loaded. "ipv6 sealed too" checks the
kernel's IPv6 rules, or, without `ip6tables`, that IPv6 is off, independently of what the script
says. `IPV6_SEALED_OR_OFF` is that command. On the proxy host,
[`infra/proxy/verify.py`](../../outpost/infra/proxy/verify.py) adds "proxy exception only for its own
user": the owner rule for port 443 exists in both tables, and `OUTPOST-OUT` in `filter` has exactly
two `RETURN`s.

What the seal does not do is in [the seal's architecture page](../architecture/egress.md): it does
not touch inbound traffic, it does not inspect content, and root on the node can remove it (the log
then shows it).

## Try it

On the lab, after `outpost infra setup dev` (and `outpost infra setup k8s` for the k3s part):

```
ssh -F lab/ssh_config lab-node-1
iptables -S OUTPOST                      # the filter copy, ending in REJECT
iptables -t security -S OUTPOST          # the security copy, ending in DROP
iptables -S OUTPUT; iptables -S FORWARD | head; iptables -S DOCKER-USER
ip6tables -S OUTPOST
```

Watch a rejection, with the counters:

```
iptables -L OUTPOST -v -n                # note the REJECT line's packet count
curl -sS --max-time 5 https://pypi.org/simple/ -o /dev/null      # fails in well under a second
bash -c 'exec 3<>/dev/tcp/1.1.1.1/80'   # bash says: No route to host
iptables -L OUTPOST -v -n                # the REJECT counter went up
curl -sS --max-time 5 https://gitea.lab/api/v1/version          # Gitea: fine
```

A container, through `FORWARD`:

```
docker run --rm gitea.lab/pkgs/library/alpine:3.20 wget -q -T 5 -O /dev/null https://pypi.org/simple/
```

See the backstop work on its own. Put an `ACCEPT` at the top of `filter OUTPUT`, as another program
might, and try again: `filter` now lets the packet through, `security` drops it, and curl times out
instead of failing at once. Then take it out.

```
iptables -I OUTPUT 1 -j ACCEPT
curl -sS --max-time 5 https://pypi.org/simple/ -o /dev/null      # times out after 5 s
iptables -D OUTPUT 1
```

Connections in the tracker:

```
grep -c . /proc/net/nf_conntrack
grep 'dport=22 ' /proc/net/nf_conntrack | head -2               # your ssh session
```

Open and seal from the laptop, and read the log:

```
outpost egress dev open --reason "chapter 08"
outpost egress dev status
outpost egress dev seal --reason "chapter 08"
ssh -F lab/ssh_config lab-node-1 cat /var/log/outpost-egress.log
```

On the k3s node, look at who is above whom in `filter FORWARD`, and prove a pod is still sealed:

```
ssh -F lab/ssh_config lab-k3s
iptables -S FORWARD | head -8
iptables -t security -S FORWARD
outpost check hello-k3s --infra k8s       # from the laptop: runs a pod that must print SEALED
```

## What went wrong here

From [design/decisions.md](../../design/decisions.md): the first three are in "What we learned", the
last is the decision "A host process, not a container".

**k3s pods could reach the internet while the host could not.** The first seal hooked only `OUTPUT`
(the host) and `DOCKER-USER` (Docker's hook). A pod's traffic is *routed*: it passes `FORWARD`, where
flannel accepts it, and never touches `OUTPUT` or `DOCKER-USER`. No host-level check could see it; the
demo page's live probe, running in a pod, did. Fix one: hook `FORWARD` too. Lesson: every runtime
needs an egress test from inside it.

**Being first in `FORWARD` cannot be promised.** With the `FORWARD` hook, a fresh node still leaked.
k3s starts after the seal, and kube-router, kube-proxy and flannel each insert at the top of the chain,
kube-router with a rule that accepts all policy-compliant pod traffic, which with no policies is all
of it. The lab had passed only because it was re-sealed with k3s already running. Fix two: the same chain
again in the `security` table, which the kernel evaluates after `filter` and which nothing else
writes to. `REJECT` is not allowed there, so it drops.
Lesson: never rely on rule order in a chain other software edits; use a hook it does not use.

**A 1-second readiness probe against a health check that measures the internet.** Fix two changed
*how* pods fail: a pod's packet now gets past `filter` and is dropped by `security`, silently, so its
connection attempt waits out its timeout instead of failing at once. The demo's `/healthz` probes the
internet, took two seconds, and Kubernetes' one-second readiness probe marked every pod unready. Fix:
`timeoutSeconds: 5`. Lesson: when you change how something fails, check who was timing the failure.

**`sealed`, with IPv6 open.** `TOOLS` added `ip6tables` only when the program was there, and
`status` asked one IPv4 hook. On a server with IPv6 on and no `ip6tables`, both said `sealed`, and so
did the report. Nothing was wrong with the rules that were written; the hole was in what was *not*
written, and in a status that checked less than the seal promised. The fix is in
[change 0004](../../design/changes/0004-seal-at-boot-and-ipv6.md). Lesson: a status must check every
part of the promise, and a tool that is missing is a failure, not a smaller job.

**The owner match in the wrong chain.** The egress proxy needed one exception for its own user. The
natural place, a rule in `OUTPOST`, is refused by the kernel with "Invalid argument", because
`FORWARD` jumps to `OUTPOST` and forwarded packets have no owner. Hence `OUTPOST-OUT`, hooked from
`OUTPUT` only. It is also why the proxy runs as a host process, not a container: a container's packets
are forwarded, and its exception would have to be by source address, in the very chain Docker and k3s
edit ("A host process, not a container" in the decisions).

## Exercises

1. **Which rule let it through?** On `lab-node-1`, zero the counters (`iptables -Z OUTPOST`), run
   `curl -sS https://gitea.lab/api/v1/version`, `getent ahostsv4 pypi.org` and a curl to pypi.org,
   and read `iptables -L OUTPOST -v -n`. Explain every counter that is not zero.
2. **An open connection survives.** On a node with the seal open, start a slow download that keeps a
   connection open, seal from the laptop, and watch whether the download finishes. Explain it with
   conntrack. Is that a problem for a seal that is only ever applied at setup and at boot?
3. **Status that sees everything.** `outpost-egress status` once checked one hook; read
   `sealed_everywhere` and [change 0004](../../design/changes/0004-seal-at-boot-and-ipv6.md) for how it
   was fixed. It still does not look at `DOCKER-USER`. Why is that safe, given which chain jumps to
   `DOCKER-USER`? Remove only the `DOCKER-USER` hook on a lab node, read `outpost egress dev status`,
   then start a container and try to reach pypi.org from it.
4. **No `ip6tables`.** Run the tests in [`tests/test_egress.py`](../../tests/test_egress.py) and read
   how they fake `ip6tables` being missing and IPv6 being on. Then think of a server where IPv6 is off
   at setup and turned on later (a cloud adding IPv6 to the network): which verification notices, and
   when? What would a seal that also ran at every network change need?
5. **Try the backstop on k3s.** On `lab-k3s`, remove only the `security` hook
   (`iptables -t security -D FORWARD -j OUTPOST`), and run `outpost check hello-k3s --infra k8s`. Does
   the pod print `LEAK` or `SEALED`? Read `iptables -S FORWARD` to explain why. Then put the seal back
   with `outpost egress k8s seal`.
6. **Reject in the backstop.** Try `iptables -t security -A OUTPOST -j REJECT` on a lab node and read
   the error. Then find, in the kernel source or the nftables wiki, which tables `REJECT` is
   registered for.

## Further reading

- `man 8 iptables` (tables, chains, targets): https://man7.org/linux/man-pages/man8/iptables.8.html
- `man 8 iptables-extensions` (`conntrack`, `owner`, `REJECT`): https://man7.org/linux/man-pages/man8/iptables-extensions.8.html
- The netfilter project's documentation: https://www.netfilter.org/documentation/
- Netfilter hooks and priorities, on the nftables wiki: https://wiki.nftables.org/wiki-nftables/index.php/Netfilter_hooks
- The priorities in the kernel source: https://github.com/torvalds/linux/blob/master/include/uapi/linux/netfilter_ipv4.h
- Docker, packet filtering and firewalls (`DOCKER-USER`): https://docs.docker.com/engine/network/packet-filtering-firewalls/
- RFC 792 (ICMP) and RFC 1812 section 5.2.7.1 (code 13, administratively prohibited):
  https://www.rfc-editor.org/rfc/rfc792 and https://www.rfc-editor.org/rfc/rfc1812
- RFC 4443 (ICMPv6): https://www.rfc-editor.org/rfc/rfc4443
- Outpost's own pages: [the seal](../architecture/egress.md) and [named exceptions](../architecture/proxy.md)
- Previous: [07 · DNS](07-dns.md). Next: [09 · HTTP, tunnels and proxies](09-http-and-proxies.md)
