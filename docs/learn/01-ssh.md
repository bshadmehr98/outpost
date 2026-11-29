# 01 · ssh: running things on other machines

## What you will learn

- What ssh is: a client, a server (`sshd`), and an encrypted channel between them
- Keys: a key pair, `authorized_keys`, host keys and `known_hosts`
- `~/.ssh/config`: aliases, and choosing another config file with `-F`
- What really happens when you type `ssh server command`: the remote shell, stdin, stdout, stderr
- Exit codes, and why ssh's own 255 is a problem for a tool
- `BatchMode`, `ConnectTimeout` and `LogLevel`: ssh for programs, not people
- sudo without a prompt: `NOPASSWD` and `sudo -n`
- Port forwarding with `-L` and `-N`, and copying files with `scp`

## Why Outpost needs it

Outpost has one rule about servers: they get sshd and nothing else. There is no agent to install,
no Python on the servers, and no port open towards the laptop. Every change Outpost makes is a shell
script sent over ssh, which you can read in the source ("The laptop is the control machine" in
[design/decisions.md](../../design/decisions.md)). Even Gitea's HTTP API is reached through ssh, by
a tunnel.

So ssh is the floor that everything else in this course stands on. Outpost reaches servers through
one package, `outpost/ssh/`: a class `Host` runs commands and copies files (it starts `ssh` in one
place and `scp` in one other), and a class `Tunnel` forwards a port. Every other module uses these.
To read any setup code you must know what `host.run(...)` does underneath, and what can go wrong
there.

## The idea

### A client, a server and a channel

ssh is a protocol for a secure connection to another machine, and the name of the programs that speak
it. The **server** side is a daemon, `sshd`, listening on TCP port 22. The **client** is the `ssh`
program on your laptop. When you connect, three things happen in order:

1. **Key exchange.** Client and server agree on session keys. From now on, everything is encrypted.
2. **Server authentication.** The server proves who it is with its **host key**. The client checks it
   against `~/.ssh/known_hosts`.
3. **User authentication.** You prove who you are, usually with your **user key**, sometimes with a
   password.

After that, the connection carries **channels**: a shell, a command, a forwarded port. One connection
can carry several.

```mermaid
sequenceDiagram
    participant L as laptop: ssh
    participant S as server: sshd
    L->>S: TCP connect to port 22
    L->>S: key exchange (now encrypted)
    S->>L: host key, signed
    Note over L: is this key in known_hosts?
    L->>S: user key: "I can sign with the key for root"
    Note over S: is the public key in /root/.ssh/authorized_keys?
    L->>S: channel: run "bash -s"
    S->>L: stdout, stderr, exit status
```

### Keys

A **key pair** is two files: a private key, which never leaves your laptop, and a public key, which
you give away. `ssh-keygen -t ed25519 -f key` makes `key` (private) and `key.pub` (public). Ed25519
is the modern choice (and ssh-keygen's default since OpenSSH 9.5): short keys, fast, safe. The lab
makes one with `ssh-keygen -q -t ed25519 -N "" -f lab/id_ed25519`: `-N ""` means no passphrase, so no
prompt.

To let a key log in as a user, put its public half on its own line in that user's
`~/.ssh/authorized_keys` on the server. sshd is strict about permissions here: with its default
`StrictModes yes`, it ignores `authorized_keys` if the file or the `.ssh` folder can be written by
other users. That is why you see `chmod 700 ~/.ssh` and `chmod 600 ~/.ssh/authorized_keys` everywhere
(chapter [04](04-users-and-permissions.md) explains the numbers).

The server has keys too: its **host keys**, in `/etc/ssh/ssh_host_*_key`. The first time you connect,
ssh shows the host key's fingerprint and asks whether to trust it; it then stores it in
`~/.ssh/known_hosts`. Next time, a different key means either the server was reinstalled or someone
is in the middle, and ssh refuses to connect. This check is the only thing that stops you from typing
your secrets into an impostor.

### `~/.ssh/config`

Nobody types `ssh -i ~/.ssh/work -p 2222 deploy@203.0.113.7`. You give the server a name in
`~/.ssh/config`:

```
Host gitea-1
  HostName 203.0.113.7
  User deploy
  Port 2222
  IdentityFile ~/.ssh/work
```

Now `ssh gitea-1` is enough, and so are `scp`, `rsync` and `git`, which all read the same file. The
name `gitea-1` is an **alias**; Outpost's `servers.yml` names servers only by alias, so anything ssh
can do (jump hosts with `ProxyJump`, odd ports, certificates) works with Outpost too, without Outpost
knowing about it.

Two rules worth knowing. For most options, ssh uses the **first value it finds**: the command line
first, then the config file from top to bottom. So general `Host *` blocks go at the end. And `-F
file` tells ssh to read that config file instead of `~/.ssh/config` (it then skips the system-wide
`/etc/ssh/ssh_config` too).

### What `ssh server command` really does

When you give ssh a command, it does not run that command directly. It sends the command line as **one
string** to sshd, and sshd runs it with the user's login shell (the one named in `/etc/passwd`), as
`shell -c 'the string'`. Two consequences:

- **Quoting happens twice.** Your local shell parses the line first, then the remote shell parses what
  is left. `ssh s echo $HOME` prints your laptop's home; `ssh s 'echo $HOME'` prints the server's.
- **The three streams are connected through.** What you send to ssh's stdin arrives at the command's
  stdin; the command's stdout and stderr come back separately. So `ssh s 'cat > /tmp/f' < local-file`
  copies a file, and `ssh s 'bash -s' < script.sh` runs a local script remotely, with no quoting
  problems at all, because the script is data, not part of the command line.

Without `-t`, ssh asks for no terminal (no "tty"). Programs then know nobody is typing, and most of
them behave: no colours, no progress bars, no questions.

### Exit codes

Every Unix program ends with an **exit code**, a number from 0 to 255. 0 means success; anything else
means failure, and the number may say which kind. The shell keeps the last one in `$?`.

`ssh server command` exits with the remote command's exit code. That is what makes ssh scriptable:
`ssh s 'test -f /etc/gitea/app.ini'` exits 0 or 1, and you can branch on it.

But ssh also needs a code for its own failures: wrong address, refused key, timeout, broken
connection. It uses **255**. And a remote command may exit with 255 as well. For a person this rarely
matters. For a tool it does: "the server is down" and "the command failed" call for different actions
(retry later, or show the command's error), and the exit code alone cannot tell them apart.

### ssh for programs: `BatchMode`, `ConnectTimeout`, `LogLevel`

ssh was made for people, and it likes to ask questions: a password, a key passphrase, "are you sure
you want to continue connecting?". A program that started ssh cannot answer, so it hangs forever.
Three options turn ssh into a well-behaved tool:

- `-o BatchMode=yes`: never ask anything. Where ssh would prompt, it fails instead.
- `-o ConnectTimeout=20`: give up if the server has not answered in 20 seconds. Without it, a server
  that drops packets can keep ssh waiting for minutes.
- `-o LogLevel=ERROR`: drop warnings such as "Permanently added ... to the list of known hosts", which
  ssh prints on stderr and which would mix with the command's own errors.

### Root, sudo, and never a prompt

Most setup work needs root: writing to `/etc`, installing services, changing the firewall. Servers
come in two flavours. Either you log in as `root` directly, or you log in as a normal user who may use
`sudo`. `sudo command` checks `/etc/sudoers` (and `/etc/sudoers.d/*`), usually asks for *your*
password, and then runs the command as root.

The password question is a problem for a tool, for the same reason as above. Two pieces solve it:

- On the server, the sudoers line allows the user without a password:
  `deploy ALL=(ALL) NOPASSWD: ALL`.
- On the client side, `sudo -n` ("non-interactive") never asks. If a password would be needed, it
  fails at once with "sudo: a password is required" and exit 1.

sudo also leaves a trace: it sets `SUDO_USER` to the name of the user who called it. Outpost uses that
in two places: the egress log records who opened or closed the seal
([`egress.py`](../../outpost/egress.py)), and Docker setup adds that user to the `docker` group
([`infra/node/docker.py`](../../outpost/infra/node/docker.py)).

### Port forwarding

ssh can carry TCP connections as well as commands. `ssh -L 8443:127.0.0.1:443 gitea-1` means: listen
on port 8443 *on my laptop*; for each connection there, ask sshd on `gitea-1` to connect to
`127.0.0.1:443` *as seen from the server*, and pass the bytes along through the encrypted connection.

```mermaid
flowchart LR
    subgraph laptop
        app["urllib client"] -->|"127.0.0.1:8443"| ssh["ssh -N -L"]
    end
    subgraph server["Gitea server"]
        sshd -->|"127.0.0.1:443"| gitea["Gitea"]
    end
    ssh ==>|"encrypted, port 22"| sshd
```

Note what this buys. The laptop needs no route to Gitea's address, no DNS name for it, and no open
port 443 in any firewall: only ssh. Add `-N` ("run no command") when you only want the tunnel, and
`-o ExitOnForwardFailure=yes` so that ssh exits, rather than staying up uselessly, when the local port
cannot be opened.

### Copying files: `scp`

`scp local server:/path` copies a file over the same kind of connection, with the same config,
keys and options. Since OpenSSH 9.0, `scp` uses the SFTP protocol underneath by default, but the
command line is the same. One limit matters: scp writes the file **as the user it logged in as**. If
that user is `deploy`, it cannot write into `/usr/local/bin`. There is no `sudo` for scp.

## Where it is in the code

The package is [`outpost/ssh/`](../../outpost/ssh/__init__.py), and it is the model for the style of the
whole project. Its files:

- [`host.py`](../../outpost/ssh/host.py): `Host`, one server, with `run`, `write`, `put`, `get`, `ip`, `facts`
- [`options.py`](../../outpost/ssh/options.py): the options every call gets, and which config file
- [`markers.py`](../../outpost/ssh/markers.py): telling "ssh failed" from "the command failed"
- [`tunnel.py`](../../outpost/ssh/tunnel.py): `Tunnel`, an `ssh -N -L` for the length of a `with` block
- [`errors.py`](../../outpost/ssh/errors.py): `Result`, `SshError`, `Unreachable`, `CommandFailed`
- [`commands.py`](../../outpost/ssh/commands.py): the shell commands `Host` sends, such as the one
  that finds the server's address
- [`permissions.py`](../../outpost/ssh/permissions.py): a file's owner and mode, in words, for the logs

### The options

From [`options.py`](../../outpost/ssh/options.py):

```python
    options = [
        "-o",
        "BatchMode=yes",  # never ask for a password or anything else; fail instead
        "-o",
        f"ConnectTimeout={connect_timeout}",  # give up if the server does not answer in time
        "-o",
        "LogLevel=ERROR",  # hide ssh's warnings, so they don't mix into the command's output
    ]
    if config_file:
        options += ["-F", str(config_file)]  # -F: use this config file instead of ~/.ssh/config
```

These are the three options from "ssh for programs", plus `-F`. Which file `-F` names is decided once,
by `choose_config_file`: `ssh_config:` in `servers.yml`, else the `OUTPOST_SSH_CONFIG` variable, else
nothing (ssh's own `~/.ssh/config`). It refuses two different files, and a file that does not exist,
*before* any ssh call, because, as its docstring says, "ssh would only fail later, with exit 255, which
looks like a server that is down". The rules are in the [CLI reference](../reference/cli.md).

### The one place that starts ssh

`run`, `write`, `ip` and `facts` all end in `_run_with_ssh`; `put` and `get` end in `_copy_with_scp`,
the only place that starts scp. Here is the ssh one:

```python
        try:
            completed = subprocess.run(
                ["ssh", *ssh_options(self.connect_timeout, self.config_file), self.alias, wrap_with_markers(command)],
                input=stdin,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            logger.debug("[%s] %s: timed out after %ds", self.alias, label, timeout)
            raise Unreachable(
                f"[{self.alias}] `{label}` did not finish within {timeout}s; the server may be overloaded or "
                "the connection hung. Run it again, or log in and look."
            ) from None
```

The argument list is passed to `subprocess.run` as a list, so no local shell is involved: only the
remote shell parses the last element. `input=stdin` is what ssh forwards to the command's stdin, and
`capture_output=True` keeps stdout and stderr apart. A script that runs past its `timeout` makes
`subprocess.run` kill ssh and raise `TimeoutExpired`, which Outpost turns into `Unreachable`: from the
laptop, "did not finish in time" and "the connection broke" look the same, since nobody knows how far
the script got. scp gets a timeout too, from the file's size. Chapter
[17](17-python-for-systems-tools.md) is about `subprocess` itself.

### Markers: solving the 255 problem

`wrap_with_markers(command)` is the answer to "did ssh fail, or the command?". From
[`markers.py`](../../outpost/ssh/markers.py):

```python
    return "\n".join(
        [
            f"echo '{MARKER_CONNECTED}' >&2",  # >&2: print to stderr, not stdout
            as_root(command),
            "code=$?",  # $? is the exit code of the command that just ran
            f'echo "{MARKER_EXIT} $code" >&2',
            "exit $code",  # exit with the command's code, so ssh's exit code matches too
        ]
    )
```

The server prints `outpost-ssh: connected` to stderr first, then runs the command, then prints
`outpost-ssh: exit N`. Back on the laptop, `_run_with_ssh` reads stderr:

- no first marker: ssh never logged in. That raises `Unreachable`, whatever the exit code was.
- first marker but no last one: the connection broke halfway. Also `Unreachable`.
- both: the command ran to the end, and `N` is its real exit code, which goes into a `Result`.

The last marker must be the **last line** of stderr (`_MARKER_EXIT_AS_LAST_LINE` ends in `\Z`), so a
command that happens to print something similar earlier cannot fool it. And `without_markers` takes
both lines out again, so callers see only what the command printed. This is why the
[error hierarchy](../../outpost/ssh/errors.py) can promise: `Unreachable` means "ssh failed",
`CommandFailed` means "the command ran and failed".

### Root, the same way everywhere

```python
    return f'if [ "$(id -u)" = 0 ]; then {command}; else sudo -n {command}; fi'
```

`id -u` prints the user's number, and root's is always 0. Logged in as root, the command runs as it
is; logged in as anyone else, it runs under `sudo -n`, which fails instead of waiting at a password
prompt. That is the whole contract with a server, written in the
[package docstring](../../outpost/ssh/__init__.py): "The server needs only sshd, and a login that is root
or may use sudo without a password."

### Scripts on stdin, files on stdin

`Host.run` sends the script as stdin to `bash -s` (read the script from stdin), with
`set -euo pipefail` added on top:

```python
        script_on_stdin = ("set -euo pipefail\n" + script).encode()
        # bash -s: read the script from stdin.
        result = self._run_with_ssh("bash -s", script_on_stdin, label=_first_line(script), timeout=timeout)
```

So the command line ssh sends is only `bash -s`, wrapped in the markers; the script, with all its
quotes and lines, travels as data. Chapter [02](02-shell-scripts.md) is about that script.

`Host.write` needs stdin for the file's content, so its few steps go on the command line instead, as
`bash -c '...'` quoted with `shlex.quote`. No scp. `umask 077` comes first, so a new file is 600 until
`chmod` gives it its mode (chapter [04](04-users-and-permissions.md) explains the umask). The content
then goes to a `mktemp` file, and is copied over the file only when the two differ by sha256
(`replace_with_stdin_if_different` in [`commands.py`](../../outpost/ssh/commands.py)); the script
prints `changed` or `unchanged`, and `write` returns `True` or `False`. A step that must restart a
service when its config changed, and only then, uses that answer (chapter
[14](14-containers-and-docker.md)).

### `put`: a private folder, scp, then root

`Host.put` uploads a real file, such as the 100 MB Gitea binary, with scp. Because scp writes as the
ssh user, it takes three steps, as its docstring explains. First root makes a folder for it:

```python
def make_private_folder_for_ssh_user(parent: str) -> str:
    ...
    return f'folder=$(mktemp -d {parent}/outpost-XXXXXXXX) && chown {SSH_USER} "$folder" && echo "$folder"'
```

`mktemp -d` makes a folder with a random name and mode 700, and `chown` gives it to the ssh user
(`SSH_USER` is `"${SUDO_USER:-root}"`: sudo sets `SUDO_USER` to the user who called it). Then scp copies
the file into it, and a last `self.run(...)` makes the file `root:root` with its mode, `mv`s it into
place and removes the folder. The order matters: the file gets its owner and mode while only root and
the ssh user can see it, and `mv` keeps both. scp cannot use the markers, and it exits 1 both when the
server is down and when the file is missing, so every scp failure becomes a `CommandFailed` (and the
folder is removed).

### The tunnel

From [`tunnel.py`](../../outpost/ssh/tunnel.py):

```python
        self._ssh = subprocess.Popen(
            [
                "ssh",
                "-N",  # run no command on the server; only forward the port
                "-o",
                "ExitOnForwardFailure=yes",  # if the port can't be forwarded, exit instead of staying up
                *ssh_options(self.connect_timeout, self.config_file),
                "-L",  # -L here:port:there:port
                f"127.0.0.1:{self.port}:127.0.0.1:{self.remote_port}",
                self.alias,
            ],
```

`Popen` starts ssh in the background instead of waiting for it. `self.port` is a free port picked by
asking the kernel for port 0 (`_free_local_port`). `__enter__` then waits until that port accepts
connections, or until ssh exits, whichever comes first; `__exit__` stops ssh, politely and then by
force. [`gitea/connect.py`](../../outpost/gitea/connect.py) wraps every API session in one of these
tunnels, which is why "wherever `ssh gitea-1` works, the API works"
([architecture: Gitea](../architecture/gitea.md)).

### The lab's ssh config

[`lab.py`](../../outpost/lab.py) writes `lab/ssh_config`, one block per server:

```python
        f"Host {alias}\n  HostName {SERVERS[alias][0]}\n  User root\n  IdentityFile {key}\n"
        "  StrictHostKeyChecking no\n  UserKnownHostsFile /dev/null\n  LogLevel ERROR\n"
```

The lab servers are remade from scratch with new host keys on every `outpost lab up`, so their host
keys are neither checked nor stored. That is right for throwaway containers on your own laptop, and
wrong for any real server: keep host key checking on there.

## Try it

You need the lab: `outpost lab up` in a workspace (see [guide chapter 3](../guide/03-lab.md)). Run
these from the workspace folder.

The config file and a login:

```
cat lab/ssh_config
ssh -F lab/ssh_config lab-node-1 'id; hostname'
```

Quoting twice. The first prints your laptop's `$HOME`, the second the server's:

```
ssh -F lab/ssh_config lab-node-1 echo $HOME
ssh -F lab/ssh_config lab-node-1 'echo $HOME'
```

Exit codes come through. This prints `3`, then `255` for a server that does not exist:

```
ssh -F lab/ssh_config lab-node-1 'exit 3'; echo $?
ssh -F lab/ssh_config -o ConnectTimeout=3 nosuchserver true; echo $?
```

A script on stdin, the way `Host.run` sends it:

```
printf 'set -euo pipefail\nuname -a\ncat /etc/os-release | head -2\n' | ssh -F lab/ssh_config lab-node-1 bash -s
```

sudo without a prompt. Make a user that logs in with the lab key but is not root, then watch `sudo -n`
fail, and then work once the sudoers line is there:

```
ssh -F lab/ssh_config lab-node-1 'useradd -m -s /bin/bash -p "*" ada && mkdir -p ~ada/.ssh && cp /root/.ssh/authorized_keys ~ada/.ssh/ && chown -R ada:ada ~ada/.ssh'
ssh -F lab/ssh_config -l ada lab-node-1 'sudo -n id -u; echo "exit $?"'
ssh -F lab/ssh_config lab-node-1 'echo "ada ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/ada && chmod 440 /etc/sudoers.d/ada'
ssh -F lab/ssh_config -l ada lab-node-1 'sudo -n id -u; echo "SUDO_USER is $(sudo -n printenv SUDO_USER)"'
```

`-l ada` wins over `User root` in the file, because the command line comes first.

A tunnel by hand, after `outpost gitea setup`. In one terminal:

```
ssh -F lab/ssh_config -N -L 8443:127.0.0.1:443 lab-gitea
```

In another, Gitea's API through it (`-k` skips the certificate check here; chapter
[10](10-tls-and-pki.md) does it properly):

```
curl -k https://127.0.0.1:8443/api/v1/version
```

Every ssh and scp call of a whole command, with its exit code and time:

```
outpost --debug hosts --refresh
```

And `Host` itself, with its DEBUG log, from the workspace folder (use the Python that has Outpost
installed):

```
python3 -c 'import logging; from pathlib import Path; from outpost.ssh import Host
logging.basicConfig(level=logging.DEBUG)
print(Host("lab-node-1", config_file=Path("lab/ssh_config")).facts())'
```

## What went wrong here

[design/decisions.md](../../design/decisions.md) records no ssh failure as such: ssh itself held. The
lessons in this layer are in the code and its tests.

**A reason with a quote in it.** `outpost egress <target> open --reason "..."` passes the reason to the
seal script on the server, through the command line ssh sends. It used to go in unquoted. "can't
build" broke the command, and a reason containing `$(...)` *ran on the server as root*, because the
remote shell parses the command line. Now `_seal_command` in [`egress.py`](../../outpost/egress.py)
passes it through `shlex.quote`, and
`test_a_reason_with_quotes_reaches_the_egress_log_as_typed` in
[`tests/test_infra.py`](../../tests/test_infra.py) proves it. Lesson: anything that goes on an ssh
command line is parsed by a shell on the other side. Quote it, or send it on stdin.

**Secrets on command lines.** Every user on a server can see every process's command line (`ps`, or
`/proc/<pid>/cmdline`). So the Gitea API token, the runner registration token and the admin password
never go on one: they travel in the script on stdin, or in a here-document that curl reads (`-H @-`,
`-K -`). See `token_works` in [`gitea/service.py`](../../outpost/gitea/service.py) and
`_change_password` in [`gitea/setup/admin.py`](../../outpost/gitea/setup/admin.py). Chapter
[02](02-shell-scripts.md) shows the here-documents.

**A predictable path in `/tmp`.** `put` used to scp into `/tmp/outpost-<name>` and `mv` it into
place. Any user on the server could create that path first, as a file they could rewrite before root
moved it into `/usr/local/bin`; and `mv` kept the ssh user as the owner of what root installed. Now the
file goes through a fresh `mktemp -d` folder and is made `root:root` before it moves
([design/changes/0005](../../design/changes/0005-secrets-and-file-modes.md)). Lesson: a shared folder
like `/tmp` is shared with every user; a name you can guess is a name someone else can take first.

**A hung server ended `outpost` with a traceback.** `_run_with_ssh` passed `timeout=` to
`subprocess.run` but never caught `subprocess.TimeoutExpired`, which is not an `SshError`. A node
that hung during `infra verify` ended the command with a Python traceback, and `outpost hosts
--refresh` stopped at it instead of listing it as unreachable. Now a timeout is `Unreachable`, with
the server, the script's label and the timeout in the message
(`test_a_hung_ssh_command_is_unreachable_with_the_label_and_timeout` in
[`tests/test_ssh.py`](../../tests/test_ssh.py)). Lesson: every exception a call can raise is part of
its contract; a timeout you ask for is one of them.

**A config file that does not exist looks like a dead server.** Before `choose_config_file` checked
it, a wrong `ssh_config:` path made every ssh call exit 255, and every server looked unreachable. Now
the error names the file. Lesson: check what you can check before the first network call, because
afterwards every mistake looks like the network.

## Exercises

1. **Test the markers.** [`markers.py`](../../outpost/ssh/markers.py) has no unit test of its own.
   Add tests to [`tests/test_ssh.py`](../../tests/test_ssh.py) that build stderr texts by hand and
   check `ssh_logged_in`, `command_finished`, `exit_code` and `without_markers`: a command that exits
   255 (both markers, code 255), a login that failed (no markers), a connection that broke (first
   marker only), and a command that prints `outpost-ssh: exit 0` itself before failing with 2.
2. **Run a wrapped command for real.** In a test, run `bash -c` on
   `wrap_with_markers("sh -c 'exit 255'")` with `subprocess.run`, the way `tests/test_ssh.py` already
   runs `ADDRESS_ON_DEFAULT_ROUTE`, and check that its stderr gives `exit_code(...) == 255` and that
   `bash` itself exited 255 too. Your laptop user is not root, so `as_root` would add `sudo -n`:
   replace it for the test with pytest's `monkeypatch.setattr(markers, "as_root", lambda c: c)`.
3. **Keep idle connections alive.** A long `apt-get upgrade` prints nothing for minutes, and some
   firewalls drop quiet connections. Add `-o ServerAliveInterval=15` to `ssh_options`. Which existing
   test in [`tests/test_lab.py`](../../tests/test_lab.py) checks the options, and does it still pass?
   What does `ServerAliveCountMax` do with it (`man ssh_config`)?
4. **sudo with a password.** Using the user `ada` from "Try it", remove `/etc/sudoers.d/ada` and point a
   `Host` at ada (a second ssh config file with `User ada`). Run
   `host.run("id -u", raise_on_failure=True)`. Which error do you get, `Unreachable` or
   `CommandFailed`, and why is that the right one? What does `host.run("id -u")` return without
   `raise_on_failure`?
5. **Read the DEBUG log.** Run `outpost --debug infra verify <name>` against the lab. How many ssh
   calls does one node take, and which one is the slowest? Then read `_first_line` in
   [`ssh/host.py`](../../outpost/ssh/host.py): the label you see is a script's first line. Why must a
   script that carries a secret never have it there, and which test checks it
   (`test_no_script_that_carries_a_secret_shows_it_in_its_label`)?

## Further reading

- `man ssh`, `man ssh_config`, `man sshd_config`, `man ssh-keygen`, `man scp`: the OpenSSH manuals,
  also at [man.openbsd.org/ssh](https://man.openbsd.org/ssh) and
  [man.openbsd.org/ssh_config](https://man.openbsd.org/ssh_config)
- [RFC 4251](https://www.rfc-editor.org/rfc/rfc4251): the ssh protocol architecture;
  [RFC 4254](https://www.rfc-editor.org/rfc/rfc4254): channels, commands and port forwarding
- [OpenSSH 9.0 release notes](https://www.openssh.com/txt/release-9.0): scp switches to SFTP
- `man sudo`, `man sudoers`: `-n`, `NOPASSWD`, `SUDO_USER`
- [Architecture: Gitea](../architecture/gitea.md), "Reaching the API from the laptop"

**Next:** [02 · Shell scripts that run on servers](02-shell-scripts.md)
