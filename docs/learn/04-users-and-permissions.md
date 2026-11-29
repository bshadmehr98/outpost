# 04 · Users, permissions and confinement

## What you will learn

- Users and groups: user IDs, `/etc/passwd`, `/etc/group`, and why root is special
- System users: accounts for programs, not people
- File permissions: read, write and execute for owner, group and others, and the octal numbers
- What permissions mean on a folder, and walking a path with `namei`
- Changing user: `su`, `sudo` and `runuser`
- What other users can see of your processes: command lines and environments
- Capabilities: root's power, split into pieces
- `NoNewPrivileges` and the sandboxing options of systemd
- Mandatory access control: AppArmor, which can refuse what every permission bit allows

## Why Outpost needs it

Outpost runs as root on every server (chapter [01](01-ssh.md)), but it does not run its services as
root. Gitea runs as `git`, the egress proxy as `outpost-proxy`. Their keys and configuration files are
readable by exactly who needs them. And the seal's one exception, on the proxy host, is written for one
user: the kernel lets packets through when that user sent them, and nobody else.

Getting this right is what "least privilege" means in practice. Getting it wrong shows up in two ways:
a secret anyone can read, or a service that cannot open its own files. Outpost has had the second, in
a form that no permission bit could explain.

## The idea

### Users and groups

To the kernel, a user is a number, the **user ID** (UID). The names are for people, and live in
`/etc/passwd`, one line per user:

```
git:x:999:999::/var/lib/gitea:/bin/bash
name:password:UID:GID:comment:home:shell
```

(The `x` means the password hash is in `/etc/shadow`, which only root can read.) A **group** has a
number too, the GID, and a list of members in `/etc/group`. Every user has one primary group (the GID
in `/etc/passwd`) and may be in more. Every process runs as one UID, with a set of GIDs. `id` prints
them:

```
$ id git
uid=999(git) gid=999(git) groups=999(git)
```

UID 0 is **root**. The kernel skips most permission checks for it. That is why services should not
run as root: a bug in the service becomes a bug with every power on the machine.

### System users

A **system user** is an account for a program. `useradd --system` gives it a UID from the low range
(below 1000 on most distributions), no password and, unless you ask, no home folder. You usually also
give it a shell that refuses logins, with `--shell /usr/sbin/nologin` (`useradd` does not do that by
itself). It exists only so a service can run as "somebody who is not root", own its files, and be
named in rules.

### File permissions

Every file has an owner (a UID), a group (a GID), and a **mode**: three sets of three permissions.

```
$ ls -l /etc/gitea/gitea.key
-rw-r----- 1 root git 1704 Nov  1 10:00 /etc/gitea/gitea.key
 ^^^ owner root: read, write
    ^^^ group git: read
       ^^^ others: nothing
```

The kernel picks **one** set, in order: if you are the owner, the owner's set; else if you are in the
group, the group's set; else the others' set. Then it checks the one bit it needs: `r` read, `w` write,
`x` execute.

The mode is usually written in **octal**, one digit per set, each the sum of read = 4, write = 2,
execute = 1:

| octal | letters | typical use |
|---|---|---|
| `644` | `rw-r--r--` | a normal file: owner writes, everyone reads |
| `640` | `rw-r-----` | owner writes, group reads, others nothing |
| `600` | `rw-------` | secrets: only the owner |
| `755` | `rwxr-xr-x` | programs and folders |
| `750` | `rwxr-x---` | a folder only owner and group may enter |

A fourth digit in front (`0644`) holds the special bits (setuid, setgid, sticky); `0` means none.
`chmod 640 file` sets the mode, `chown root:git file` sets owner and group, and `stat -c '%U %G %a'
file` prints them. A new file gets mode 666 (or 777 for folders) minus the process's **umask**, usually
022, so new files are 644.

### Permissions on folders

For a folder, `r` means "list its names", `w` means "create, rename and delete entries", and `x` means
"go through it", that is, use any path inside it. To open `/etc/gitea/app.ini` you need `x` on `/`,
on `/etc` and on `/etc/gitea`, and then `r` on the file. One folder without `x` on the way blocks
everything below it, whatever the file's own mode says. `namei -l <path>` prints every component of a
path with its owner and mode, which is the fastest way to find that folder.

### Changing user: `su`, `sudo`, `runuser`

- `su user -c cmd`: run as another user. Asks for *that* user's password unless you are root, and runs
  their login shell, so it fails for a user whose shell is `nologin` ("This account is currently not
  available").
- `sudo -u user cmd`: run as another user if `/etc/sudoers` allows *you*. Chapter [01](01-ssh.md).
- `runuser -u user -- cmd`: for root only. Runs `cmd` as `user` directly, with no password, no sudoers,
  and no shell in between, so it works for system users with `nologin`. It is part of util-linux, so
  it is on almost every Linux server. `--` ends `runuser`'s own options.

### What other users can see

Every process has a folder in `/proc`. On most systems, `/proc/<pid>/cmdline`, the process's command
line, is readable by **every** user; that is how `ps aux` shows it. `/proc/<pid>/environ`, its
environment variables, is readable only by the process's own user and root. So a secret on a command
line is visible to everyone on the server for as long as the process runs, and a secret in an
environment variable is not. A secret on stdin is in neither place.

### Capabilities

Root's power is split into about forty **capabilities**, each a bit the kernel checks:
`CAP_NET_BIND_SERVICE` (listen on ports below 1024), `CAP_NET_ADMIN` (change network and firewall
settings), `CAP_CHOWN`, `CAP_SYS_ADMIN` (a great many things), and so on. A root process normally has
them all; an ordinary process has none. A process can also be given just one. Gitea, for example,
must listen on port 443, but needs nothing else root can do.

Each process has several sets of capabilities. Two matter here:

- the **bounding set**: the most it can ever have; whatever is not in it is gone for good, for this
  process and its children.
- the **ambient set**: capabilities kept across `exec` by a program that is not root, which is how a
  non-root service gets one.

`grep Cap /proc/<pid>/status` shows the sets as hex numbers; `CAP_NET_BIND_SERVICE` is bit 10, so a
process with only that capability shows `0000000000000400`.

### `NoNewPrivileges`, and systemd's sandbox

A **setuid** program, such as `sudo` or `passwd`, runs as its file's owner, usually root, whoever starts
it. The kernel flag **no_new_privs** turns that off for a process and its children: nothing they `exec`
can gain privileges, by setuid or file capabilities. systemd sets it with `NoNewPrivileges=yes`.

systemd has more options that shrink what a service can touch, without changing its code:

- `ProtectSystem=full`: `/usr`, `/boot` and `/etc` are read-only for the service.
- `ProtectHome=yes`: `/home`, `/root` and `/run/user` look empty.
- `PrivateTmp=yes`: the service gets its own `/tmp` and `/var/tmp`, invisible to others.

### Mandatory access control: AppArmor

Everything so far is **discretionary**: the owner of a file decides who may use it. **Mandatory access
control** (MAC) adds rules from the administrator that apply on top, and that even root cannot ignore.
The kernel checks both: an action needs permission from the file mode *and* from the MAC.

There are two common MAC systems on Linux. **SELinux** (the RHEL family) labels every file and process
and writes rules between labels. **AppArmor** (Ubuntu, Debian, SUSE) writes rules by **path**: a
**profile**, attached to a program by its path, lists the files it may read, write or run. Anything not
listed is refused. Profiles live in `/etc/apparmor.d/`; a profile is in *enforce* mode (refuse and log)
or *complain* mode (only log). `aa-status` lists what is loaded.

When AppArmor refuses, the program sees a plain "permission denied", indistinguishable from a wrong
file mode. The only place that says the truth is the **kernel log**:

```
apparmor="DENIED" operation="open" profile="tinyproxy" name="/etc/outpost/proxy.conf" ...
```

Read it with `journalctl -k` or `dmesg`. One more thing: AppArmor is part of the kernel. A container
uses the kernel of its host, so the host's profiles are what applies inside a container.

## Where it is in the code

### Modes, in words

[`ssh/permissions.py`](../../outpost/ssh/permissions.py) turns a mode into a sentence for the logs:

```python
    # Pick each digit out of the number: shift it to the right end (>>), keep its 3 bits (& 7).
    owner_bits, group_bits, others_bits = mode >> 6 & 7, mode >> 3 & 7, mode & 7
```

Each octal digit is three bits. `mode >> 6` moves the owner's three bits to the right end, `& 7`
(binary `111`) keeps only them. `0o640 >> 6 & 7` is 6 (read, write), `0o640 >> 3 & 7` is 4 (read),
`0o640 & 7` is 0. `Host.write` and `Host.put` run `stat -c '%U %G %a'` after each write and log the
result through this function, so a DEBUG log shows who may read every file Outpost wrote.

### Gitea's user and files

From [`gitea/setup/service_config.py`](../../outpost/gitea/setup/service_config.py):

```python
        "id git >/dev/null 2>&1 || useradd --system --shell /bin/bash --home /var/lib/gitea --create-home git\n"
        f"mkdir -p /var/lib/gitea/{{custom,data,log}} {CONF_DIR}\n"
        "chown -R git:git /var/lib/gitea && chmod 750 /var/lib/gitea\n",
```

A system user `git`, which owns Gitea's data; `750` keeps everyone else out of it. Then the files:

```python
        f"chown git:git {APP_INI_PATH} && chmod 640 {APP_INI_PATH} && chown root:git {CONF_DIR}/gitea.key {CONF_DIR}/gitea.crt",
```

`app.ini` holds Gitea's secret keys and is owned by `git`, because Gitea sometimes writes settings
back into it (the comment above the line says so). The TLS key is written with mode `0640` by
`write_certificate` and owned by `root:git`: Gitea, in the group, may read it; it may not change it;
others may do neither.

### Running a command as `git`

From [`gitea/service.py`](../../outpost/gitea/service.py):

```python
GITEA_CLI = "runuser -u git -- /usr/local/bin/gitea --config /etc/gitea/app.ini"  # gitea's admin CLI, as user git
```

Gitea's admin commands (`admin user create`, `generate-access-token`) touch its database, which `git`
owns. Run as root, they would create files owned by root that the Gitea service could then not write.
`runuser` makes them run as the same user as the service.

### Capabilities instead of root

The Gitea unit in [`gitea/setup/files.py`](../../outpost/gitea/setup/files.py):

```python
User=git
Group=git
...
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
```

`User=git`: not root. `AmbientCapabilities=CAP_NET_BIND_SERVICE`: the one power it needs, to listen on
443. `CapabilityBoundingSet=` the same single capability: it can never get any other, not even through
a child process. `NoNewPrivileges=true`: no setuid program it runs can raise it again.

### The proxy's user

The egress proxy gets an even smaller account, in
[`infra/proxy/setup.py`](../../outpost/infra/proxy/setup.py):

```python
    f"id -u {USER} >/dev/null 2>&1 || useradd --system --gid {USER} --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin {USER}\n"
```

No home, no login shell. Its unit in [`tinyproxy.py`](../../outpost/infra/proxy/tinyproxy.py) adds the
sandbox:

```python
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full
ProtectHome=yes
```

tinyproxy only reads `/etc` and `/usr`, so `ProtectSystem=full` costs it nothing. The preparation step
that must write as root uses `ExecStartPre=+` (chapter [03](03-systemd.md)). Before it starts the
service, setup asks the user's own view of its files:

```python
USER_CAN_READ_ITS_FILES = (
    f"runuser -u {USER} -- test -r {CONF_PATH} && runuser -u {USER} -- test -r {ALLOW_PATH} && "
    f"runuser -u {USER} -- test -w {LOG_PATH}"
)
```

`test -r` and `test -w` ask the kernel "may I read, may I write?", so running them *as the user* gives
the real answer, folders on the way included.

This user is also what the seal's one exception names: `-m owner --uid-owner outpost-proxy` in
[`egress.py`](../../outpost/egress.py). A rule by user works only for a program on the server itself,
whose packets the kernel knows the owner of; chapter [08](08-firewall.md) explains it.

### Secrets off the command line

`register_script` in [`infra/runner.py`](../../outpost/infra/runner.py) explains its own choice: "a
command line is visible to every user on the node (`ps`), a process's variables only to root". The
runner runs as root, so here "the process's own user" and root are the same. Chapter
[02](02-shell-scripts.md) showed the here-documents that do the same for curl.

On the laptop, `write_secret` in [`workspace.py`](../../outpost/workspace.py) makes each secret 600
*before* the value goes in:

```python
        file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # a new file is 600 from the start
        try:
            os.fchmod(file, 0o600)  # a file that was there may be more open
            os.write(file, (value.strip() + "\n").encode())
        finally:
            os.close(file)
```

The mode given to `os.open` is used only when the file is new (and the umask can only take bits away
from it); `fchmod` covers a file that was already there. Writing first and `chmod`ing after, as the
first version did, leaves the token readable for a moment. [`pki.py`](../../outpost/pki.py) sets 600 on
the CA's private key; openssl already creates it that way.

On a server, `Host.write` does the same with the shell: `umask 077` before `cat > file`, so a new file
is 600 until its `chmod` opens it to the mode asked for. And `Host.put` gives the file to root
(`chown root:root`) and its mode while it is still in a private folder, so it appears at its place
already owned by root; the next section of [chapter 01](01-ssh.md#put-a-private-folder-scp-then-root) shows
why scp makes that necessary.

### Two places where the group *is* the power

[`infra/node/docker.py`](../../outpost/infra/node/docker.py):

```python
    "groupadd -f docker\n"
    'if [ -n "${SUDO_USER:-}" ]; then usermod -aG docker "$SUDO_USER"; fi\n'
```

The ssh user who ran `sudo` is added to the `docker` group, so they can use `docker` without sudo.
Know what that means: whoever can talk to the Docker daemon can start a privileged container with the
host's disk mounted, so the `docker` group is root in all but name. The same holds for the Actions
runner, which runs jobs as root; [Limits](../reference/limits.md) says so plainly.

### When the bits say yes and the program says no

[`infra/proxy/diagnose.py`](../../outpost/infra/proxy/diagnose.py) is a small lesson in looking. Its
`access_script` runs `namei -l` on each path and `id` on the user; `_run_by_hand` starts tinyproxy as
the user, as root, and from a copy of its config in `/tmp`, and then looks at AppArmor:

```python
        "echo '--- apparmor'; cat /sys/module/apparmor/parameters/enabled 2>&1; "
        "grep -i tinyproxy /sys/kernel/security/apparmor/profiles 2>&1 | head -5; cat /proc/self/attr/current 2>&1",
        "echo '--- kernel denials'; dmesg 2>&1 | grep -iE 'denied|apparmor' | tail -8",
```

The docstring says what the comparison is for: "When the file is readable by the user but tinyproxy
cannot open it, this tells a path-based MAC (AppArmor on the kernel, which a privileged container
shares) from anything else."

## Try it

On the lab, after `outpost gitea setup`.

Users and files of Gitea:

```
ssh -F lab/ssh_config lab-gitea 'id git; grep ^git: /etc/passwd; ls -l /etc/gitea; namei -l /etc/gitea/app.ini'
```

The group may read the key; others may not:

```
ssh -F lab/ssh_config lab-gitea 'runuser -u git -- test -r /etc/gitea/gitea.key && echo "git may read it"; useradd -M nobody2; runuser -u nobody2 -- test -r /etc/gitea/gitea.key || echo "nobody2 may not"; userdel nobody2'
```

Gitea's capabilities. `CapEff` and `CapBnd` should both be `0000000000000400`, bit 10 alone
(`systemctl show -p MainPID --value` prints the service's process ID):

```
ssh -F lab/ssh_config lab-gitea 'pid=$(systemctl show -p MainPID --value gitea); grep -E "^(Uid|Cap(Eff|Bnd|Amb)|NoNewPrivs)" /proc/$pid/status'
```

`su` and `runuser` with a `nologin` user (after `outpost proxy setup`, or with any system user):

```
ssh -F lab/ssh_config lab-gitea 'useradd --system --shell /usr/sbin/nologin demo-svc; su demo-svc -c id; runuser -u demo-svc -- id; userdel demo-svc'
```

Command lines are public, environments are not. Start a process as root with a "secret" on its
command line, then read its `/proc` files as another user. (The secret is put together from two halves
so that it is not on the command line of the ssh session itself. `$!` is the process ID of the
command just started in the background.)

```
ssh -F lab/ssh_config lab-gitea 's=hun; bash -c "sleep 30; :" "${s}ter2" >/dev/null 2>&1 & useradd -M peek; runuser -u peek -- cat /proc/$!/cmdline | tr "\0" " "; echo; runuser -u peek -- cat /proc/$!/environ; userdel peek'
```

The first `cat` prints the command line, secret included; the second says "Permission denied".

AppArmor, if your laptop's kernel has it (Ubuntu and Debian do; many others do not). The lab containers
share your kernel:

```
ssh -F lab/ssh_config lab-node-1 'cat /sys/module/apparmor/parameters/enabled 2>&1; cat /proc/self/attr/current 2>&1'
```

## What went wrong here

**A program can be confined by path, below every permission bit.** The longest entry in
[design/decisions.md](../../design/decisions.md). The proxy's configuration was
`/etc/outpost/proxy.conf`, mode 0644, readable by the proxy's user: `runuser ... head` read it. In CI,
tinyproxy still said "Could not open config file", as that user, as root, and on a copy in `/tmp`. The
kernel log said why: `apparmor="DENIED" operation="open" profile="tinyproxy"`. The CI runner had moved
to Ubuntu 26.04, whose AppArmor profile set includes a profile for `/usr/bin/tinyproxy`, and the lab's
containers share the runner's kernel. The profile allows `/etc/tinyproxy/tinyproxy.conf`,
`/usr/share/tinyproxy/*`, the log and the pid file, and nothing else. Outpost could have added rules
to the profile, but that is one more thing to install, and it would not reach a container, whose
profiles live on the host. Instead it moved to the package's own paths: the configuration replaces the
package's, the allow list sits next to the package's error pages, the log is the package's log. That
works with the profile and without it. Lessons from the record: "when a file is readable and a program
still cannot open it, look at the kernel's denials before the permissions; and a packaged daemon is
safest where its package expects it to be."

**A token with `--scopes all` is a root password.** Also from the record. The first version kept an
all-scope admin token in `secrets/gitea-token`, because it was convenient. It could create users and
change the admin password. Now `TOKEN_SCOPES` in [`gitea/setup/files.py`](../../outpost/gitea/setup/files.py)
lists five scopes, none of them admin, and the integration suite checks that the token gets a 403 from
the admin API. Least privilege applies to tokens as much as to users.

**The runner is root.** Not a bug, a documented limit ([Limits](../reference/limits.md)): jobs of the
Actions runner run as root, and a separate user would not change much, because the deploy steps need
`docker` or `k3s kubectl`, each root in all but name. Sometimes the honest answer is to write the
privilege down, not to pretend to remove it.

## Exercises

1. **Who owns what `put` installs?** `Host.put` in [`ssh/host.py`](../../outpost/ssh/host.py) once
   left files owned by the ssh user: scp writes as that user and `mv` keeps a file's owner. Read how
   it was found and fixed in [design/changes/0005](../../design/changes/0005-secrets-and-file-modes.md),
   then make a `Host` that logs in as the sudo user `ada` from chapter [01](01-ssh.md)'s "Try it" (a
   second ssh config file with `User ada`), `put` a file into `/usr/local/bin`, and check with
   `stat -c '%U %G %a'` that it is `root root 755`. Why could the lab's integration tests never catch
   the old bug? (Hint: who does the lab log in as?) `LocalHost` in
   [`tests/test_ssh.py`](../../tests/test_ssh.py) is how a unit test catches it.
2. **Read the bits.** Extend `permissions_in_words` in [`ssh/permissions.py`](../../outpost/ssh/permissions.py)
   to say "(setuid)" when bit `0o4000` is set, and write a test for `0o4755` and `0o0644` in
   [`tests/test_ssh.py`](../../tests/test_ssh.py).
3. **A window for secrets.** `Host.write` runs `umask 077` first, saves the content in a `mktemp`
   file, copies it over the file with `cat "$new" > file` when it differs, and runs `chmod` last. What
   mode would a new file have between that `cat` and `chmod` without the `umask` (think of the usual
   umask, 022)? Read `test_write_never_creates_the_file_more_open_than_600` in
   [`tests/test_ssh.py`](../../tests/test_ssh.py): how does its fake `cat` see the file's mode at the
   moment the content arrives? Remove the `umask` line and run the test.
4. **Drop a capability.** On a lab Gitea, add a drop-in that empties the bounding set
   (`mkdir -p /etc/systemd/system/gitea.service.d` and a `.conf` file with `[Service]` and
   `CapabilityBoundingSet=`), then `systemctl daemon-reload && systemctl restart gitea`. Read the
   journal. Which error does Gitea give, and why? Remove the drop-in afterwards.
5. **Who can see the token?** `ensure_api_token` in [`gitea/setup/admin.py`](../../outpost/gitea/setup/admin.py)
   runs `gitea admin user generate-access-token ... --raw`. Where does the new token appear: on a
   command line, in an environment, or on stdout? Who on the server could see it, and for how long?

## Further reading

- `man 5 passwd`, `man 5 group`, `man 8 useradd`, `man 1 runuser`, `man 1 namei`
- `man 1 chmod`, `man 2 umask`, `man 7 inode` (the section "The file type and mode")
- `man 7 capabilities`: every capability and every set
- `man 5 proc`: `/proc/<pid>/cmdline`, `environ`, `status`
- `man 5 systemd.exec`: `User=`, `AmbientCapabilities=`, `CapabilityBoundingSet=`, `NoNewPrivileges=`,
  `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`
- [Kernel docs: no_new_privs](https://docs.kernel.org/userspace-api/no_new_privs.html)
- [AppArmor documentation](https://gitlab.com/apparmor/apparmor/-/wikis/Documentation) and
  [Ubuntu Server: AppArmor](https://ubuntu.com/server/docs/apparmor)
- [Architecture: the egress proxy](../architecture/proxy.md), "The one exception in the seal: the owner match"

**Next:** [05 · Files the system rewrites](05-files-the-system-rewrites.md)
