# 15 · Orchestrators: Swarm and k3s

## What you will learn

- What an orchestrator does that `docker run` does not: desired state, and a loop that keeps it
- Docker Swarm: managers and workers, join tokens, the advertise address, services, stacks, the routing mesh
- The Kubernetes ideas you need to read a manifest: pods, deployments, services, ConfigMaps, `envFrom`, readiness probes
- k3s: Kubernetes in one binary, server and agents, the node token, containerd, airgap images, `registries.yaml`
- How pod traffic leaves a node: CNI, flannel, kube-proxy and kube-router, and why that is the `FORWARD` chain
- Why Outpost hands proxy settings to pods through a ConfigMap and not through the k3s unit

## Why Outpost needs it

An infrastructure of type `swarm` or `k3s` is a cluster: several nodes that act as one place to run
workloads. Outpost has to build the cluster on sealed nodes, with nothing but Gitea to download from,
and keep it sealed. That means knowing how nodes find and trust each other, where the cluster gets the
images it needs for itself, and every path by which a packet from a workload can leave the node. The
last one is where Outpost's most important bug was found.

This chapter builds on [14 · Containers and Docker](14-containers-and-docker.md) and on the firewall
chapter, [08](08-firewall.md).

## The idea

### Why orchestrate

`docker run` is an order: start this container, now, here. If the container dies, or the machine
reboots, or you want three copies on three machines, you do it again by hand.

An **orchestrator** takes a different kind of input: a description of what should be running ("two
copies of this image, reachable on port 8080"). This is the **desired state**. A loop inside the
orchestrator compares it with the **actual state** and acts on the difference: it starts a missing copy,
replaces a dead one, moves work off a node that is gone. This is called **reconciliation**, and every
orchestrator, Swarm and Kubernetes alike, is built around it.

```mermaid
flowchart LR
    you["you: desired state<br/>(stack.yml, k8s.yml)"] --> store["cluster store"]
    store --> loop{"compare with<br/>actual state"}
    loop -- "a copy missing" --> act["start one on some node"]
    loop -- "all good" --> wait["wait, look again"]
    act --> loop
    wait --> loop
```

A cluster needs three more things: a way for machines to **join** it securely, a **scheduler** that
picks a node for each piece of work, and a **network** that lets the pieces talk across nodes.

### Docker Swarm

Swarm is built into `dockerd`. A node is either a **manager** or a **worker**.

- **Managers** keep the cluster state and schedule work. With several managers they agree on the
  state with the Raft consensus algorithm, so an odd number (1, 3, 5) is used; a majority must be up
  for the cluster to accept changes.
- **Workers** only run what managers give them.

`docker swarm init --advertise-addr <ip>` turns a Docker node into the first manager. The **advertise
address** is the address the other nodes will use to reach it; on a machine with several interfaces
Docker cannot guess it reliably. The manager then prints **join tokens**, one for workers and one for
managers. A token looks like `SWMTKN-1-<digest>-<secret>`: the digest is a hash of the swarm's own CA
certificate, so the joining node can check it is talking to the right manager before it trusts it, and
the secret proves the node was invited. `docker swarm join --token <token> <manager ip>:2377` joins.

Swarm uses three ports between nodes: TCP 2377 for cluster management, TCP and UDP 7946 for nodes to
find each other, and UDP 4789 for the VXLAN **overlay network**, which carries container traffic
between nodes as if they were on one switch.

The unit of work is a **service**: an image, a number of **replicas**, ports, environment. Each replica
is a **task**, which becomes one container on some node. A **stack** is a set of services described in
a Compose-format file and deployed together with `docker stack deploy -c stack.yml <name>`.

A published port on a service is answered on **every** node, whether or not a replica runs there. This
is the **routing mesh**: each node accepts the connection and forwards it, through the `ingress`
overlay, to a replica.

One detail matters below. `docker stack deploy` is a client command. It reads the stack file on the
machine where you run it, fills in `${VARIABLES}` from that shell, and reads any `env_file:` there too.
What it sends to the manager is a finished service definition. The containers are then created by the
daemons of whichever nodes the tasks land on, not by your `docker` client.

### Kubernetes in brief

Kubernetes is a larger orchestrator, with the same core idea. Its parts:

- the **API server**, the only thing anyone talks to (`kubectl` is a client of it);
- a **store** for the cluster state (etcd in standard Kubernetes);
- the **scheduler**, which picks a node for each new pod;
- the **controller manager**, a set of reconciliation loops (one per kind of object);
- on every node, the **kubelet**, which runs the pods assigned to its node through a container runtime
  such as containerd, and **kube-proxy**, which makes services work (below).

You describe desired state as objects, usually in YAML. The ones you need to read the demo:

- A **Pod** is one or more containers that share a network namespace (one IP address) and are
  scheduled together. Pods are disposable; nobody repairs a pod, it is replaced.
- A **Deployment** says "keep N pods of this template". It creates a ReplicaSet, which creates the pods.
  Changing the image makes a new ReplicaSet and swaps pods over gradually (a rolling update);
  `kubectl rollout status` waits until that is done.
- A **Service** gives a changing set of pods one stable address. Its `selector` picks pods by label.
  Type `ClusterIP` (the default) is reachable inside the cluster; type `NodePort` also opens a port
  (from 30000 to 32767 by default) on every node.
- A **ConfigMap** holds plain key-value settings. A container can take all of them as environment
  variables with `envFrom: [{configMapRef: {name: ...}}]`; with `optional: true` the pod still starts
  when the ConfigMap does not exist.
- A **readiness probe** is a check the kubelet runs on a container (for example an HTTP GET to
  `/healthz`). Until it passes, the pod gets no traffic from services, and a rollout does not move on.
  Its defaults: every 10 seconds, a **1-second timeout**, unready after 3 failures. Remember the
  timeout.

### k3s: Kubernetes in one binary

k3s is a certified Kubernetes distribution packed into one binary of well under 100 MB. The same binary runs
as a **server** (`k3s server`: API server, scheduler, controllers, and a kubelet, so it runs pods too)
or as an **agent** (`k3s agent`: kubelet and networking only). By default the server keeps its state in
SQLite instead of etcd.

It embeds what a cluster needs: **containerd** as the container runtime (no Docker), **flannel** for pod
networking, **kube-proxy**, the network policy controller from **kube-router**, and it deploys CoreDNS,
Traefik, metrics-server and a local storage provisioner as pods.

The parts that matter for an offline install:

- **Joining.** The server writes a **node token** to `/var/lib/rancher/k3s/server/node-token`. Like a
  Swarm token, it starts with a hash of the cluster CA (`K10<hash>::server:<secret>`), so an agent can
  verify the server. An agent is started with `K3S_URL=https://<server>:6443` and `K3S_TOKEN`.
- **Airgap images.** CoreDNS, Traefik, the `pause` container and the rest are images, and containerd
  would pull them from the internet. k3s publishes them as one tarball per release,
  `k3s-airgap-images-<arch>.tar.gz`. A file placed in `/var/lib/rancher/k3s/agent/images/` is imported
  into containerd at start, so the pull never happens.
- **Registries.** `/etc/rancher/k3s/registries.yaml` tells k3s's containerd where to pull a registry's
  images (`mirrors`) and how to trust it (`configs`, with a `ca_file`).
- **DNS.** The kubelet gives pods whose DNS policy is "Default", the cluster's CoreDNS among them, the
  node's `resolv.conf`. `--resolv-conf <file>` names that file. The cluster's CoreDNS answers cluster
  names and forwards the rest there.
- **The installer.** k3s's `install.sh` writes the systemd unit (`k3s.service` or `k3s-agent.service`)
  and the `kubectl`, `crictl` and `ctr` links. `INSTALL_K3S_SKIP_DOWNLOAD=true` makes it use a binary
  already in `/usr/local/bin`; `INSTALL_K3S_EXEC` is the command line the unit runs.

### Pod networking: CNI, flannel, kube-proxy

How a pod gets its network is not part of Kubernetes itself. The kubelet calls a **CNI** (Container
Network Interface) plugin, which creates the pod's interface and gives it an address. In k3s that is
flannel: every node gets a slice of the pod network (`10.42.0.0/16` by default), pods on a node hang off
a bridge (`cni0`) with veth pairs, as with Docker, and traffic to pods on other nodes is wrapped in
VXLAN (UDP 8472).

**kube-proxy** makes Service addresses work. A Service IP belongs to no interface; kube-proxy writes
`nat` rules that rewrite a packet for the Service IP to the IP of one of its pods. **kube-router**'s
policy controller enforces NetworkPolicies with its own chains.

So, exactly as with Docker, a pod's packet to the outside world is *routed* by the node and passes the
`FORWARD` chain. And flannel, kube-proxy and kube-router all add `ACCEPT` rules near the top of `filter
FORWARD` when they start, so that pod traffic flows. Keep that in mind for "What went wrong here".

```mermaid
flowchart LR
    p["pod 10.42.0.7"] --> b["veth / cni0"]
    b --> f["filter FORWARD<br/>flannel, kube-proxy, kube-router insert ACCEPTs at the top"]
    f --> s["security FORWARD<br/>evaluated after filter"]
    s --> n["nat POSTROUTING: MASQUERADE"]
    n --> e["eth0, out"]
```

## Where it is in the code

### Swarm

[`swarm.py`](../../outpost/infra/swarm.py) prepares and gives Docker to every node first (chapter 14),
then makes the first node the manager:

```python
def _start_swarm(manager: Host, manager_ip: str, args: str, log) -> str:
    """Make manager a swarm manager, unless it is one already. Returns the token workers join with."""
    if _in_a_swarm(manager):
        log(f"  [{manager.alias}] already a swarm node")
    else:
        manager.run(f"docker swarm init --advertise-addr {manager_ip} {args}".strip(), raise_on_failure=True)
        log(f"  [{manager.alias}] swarm initialised (manager)")
    return manager.run("docker swarm join-token -q worker", raise_on_failure=True).stdout.strip()
```

Setup must be safe to run again, so it asks first: `_in_a_swarm` compares
`docker info --format '{{.Swarm.LocalNodeState}}'` with `active`. `manager_ip` is the address the node
reported in its facts. `args` is `args:` from `servers.yml`. Every other node joins as a worker with
`docker swarm join --token {join_token} {manager_ip}:2377`. So an Outpost swarm has exactly one
manager.

The nodes must reach each other on 2377, 7946 and 4789 through the seal.
[`context.py`](../../outpost/infra/context.py) puts every node's IP in the allow list of the others when
an infrastructure has more than one node:

```python
    node_ips = [node.ip() for node in nodes] if len(nodes) > 1 else []
```

The demo's [`stack.yml`](../../outpost/templates/workspace/demo/stack.yml) shows the stack side:
`replicas: 2`, `update_config: order: start-first` (start the new task before stopping the old), and
`NODE: "{{.Node.Hostname}}"`, a Swarm template that each task fills with its own node's name. And:

```yaml
    env_file: /etc/outpost/proxy.env
```

That is how a Swarm service gets the egress proxy's variables. The Docker client config that gives
`docker run` containers the egress proxy (chapter 14) does not apply, because `docker stack deploy` creates
services, not containers. `stack deploy` reads `env_file` on the node that runs it (the manager, in the
demo's workflow), and a missing file is an error. So `outpost infra setup` always writes it, as a
comment only when there is no proxy ([`node/proxy_settings.py`](../../outpost/infra/node/proxy_settings.py)).

### k3s: the server, then the agents

[`k3s.py`](../../outpost/infra/k3s.py) prepares the first node, installs it as the server, waits, reads
its token, then does each agent:

```python
    server_args = f"server --node-ip {server_ip} --resolv-conf {PATH_NODE_RESOLV_CONF} {ctx.args}".strip()
    _install(server, ctx, "k3s", server_args, {}, log)
    server.run(WAIT_UNTIL_READY, raise_on_failure=True)
    join_token = server.run("cat /var/lib/rancher/k3s/server/node-token", raise_on_failure=True).stdout.strip()
```

```python
        join = {"K3S_URL": f"https://{server_ip}:6443", "K3S_TOKEN": join_token}
        agent_args = f"agent --node-ip {facts[host.alias]['ip']} --resolv-conf {PATH_NODE_RESOLV_CONF}"
        _install(host, ctx, "k3s-agent", agent_args, join, log)
```

Every node, server or agent, announces its own address with `--node-ip`. Without it k3s takes the
address on the default route, which on a node with two interfaces may be the one the other nodes
cannot reach (chapter [06](06-addresses-and-routes.md)).

`PATH_NODE_RESOLV_CONF` is `/etc/outpost/resolv.conf`, which holds `nameserver <node ip>`: the node's
own CoreDNS from chapter 14. So a pod's lookup of `gitea.lab` goes: the cluster's CoreDNS → the node's
CoreDNS → the node's `/etc/hosts`.

"Ready" is more than the service running:

```python
# ready means: the node reports Ready and the default service account exists, so pods can be created
```

The `default` service account is created by a controller a little after the API server is up; a pod
created before it exists is refused. `WAIT_UNTIL_READY` polls both, up to 90 times, 2 seconds apart.

### k3s offline

`_install_script` downloads three files from Gitea's generic registry and runs the installer offline:

```python
    installer_env = " ".join(
        [
            "INSTALL_K3S_SKIP_DOWNLOAD=true",  # use the binary we put in /usr/local/bin
            f"INSTALL_K3S_EXEC={shlex.quote(exec_args)}",
            *[f"{name}={shlex.quote(value)}" for name, value in env.items()],
        ]
    )
```

The airgap tarball goes into `IMAGES_DIR = "/var/lib/rancher/k3s/agent/images"`, so k3s starts its own
pods without a single pull. Every value is quoted with `shlex.quote`, because `args:` in `servers.yml`
may contain quotes or `$` (chapter [02](02-shell-scripts.md)); `test_k3s_args_reach_the_installer_exactly`
in [`tests/test_infra.py`](../../tests/test_infra.py) runs the line through a real shell.

Every setup, before anything else, writes `/etc/rancher/k3s/registries.yaml` from `registries_yaml()`:

```python
    return (
        "mirrors:\n"
        f'  "{g.name}":\n'
        f'    endpoint:\n      - "{g.url}"\n'
        "configs:\n"
        f'  "{g.name}":\n'
        f"    tls:\n      ca_file: {PATH_CA}\n"
    )
```

The only registry named is Gitea itself, with Outpost's CA. There is no `docker.io` entry, so a manifest
that says `image: alpine:3.20` asks Docker Hub and fails at the seal, while
`gitea.lab/pkgs/library/alpine:3.20` works. The verification `registries.yaml points at gitea` greps
for the Gitea name.

k3s reads `registries.yaml` only when it starts, and the installer only runs when needed, so
`_install` decides what a second run does:

```python
    registries_changed = host.write(REGISTRIES_PATH, registries_yaml(ctx))
    if not _installed_with(host, exec_args):
        log(f"==> {host.alias}: installing k3s {versions.K3S} from Gitea")
        host.run(_install_script(ctx, exec_args, env), raise_on_failure=True)
        host.write(INSTALL_EXEC_PATH, exec_args + "\n", mode="0600")  # only now: a failed install is tried again
    elif registries_changed:
        log(f"  [{host.alias}] registries.yaml changed, restarting {service}")
        host.run(f"systemctl restart {service}", raise_on_failure=True)
```

`host.write` answers whether the file's content changed (chapter [01](01-ssh.md)). `_installed_with`
is true when k3s is at the pinned version and `/etc/rancher/k3s/outpost-install-exec` holds the same
command line, so a new `--node-ip` or a changed `args:` runs the installer again, which restarts the
service. A new Gitea name or CA only restarts it. With nothing changed, nothing restarts: running
pods are left alone. Why it is built this way: [design/changes/0007](../../design/changes/0007-node-config-stays-current.md).

### The egress proxy for pods: a ConfigMap

The module docstring explains why the k3s unit never gets `HTTPS_PROXY`: "proxy variables there would
make containerd pull images through the proxy". Pods opt in instead. `configmap_yaml()` builds
the ConfigMap `outpost-proxy` in the `default` namespace. `apply_configmap()` pipes it into
`k3s kubectl apply -f -`, which changes nothing when the ConfigMap is already the same. When there is
no proxy, it deletes the ConfigMap instead. k3s setup calls it, and so does `outpost proxy setup` for
every k3s infrastructure already set up. The demo's [`k8s.yml`](../../outpost/templates/workspace/demo/k8s.yml) takes it, optionally:

```yaml
          envFrom:   # the egress proxy's variables, when `outpost proxy setup` made the ConfigMap
            - configMapRef: {name: outpost-proxy, optional: true}
```

### The seal for routed traffic

The seal ([`egress.py`](../../outpost/egress.py)) builds its chain twice: in `filter`, ending in
`REJECT`, hooked into `OUTPUT`, `FORWARD` and `DOCKER-USER`; and in `security`, ending in `DROP`, hooked
into `OUTPUT` and `FORWARD`. The kernel evaluates `security` after `filter`, an `ACCEPT` in `filter` does
not skip it, and nothing else writes to it. The verification that proves both hooks, from
[`verify.py`](../../outpost/infra/verify.py):

```python
        (
            "routed traffic sealed too (containers, pods)",
            "iptables -C FORWARD -j OUTPOST && iptables -t security -C FORWARD -j OUTPOST",
        ),
```

And the check that proves it from inside a pod, in
[`checks/hello-k3s.yml`](../../outpost/templates/workspace/checks/hello-k3s.yml): a pod runs
`wget -q -T 5 -O /dev/null https://pypi.org/simple/ && echo LEAK || echo SEALED`, and the step
expects `SEALED`.

## Try it

Set up the infrastructures `prod` (Swarm) and `k8s` (k3s) on the lab
([guide chapter 7](../guide/07-nodes.md)). Swarm first:

```
ssh -F lab/ssh_config lab-node-1
docker node ls                                  # lab-node-1 Leader, lab-node-2 a worker
docker info --format '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}'
docker swarm join-token worker                  # the SWMTKN-1-... token
docker network ls                               # ingress, docker_gwbridge
docker service create --name try --replicas 2 -p 8099:80 gitea.lab/pkgs/library/alpine:3.20 sleep 600
docker service ps try                           # one task per node, perhaps
docker service rm try
exit
```

Then k3s:

```
ssh -F lab/ssh_config lab-k3s
k3s kubectl get nodes -o wide
k3s kubectl get pods -A                         # coredns, traefik, metrics-server..., none pulled
ls /var/lib/rancher/k3s/agent/images/
cat /etc/rancher/k3s/registries.yaml /etc/outpost/resolv.conf
k3s crictl images                               # what containerd has
k3s kubectl -n kube-system get configmap coredns -o jsonpath='{.data.Corefile}'   # forward . /etc/resolv.conf
iptables -S FORWARD | head                      # who is first in filter FORWARD now?
iptables -t security -S FORWARD
k3s kubectl run try --image=alpine:3.20 --restart=Never -- true
k3s kubectl describe pod try | tail -5          # the pull fails: Docker Hub is sealed
k3s kubectl delete pod try
exit
```

Run the smoke check from the laptop: `outpost check --infra k8s` ([guide chapter 8](../guide/08-prove.md)).
After `outpost demo push` ([guide chapter 9](../guide/09-deploy.md)), look at what it deployed:
`docker stack services demo-prod` on `lab-node-1`, and `k3s kubectl get deploy,rs,pods,svc` on `lab-k3s`.
Open `http://172.31.252.22:8080`: no demo replica need run there for the routing mesh to answer.

## What went wrong here

**k3s pods could reach the internet while the host could not.** The first seal hooked only `OUTPUT`
(the node's own traffic) and `DOCKER-USER` (Docker's hook). Pod traffic is routed, so it passes
`FORWARD`, where flannel accepts it. No host-level check noticed. The demo page's live probe, run from
inside a pod, did. Fix one: hook `FORWARD` too. Lesson: every runtime needs an egress test from inside
a workload, which is why `hello-k3s` has its `SEALED` step.

**Being first in `FORWARD` cannot be promised.** With the `FORWARD` hook, a fresh node still leaked.
k3s starts after the seal, and kube-router, kube-proxy and flannel each insert at the top of the chain,
kube-router with a rule that accepts all traffic that complies with network policy (and with no policy,
that is all of it). The lab had passed only because it was sealed again with k3s already running, which
put Outpost's rule back on top. Fix two: build the chain again in the `security` table, which the
kernel evaluates after `filter` and which nothing else writes to. `REJECT` is not allowed there, so the
backstop drops. Lesson: never rely on rule order in a chain that other software edits; use a hook it
does not use.

**A 1-second readiness probe against a health check that measures the internet.** Once pod packets
were dropped instead of rejected, a connection to the internet no longer failed at once; it waited for
the demo probe's own 2-second timeout. `/healthz` runs that probe, so it took two seconds, the
readiness probe's default timeout is one, and Kubernetes marked the pods unready forever. The fix is the
line in `k8s.yml`:

```yaml
            timeoutSeconds: 5     # /healthz measures the internet; a dropped packet takes 2 s to give up
```

Lesson: when you change *how* something fails, check who was timing the failure.

## Exercises

1. Draw the path of a packet from a pod on `lab-k3s` to `pypi.org` through every chain it passes, with
   the table of each. Mark where it would be accepted without the `security` copy. Check your drawing
   against `iptables -S` and `iptables -t security -S` on the node.
2. On `lab-k3s`, deploy the demo's Deployment with the readiness probe's `timeoutSeconds` removed, and
   watch `k3s kubectl get pods -w`. Explain what you see in terms of the defaults above.
3. Outpost's swarm has one manager. Add a `manager_count` idea on paper: which nodes would join with
   the manager token, and what does Raft need for a 3-manager swarm to survive one failure? If you
   implement it, extend `test_swarm_init_and_join` in `tests/test_infra.py` (it already shows how a
   `FakeHost` answers `join-token`).
4. `configmap_yaml()` quotes every value with `json.dumps`. Write a test in `tests/test_proxy.py`, next
   to `test_configmap_and_verify_lines`, that gives the egress proxy a `NO_PROXY` value with a `:` and a `#`
   in it and checks that `yaml.safe_load` of the result gives the value back unchanged. Then show what
   breaks if you remove the `json.dumps`.
5. Agents used to be installed with `agent --resolv-conf ...` and no `--node-ip`. On `lab-k3s`, run
   `k3s kubectl get nodes -o wide` and compare each node's `INTERNAL-IP` with `ip -4 addr`. Which
   address would an agent with two interfaces have announced without the flag, and why would pod
   traffic between nodes then break? Read how it was fixed, and how existing agents get the flag, in
   [design/changes/0007](../../design/changes/0007-node-config-stays-current.md).

## Further reading

- Docker Swarm: [key concepts](https://docs.docker.com/engine/swarm/key-concepts/),
  [deploy a stack](https://docs.docker.com/engine/swarm/stack-deploy/),
  [the routing mesh](https://docs.docker.com/engine/swarm/ingress/),
  [Raft in Swarm](https://docs.docker.com/engine/swarm/raft/)
- Kubernetes: [components](https://kubernetes.io/docs/concepts/overview/components/),
  [pods](https://kubernetes.io/docs/concepts/workloads/pods/),
  [Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/),
  [Services](https://kubernetes.io/docs/concepts/services-networking/service/),
  [ConfigMaps](https://kubernetes.io/docs/concepts/configuration/configmap/),
  [probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/),
  [DNS for pods](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/)
- k3s: [architecture](https://docs.k3s.io/architecture),
  [air-gap install](https://docs.k3s.io/installation/airgap),
  [private registries](https://docs.k3s.io/installation/private-registry),
  [network options](https://docs.k3s.io/networking/basic-network-options)
- [The CNI specification](https://github.com/containernetworking/cni/blob/main/SPEC.md)
- [iptables(8)](https://man7.org/linux/man-pages/man8/iptables.8.html), for the `security` table
- In this project: [what a node runs](../architecture/nodes.md), [the seal](../architecture/egress.md),
  [named exceptions](../architecture/proxy.md)

**Next:** [16 · CI/CD with Gitea Actions](16-ci-cd.md)
