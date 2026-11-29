# 03 · systemd: services and the boot

## What you will learn

- What systemd is, and what a **unit** is
- Where unit files live, and the three sections of a service unit
- Service types: `simple` and `oneshot`, `RemainAfterExit`, `Restart=`
- The difference between *dependencies* (`Wants=`, `Requires=`) and *ordering* (`Before=`, `After=`)
- Targets, `network.target` and `network-online.target`
- `enable`, `start`, `restart`, `daemon-reload`, `mask`, and why `enable --now` is not a restart
- `ExecStartPre=` and its `+` prefix
- Reading the journal with `journalctl`

## Why Outpost needs it

Outpost puts long-running programs on servers: Gitea, CoreDNS, Docker, the Actions runner, the egress
proxy. Each must start at boot, restart when it crashes, and log somewhere you can read. And some
things are not programs at all but *facts* that must be true from the first second after boot: the
seal must be on before Docker starts, and the Gitea name must be in `/etc/hosts` before anything looks
it up. Firewall rules and `/etc/hosts` edits do not survive a reboot by themselves.

On every distribution Outpost supports as a server (Debian, Ubuntu and the RHEL family; not Alpine,
see below), the program that does all of this is systemd. Outpost writes seven unit files of its own,
and the order between them is part of what the seal guarantees.

## The idea

### PID 1 and units

When the kernel has booted, it starts one program, with process ID 1, and that program starts
everything else. On nearly all Linux distributions today PID 1 is **systemd** (Alpine is the
well-known exception: it uses OpenRC, which is why Outpost does not run on Alpine servers). systemd
starts services, stops them, restarts them, tracks every process they make, and collects their output.

Everything systemd manages is a **unit**, described by a small text file. The kind of unit is its
file extension:

| unit | what it is | example |
|---|---|---|
| `.service` | a program, or a command to run once | `gitea.service` |
| `.target` | a named group of units, a point in the boot | `multi-user.target` |
| `.socket`, `.timer`, `.mount` | start on a connection, on a schedule; a mounted filesystem | |

### Where unit files live

- `/lib/systemd/system/` (or `/usr/lib/systemd/system/`): units installed by packages. Do not edit them.
- `/etc/systemd/system/`: units written by the administrator. A file here wins over one with the same
  name from a package. This is where Outpost writes its units.
- `/etc/systemd/system/<unit>.d/*.conf`: **drop-ins**, small files that change single settings of a
  unit without replacing it.

systemd reads unit files into memory. After you write or change one, run `systemctl daemon-reload`, or
systemd keeps using the old text.

### A service unit

Here is a service unit, a shortened copy of Outpost's CoreDNS unit (`DNS_UNIT` in
[`infra/node/dns.py`](../../outpost/infra/node/dns.py)):

```
[Unit]
Description=Outpost node DNS
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/coredns -conf /etc/outpost/Corefile
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
```

- `[Unit]`: what it is, and how it relates to other units.
- `[Service]`: how to run it. `ExecStart=` is the command; it is not run through a shell, so pipes and
  `&&` do not work in it unless you write `/bin/sh -c '...'`. `Restart=always` starts it again whenever
  it exits, after `RestartSec=` seconds.
- `[Install]`: what `systemctl enable` should do. `WantedBy=multi-user.target` means "when enabled,
  start me whenever `multi-user.target` is started", which is at every normal boot.

### Service types

`Type=` tells systemd when a service counts as started:

- `simple` (the default): as soon as the program is running. The program is the service; when it
  exits, the service has stopped. Daemons like Gitea and CoreDNS are this type.
- `oneshot`: the command runs to the end, and the service counts as started only *after* it has exited
  with 0. Units ordered after it wait for it to finish. This is for setup steps: "load these firewall
  rules", "fix this file".

A `oneshot` service goes back to "inactive" when its command ends, which looks like "not running".
`RemainAfterExit=yes` keeps it "active" after the command has succeeded. That makes `systemctl status`
read correctly ("active (exited)"), and it means a second `systemctl start` does nothing, because the
unit is already active.

### Dependencies are not ordering

This is the part most people get wrong. systemd has two separate kinds of relation:

- **Dependencies** say *whether* another unit is started. `Wants=b` starts `b` too, and does not care
  if it fails. `Requires=b` starts `b` too; if `b` fails to start (and this unit is `After=b`), this
  one is not started, and if `b` is stopped or restarted on purpose, this one is too. (A `b` whose
  process just exits does not stop this one; that is what `BindsTo=` is for.)
- **Ordering** says *when*. `After=b` means: if both are being started, start this one only after `b`
  has finished starting. `Before=b` is the same from the other side.

They are independent. `Wants=` without `After=` starts both at the same time. `After=` without any
dependency starts nothing: it only orders units that something else already starts. So
`Before=docker.service` in a unit means "if Docker is starting in the same boot, I go first", and it is
harmless on a server that has no Docker at all.

By default systemd starts as much as possible in parallel. Ordering is the only thing that holds a unit
back.

### Targets, and the network

A **target** is a unit that does nothing itself; it groups others and marks a point in the boot.
`multi-user.target` is "the system is fully up, without a graphical login". Two network targets are
easy to mix up:

- `network.target`: the network *management* has been started. It does not mean any interface has an
  address yet. Ordering `After=network.target` mostly matters at shutdown: your service is stopped
  before the network is.
- `network-online.target`: the network is configured and up, as judged by a "wait online" service.
  Use `Wants=network-online.target` together with `After=network-online.target` when a service really
  needs to reach something at start.

There is a third, `network-pre.target`, that a unit orders itself *before* when it must run before any
interface is configured, which is what firewall services usually do.

### `enable`, `start` and friends

Starting and enabling are different things:

| command | does |
|---|---|
| `systemctl start x` | start it now. If it is running already, do nothing. |
| `systemctl restart x` | stop it if running, then start it. |
| `systemctl enable x` | follow `[Install]`: make a symlink in `/etc/systemd/system/multi-user.target.wants/`, so it starts at boot. Starts nothing now. |
| `systemctl enable --now x` | `enable`, then `start`. So: also does nothing to a service that is running already. |
| `systemctl mask x` | link the unit to `/dev/null`, so nothing can start it, by hand or as a dependency. |
| `systemctl is-active x`, `is-enabled x` | print the state. `is-active` exits 0 only for "active"; `is-enabled` exits 0 for "enabled" and a few similar states, such as "static". |

`mask` works on package units. It refuses a unit whose file is in `/etc/systemd/system` itself, because
the mask is a file of that name in that folder.

### Before and after the program: `ExecStartPre=`

`ExecStartPre=` runs a command before `ExecStart=`, and a failure stops the start. Each command can have
a prefix. The one Outpost uses is `+`: "run this with full privileges", ignoring `User=` and the
sandboxing options of the unit. So a service can run as an unprivileged user while one preparation
step still runs as root.

### The journal

systemd collects everything a service writes to stdout and stderr, with the time and the unit's name,
in the **journal**. Read it with `journalctl`:

```
journalctl -u gitea                # everything from one unit
journalctl -u gitea -n 20 --no-pager   # the last 20 lines, printed (not paged)
journalctl -b                      # everything since this boot
journalctl -k                      # the kernel's messages (like dmesg)
systemctl status gitea             # the state, and the last few journal lines
```

## Where it is in the code

### The units Outpost writes

| unit | type | file | job |
|---|---|---|---|
| `outpost-hosts` | oneshot | [`hostsfile.py`](../../outpost/hostsfile.py) | put the Gitea name back into `/etc/hosts` |
| `outpost-egress` | oneshot | [`egress.py`](../../outpost/egress.py) | seal at boot |
| `outpost-dns` | simple | [`infra/node/dns.py`](../../outpost/infra/node/dns.py) | CoreDNS for containers |
| `docker` | simple | [`infra/node/docker.py`](../../outpost/infra/node/docker.py) | Docker from static binaries |
| `gitea` | simple | [`gitea/setup/files.py`](../../outpost/gitea/setup/files.py) | Gitea |
| `outpost-runner` | simple | [`infra/runner.py`](../../outpost/infra/runner.py) | the Actions runner |
| `outpost-proxy` | simple | [`infra/proxy/tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py) | the egress proxy |

k3s writes its own units (`k3s`, `k3s-agent`) with its install script.

### The seal at boot

Firewall rules live in kernel memory; after a reboot they are gone. So the seal is re-applied by a
unit, from [`egress.py`](../../outpost/egress.py):

```python
UNIT = f"""[Unit]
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
ExecStart={SCRIPT_PATH} seal boot
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""
```

The `[Unit]` lines are copied from Debian's own firewall loader, `netfilter-persistent.service`, and
each one has a job:

- `DefaultDependencies=no`. A normal service is implicitly `After=basic.target`, which is late: on a
  cloud image, cloud-init's network stage sits before `sysinit.target` and after the network, so the
  seal could never come before the network with the defaults. Without them, the unit says itself what
  it needs: the filesystems (`local-fs.target`: the script and its log are on disk) and the netfilter
  modules (`systemd-modules-load.service`). `/run`, where `iptables` keeps its lock, is mounted by
  systemd before any unit runs.
- `Before=network-pre.target`, and `Wants=` it. `network-pre.target` is a passive target: nothing
  reaches it unless a unit wants it, and the network services (systemd-networkd, NetworkManager,
  ifupdown) are ordered after it. So the seal is in before any interface is configured, and nothing can
  connect out before it.
- `After=` the other firewall loaders and `cloud-init-local.service`. They too run before
  `network-pre.target`; ordering after them keeps what ran before the seal with the old unit running
  before it still. A loader that flushes every rule (firewalld with the iptables backend, or an
  `nftables.conf` that starts with `flush ruleset`) would otherwise remove the seal it ran after. An
  `After=` on a unit that is not installed orders against nothing.
- `Before=shutdown.target` and `Conflicts=shutdown.target`: what the default dependencies would have
  added, so the unit is stopped cleanly at shutdown. There is no `ExecStop`, so stopping it leaves the
  rules in.

`oneshot` is the important word. Because systemd waits for a oneshot command to *finish* before it
starts the units ordered after it, `Before=docker.service` means Docker starts only once the seal is
in place. With `Type=simple` the order would only cover the moment the script was *started*.
`RemainAfterExit=yes` keeps the unit "active" so the state reads true. `seal boot` passes `boot` as the
reason, which the script writes to `/var/log/outpost-egress.log`.

Docker's own unit, written by Outpost, says the same from the other side:

```python
After=network-online.target outpost-egress.service
```

Both directions are allowed and mean the same; saying it in both units keeps the order even if one of
them is replaced. "Seal before installing the runtime" in [decisions.md](../../design/decisions.md) is
the reason: everything a node installs after the seal comes from Gitea, which is the proof the box was
complete.

### Enabling, the way Outpost does it

```python
ENABLE_AT_BOOT = (
    f"systemctl daemon-reload && systemctl enable outpost-egress.service >/dev/null 2>&1 && touch {LOG_PATH}"
)
```

`daemon-reload` first, because the unit file was just written. `enable` only, not `--now`: installing
the seal does not turn it on; `seal_host` does that, separately. And verify proves the boot half with
"egress seal survives reboot", which is `systemctl is-enabled outpost-egress.service`
([`infra/verify.py`](../../outpost/infra/verify.py)).

### Restart, not `enable --now`

From [`infra/node/docker.py`](../../outpost/infra/node/docker.py):

```python
# restart, not `enable --now`: an already running daemon would keep the old binary
RESTART_DOCKER = "systemctl daemon-reload && systemctl enable docker >/dev/null 2>&1; systemctl restart docker"
```

When the binary on disk is replaced, the running process is still the old program in memory. Only a
restart loads the new one. CoreDNS, Gitea, the runner and the proxy are all started the same way, with
`restart`. Gitea is then polled until it answers (below); the others are checked with
`systemctl is-active`, as in `START_DNS`:

```python
START_DNS = (
    "systemctl daemon-reload && systemctl enable outpost-dns >/dev/null 2>&1; "
    "systemctl restart outpost-dns && sleep 1 && systemctl is-active outpost-dns"
)
```

The `;` after `enable` is deliberate: a failing `enable` must not stop the restart. The `sleep 1` gives
a daemon that crashes at once the second it needs to crash, so `is-active` sees it.

### A unit that waits for cloud-init

`outpost-hosts` in [`hostsfile.py`](../../outpost/hostsfile.py) has the longest ordering lines:

```python
After=network.target cloud-init.service cloud-init-network.service
Before=outpost-dns.service docker.service k3s.service k3s-agent.service gitea.service
```

It must run after whatever rewrites `/etc/hosts` at boot and before everything that reads the Gitea
name. In cloud-init that is the module `update_etc_hosts`, which runs in the init stage:
`cloud-init.service`, renamed `cloud-init-network.service` in cloud-init 24.3, so the line names both.
On a server without cloud-init, or with only one of the two names, the others order against nothing,
as explained above.

It used to say `cloud-final.service` too, and that was a cycle. `cloud-final.service` is
`After=multi-user.target`; `outpost-hosts` is `WantedBy=multi-user.target`, and a target is ordered
after the units it wants. So `outpost-hosts` waited for `cloud-final`, which waited for
`multi-user.target`, which waited for `outpost-hosts`. systemd breaks a cycle by deleting one start
job from the boot, and says so only in the journal ("Found ordering cycle"). Chapter [05](05-files-the-system-rewrites.md) is about why this unit exists.

### Masking the package's unit

The egress proxy is the distro's tinyproxy package, which brings its own `tinyproxy.service`. Outpost
runs tinyproxy with its own unit instead, so it first masks the stock one, *before* installing the
package, so that the package's install script cannot start it either
([`infra/proxy/setup.py`](../../outpost/infra/proxy/setup.py)):

```python
    out = host.run(f"systemctl mask {STOCK_UNIT} >/dev/null 2>&1 || true\n" + INSTALL[family], timeout=900)
```

### `ExecStartPre=+`

From `unit()` in [`tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py):

```python
User={USER}
Group={USER}
ExecStartPre=+/bin/sh -c '{LOG_PREP}'
ExecStart={binary} -d -c {CONF_PATH}
```

tinyproxy runs as the user `outpost-proxy`, and opens its log file after it has started as that user.
The package's install script gives the log folder back to the package's own user on every upgrade. So
before each start, `LOG_PREP` (`mkdir`, `chown`, `chmod` of `/var/log/tinyproxy` and its log file) runs as root, thanks
to the `+`, and hands the folder to `outpost-proxy` again. `-d` keeps tinyproxy in the foreground, which
is what a `simple` service must do. The other settings of this unit (`NoNewPrivileges`,
`ProtectSystem`, ...) are in chapter [04](04-users-and-permissions.md).

### When a service does not start

`wait_for_gitea` in [`gitea/service.py`](../../outpost/gitea/service.py) polls Gitea for about 90 seconds,
and when it gives up, it shows the journal:

```python
        "journalctl -u gitea --no-pager -n 20; exit 1"
```

`start_service` for the proxy does the same with `journalctl -u outpost-proxy -n 15 --no-pager`. An
error message that carries the last lines of the journal saves a login.

## Try it

On the lab, after `outpost gitea setup` and `outpost infra setup dev`.

A unit, as systemd sees it (`systemctl cat` prints the file and any drop-ins):

```
ssh -F lab/ssh_config lab-node-1 'systemctl cat outpost-egress; systemctl status outpost-egress --no-pager'
```

Look for "active (exited)": that is `oneshot` with `RemainAfterExit=yes`.

The ordering, as systemd computed it:

```
ssh -F lab/ssh_config lab-node-1 'systemctl show -p After -p Before docker.service'
ssh -F lab/ssh_config lab-node-1 'ls -l /etc/systemd/system/multi-user.target.wants/'
```

The symlinks are what `enable` made.

The journal of one unit, and of this boot:

```
ssh -F lab/ssh_config lab-node-1 'journalctl -u outpost-egress --no-pager; cat /var/log/outpost-egress.log'
ssh -F lab/ssh_config lab-gitea 'journalctl -u gitea -n 5 --no-pager'
```

The reboot test. A lab server is a container with systemd as PID 1, so restarting the container boots
it from scratch: the firewall rules are gone, and the units must bring everything back.

```
docker restart lab-node-1
sleep 10
ssh -F lab/ssh_config lab-node-1 'journalctl -b -u outpost-hosts -u outpost-egress -u outpost-dns -u docker --no-pager | head -30'
outpost infra verify dev
```

The journal shows the order they really started in, and verify should say "all good".

`enable --now` is not a restart. Note the main PID, run it, and see that the PID has not changed:

```
ssh -F lab/ssh_config lab-node-1 'systemctl show -p MainPID --value docker; systemctl enable --now docker; systemctl show -p MainPID --value docker'
```

## What went wrong here

**`systemctl enable --now` does not restart a running daemon.** From
[decisions.md](../../design/decisions.md): the Docker install used it, so bumping the pinned Docker
replaced the binaries on disk while the old daemon kept running. `verify` was happy, because
`docker --version` asks the client, which was new. The fix is the explicit `restart` you saw above, and
a version check against the *server*. Lesson from the record: "verify the server side of everything,
not the client."

**`/etc/hosts` is not yours.** Also from the record. The reboot test came back sealed, with CoreDNS,
Docker and k3s up, and the node unable to resolve the Gitea name: Docker had regenerated `/etc/hosts`.
The line had been written once, by setup. Now it is written by the oneshot unit `outpost-hosts` at
every boot, ordered after cloud-init and before CoreDNS, Docker, k3s and Gitea, and verify checks that
the unit is enabled. Lesson: "anything a node must have at boot needs a unit, not a one-time edit, and
the reboot test belongs in the suite."

**A cycle hides in the journal.** `outpost-hosts` was ordered after `cloud-final.service`, which is
after `multi-user.target`, which wants `outpost-hosts`. On every cloud image that was an ordering cycle,
and systemd deleted a start job to boot at all: maybe `outpost-hosts`, maybe something else. The lab
has no cloud-init, so the tests never saw it. The fix, and how the stage that rewrites `/etc/hosts` was
found, are in [change 0004](../../design/changes/0004-seal-at-boot-and-ipv6.md). Lesson: an `After=`
on a unit you do not own is a promise about *its* ordering too; read its unit file first.

**Ordering is not ownership.** The seal unit is ordered before k3s, and still a fresh k3s node leaked:
k3s starts after the seal, and its networking components insert their own rules at the top of the
firewall chain the seal had hooked. The lab had passed only because it was re-sealed with k3s already
running. `Before=` guaranteed the seal came first; it could not guarantee the seal stayed first. The
fix was in the firewall, not in systemd (chapter [08](08-firewall.md)). Lesson: ordering at boot says
who starts first, nothing about what each one does afterwards.

**The package fights back.** tinyproxy's package hands its log folder back to its own user on every
upgrade, and Outpost's tinyproxy, running as `outpost-proxy`, then could not open its log. The
`ExecStartPre=+` line repairs it before every start, as root, which also covers the next upgrade. See
"A program can be confined by path" in the record, and chapter [04](04-users-and-permissions.md).

## Exercises

1. **`simple` instead of `oneshot`.** Change `Type=oneshot` to `Type=simple` in the seal's `UNIT` in
   [`egress.py`](../../outpost/egress.py), and remove `RemainAfterExit`. What does `Before=docker.service`
   then guarantee? What would `systemctl is-active outpost-egress` print after boot? Undo it, and add an
   assertion to `test_egress_script` in [`tests/test_infra.py`](../../tests/test_infra.py) that keeps
   `Type=oneshot` in the unit.
2. **The first seconds of boot.** The seal unit used to be `After=network.target`, so the network could
   come up before the seal was applied. Read [change 0004](../../design/changes/0004-seal-at-boot-and-ipv6.md)
   and the unit above. Remove `DefaultDependencies=no` in your head: which implicit `After=` comes back,
   and on a Debian cloud image, where `cloud-init-network.service` is `Before=sysinit.target` and
   `After=networking.service`, which chain of units would then form a cycle? Check your answer on a
   lab node with `systemd-analyze verify /etc/systemd/system/outpost-egress.service`.
3. **Find a cycle.** Write, on a lab node, a oneshot unit `a.service` with `After=b.service`, and
   `b.service` with `After=a.service`, both `WantedBy=multi-user.target`. Enable them,
   `docker restart lab-node-1`, and find what systemd did with `journalctl -b | grep -i cycle`. Which
   job did it delete? Then compare the old `outpost-hosts` lines in change 0004 with
   `systemctl cat cloud-final.service` on a cloud image, and draw the chain that made it a cycle.
4. **A unit for a check.** Write, by hand on a lab node, a oneshot unit that runs
   `curl --cacert /etc/outpost/ca.crt -fsS https://gitea.lab/api/v1/version` at boot,
   `After=outpost-hosts.service`. Enable it, `docker restart lab-node-1`, and read its result with
   `journalctl -u`. What happens if you forget `daemon-reload` after editing it?
5. **Restart on failure.** Kill CoreDNS on a lab node
   (`kill $(systemctl show -p MainPID --value outpost-dns)`) and watch `systemctl status outpost-dns`. Which line of `DNS_UNIT` in
   [`infra/node/dns.py`](../../outpost/infra/node/dns.py) brought it back, and after how long?

## Further reading

- `man systemd.unit`: `[Unit]`, `[Install]`, `Wants=`, `Requires=`, `Before=`, `After=`
- `man systemd.service`: `Type=`, `RemainAfterExit=`, `Restart=`, `ExecStartPre=` and its prefixes
- `man systemd.special`: `multi-user.target`, `network.target`, `network-online.target`, `network-pre.target`
- `man systemctl`, `man journalctl`
- [systemd: Running Services After the Network Is Up](https://systemd.io/NETWORK_ONLINE/)
- [The systemd documentation index](https://systemd.io/) and the
  [man pages online](https://www.freedesktop.org/software/systemd/man/latest/)
- [Architecture: the seal, Boot](../architecture/egress.md) and [What a node runs](../architecture/nodes.md)

**Next:** [04 · Users, permissions and confinement](04-users-and-permissions.md)
