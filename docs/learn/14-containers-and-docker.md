# 14 · Containers and Docker

## What you will learn

- What a container really is: an ordinary Linux process, with namespaces, cgroups and its own root filesystem
- How an image's layers become that root filesystem
- Who does what in Docker: the `docker` client, `dockerd`, containerd and runc
- How Docker connects containers to the network, and the iptables rules it adds, `DOCKER-USER` among them
- How a container resolves names, and why it cannot read the node's `/etc/hosts`
- How Docker trusts a private registry (`certs.d`), and where proxy settings go (client or daemon)
- Multi-stage builds and `COPY --from`, the trick behind Outpost's config image
- How Outpost installs Docker from static binaries, and how the lab runs systemd inside containers

## Why Outpost needs it

Two of the three infrastructure types, `compose` and `swarm`, run your workloads in Docker. So Outpost
must install Docker on a node that has no internet, from files in Gitea. It must make every container
and every `docker build` use Gitea and nothing else. And it must make sure the seal still holds for
traffic that comes out of a container, which is not traffic of the node itself.

Docker is also on the laptop: `outpost fetch` resolves apt, apk and rpm packages inside throwaway
containers, and `outpost lab up` builds the whole test system out of containers that pretend to be
servers. So containers appear three times in this project: as the workload, as a tool, and as the
test rig.

## The idea

### A container is a process

There is no "container" object in the Linux kernel. A container is a normal process that the kernel
shows a smaller, private view of the machine. Two kernel features make that view.

**Namespaces** decide what a process can *see*. Each namespace type wraps one global resource, and a
process in a new namespace of that type gets its own copy:

| namespace | gives the process its own | so inside the container |
|---|---|---|
| `mnt` | list of mounts | `/` is the image, not the node's disk |
| `pid` | process numbers | the first process is PID 1, the node's processes are invisible |
| `net` | interfaces, routes, iptables rules, ports | it has its own `eth0` and its own `127.0.0.1` |
| `uts` | hostname | `hostname` prints the container's name |
| `ipc` | shared memory, semaphores | it cannot touch other processes' shared memory |
| `user` | user and group numbers | root inside can be a normal user outside (Docker does not do this by default) |
| `cgroup` | view of the cgroup tree | it sees its own cgroup as the root |
| `time` | some clocks | rarely used |

You can make namespaces by hand. On any Linux machine, as root:

```
unshare --pid --fork --mount-proc --uts bash
hostname inside-a-namespace
ps aux        # two processes: bash and ps
hostname      # inside-a-namespace; the real hostname has not changed
exit
```

That is most of a container already. `lsns` lists the namespaces on a machine, and
`/proc/<pid>/ns/` shows the ones a process is in.

**cgroups** (control groups) decide how much a process may *use*. A cgroup is a folder under
`/sys/fs/cgroup`; the processes listed in it share its limits (memory, CPU, number of processes, I/O)
and its accounting. With cgroup v2, `docker run --memory 256m` writes `268435456` (256 MiB, in
bytes) into the container's `memory.max` file.
`cat /proc/<pid>/cgroup` tells you which cgroup a process belongs to. Namespaces hide things; cgroups
ration things. Neither one alone is a container.

### The root filesystem, from image layers

The third ingredient is a root filesystem. An image (chapter [13](13-container-images.md)) is a list
of layers, each a tar file of changes. On the node, each layer is unpacked into its own folder, and
**overlayfs** stacks them: the layers are the read-only `lowerdir`s, an empty folder per container is
the writable `upperdir`, and the merged view is mounted as the container's `/`.

```mermaid
flowchart BT
    l1["layer 1: debian base"] --> l2["layer 2: apt-get install curl"]
    l2 --> l3["layer 3: pip install"]
    l3 --> up["upper: this container's writes"]
    up --> merged["merged: the container's /"]
```

A file written in the container goes to the upper folder. A file deleted is hidden by a "whiteout"
entry. The layers themselves never change, so a hundred containers of one image share one copy.
Because the root is an overlay mount, overlayfs cannot easily be stacked on another overlayfs. That is
why the lab gives each Docker-in-Docker node a real volume for `/var/lib/docker` (see below).

A container then is: a process, started with `pivot_root` into that merged folder, in new namespaces,
in its own cgroup, with fewer capabilities (chapter [04](04-users-and-permissions.md)) and a seccomp
filter.

### Who does what in Docker

Docker is several programs, not one:

```mermaid
flowchart LR
    cli["docker (the client)<br/>reads ~/.docker/config.json"] -- "HTTP over /var/run/docker.sock" --> d["dockerd<br/>reads /etc/docker/daemon.json"]
    d --> c["containerd<br/>images, snapshots, lifecycle"]
    c --> s["containerd-shim"]
    s --> r["runc<br/>namespaces, cgroups, pivot_root"]
    r --> p["your process"]
```

- `docker` is only a client. It turns `docker run ...` into HTTP requests to the daemon's socket. CLI
  plugins add subcommands: `docker compose` is the program `docker-compose` in a plugin folder, and
  `docker buildx` is `docker-buildx`.
- `dockerd` is the daemon. It pulls images, sets up networks, writes iptables rules, and asks
  containerd to run containers. It runs as root.
- `containerd` manages images and container lifecycles; k3s uses it directly, without dockerd
  (chapter [15](15-orchestrators.md)).
- `runc` does the kernel work described above, then gets out of the way.

Two consequences matter here. First, the client and the daemon each have their own configuration, and
settings in one do not reach the other. Second, `docker --version` asks the client, while
`docker info --format '{{.ServerVersion}}'` asks the daemon. They can differ.

Docker publishes all of these as **static binaries**: one `docker-<version>.tgz` with `docker`,
`dockerd`, `containerd`, `containerd-shim-runc-v2`, `ctr`, `runc`, `docker-init` and `docker-proxy`,
linked so they need no shared libraries from the distro. Unpack, add a systemd unit, start. That is
exactly what an offline node needs: no apt repository and no distro packages.

### Docker's networks and its iptables rules

By default a container joins the **bridge** network. Docker makes a virtual switch, `docker0`, with a
private subnet (usually `172.17.0.0/16`). For each container it makes a **veth pair**, a virtual cable
with two ends: one end becomes `eth0` inside the container's network namespace, the other is plugged
into `docker0`. Compose and Swarm create their own networks the same way (a user-defined bridge, or
an overlay that spans nodes).

A packet from a container to the outside world is therefore not sent by the node. It is *routed* by
the node, from `docker0` to the node's real interface. In netfilter terms (chapter
[08](08-firewall.md)) it passes `FORWARD`, not `OUTPUT`:

```mermaid
flowchart LR
    c["container 172.17.0.2"] --> v["veth / docker0"]
    v --> f["filter FORWARD<br/>DOCKER-USER first"]
    f --> n["nat POSTROUTING<br/>MASQUERADE to the node's address"]
    n --> e["eth0, out"]
```

To make this work, `dockerd` writes iptables rules when it starts:

- in the `nat` table, `MASQUERADE` for each bridge subnet, so replies come back to the node, and
  `DNAT` rules for published ports (`-p 8000:8000`) that rewrite the destination to the container;
- in the `filter` table, its own chains (`DOCKER`, and others whose names start with `DOCKER-`) and
  jumps to them at the top of `FORWARD`;
- one chain it creates and leaves to you: **`DOCKER-USER`**. Docker jumps to it before its own rules
  and promises to leave your rules in it alone. It is the documented place for your own rules about container
  traffic.

So any firewall that wants to control containers must deal with rules that Docker inserts at the top
of `FORWARD`, every time the daemon starts.

### DNS inside a container

A program finds addresses through `/etc/resolv.conf` and `/etc/hosts` (chapter [07](07-dns.md)). In a
container both are the *container's* files. They live in the container's mount namespace, and Docker
writes them for each container: `/etc/hosts` holds `localhost` and the container's own name, nothing
from the node. That is why a name in the node's `/etc/hosts` is unknown inside its containers.

Which nameserver a container gets depends on its network:

- On the default bridge, Docker copies the node's `resolv.conf` (dropping `127.x` entries, which would
  point at the container itself), or uses the `dns` list from `/etc/docker/daemon.json` if there is one.
- On a user-defined network (every Compose project, every Swarm overlay), the container gets
  `nameserver 127.0.0.11`: Docker's **embedded DNS server**. It answers the names of other containers
  and services, and forwards everything else to the same upstream: `daemon.json`'s `dns`, or the
  node's resolvers.

So `daemon.json`'s `dns` is the one setting that decides where every container's outside lookups go.

### Registries and trust

`docker pull gitea.lab/pkgs/library/alpine:3.20` makes the daemon open HTTPS to `gitea.lab`. The
daemon trusts the system's CA store, plus, per registry, the files in
`/etc/docker/certs.d/<registry name>/`. A `ca.crt` there is trusted for that registry only, and for no
other.

### Proxies: the daemon or the client

Docker reads proxy settings in two unrelated places:

- the **daemon** (`proxies` in `daemon.json`, or `HTTPS_PROXY` in its systemd unit) uses them for its
  own traffic: pulling and pushing images;
- the **client** (`proxies` in `~/.docker/config.json`) copies them, as environment variables, into
  every container it creates with `docker run` and into every `docker build` as build arguments. It
  changes nothing about where images come from.

### Builds, stages and `COPY --from`

A Dockerfile can have several `FROM` lines. Each starts a **stage**, and a later stage can copy files
out of an earlier one, or out of any image, with `COPY --from=<stage or image>`. Usually this is used
to compile in one stage and ship only the result. Outpost uses it to inject configuration: an image
that holds nothing but text files (pip.conf, apt sources, the CA), copied over the base with
`COPY --from=config / /`.

One detail trips everyone: an `ARG` declared before the first `FROM` can be used only in `FROM` lines.
To use it inside a stage, declare it again after that stage's `FROM`.

## Where it is in the code

### Docker, installed from Gitea

[`node/docker.py`](../../outpost/infra/node/docker.py) installs Docker on compose and swarm nodes.
It runs after the seal, so everything it downloads must come from Gitea's generic registry
([`node/download.py`](../../outpost/infra/node/download.py) makes every download a
`curl --cacert /etc/outpost/ca.crt -fsSL`). The tarball is unpacked straight into `/usr/local/bin`:

```python
UNPACK_DOCKER = (
    "tar -xzf /tmp/docker.tgz -C /usr/local/bin --strip-components=1 && rm -f /tmp/docker.tgz\n"
    "groupadd -f docker\n"
    'if [ -n "${SUDO_USER:-}" ]; then usermod -aG docker "$SUDO_USER"; fi\n'
)
```

`--strip-components=1` drops the `docker/` folder inside the tarball. The `docker` group matters
because `dockerd` gives its socket to that group if it exists; members can use Docker without sudo.
(That is root in all but name: [limits](../reference/limits.md) says so.)

There is no distro package, so Outpost writes the systemd unit itself:

```python
DOCKER_UNIT = """[Unit]
Description=Docker (static binaries installed by Outpost)
After=network-online.target outpost-egress.service
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/dockerd
ExecReload=/bin/kill -s HUP $MAINPID
LimitNOFILE=1048576
LimitNPROC=infinity
LimitCORE=infinity
TasksMax=infinity
Delegate=yes
KillMode=process
Restart=always
RestartSec=2
```

Most lines follow Docker's own unit. `Delegate=yes` tells systemd that dockerd manages the cgroups
below its own. `After=outpost-egress.service` means that at boot the seal is up before the daemon
starts. Then it starts the daemon, and look at how:

```python
# restart, not `enable --now`: an already running daemon would keep the old binary
RESTART_DOCKER = "systemctl daemon-reload && systemctl enable docker >/dev/null 2>&1; systemctl restart docker"
```

`enable --now` starts a unit that is stopped, and does nothing to one that is running (chapter
[03](03-systemd.md)). After the binaries on disk change, only a restart runs the new ones. "What went
wrong here" has the story.

dockerd also reads `daemon.json` and its unit only when it starts. So `install_docker` writes both on
every run and restarts only when something changed:

```python
    config_changed = host.write(PATH_DOCKER_DAEMON_CONFIG, client_config.docker_daemon_config(node_ip))
    unit_changed = host.write(DOCKER_UNIT_PATH, DOCKER_UNIT)
    if binaries_replaced or daemon != versions.DOCKER or config_changed or unit_changed:
        host.run(RESTART_DOCKER, raise_on_failure=True)
```

`host.write` returns whether the file's content changed (chapter [01](01-ssh.md)). A restart stops
every container that has no restart policy, so a second `infra setup` with nothing changed must not
restart; a node with a new address must.

The plugins come next, each one only if `docker <name> version` does not already show the pinned
version, into `CLI_PLUGINS = "/usr/local/lib/docker/cli-plugins"`, one of the folders the client
searches. The pinned versions are in [`versions.py`](../../outpost/versions.py) (`DOCKER`, `COMPOSE`,
`BUILDX`).

### What the daemon is told, and what it is not

[`client_config/node_files.py`](../../outpost/client_config/node_files.py) holds two of Docker's
files. `node_files()` has the CA, written on every node:

```python
        f"/etc/docker/certs.d/{gitea.name}/ca.crt": ca_pem,  # Docker reads certs.d on every pull
```

and `docker_daemon_config()` the daemon's config, written by `install_docker`:

```python
def docker_daemon_config(node_ip: str) -> str:
    """/etc/docker/daemon.json: hand the node's DNS server to every container and build.

    No registry-mirrors: images are referenced by their Gitea name, so a bare Docker Hub name fails at once.
    """
    return json.dumps({"dns": [node_ip]}, indent=2) + "\n"
```

`dns` sends every container's lookups to the node's own address. `certs.d` makes the daemon trust
Gitea's registry with Outpost's CA; Docker reads it on each pull, so a new CA needs no restart. That
is all: no registry mirror, and no proxy on the daemon. The
module docstring of [`client_config/__init__.py`](../../outpost/client_config/__init__.py) gives the
reason: "the daemon pulls images, and image pulls must keep going to Gitea only, so a bare Docker Hub
pull still fails at the firewall."

### A DNS server for the containers

`dns: [node_ip]` only helps if something answers there. [`node/dns.py`](../../outpost/infra/node/dns.py)
installs CoreDNS (one static binary, from Gitea) with the unit ordered
`Before=docker.service k3s.service k3s-agent.service`, and `corefile()` writes its configuration:

```python
        f".:53 {{\n"
        f"    bind {node_ip}\n"
        "    hosts /etc/hosts {\n        fallthrough\n    }\n"
        "    forward . /etc/resolv.conf\n"
```

CoreDNS runs on the node, so it *can* read the node's `/etc/hosts`. It answers `gitea.lab` from there
and forwards anything else to the node's usual resolvers. It binds to the node's address, not to
`127.0.0.1`, because a container's `127.0.0.1` is its own loopback. The chain for a container on a
Compose network is: `127.0.0.11` (Docker's embedded DNS) → node IP (CoreDNS) → `/etc/hosts`.

Why not just add the name to each container (`--add-host`, `extra_hosts:`)? Because every Compose
file, stack file and build would have to carry it. And the name matters: every client file and image
name says `gitea.lab`, and pip refuses HTTPS to a bare IP, so the address alone is not enough.
[decisions](../../design/decisions.md) ("CoreDNS on every node") records the choice.

### The seal and Docker's chains

The seal ([`egress.py`](../../outpost/egress.py), chapter [08](08-firewall.md)) hooks its chain into
`OUTPUT` and `FORWARD`, and into Docker's chain too:

```python
    "seal": """      $ipt -N DOCKER-USER 2>/dev/null || true
      hook $ipt filter OUTPUT; hook $ipt filter FORWARD; hook $ipt filter DOCKER-USER
      hook $ipt security OUTPUT; hook $ipt security FORWARD""",
```

The first line creates `DOCKER-USER` if it does not exist yet. On a fresh node the seal runs before
Docker is installed, and at boot `outpost-egress.service` runs before `docker.service`. Docker, when it
starts, finds the chain, keeps its contents, and puts its jump to it at the top of `FORWARD`, above
Outpost's own `FORWARD` hook. Container traffic then reaches `OUTPOST` through `DOCKER-USER` anyway.
The `security` table copy is the backstop for everything else (chapter [15](15-orchestrators.md) shows
why it had to exist).

Published ports keep working: an inbound packet to a container is forwarded too, but its destination
after `DNAT` is the container's private address, and `OUTPOST` lets private networks through.

### The client's proxy settings

With an egress proxy ([proxy](../architecture/proxy.md)), containers need `HTTPS_PROXY` but the daemon
must not have it. So [`client_config/proxy_settings.py`](../../outpost/client_config/proxy_settings.py)
edits the *client* config, `docker_client_config()`:

```python
    if proxy:
        want = {"httpProxy": proxy.url, "httpsProxy": proxy.url, "noProxy": proxy.no_proxy}
        if proxies.get("default") == want:
            return None
        proxies["default"] = want
        data["proxies"] = proxies
```

It merges, so the `auths` that `docker login` stored stay. [`node/proxy_settings.py`](../../outpost/infra/node/proxy_settings.py)
writes it for two homes, `DOCKER_CLIENT_HOMES = ("/root", RUNNER_HOME)`, because the Actions runner
(chapter [16](16-ci-cd.md)) runs `docker` with its own `HOME`.

### The config image and the demo's Dockerfile

Host files do not reach into a build container. So `upload` builds a one-layer image, `config`, from
[`client_config/config_image.py`](../../outpost/client_config/config_image.py): the same client files
the nodes get, as `path -> (content, mode)`, text only, because "the config image is copied onto any
base, so it must not carry a distro's binaries". The demo's
[Dockerfile](../../outpost/templates/workspace/demo/Dockerfile) uses it:

```dockerfile
ARG GITEA=gitea.internal
ARG ORG=pkgs
FROM ${GITEA}/${ORG}/config:latest AS config

FROM ${GITEA}/${ORG}/library/python:3.12-slim
COPY --from=config / /
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
```

Both images are named by their Gitea copy. The `ARG`s before the first `FROM` are used in `FROM` lines
only; further down the file says `ARG GITEA` again to use the value inside the stage. The build's
`RUN` steps find `gitea.lab` through the same node DNS as containers do ([guide chapter 7](../guide/07-nodes.md)).

### What verify checks

[`compose.py`](../../outpost/infra/compose.py) adds these to the node verifications:

```python
        ("docker running", "docker info --format '{{.ServerVersion}}'"),
        (
            f"docker at pinned version {versions.DOCKER}",
            output_contains("docker info --format '{{.ServerVersion}}'", versions.DOCKER),
        ),
```

and `compose at pinned version`, `compose plugin`, `buildx plugin`, `docker trusts and reaches gitea
registry` (`registry_verification`: the CA is in `certs.d` and `https://<gitea>/v2/` answers 200 or
401) and `container egress hooked` (`iptables -C DOCKER-USER -j OUTPOST`). The version check asks the daemon,
not the client. [`swarm.py`](../../outpost/infra/swarm.py) has the same lines (its nodes get both
plugins too) and `swarm active`.

### The lab: containers that pretend to be machines

[`lab.py`](../../outpost/lab.py) builds the test rig out of containers. The image,
[`templates/lab/Dockerfile`](../../outpost/templates/lab/Dockerfile), is Ubuntu 24.04 with systemd and
sshd, and it boots systemd as PID 1:

```dockerfile
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
```

`SIGRTMIN+3` is the signal on which systemd shuts down cleanly; `docker stop` sends it instead of
`SIGTERM`. The Dockerfile also masks `systemd-resolved`, `systemd-networkd` and friends, which have no
job in a container. `_start_servers` runs each server like this:

```python
            "run",
            "-d",
            "--privileged",
            "--cgroupns=host",
            "-v",
            "/sys/fs/cgroup:/sys/fs/cgroup:rw",
            "--tmpfs",
            "/run",
```

systemd wants to manage cgroups, so it gets a writable `/sys/fs/cgroup`; it wants `/run` to be a fresh
tmpfs. `--privileged` lifts the capability and device limits, which iptables, Docker-in-Docker and k3s
need. Each lab server still has its own network namespace, so its iptables rules are its own: sealing
`lab-node-1` does not touch your laptop. Its kernel, though, is your laptop's (see the AppArmor story in
[decisions](../../design/decisions.md)). `SERVERS` gives the Docker and k3s nodes a named volume for
`/var/lib/docker` or `/var/lib/rancher`: inside, Docker stores images on overlayfs, and the container's
own root is already an overlay.

## Try it

Start the lab and set up the compose infrastructure ([guide chapter 7](../guide/07-nodes.md)), then:

```
ssh -F lab/ssh_config lab-node-1

docker --version; docker info --format '{{.ServerVersion}}'   # client and daemon
systemctl cat docker                                            # Outpost's unit
ls /usr/local/bin /usr/local/lib/docker/cli-plugins
cat /etc/docker/daemon.json; ls /etc/docker/certs.d/

docker run -d --name sleeper gitea.lab/pkgs/library/alpine:3.20 sleep 600
pid=$(docker inspect -f '{{.State.Pid}}' sleeper)
ls -l /proc/$pid/ns/             # compare with: ls -l /proc/1/ns/
cat /proc/$pid/cgroup
docker exec sleeper ps           # PID 1 is sleep
docker rm -f sleeper
```

Now DNS. On the default bridge and on a user-defined network:

```
docker run --rm gitea.lab/pkgs/library/alpine:3.20 cat /etc/resolv.conf /etc/hosts
docker network create try-dns
docker run --rm --network try-dns gitea.lab/pkgs/library/alpine:3.20 cat /etc/resolv.conf
docker run --rm --network try-dns gitea.lab/pkgs/library/alpine:3.20 nslookup gitea.lab
docker network rm try-dns
```

The first shows the node's IP as nameserver and an `/etc/hosts` without `gitea.lab`; the second shows
`127.0.0.11`; the lookup still finds Gitea through CoreDNS. Stop CoreDNS (`systemctl stop outpost-dns`),
try the lookup again, and start it.

The firewall:

```
iptables -S FORWARD          # Docker's jumps, and the jump to OUTPOST
iptables -S DOCKER-USER      # the jump to OUTPOST is first
iptables -t nat -S POSTROUTING | grep MASQUERADE
docker run --rm gitea.lab/pkgs/library/alpine:3.20 wget -T 3 -O /dev/null https://pypi.org   # refused at once
exit
```

Finally, see the lab from the outside, on your laptop: `docker inspect lab-node-1 --format '{{.HostConfig.Privileged}}'`,
and `docker exec lab-node-1 ps -p 1 -o comm=` prints `systemd`.

## What went wrong here

**`systemctl enable --now` does not restart a running daemon.** The Docker install used it. Bumping the
pinned Docker replaced the binaries on disk while the old daemon kept running. `verify` was happy,
because it checked `docker --version`, which is the client. The fix is the explicit
`systemctl restart docker` in `RESTART_DOCKER`, and a verification that asks the daemon
(`docker info --format '{{.ServerVersion}}'`). Lesson: verify the server side of everything, not the
client. The same mistake stayed in two more places, the host facts and `install_docker`'s "already
installed", until [design/changes/0008](../../design/changes/0008-verifications-and-report.md): now
both ask the daemon, and binaries ahead of their daemon get a restart.

**Swarm forgot its plugins.** Swarm nodes get the compose and buildx plugins from the same
`install_docker` as compose nodes, but only `compose.verifications()` checked them, so a swarm node
without buildx was found only when a build job failed. Two verifications installed by one function
belong in every type that calls it.

**/etc/hosts is not yours.** The reboot test restarts a lab container, so systemd starts from scratch.
It came back sealed, with CoreDNS, Docker and k3s up, and the node unable to resolve the Gitea name:
Docker had regenerated the lab container's `/etc/hosts`, which it manages like any container's.
cloud-init does the same on real cloud images. The line is now written by a oneshot unit,
`outpost-hosts`, ordered before CoreDNS and Docker ([`hostsfile.py`](../../outpost/hostsfile.py)).
Lesson: what a node needs at boot needs a unit, not a one-time edit.

**A mirror hides where an image comes from.** The first version set `registry-mirrors` in
`daemon.json` so that `FROM python:3.12-slim` kept working. It covered only Docker Hub names, and a
Dockerfile that looked like it reached Docker Hub depended on a daemon setting nobody reads. Now there
is no mirror; images are written by their Gitea name, and a bare name fails at once on a sealed node.
That is why `docker_daemon_config()` has the line about `registry-mirrors`.

**A file on disk is not the daemon's config.** `daemon.json` was rewritten on every `infra setup`, but
Docker was restarted only for new binaries. A node that got a new address had the right file and a
daemon still handing the old address to its containers, which then resolved nothing; `infra verify`
read the file and was happy. Now `Host.write` says whether a file changed and the Docker step
restarts on exactly that ([design/changes/0007](../../design/changes/0007-node-config-stays-current.md)).
Lesson: a service that reads its config at start must be restarted when the config changes, and only
then.

**The lab is the test rig.** Building servers out of containers that boot systemd and sshd made it
possible to run the whole flow, over ssh, in CI and on a laptop. It also found real bugs, the
`/etc/hosts` one above among them, because a container restart is a real boot of systemd.

## Exercises

1. On `lab-node-1`, make a namespace by hand with `unshare --net bash` and run `ip addr` and
   `iptables -S`. What is there, and why is the seal not in it? Then explain why a Docker container's
   traffic still meets the seal.
2. Change `docker_client_config()` so that it also refuses to edit a file whose `proxies` is not a
   JSON object, instead of replacing it. Add a case to
   `test_docker_client_config_is_merged_and_only_ours_is_removed` in `tests/test_proxy.py`.
3. `swarm.verifications()` and `compose.verifications()` now repeat seven lines
   (`test_swarm_verifies_the_plugins_it_installs_like_compose` in `tests/test_infra.py` was added when
   swarm lacked two of them). Would a `docker_verifications(ctx)` in `infra/node/docker.py`, used by
   both, be simpler or just another layer? Decide with `keep-it-simple` in mind, and if you make it,
   keep every name the same.
4. `install_docker` restarts the daemon only when its binaries, `daemon.json` or its unit changed,
   or the daemon runs another version than the binaries (`test_docker_restarts_only_when_its_config_changed` in `tests/test_infra.py`). On `lab-node-1`,
   start a container with `docker run -d --name keep ...`, run `outpost infra setup` again and check
   with `docker ps` that it was not restarted. Then edit `/etc/docker/daemon.json` by hand, run setup
   again, and explain what you see. Which of Docker's files need no restart at all, and why?
5. Build an image on `lab-node-1` from a Dockerfile that uses `ARG GITEA` before `FROM` and tries to
   `RUN echo $GITEA` without declaring it again. What does it print? Fix it.

## Further reading

- [namespaces(7)](https://man7.org/linux/man-pages/man7/namespaces.7.html),
  [cgroups(7)](https://man7.org/linux/man-pages/man7/cgroups.7.html),
  [unshare(1)](https://man7.org/linux/man-pages/man1/unshare.1.html)
- [The Linux kernel's overlayfs documentation](https://docs.kernel.org/filesystems/overlayfs.html)
- [OCI runtime specification](https://github.com/opencontainers/runtime-spec)
- Docker: [binaries](https://docs.docker.com/engine/install/binaries/),
  [packet filtering and firewalls](https://docs.docker.com/engine/network/packet-filtering-firewalls/),
  [daemon proxy](https://docs.docker.com/engine/daemon/proxy/),
  [client proxy](https://docs.docker.com/engine/cli/proxy/),
  [registry certificates](https://docs.docker.com/engine/security/certificates/),
  [multi-stage builds](https://docs.docker.com/build/building/multi-stage/)
- [systemd's container interface](https://systemd.io/CONTAINER_INTERFACE/): what systemd expects when it
  runs as PID 1 in a container
- In this project: [what a node runs](../architecture/nodes.md), [the seal](../architecture/egress.md),
  [Dockerfiles](../reference/dockerfiles.md)

**Next:** [15 · Orchestrators: Swarm and k3s](15-orchestrators.md)
