# 05 · Files the system rewrites

## What you will learn

- That many files in `/etc` have more than one writer, and how to find out who they are
- `/etc/hosts`: its format, and who rewrites it (cloud-init, Docker)
- What cloud-init is, and what it does at every boot
- Inodes, `rename`, and why replacing a file and writing into it are different operations
- Bind mounts, and why `mv` and `sed -i` fail on `/etc/hosts` in a container
- Owning a file versus merging into one: marker lines, keeping other people's settings
- Where environment variables come from: `/etc/environment`, `/etc/profile.d/`, systemd, Docker
- Configuration files that belong to a package: conffiles, `--force-confold`, upgrades

## Why Outpost needs it

To make a node use Gitea, Outpost has to change files that were not made for it: `/etc/hosts` so the
Gitea name resolves, `/etc/environment` and `/etc/profile.d/` for the egress proxy's variables,
`~/.docker/config.json`, the package sources, tinyproxy's configuration. Each of those files may also
be written by someone else: the cloud's boot tool, the container runtime, a package upgrade, the user,
or the program itself.

If Outpost writes such a file once and walks away, the change lasts until the next writer comes. If it
replaces the file whole, it may destroy what the other writer put there. This chapter is about living
with other writers. It has a direct consequence for the seal's promise: a node that loses the Gitea
name at reboot is sealed and useless.

## The idea

### Every file has writers

Before you change a file under `/etc`, ask: who else writes it, and when? The usual suspects:

| writer | when | examples |
|---|---|---|
| the package manager | install, upgrade | `/etc/tinyproxy/tinyproxy.conf`, `/etc/logrotate.d/*` |
| cloud-init | every boot, on cloud images | `/etc/hosts`, `/etc/hostname`, ssh host keys |
| the container runtime | every container start | `/etc/hosts`, `/etc/hostname`, `/etc/resolv.conf` |
| a network manager | when the network changes | `/etc/resolv.conf` (systemd-resolved, NetworkManager) |
| the program itself | while it runs | Gitea's `app.ini` |
| the user | any time | everything |

A file may say so in a comment ("This file is managed by ..."), but often nothing tells you. The
reboot test does.

### `/etc/hosts`

`/etc/hosts` is the oldest name service there is: a text file of addresses and names, one address per
line, with any number of names after it, separated by spaces or tabs.

```
127.0.0.1      localhost
172.31.252.10  gitea.lab
```

Most programs look names up through the C library, which reads `/etc/hosts` before asking DNS (the
order is set in `/etc/nsswitch.conf`; chapter [07](07-dns.md) has the details). So a line here is the
simplest way to give a name to an address on one machine. Outpost uses it for the Gitea name, because
the air-gapped system has no DNS server that every machine asks. (The CoreDNS on each node answers
containers, from this same file; chapter [07](07-dns.md).)

### cloud-init

Cloud images (the Ubuntu, Debian or Rocky images a VPS provider boots) contain **cloud-init**, a
program that configures the machine at boot from data the provider supplies: the hostname, the ssh
keys, users, packages, scripts. It runs as several systemd services, in stages (`cloud-init-local`,
`cloud-init`, `cloud-config`, `cloud-final`; recent releases call the second one
`cloud-init-network`). Some of its modules run once per instance, some at every
boot.

One of them is `manage_etc_hosts`. When it is `true`, cloud-init regenerates `/etc/hosts` at every boot
from a template, `/etc/cloud/templates/hosts.<distro>.tmpl`. Its default is off, but many cloud images
and providers turn it on. Then any line you added by hand is gone after the next reboot. The file even
says so in its first lines, if you read them.

### Inodes and `rename`

To change a file you have two choices, and they are not the same operation.

A file on Linux is an **inode**: the data and its metadata (owner, mode, size). A folder maps names to
inodes. So:

- **Writing in place**, `cat new > /etc/hosts`, opens the existing inode, empties it, and writes the new
  content into it. Same inode, same owner and mode. For a moment the file is empty or half written, and
  a program reading at that moment sees that.
- **Replacing**, `mv new /etc/hosts`, calls `rename(2)`: the name now points at the *new* inode, in one
  atomic step. A reader sees either the old file or the new one, never half of either. The new file
  keeps its own owner and mode. This is how careful tools write: write a temporary file, then rename it
  over the old one. `sed -i` does exactly that.

Replacing is better almost everywhere. The exception is the next section.

### Bind mounts

A **mount** attaches a filesystem at a folder. A **bind mount** attaches an existing file or folder at
another place: `mount --bind /srv/hosts /etc/hosts` makes `/etc/hosts` show the content of
`/srv/hosts`. Container runtimes use this for a few files that must differ per container. Docker
writes `/var/lib/docker/containers/<id>/hosts` on the host and bind-mounts it as `/etc/hosts` in the
container, and the same for `hostname` and `resolv.conf`. It writes them again when the container
starts.

A bind-mounted file is a **mount point**, and the kernel refuses to rename anything onto a mount point:

```
$ findmnt /etc/hosts
TARGET     SOURCE                                                   FSTYPE OPTIONS
/etc/hosts /dev/nvme0n1p2[/var/lib/docker/containers/7a06.../hosts] ext4   rw,noatime
$ cp /etc/hosts /etc/hosts.new
$ mv /etc/hosts.new /etc/hosts
mv: cannot move '/etc/hosts.new' to '/etc/hosts': Device or resource busy
$ sed -i 's/^#//' /etc/hosts
sed: cannot rename /etc/sedq5KXwE: Device or resource busy
$ cat /etc/hosts.new > /etc/hosts      # works: same inode, written in place
```

So for a file that may be a bind mount, write in place, and accept the brief half-written moment.

### Owning a file, or merging into it

There are two honest ways to write a file that is not only yours:

- **Own it whole**, and say so. Write the complete content every time, with a first line such as
  `# Written by Outpost`. Right for files only you should define, like a config file in a folder of
  your own.
- **Merge** into it. Read the file, remove only the lines you wrote before, add your current ones, keep
  everything else. A **marker line** (`# Outpost egress proxy`) shows which lines are yours. For
  structured files such as JSON, parse, change your key, and write the rest back as it was.

Merging must also handle "remove": when the setting goes away, only your lines should go with it.

### Where environment variables come from

A process gets its environment from its parent. There is no single file that sets "the" environment.
Which files matter depends on how the process was started:

| started by | reads |
|---|---|
| a login through PAM (ssh, the console) | `/etc/environment`, through `pam_env`: plain `KEY=value` lines, no `export`, no `$` expansion |
| a login shell (`bash -l`, an interactive ssh session) | also `/etc/profile`, which runs every `/etc/profile.d/*.sh`: real shell code with `export` |
| `ssh server command` | the PAM session (`/etc/environment`, when `UsePAM yes`), but not a login shell: no `/etc/profile.d` |
| a systemd service | neither: only `Environment=` and `EnvironmentFile=` in its unit |
| a Docker container | neither: `-e`, `--env-file`, `env_file:` in Compose, or the image's `ENV` |

So a variable that "works when I log in" may be missing for a service, a cron job, a container or a
script run over ssh. To reach them all, you write it in several forms.

### Package configuration files

A package that installs a file under `/etc` usually marks it as a **conffile** (dpkg's word; rpm calls
it `%config`). On upgrade, the package manager checks whether you changed the file. If you did, and the
new package has a new version too, it must choose. dpkg asks a question, which on a server with no one
typing hangs or fails, unless told in advance:

- `--force-confold`: keep my version.
- `--force-confnew`: take the package's version.

Passed to apt as `-o Dpkg::Options::=--force-confold`. Packages also run scripts on install and upgrade
(`postinst`), which may reset owners, modes, or start their service. A file you replaced keeps being a
package's file.

## Where it is in the code

### The Gitea name in `/etc/hosts`

[`hostsfile.py`](../../outpost/hostsfile.py) starts with the problem in its docstring:

```python
Nodes resolve the Gitea name through /etc/hosts, and /etc/hosts is not always ours to keep:
cloud-init rewrites it at every boot when `manage_etc_hosts` is on (the default on many cloud
images), and Docker regenerates it for a container (the lab). So besides writing the line now,
a oneshot unit puts it back at boot, after cloud-init and before CoreDNS, Docker and k3s.
```

Two scripts. `rewrite_script` runs during setup and replaces Outpost's lines now:

```python
    return (
        f"{{ grep -v {drop_old_lines} /etc/hosts; {print_new_lines}; }} > /etc/hosts.outpost"
        " && cat /etc/hosts.outpost > /etc/hosts && rm /etc/hosts.outpost"
    )
```

Read it as a merge: `grep -v` copies every line *except* the ones for Outpost's names (each `-e`
pattern is `' name$'`), the `echo`s add the current lines, and the group's output goes to a temporary
file. Then `cat ... > /etc/hosts` writes it back *in place*, not with `mv`, because, as the docstring
ends: "/etc/hosts can be a bind mount (in a container) that only allows writing in place". Whoever else
put lines in the file keeps them.

The second script, `boot_script`, becomes `/usr/local/sbin/outpost-hosts`, and only adds lines that are
missing (chapter [02](02-shell-scripts.md) showed it). Its unit runs it at every boot, ordered
`After=` the cloud-init stage that rewrites the file and `Before=` everything that needs the name
(chapter [03](03-systemd.md)):

```python
After=network.target cloud-init.service cloud-init-network.service
Before=outpost-dns.service docker.service k3s.service k3s-agent.service gitea.service
```

Which stage is that? cloud-init's configuration, `/etc/cloud/cloud.cfg`, lists the modules of each
stage: `update_etc_hosts`, the module behind `manage_etc_hosts`, is in `cloud_init_modules`, the init
stage, run by `cloud-init.service` (`cloud-init-network.service` from 24.3). The unit once also waited
for `cloud-final.service`, the last stage, and that formed a boot-order cycle (chapter
[03](03-systemd.md), and [change 0004](../../design/changes/0004-seal-at-boot-and-ipv6.md)).

Verify checks both halves: "gitea in /etc/hosts" (`getent hosts`, which asks the C library the way a
program would, and whose address must be Gitea's exactly) and "gitea name restored at boot"
(`systemctl is-enabled outpost-hosts.service`).

### Merging `/etc/environment`

`environment_script` in [`client_config/proxy_settings.py`](../../outpost/client_config/proxy_settings.py):

```python
    remove_proxy_lines = (
        f"grep -vE '^({ENVIRONMENT_MARKER}|HTTPS?_PROXY=|https?_proxy=|NO_PROXY=|no_proxy=)' {PATH_ENVIRONMENT} || true"
    )
    new_file = f"{PATH_ENVIRONMENT}.outpost"
    replace_in_place = f"cat {new_file} > {PATH_ENVIRONMENT} && rm -f {new_file}"
```

The same shape as `/etc/hosts`: drop the marker and the proxy lines, keep the rest (`PATH=...` on
Ubuntu), add the marker and the current lines, write back in place. `|| true` is there because
`grep -v` exits 1 when no line is left, which is a valid result here. Without a proxy, the script runs
only if the marker is present, and then only removes. The docstring notes the format: "pam_env reads
KEY=value lines, with no `export`."

### Merging `~/.docker/config.json`

`docker login` stores credentials in `~/.docker/config.json`. Outpost needs to add a `proxies.default`
key to the same file and must not lose the logins. `docker_client_config` parses the JSON, sets or
removes only its key, and gives up rather than guess:

```python
    try:
        data = json.loads(existing) if existing.strip() else {}
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
```

`None` means "leave the file alone": nothing to change, or a file it cannot safely edit. Without a
proxy, it removes the `default` entry only if it is Outpost's, recognised by a `noProxy` that starts
with the Gitea name. `merge_proxy_settings` in
[`infra/node/proxy_settings.py`](../../outpost/infra/node/proxy_settings.py) runs it for `/root` and for
the runner's home, and writes the result with mode `0600`, because the file holds credentials.

### One setting, four forms

The egress proxy's variables must reach shells, ssh logins, Compose services and containers, so the
module docstring of `proxy_settings.py` lists four files:

```python
    /etc/outpost/proxy.env        KEY=value lines, for `env_file:` in Compose and Swarm files and for scripts
    /etc/profile.d/outpost.sh     the same as exports, for interactive shells (node_files.profile_script)
    /etc/environment              the same, for PAM sessions (ssh logins)
    ~/.docker/config.json         `proxies.default` (httpProxy, httpsProxy, noProxy): the Docker CLI puts
```

That is the table from "The idea", turned into code. Note what is missing: systemd services. They get
the variables only if their unit asks, which is the point of "opt-in": a program that does not ask has
no internet. `/etc/outpost/proxy.env` is a file Outpost owns whole; without a proxy it still exists,
holding only a comment (`NO_PROXY_ENV`), "so `env_file:` can always name it".

`/etc/profile.d/outpost.sh` is also owned whole (`profile_script` in
[`client_config/node_files.py`](../../outpost/client_config/node_files.py)); it sets `PIP_INDEX_URL`,
`NPM_CONFIG_REGISTRY` and their CA for interactive shells, as well as the proxy's variables.

### A file written once: `app.ini`

From [`gitea/setup/service_config.py`](../../outpost/gitea/setup/service_config.py):

```python
    if host.run(f"test -s {APP_INI_PATH}").ok:
        return
```

Gitea's `app.ini` holds secrets generated on the server (`gitea generate secret ...`, filled in with
`sed -i` right after it is written), and Gitea itself sometimes writes settings back into it. So
Outpost writes it only when it is missing or empty, and never again; the unit file, which only Outpost
writes, is written on every setup. The first line of the file says what to do instead: "Edit, then
`systemctl restart gitea`."

### Package files, replaced and kept

The egress proxy uses the distro's tinyproxy package, and replaces two of its conffiles:
`/etc/tinyproxy/tinyproxy.conf` and `/etc/logrotate.d/tinyproxy` (in
[`infra/proxy/tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py); the second "replaces the
package's, which reloads the masked stock unit"). So the install tells dpkg to keep them:

```python
        f"DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o Dpkg::Options::=--force-confold {PROXY_PACKAGE} 2>&1 | tail -3\n"
```

`outpost infra upgrade` passes the same option to `apt-get upgrade`
([`infra/upgrade.py`](../../outpost/infra/upgrade.py)). `DEBIAN_FRONTEND=noninteractive` stops other
questions packages may ask during install.

### Parking, not deleting

When a node's package manager is pointed at Gitea, the stock sources are *moved aside*, not deleted.
From `configure_apt_sources` in [`infra/node/os_packages.py`](../../outpost/infra/node/os_packages.py):

```python
            "if [ -s /etc/apt/sources.list ]; then mv /etc/apt/sources.list /etc/apt/sources.disabled/sources.list; fi",
```

A file in `/etc/apt/sources.disabled/` is not read by apt, but it is still there for whoever wants to
undo the change. The RHEL family gets `/etc/yum.repos.d.disabled/`, Alpine `repositories.disabled`.

## Try it

On the lab, from the workspace folder.

`/etc/hosts` is a bind mount, and what that means for writing:

```
ssh -F lab/ssh_config lab-node-1 'findmnt /etc/hosts; cp /etc/hosts /etc/hosts.new; mv /etc/hosts.new /etc/hosts; sed -i "s/^#//" /etc/hosts; cat /etc/hosts.new > /etc/hosts && rm /etc/hosts.new && echo "written in place"'
```

Docker regenerates it. After `outpost gitea setup` and `outpost infra setup dev`, look at the Gitea
line, restart the container, and watch `outpost-hosts` put it back:

```
ssh -F lab/ssh_config lab-node-1 'grep gitea /etc/hosts'
docker restart lab-node-1
sleep 10
ssh -F lab/ssh_config lab-node-1 'journalctl -b -u outpost-hosts --no-pager; grep gitea /etc/hosts; getent hosts gitea.lab'
```

To see the unit matter, disable it, restart again, and run verify:

```
ssh -F lab/ssh_config lab-node-1 'systemctl disable outpost-hosts'
docker restart lab-node-1; sleep 10
outpost infra verify dev
```

"gitea in /etc/hosts" and "gitea name restored at boot" fail, and so does everything that needs the
name. `outpost infra setup dev` repairs it.

Where variables come from. `/etc/profile.d/outpost.sh` is read by a login shell, not by a plain ssh
command:

```
ssh -F lab/ssh_config lab-node-1 'echo "plain: ${PIP_INDEX_URL:-unset}"'
ssh -F lab/ssh_config lab-node-1 'bash -lc "echo login: \$PIP_INDEX_URL"'
ssh -F lab/ssh_config lab-node-1 'cat /etc/environment; cat /etc/outpost/proxy.env'
```

A package's conffiles (a file name in this list is one dpkg will ask about on upgrade):

```
ssh -F lab/ssh_config lab-node-1 'cat /var/lib/dpkg/info/openssh-server.conffiles'
```

## What went wrong here

**/etc/hosts is not yours.** From [design/decisions.md](../../design/decisions.md): the reboot test, a
container restart with systemd starting from scratch, came back sealed, with CoreDNS, Docker and k3s up,
and the node unable to resolve the Gitea name. Docker had regenerated `/etc/hosts`. cloud-init does the
same on most cloud images at every boot. The line is now written by the `outpost-hosts` unit, after
cloud-init and before CoreDNS, Docker, k3s and Gitea, and verify checks that the unit is enabled.
Lesson from the record: "anything a node must have at boot needs a unit, not a one-time edit, and the
reboot test belongs in the suite."

**A packaged daemon is safest where its package expects it to be.** The end of the AppArmor story from
chapter [04](04-users-and-permissions.md). After tinyproxy's profile refused files in `/etc/outpost`,
Outpost moved its configuration to the package's own paths, and that meant *replacing* package files:
tinyproxy's configuration, and its logrotate file. Two consequences followed, both visible in the code:
`--force-confold`, so an upgrade keeps Outpost's versions, and the `ExecStartPre=+` step that gives the
log folder back to `outpost-proxy` after the package's `postinst` has taken it. When you take over a
package's file, you take over its upgrade too.

**A single layer cannot move a file aside.** From "One RPM group per distro" in the record: in the
config image (one layer, copied into every build with `COPY --from=config / /`), the stock `rocky.repo`
and friends cannot be parked the way they are on a node, because copying a layer can add and overwrite
files but not move or delete them. So the image overwrites each stock repo file with a comment-only one
(`STOCK_RPM_REPOS` in [`client_config/paths.py`](../../outpost/client_config/paths.py)). Same goal, a
different tool: you write files the way the medium allows.

**A proxy named like its destination.** The egress proxy's variables went into all four files above
with the URL `http://<gitea name>:3128`, and `NO_PROXY` started with the Gitea name. apt then
connected to Gitea directly, as it should, but kept the proxy's host name, saw that it equals the
destination, and wrapped the connection in a `CONNECT` to Gitea itself, which hung up. curl, pip and
Python were fine. The URL now uses the Gitea *address*. Lesson from the record: "a proxy's name and the
names on `NO_PROXY` should not overlap, however harmless it looks." Chapter
[09](09-http-and-proxies.md) has the full story.

## Exercises

1. **A stale address survives.** `boot_script` adds a line only when the name is *missing*. Suppose
   Gitea moves to a new address and someone runs only `outpost egress dev seal`, not `infra setup`.
   What does `/etc/hosts` hold after the next reboot, and which verification notices? Write the case
   down as a test of `boot_script`'s text in [`tests/test_infra.py`](../../tests/test_infra.py), or
   change the script to replace the line instead (keeping the in-place write).
2. **Atomic, but in place.** `rewrite_script` empties `/etc/hosts` for a moment while `cat` writes it.
   Could a program starting in that moment fail to resolve `localhost`? Is there a way to write a bind
   mounted file atomically? (Look at what Docker itself does on the host side.)
3. **Merge JSON safely.** Add tests to [`tests/test_proxy.py`](../../tests/test_proxy.py) for
   `docker_client_config`: an existing file with `auths` keeps them when the proxy is added and when it
   is removed; a file that is a JSON list is left alone (`None`); a `proxies.default` written by the user
   (its `noProxy` does not start with the Gitea name) is not removed.
4. **Who reads what.** On a lab node set up with an egress proxy, find out which of these see
   `HTTPS_PROXY`: an interactive ssh login, `ssh lab-node-1 env`, a `systemd-run --wait -p
   StandardOutput=journal env` unit, `docker run --rm gitea.lab/pkgs/library/alpine:3.20 env` (with
   `alpine:3.20` in your needs and uploaded; a bare Docker Hub name fails on a sealed node), and a
   Compose service with `env_file: /etc/outpost/proxy.env`. Compare with the table in "The idea".
5. **Find the other writers.** On a real cloud server (not the lab), read the first lines of
   `/etc/hosts` and `/etc/resolv.conf`, `grep -r manage_etc_hosts /etc/cloud/`, and `ls -l
   /etc/resolv.conf`. Who writes each file, and when?
6. **Which stage, exactly?** On a cloud server, find the stage that rewrote `/etc/hosts` at the last
   boot: `grep -n update_etc_hosts /etc/cloud/cloud.cfg` tells you the module list, and
   `grep update_etc_hosts /var/log/cloud-init.log` shows when it ran. Compare the time with
   `journalctl -b -u outpost-hosts`. Did `outpost-hosts` run after it?

## Further reading

- `man 5 hosts`, `man 5 nsswitch.conf`
- [cloud-init: Update Etc Hosts module](https://docs.cloud-init.io/en/latest/reference/modules.html#update-etc-hosts)
  and [Boot stages](https://docs.cloud-init.io/en/latest/explanation/boot.html)
- `man 2 rename` (the `EBUSY` case), `man 8 mount` (bind mounts), `man 8 findmnt`, `man 7 inode`
- `man 8 pam_env`, `man 5 pam_env.conf`, `man 5 environment.d`; `man bash`, section INVOCATION (which
  files a login shell reads)
- `man 1 dpkg` (`--force-confold`, `--force-confnew`) and the
  [Debian Policy Manual on configuration files](https://www.debian.org/doc/debian-policy/ch-files.html#configuration-files)
- [Docker: Configure the Docker client to use a proxy](https://docs.docker.com/engine/cli/proxy/)
- [Architecture: what a node runs](../architecture/nodes.md) and [the egress proxy](../architecture/proxy.md)

**Next:** [06 · Addresses and routes](06-addresses-and-routes.md)
