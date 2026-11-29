# 20 · Thinking about security

## What you will learn

- What an air gap is, what it protects against, and what it does not
- Threat modelling from zero: assets, adversaries, trust boundaries, and the questions to ask at each
- Least privilege, with a real example: a token whose scopes are a root password
- Defence in depth: several independent layers, each enough on its own for some failures
- Keeping secrets off command lines, and where they go instead (stdin, here-documents, the environment)
- The supply chain: what is checked on the way in, and what is not
- How a web page in your browser can attack a server on `localhost`, and the four defences against it
- The limits: what the seal does not do, and who is root where

## Why Outpost needs it

Outpost's whole job is a security property: servers that need nothing from outside Gitea and cannot get
anything from outside Gitea. It is also a tool that holds every private key of the system on one
laptop, runs scripts as root on every server, and serves a dashboard that can start those scripts. A
tool like that has to be clear about what it promises, what it trusts, and where the promise ends.
[`docs/architecture/security.md`](../architecture/security.md) is the precise statement; this chapter
teaches the thinking behind it.

## The idea

### What an air gap is

An **air gap**, strictly, is a network with no physical connection to the internet. Data crosses it on
a carried medium: a USB stick, a disk. Outpost builds the usual practical version: servers that may sit
on a network with a route out, but whose *outbound* traffic the kernel firewall refuses, except to one
internal server (Gitea) and private ranges. Everything they need arrives through Gitea, which was filled
from a box fetched outside.

What that protects against:

- **Phoning home.** Malware or a compromised dependency on a node cannot download its second stage or
  send data out over the internet.
- **Surprise dependencies.** A build that quietly fetches something at build time fails at once instead
  of working until the day that site is down or changed.
- **Upstream changes.** What runs is what was fetched and reviewed, not whatever a registry serves today.

What it does not protect against:

- Anything that comes *in* through the gap. The box is the gap's door: a malicious package in the box is
  served by Gitea like a good one.
- Anyone with root on a node: the seal is a firewall rule, and root can remove it.
- Inbound attacks: the seal is about outbound traffic only.
- Covert channels through what is still allowed. DNS is the classic one: if a node may ask any resolver,
  data can be encoded in the names it asks for.

### Threat modelling

A **threat model** is a written answer to four questions (Adam Shostack's framing): What are we
working on? What can go wrong? What are we going to do about it? Did we do a good job? Three words
make the second question concrete:

- **Assets**: what is worth protecting. Here: the CA's private key, the API token, the admin password,
  the box, Gitea's data, the workloads on the nodes.
- **Adversaries**: who might attack, and what they can already do. A compromised package running in a
  container. A user without root on a server. Someone who can push to a repository. A web page open in
  the operator's browser. A thief with the laptop.
- **Trust boundaries**: lines where data or control passes between parts that trust each other
  differently. Every boundary is a place to ask: who can send what across it, and what checks it?

```mermaid
flowchart LR
    subgraph internet["Internet (untrusted)"]
        mirrors["PyPI, npm, Docker Hub,<br/>distro archives, GitHub"]
        web["any web page"]
    end
    subgraph laptop["Laptop (trusted: holds secrets/)"]
        cli["outpost CLI"]
        ui["dashboard 127.0.0.1"]
        box["box/"]
    end
    subgraph system["Air-gapped system"]
        gitea["Gitea server<br/>(sealed)"]
        nodes["nodes, sealed<br/>workloads, runner jobs as root"]
    end
    mirrors -- "fetch: TLS, sha256 manifest" --> box
    web -. "browser requests to localhost" .-> ui
    cli -- "ssh as root" --> gitea
    cli -- "ssh as root" --> nodes
    box -- "upload through ssh tunnel" --> gitea
    nodes -- "HTTPS, private CA" --> gitea
```

A useful checklist for each boundary is **STRIDE**: Spoofing (pretending to be someone), Tampering
(changing data), Repudiation (denying an action), Information disclosure, Denial of service, Elevation of
privilege.

### Least privilege

Give each part the smallest power that lets it do its job. Then a part that is stolen or misused can do
only that much. In practice: a service runs as its own user, not root; a token has the scopes it needs,
not "all"; a key file is readable by its owner only. The hard part is honesty: "all" is always more
convenient, and the cost only shows on the day the thing leaks.

### Defence in depth

Do not rely on one control. Stack independent layers, so that a failure of one is caught by the next:
configuration that points every client at the right place, a firewall that blocks what configuration
missed, a second firewall copy that other software cannot override, and checks that prove the result.
The layers should fail *differently*: two copies of the same rule in the same place fail together.

### Secrets on command lines

On Linux every process's command line is in `/proc/<pid>/cmdline`, which by default any user can read;
`ps -ef` shows it. A password passed as `--password hunter2` is visible to every user of the machine
while the program runs, and may land in shell history and audit logs. Better places:

- **stdin**: the program reads the secret from its standard input. curl does this with `-H @-` (headers
  from stdin) and `-K -` (a whole config, including `user = ...`, from stdin).
- **a here-document** in a script: `cmd <<'END'` feeds the lines up to `END` to `cmd`'s stdin. Quoting
  the delimiter (`'END'`) stops the shell from expanding `$` inside.
- **the environment**: `/proc/<pid>/environ` is readable only by the process's owner and root. Weaker
  than stdin (child processes inherit it), much better than argv.
- **a file with mode 0600**, named on the command line: the name is public, the content is not.

### The supply chain

The **supply chain** is everything between the author of a package and your server: the registry, the
network, the build, the mirror. Integrity checks (chapter [11](11-integrity.md)) answer "is this the file
I meant?" at different points:

- TLS to the mirror proves you talked to the mirror, not that the mirror served a good file.
- A **pin by hash** (sha256 written in advance) proves the file is the one someone reviewed.
- A **signature** proves who vouched for a set of files.
- A **content address** (an OCI digest) proves the bytes match the name you asked for.

None of these says the content is *safe*. They say it is the content you chose.

### Attacks on `localhost` through the browser

A server on `127.0.0.1` cannot be reached from another machine. But the browser on the same laptop runs
code from every page you open, and that code can send requests to `http://127.0.0.1:8484`. Four tricks
matter:

1. **Cross-site "simple" requests.** A page can send a POST to any URL without asking first, if its
   `Content-Type` is `text/plain`, `application/x-www-form-urlencoded` or `multipart/form-data` (a plain
   HTML form can do it too). The page cannot read the answer, but the server has already acted.
2. **Preflight.** Any other request (a POST with `application/json`, a PUT, a DELETE) makes the browser
   first send `OPTIONS` and ask permission (CORS). A server that does not grant it is never sent the real
   request.
3. **The `Origin` header.** A browser sends `Origin: https://the-page.example` on cross-site writes; the
   server can refuse foreign origins.
4. **DNS rebinding.** A page at `evil.example` makes its name resolve to `127.0.0.1` after the page has
   loaded. Its scripts then talk to your local server *as the same origin*, so the browser lets them read
   the answers. The defence is the `Host` header: the request still says `Host: evil.example:8484`, and a
   server that only answers to `127.0.0.1` and `localhost` refuses it.

## Where it is in the code

### Least privilege: the token and the Gitea service

[`gitea/setup/files.py`](../../outpost/gitea/setup/files.py):

```python
# No write:admin and no write:user: a stolen secrets/gitea-token cannot take over the server.
TOKEN_SCOPES = "write:organization,write:repository,write:package,read:user,read:misc"
```

Runners are registered on the organisation, not the instance, which is what made an admin scope
unnecessary ([`gitea/client.py`](../../outpost/gitea/client.py):
`/api/v1/orgs/{org}/actions/runners/registration-token`). The integration suite checks the token gets
403 from `/api/v1/admin/users` (chapter [18](18-testing-infrastructure-code.md)).

The same file's systemd unit runs Gitea as user `git`, with exactly one capability, to bind port 443:

```
User=git
Group=git
...
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
```

(chapter [04](04-users-and-permissions.md) explains capabilities and `NoNewPrivileges`). `app.ini` turns
off sign-up (`DISABLE_REGISTRATION = true`). On the laptop, `Workspace.write_secret` creates every file
in `secrets/` with mode 0600 before the value goes in, and [`pki.py`](../../outpost/pki.py) sets 0600 on
the keys it makes. On a server, `Host.write` writes under `umask 077`, so `app.ini` and `gitea.key` are
never readable by others, not even between `cat` and `chmod`; Gitea's backups are readable only by root
and the ssh user, on the server and on the laptop ([chapter 19](19-day-two.md)).

### Defence in depth: the seal

Four layers, from [`egress.py`](../../outpost/egress.py) and the client configuration:

1. Every client on a node (pip, npm, apt, apk, dnf, Docker, containerd) is configured to use Gitea, so
   nothing *tries* to go elsewhere (chapter [12](12-package-managers.md)).
2. The `OUTPOST` chain in the `filter` table, hooked into `OUTPUT`, `FORWARD` and `DOCKER-USER`, rejects
   everything else at once.
3. The same chain again in the `security` table, which the kernel consults after `filter` and which
   Docker, kube-proxy, kube-router and flannel do not write to, drops what any of them accepted ahead of
   us (chapter [08](08-firewall.md)).
4. `verify` proves the result from the node: the public internet is rejected, routed traffic is sealed,
   sources point at Gitea *and only* Gitea.

The chain lets through, in order: loopback, replies (`ESTABLISHED,RELATED`), DNS on port 53, the Gitea
address, the private ranges and `allow:` addresses:

```bash
    $ipt -t $t -A $CHAIN -p udp --dport 53 -j RETURN
    $ipt -t $t -A $CHAIN -p tcp --dport 53 -j RETURN
    $ipt -t $t -A $CHAIN -d "$GITEA_IP" -j RETURN
```

Note the DNS rule has no destination: any resolver. Every seal and open is appended to
`/var/log/outpost-egress.log` with the time, `${SUDO_USER:-root}` and the reason: non-repudiation, for
the flips made through the script.

### Secrets off command lines

[`gitea/service.py`](../../outpost/gitea/service.py) checks the token with curl reading the header from
a here-document:

```python
    result = host.run(
        "curl -sk --max-time 5 -o /dev/null -w '%{http_code}' -H @- https://127.0.0.1/api/v1/user "
        f"<<'{TOKEN_HEADER_END}'\nAuthorization: token {token}\n{TOKEN_HEADER_END}"
    )
```

And the whole script reaches the server on ssh's stdin (`bash -s`, [chapter 01](01-ssh.md)), so the
token is on no command line on the laptop either. [`gitea/setup/admin.py`](../../outpost/gitea/setup/admin.py)
lets Gitea generate the admin password (`--random-password`) and, to set a saved one back, hands curl its
whole request with `-K -`, quoting values for curl's config format in `_curl_quoted`. The runner's
registration token goes in an environment variable (`register_script` in
[`infra/runner.py`](../../outpost/infra/runner.py)):

```python
        f"HOME={RUNNER_HOME} GITEA_RUNNER_REGISTRATION_TOKEN={shlex.quote(registration_token)} "
```

A command line is not the only place a secret leaks. `Host.run` names each script by its first line
in the debug log (`outpost --debug`) and in an `Unreachable` error, so no script that carries a
secret may have it on its first line. One did: the swarm join, `docker swarm join --token
SWMTKN-...`, whose first 70 characters were its label. It now starts with a comment line, and
`test_no_script_that_carries_a_secret_shows_it_in_its_label` in
[`tests/test_infra.py`](../../tests/test_infra.py) checks every script that carries one. The swarm
token is still on `docker`'s command line on the joining worker for a moment, because Docker reads
it from nowhere else: a known limit, written down in [limits](../reference/limits.md).

Three unit tests hold these in place: `test_the_token_is_never_on_a_command_line`,
`test_admin_password_never_on_a_command_line` and `test_token_works_hands_curl_the_header_on_stdin`
(which runs the script with a fake curl that records its argv and its stdin) in
[`tests/test_gitea_setup.py`](../../tests/test_gitea_setup.py).

### The supply chain: what is and is not checked

Checked:

- `fetch` downloads over TLS, and every download goes through `.part` and is hashed as it streams
  ([chapter 17](17-python-for-systems-tools.md)).
- The box has a manifest with every file's sha256; `upload` refuses a box that does not match it,
  in both directions: a listed file missing or changed, or a file in a kind's folder that is not
  listed (`verify_manifest` in [`box.py`](../../outpost/box.py)).
- `outpost pack` signs the manifest with ed25519, and `upload` refuses a signature that does not match
  `pki/box.pub`. A box from elsewhere must be signed
  ([`gitea/upload.py`](../../outpost/gitea/upload.py)):

  ```python
    if own_box:
        log(f"box/ is this workspace's own and not signed, which is fine: it never left this machine ({problem})")
    elif allow_unsigned:
        log(f"warning: {problem}; uploading it anyway (--allow-unsigned)")
  ```

  and otherwise it raises. Only the workspace's own `box/`, which never left the laptop, may be
  unsigned; `--allow-unsigned` is the explicit way to say "I trust where this came from".
- Image blobs are downloaded with `sha256=` their digest ([`oci/registry.py`](../../outpost/oci/registry.py)).
- The pinned downloads in [`versions.py`](../../outpost/versions.py) carry a sha256 each
  (`PINNED_SHA256`), copied from the projects' checksum files, and
  [`fetch/files.py`](../../outpost/fetch/files.py) passes it to `http.download`. The k3s installer
  is the `install.sh` of the pinned k3s tag, pinned the same way.

Not checked, and worth knowing:

- The Docker static tgz has no pin: Docker publishes no checksum for 29.9.2. TLS to
  download.docker.com is the only check for that one file.
- A pin proves "the same bytes as on the day it was copied", nothing more. Copying the checksum from
  the same server as the file is trust on first use; it stops a changed file or a bad mirror later,
  not a release that was bad from the start.
- Python lockfile hashes are dropped ([chapter 11](11-integrity.md)).
- Content is not vetted. If a lockfile pins a malicious version, the box contains it. The gain is that
  the list is explicit and reviewable (`outpost needs`).

### The dashboard's defences: `ui/server.py`

[`ui/server.py`](../../outpost/ui/server.py) binds to `127.0.0.1` only, and checks every request in
`_refused` before routing it:

```python
        host = self.headers.get("Host", "")
        if _host_name(host) not in LOCAL_NAMES:
            return f"the dashboard answers only to 127.0.0.1 or localhost, not {host or 'no Host header'}"
        if self.command == "GET":
            return None
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{host}":
            return f"requests from {origin} may not change anything here"
        takes_json = self.command == "POST" or (self.command == "PUT" and path in JSON_PUT_PATHS)
        sends_json = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() == JSON_TYPE
        if takes_json and not sends_json:
            return f"send the body as {JSON_TYPE}"
        return None
```

Map it to the four tricks: the `Host` check stops DNS rebinding, for reads too. The `Origin` check
stops a foreign page's writes (a missing `Origin`, as from curl, is allowed: that is not a browser
page). The JSON requirement means a "simple" cross-site POST is refused, and a JSON one needs a
preflight, which this server never grants: `BaseHTTPRequestHandler` answers `OPTIONS` with 501, since
there is no `do_OPTIONS`. `test_a_foreign_web_page_cannot_run_commands` in
[`tests/test_ui.py`](../../tests/test_ui.py) starts with the bug it fixed: "POST /api/run took any Origin
and a text/plain body".

Behind that, what the page may do is narrow. [`ui/runs.py`](../../outpost/ui/runs.py) starts only
commands in `ALLOWED_COMMANDS`, one at a time, as an argument list (no shell):

```python
    if not args or args[0] not in ALLOWED_COMMANDS:
        raise PermissionError(f"command not allowed: {' '.join(args)}")
```

`past_run` accepts only ids that match `[0-9-]+-[a-z]+`, so a run id cannot name a file outside
`state/runs/`; the editable files are limited to `servers.yml`, `mirrors.yml` and the YAML in `needs/`
and `checks/` ([`ui/files.py`](../../outpost/ui/files.py)); ssh aliases must match
`[A-Za-z0-9._-]+` ([`ui/reach.py`](../../outpost/ui/reach.py)).

### What the seal does not do

From [`docs/architecture/security.md`](../architecture/security.md) and
[`docs/reference/limits.md`](../reference/limits.md):

- **Root on a node can open the internet.** `outpost-egress open` is one command. The log records flips
  made through the script, not someone typing `iptables -F`.
- **Who can push a workflow is root on the first node.** `outpost-runner.service` has no `User=`, so
  every `run:` step runs as root, and a separate user would not help much: deploying needs `docker` or
  the k3s admin config, both root in all but name.
- **Inbound traffic is untouched.** Use your provider's firewall.
- **Private ranges are allowed**, and DNS to any resolver.
- **The laptop is trusted.** It holds `secrets/` and the CA key, and it is where fetch meets the
  internet. If the CA key may have leaked, `outpost pki rotate` replaces it (chapter
  [19](19-day-two.md)).

## Try it

On the laptop:

```
.venv/bin/python -m pytest -q tests/test_ui.py -k foreign -v
.venv/bin/python -m pytest -q tests/test_gitea_setup.py -k command_line -v
```

With the dashboard running (`outpost ui --port 8484` in a workspace), play the attacker with curl:

```
curl -s -X POST -H 'Content-Type: text/plain' -d '{"args":["needs"]}' http://127.0.0.1:8484/api/run
curl -s -X POST -H 'Content-Type: application/json' -H 'Origin: https://evil.example' -d '{"args":["needs"]}' http://127.0.0.1:8484/api/run
curl -s -H 'Host: evil.example:8484' http://127.0.0.1:8484/api/overview
curl -s -X OPTIONS -i http://127.0.0.1:8484/api/run | head -1
```

The first three get 403 with the reason; the last shows the 501 a preflight would get.

On the lab, after `outpost gitea setup`: what a stolen token can and cannot do.

```
TOKEN=$(cat secrets/gitea-token)
ssh -F lab/ssh_config lab-gitea "curl -sk -o /dev/null -w '%{http_code}\n' -H @- https://127.0.0.1/api/v1/admin/users" <<< "Authorization: token $TOKEN"
```

403. And what a command line shows to everyone:

```
ssh -F lab/ssh_config lab-node-1 'bash -c "sleep 30; true" demo --password=hunter2 & sleep 1; ps -ef | grep [h]unter2'
```

The command returns when the `sleep 30` ends. You will see the made-up password at least twice: in the `bash` you started, and in the shell that sshd
started to run this very command line. That second one is why Outpost sends its scripts on ssh's stdin
(`bash -s`) instead of on the ssh command line.

Finally, the seal's backstop and its log:

```
ssh -F lab/ssh_config lab-node-1 'iptables -t security -S OUTPOST; tail -3 /var/log/outpost-egress.log'
```

## What went wrong here

**A token with `--scopes all` is a root password.** The first version kept an all-scope admin token in
`secrets/gitea-token` because it was convenient. It could create users and change the admin password:
whoever read that file owned Gitea, and through it every node's packages. Now the token has
`write:organization, write:repository, write:package, read:user, read:misc`, which covers uploads, the
demo repository and runner registration, and the runners belong to the organisation instead of the
instance, which is what made the admin scope unnecessary. The integration suite checks that the token
gets a 403 from the admin API. Least privilege usually needs a small redesign, not only a smaller list.

**Being first in `FORWARD` cannot be promised.** With the seal hooked into `FORWARD`, a fresh node still
leaked: k3s starts after the seal, and kube-router, kube-proxy and flannel each insert at the top of the
chain, kube-router with a rule that accepts all policy-compliant pod traffic. The fix was the `security`
table copy, which nothing else writes to. Defence in depth means a layer *that other software cannot
reorder*, not a second rule in the same contested chain.

**A dashboard any page could drive.** `POST /api/run` once took any `Origin` and a `text/plain` body. A
"simple" cross-site request needs no preflight, so any web page open in the browser could have started
`outpost` commands on the laptop. The `Origin`, JSON and `Host` checks above are the fix, and the test
names the bug.

## Exercises

1. **Close the window on new secrets.** `Workspace.write_secret` in
   [`workspace.py`](../../outpost/workspace.py) once wrote the file and *then* set mode 0600, so for a
   moment it had the default mode (often 0644). Read the fix (`os.open` with 0o600, then `fchmod`) and
   `test_a_secret_is_600_before_its_value_is_written` in
   [`tests/test_workspace.py`](../../tests/test_workspace.py). Why does the test set the umask to 022,
   and why does it also try a secret file that already exists with 0644? `pki.py` writes keys with
   openssl and `chmod`s them after: find out (`strace -f -e trace=openat`) which mode openssl creates
   `-keyout` files with.
2. **Backups are secrets too.** A backup archive holds `app.ini` (Gitea's `SECRET_KEY` and
   `INTERNAL_TOKEN`), `gitea.key` and the database. Before
   [design/changes/0005](../../design/changes/0005-secrets-and-file-modes.md),
   `_archive_on_server` in [`gitea/backup.py`](../../outpost/gitea/backup.py) made it 644 in a 755
   folder, because `scp` logs in as the ssh user. Now the folder belongs to the ssh user with 700. On a
   lab Gitea, run `outpost gitea backup --keep-on-server`, then, as a user that is neither root nor the
   ssh user (`useradd -m eve; runuser -u eve -- ls /var/tmp/outpost-backups`), try to list the folder.
   What does `stat -c '%U %a'` say about the folder and the archive? Which line of the script would you
   change to let a backup operator group read archives, and what would that cost?
3. **Who decides a box is trusted?** `outpost upload` refuses an unsigned box from elsewhere unless
   `--allow-unsigned` is given (read `_check_signature` in
   [`gitea/upload.py`](../../outpost/gitea/upload.py) and
   [design/changes/0009](../../design/changes/0009-cli-errors-and-supply-chain.md)). Write the
   threat each case answers: the own `box/`, a signed archive, an unsigned folder on a USB stick.
   Which one does the flag reopen, and who carries that risk?
4. **Pin by hash.** `PINNED_SHA256` in `versions.py` holds a sha256 for each pinned file. What does
   it cost every time a version is bumped, and which test reminds you? `k3s-install` used to come
   from `get.k3s.io`, which could never have a fixed hash: why, and what changed so it could?
5. **Option injection.** `SSH_ALIAS` in [`ui/reach.py`](../../outpost/ui/reach.py) allows an alias that
   starts with `-`, and the alias is passed to `ssh` as an argument. What could `-oProxyCommand=...` not
   do here, and what could `-Fsomething` do? Fix it by refusing a leading `-` (or by passing `--` before
   the alias) and add a case to `test_ssh_check_rejects_odd_aliases` in
   [`tests/test_ui.py`](../../tests/test_ui.py).
6. **Write a threat model.** For one boundary in the diagram above (say, nodes to Gitea), list the
   STRIDE threats, the control Outpost has for each, and the ones it accepts. Compare with
   [`docs/architecture/security.md`](../architecture/security.md).

## Further reading

- OWASP: [Threat Modeling Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Threat_Modeling_Cheat_Sheet.html)
- Adam Shostack: [the Four Question Framework](https://github.com/adamshostack/4QuestionFrame)
- Microsoft: [the STRIDE threat model](https://learn.microsoft.com/en-us/azure/security/develop/threat-modeling-tool-threats)
- OWASP: [Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)
- MDN: [Cross-Origin Resource Sharing (CORS)](https://developer.mozilla.org/en-US/docs/Web/HTTP/CORS),
  including "Simple requests"
- OWASP: [Cross-Site Request Forgery Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)
- `man 5 proc`: `/proc/pid/cmdline`, `/proc/pid/environ`, and the `hidepid` mount option
- [SLSA](https://slsa.dev/), a framework for supply-chain integrity
- Gitea: [API usage](https://docs.gitea.com/development/api-usage), tokens and their scopes
