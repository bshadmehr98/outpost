# 0004: The seal starts before the network, the names unit has no boot cycle, and IPv6 is never left open

## Status

`implemented, unreleased` (asked for by the maintainer and merged in pull request #4, 2026-11-29).

## Context

The seal ([design §8](../current.md#8-the-seal-and-the-egress-proxy)) is the product: a server
reaches Gitea, DNS and the private networks, and nothing else, and it stays that way after a
reboot (G-4). A review of the boot units and the seal script found three ways in which it does not
quite hold:

1. the seal comes back at boot *after* the network is up, not before;
2. the unit that keeps the Gitea name in `/etc/hosts` forms an ordering cycle on cloud images, and
   systemd breaks a cycle by dropping a job;
3. on a server with IPv6 and no `ip6tables` program, the seal reports `sealed` while IPv6 is open.

Each is a change to what lands on the servers and to the seal, so it is a design change (AGENTS.md
rule 11). They are small and touch the same files, so they share this record.

## 1. The seal starts late at boot

### Problem

[outpost/egress.py](../../outpost/egress.py) `UNIT` said:

```ini
After=network.target
Before=docker.service k3s.service k3s-agent.service
```

`network.target` is reached when the network *services* have started, so the network is up before
the seal is. Anything that starts in that window, and anything that is not ordered against the seal
(sshd, cron, a distro's own update timer, `cloud-config.service` and `cloud-final.service`, which
run `apt-get update` and `runcmd`, a service a user installed), can open a connection to the
internet. The seal comes a moment later; `ESTABLISHED,RELATED` then lets that connection go on.

A failing scenario: a sealed node reboots; `apt-daily.service` or a user's `curl` in `runcmd`
starts after `network-online.target`, which the old unit did not order itself before; on a fast
machine it opens a TCP connection to the internet before `outpost-egress seal boot` ran, and the
reply rule keeps it open after the seal is in.

### Options

1. **Leave it.** The window is short and Docker and k3s are ordered after the seal. But the window
   is real, and a long download that starts in it keeps running.
2. **`Before=network-pre.target` with the default dependencies.** RHEL's `iptables.service` does
   this. It keeps `After=basic.target`, so the seal waits for the whole of `sysinit.target`, and
   on Debian-family cloud images `cloud-init-network.service` is `Before=sysinit.target` and
   `After=networking.service`: that path would need the network before the seal and make a cycle.
3. **The pattern of Debian's `netfilter-persistent.service` (and Ubuntu's `ufw.service`)**:
   `DefaultDependencies=no`, after `local-fs.target` and `systemd-modules-load.service`, before
   `network-pre.target` and `shutdown.target`, `Wants=network-pre.target` so the target is in the
   boot transaction and networkd, NetworkManager and ifupdown wait for it.

### Decision

Option 3, copied from `netfilter-persistent.service`, which has run on Debian and Ubuntu servers
for years:

```ini
[Unit]
Description=Outpost egress seal (block outbound internet at boot)
DefaultDependencies=no
Wants=network-pre.target local-fs.target systemd-modules-load.service
After=local-fs.target systemd-modules-load.service
After=cloud-init-local.service firewalld.service ufw.service netfilter-persistent.service iptables.service ip6tables.service nftables.service
Before=network-pre.target shutdown.target
Before=docker.service k3s.service k3s-agent.service
Conflicts=shutdown.target
```

Two lines are Outpost's own:

- **After the firewall loaders** (`firewalld`, `ufw`, `netfilter-persistent`, `iptables`,
  `ip6tables`, `nftables`). Each is itself `Before=network-pre.target`. Under the old unit the seal
  came after all of them; with option 3 alone the order between them and the seal would be left
  open, and a loader that flushes everything (firewalld with the iptables backend, an
  `nftables.conf` that starts with `flush ruleset`) would remove the seal it ran after. An `After=`
  on a unit that is not installed does nothing.
- **After `cloud-init-local.service`.** cloud-init's local stage runs before `network-pre.target`
  and, on most clouds, reads the instance's metadata over a short-lived DHCP lease (only cloud-init
  itself runs then). Under the old unit it always ran before the seal; cloud-init upstream orders
  it before `firewalld.target` for the same reason. Keeping it first means a sealed server is still
  recognised as the same instance at boot, so cloud-init does not run its per-instance modules again
  (new ssh host keys, among others).

`Before=docker.service k3s.service k3s-agent.service` stays: those units are ordered after
`network-online.target` anyway, but the line says what the seal protects.

What the script needs that early: `/usr/local/sbin` and `/var/log` (`local-fs.target`), `/run`
for the xtables lock (mounted by systemd before any unit), the netfilter modules
(`systemd-modules-load.service`; the kernel loads the rest on demand), `date`, and on the proxy
host `id`, which reads `/etc/passwd`. It reads nothing from the network: the Gitea address and the
allow list are literals in the script.

No cycle: every unit the seal is now after is itself before `network-pre.target` or before
`sysinit.target`, and every unit it is before (`network-pre.target`, `shutdown.target`, Docker, k3s)
comes after the network. A cycle would need a path from one of those back to a firewall loader,
which would already be a cycle without Outpost.

## 2. A boot-order cycle in `outpost-hosts.service`

### Problem

[outpost/hostsfile.py](../../outpost/hostsfile.py) `UNIT` said:

```ini
After=network.target cloud-init.service cloud-final.service
Before=outpost-dns.service docker.service k3s.service k3s-agent.service gitea.service
[Install]
WantedBy=multi-user.target
```

cloud-init's [cloud-final.service](https://github.com/canonical/cloud-init/blob/main/systemd/cloud-final.service)
is `After=multi-user.target`. `WantedBy=multi-user.target` makes `multi-user.target`
`After=outpost-hosts.service` (a target is ordered after what it wants). So on every cloud image:

```text
outpost-hosts -> after cloud-final -> after multi-user.target -> after outpost-hosts
```

and Docker, k3s and Gitea, which `multi-user.target` also wants, join the same loop. systemd logs
"Found ordering cycle" and deletes one start job to break it: `outpost-hosts`, `cloud-final`, or one
of the others. If it is `outpost-hosts`, the Gitea name is not put back after cloud-init rewrote
`/etc/hosts`, and image pulls fail; if it is Docker or Gitea, the service does not start.

Which stage rewrites `/etc/hosts`: the module `update_etc_hosts` is in `cloud_init_modules` in
cloud-init's [cloud.cfg](https://github.com/canonical/cloud-init/blob/main/config/cloud.cfg.tmpl),
the init (network) stage. That stage is `cloud-init.service` up to cloud-init 24.2 and
`cloud-init-network.service` from 24.3. `cloud-config` and `cloud-final` do not touch the file.

### Options

1. **Leave it.** Works on servers without cloud-init, and on cloud images when systemd happens to
   drop a harmless job. A boot that drops the wrong job breaks the system.
2. **Drop `WantedBy=multi-user.target`** and hook the unit into something earlier. More change, and
   the ordering after `cloud-final` would still be wrong.
3. **Order after the stage that rewrites the file, only**: `After=network.target
   cloud-init.service cloud-init-network.service`.

### Decision

Option 3:

```ini
After=network.target cloud-init.service cloud-init-network.service
Before=outpost-dns.service docker.service k3s.service k3s-agent.service gitea.service
```

No cycle: both cloud-init units are before `network-online.target` (and, on Debian and Ubuntu,
before `sysinit.target`), and nothing in the `Before=` list or `multi-user.target` comes before them.
`cloud-final`, which is after `multi-user.target`, is now simply after `outpost-hosts` too.

## 3. No IPv6 seal without `ip6tables`

### Problem

The script set `TOOLS=iptables` and added `ip6tables` only when the program exists. On a server
with IPv6 and without `ip6tables`, `seal` sealed IPv4, printed `sealed` and logged it. `status`
checked only `iptables -C OUTPUT -j OUTPOST`, so it said `sealed` too, and so did the verification
"egress sealed". IPv6 traffic to the internet went out.

A failing scenario: a node with IPv6 on and an image that leaves out `ip6tables` (Alpine and some
minimal images split it into its own package). Setup prints `egress: sealed`, the dashboard and
the report count the node as sealed, and `curl -6 https://pypi.org` works as soon as the node has
an IPv6 route. The verification "public internet rejected" notices only if the node has that route
at the moment it runs; one that arrives later (a router advertisement, a cloud adding IPv6) is open
with nothing saying so.

The same `status` also said `sealed` when only `filter OUTPUT` was hooked: a server whose
`security` hooks or `FORWARD` hooks were gone reported sealed.

### Options

1. **Leave it**, and document that `ip6tables` is required.
2. **Turn IPv6 off** in the script when `ip6tables` is missing (`disable_ipv6=1`). It seals, but it
   changes the server's network behind the user's back, `open` would not restore it, and Docker or
   k3s set up for IPv6 would break.
3. **Refuse to say sealed.** `seal` puts in every IPv4 rule as before, then, when IPv6 is on and
   there is no `ip6tables`, logs it, prints what to do and exits 1. `status` prints `sealed` only
   when every hook `seal` puts in is in place for every protocol that can carry traffic, `open`
   when none of the `OUTPUT` hooks is, and `partly sealed` otherwise. A new verification,
   "ipv6 sealed too", proves the same from the kernel's rules, independently of the script.

### Decision

Option 3. "IPv6 is on" means: some interface other than `lo` (or `all`, or `default`, which new
interfaces get) has `/proc/sys/net/ipv6/conf/<if>/disable_ipv6` equal to 0. A kernel without IPv6
has no such files and counts as off.

```bash
IPV6_CONF=/proc/sys/net/ipv6/conf

ipv6_left_open() {  # IPv6 is on (on an interface other than lo) and there is no ip6tables to seal it
  [ "$TOOLS" = iptables ] || return 1
  local f
  for f in $IPV6_CONF/*/disable_ipv6; do
    case $f in */lo/*) continue ;; esac
    if [ -e "$f" ] && [ "$(cat "$f")" = 0 ]; then return 0; fi
  done
  return 1
}
```

Under `set -e` the failure comes after the IPv4 rules are in, at boot too, so a server is never
less sealed than before: the unit ends `failed` (visible in `systemctl --failed`), IPv4 is sealed,
and Docker and k3s still start in order (they are ordered after the seal, not `Requires=` it).
`outpost gitea setup`, `infra setup` and `proxy setup` stop at the seal step with the script's
message:

```text
IPv6 is on but ip6tables is missing, so IPv6 traffic is not sealed. Install ip6tables (part of the iptables package on Debian, Ubuntu and the RHEL family), or turn IPv6 off (net.ipv6.conf.all.disable_ipv6=1 and net.ipv6.conf.default.disable_ipv6=1), then seal again.
```

`status` requires, for `iptables` and (when present) `ip6tables`, the `OUTPUT` hook (to `OUTPOST`,
or to `OUTPOST-OUT` on the proxy host) and the `FORWARD` hook in both `filter` and `security`. It
does not require `DOCKER-USER`, which `FORWARD` already covers. `partly sealed` does not start with
`sealed`, so the report, the dashboard and the verification "egress sealed" count it as not sealed,
and the dashboard offers to seal it.

## Verifications

Two new node verifications, after "egress script is the current one":

| name | command | passes when |
|---|---|---|
| `egress seal starts before the network` | `output_contains("systemctl show -p Before --value outpost-egress.service", "network-pre.target")` | the loaded unit is the new one |
| `ipv6 sealed too` | with `ip6tables`: `OUTPUT` and `FORWARD` jump to the chain in `filter` and `security`; without it: no interface but `lo` has IPv6 on | |

"egress script is the current one" now greps for `ipv6_left_open`, which only the new script has, so
a server still running the old script fails it and says to run setup again. (The old grep,
`build_chain $ipt security DROP`, still matches the new script, and matched every script since the
`security` copy was added.)

## Consequences

- At boot the seal is in before any network interface is configured. Every process that starts
  later, cloud-init's network, config and final stages included, sees the seal.
- cloud-init's network stage can no longer reach a metadata service at `169.254.169.254` after the
  first boot. On clouds whose datasource is found in the local stage (most of them) that changes
  nothing. A datasource found only in the network stage falls back to its cache when the instance
  check passes; where it does not (the record cannot list every cloud), add `169.254.169.254` to the
  `allow:` of that server in `servers.yml`. The default seal is not widened.
- A server with IPv6 and no `ip6tables` now fails its seal step (setup stops) and its boot unit,
  instead of reporting `sealed`. Before, it was not sealed and said it was.
- `outpost-egress status` has a third answer, `partly sealed`.
- No guarantee is weakened. G-4 is sharpened: the seal is back before the network, not only before
  Docker and k3s. New: **G-28. IPv6 is sealed or off.** A server never reports `sealed` while IPv6
  can carry traffic and has no rules.

### Risks answered

- **The seal**: no traffic can leave that could not before; the window at boot is closed. The seal
  is installed before what it protects, survives a reboot (enabled, `WantedBy=multi-user.target`
  pulls it in), and covers containers and pods as before (FORWARD and DOCKER-USER hooks unchanged).
  The new IPv6 refusal comes after the IPv4 rules, so a failure leaves IPv4 sealed.
- **Idempotence**: `install_seal` writes the script and unit whole, then `daemon-reload` and
  `enable`; a second run writes the same text. `seal` twice is unchanged (`hook` checks with `-C`).
  On a server set up by the previous version, the new script finds the old chains and hooks and
  keeps them.
- **Secrets**: none involved.
- **Air gap**: nothing new is needed on a server. `ip6tables` ships with the iptables package on
  every distro Outpost supports as a node; where it does not, the message says what to do.
- **Compatibility**: `servers.yml`, `state/` and the workspace do not change. `status` gains a value
  that every reader already treats as "not sealed".
- **A smaller option**: for bug 3, only the refusal in `seal`, without the stricter `status`. It
  would leave a server sealed by the old script, or with hooks removed later, reporting `sealed`.
  The stricter `status` is a few lines.

## Migration and compatibility

Servers sealed by an earlier Outpost keep their old script and unit until the next
`outpost gitea setup` (the Gitea server), `outpost infra setup <name>` (its nodes) or
`outpost proxy setup` (the proxy host). `install_seal` rewrites `/usr/local/sbin/outpost-egress`
and `outpost-egress.service`, `keep_names` rewrites `outpost-hosts.service`, both run
`systemctl daemon-reload`, and the seal is applied again with the new script; the new ordering
takes effect at the next boot. Until then, `outpost infra verify` fails "egress script is the
current one" and "egress seal starts before the network" on those nodes, which says what to do.
`outpost egress <target> status` against an old script still answers with the old logic.

No workspace or state file changes.

## Tests

Unit tests (`FakeHost`, and the generated script run by bash with stub `iptables`/`ip6tables`):

- `tests/test_egress.py::test_seal_unit_starts_before_the_network`: the unit's ordering lines.
- `tests/test_egress.py::test_seal_without_ip6tables_fails_when_ipv6_is_on_and_keeps_ipv4_sealed`:
  stub `iptables` only, a fake `/proc/sys/net/ipv6/conf` with `eth0` at 0; `seal` exits 1 with the
  message, and every IPv4 hook went in first.
- `tests/test_egress.py::test_seal_without_ip6tables_is_sealed_when_ipv6_is_off`: the same with
  every interface at 1, or no IPv6 at all; `seal` prints `sealed`.
- `tests/test_egress.py::test_status_needs_every_hook`: `sealed`, `partly sealed` and `open` from
  stub tools that report which hooks exist, plain and on the proxy host.
- `tests/test_infra.py::test_hosts_unit_runs_after_the_stage_that_rewrites_etc_hosts`: the
  `outpost-hosts` unit is after `cloud-init-network.service`, not after `cloud-final.service`.
- `tests/test_egress.py::test_seal_with_ip6tables_seals_ipv6_whatever_its_setting`.
- `tests/test_egress.py::test_ipv6_verification_passes_only_when_ipv6_is_sealed_or_off`: the new
  verification run under bash against the same stubs, plain and on the proxy host, with and
  without `ip6tables`.
- `tests/test_egress.py::test_the_current_script_check_matches_only_the_new_script`: the "current
  script" grep and the boot-order verification.

Integration (run by the maintainer in CI): `test_10_reboot_keeps_the_seal_and_the_apps` covers the
reboot; the lab's containers have `ip6tables`, so the refusal path is unit-tested only.
