# Following three commands through the code

The [overview](overview.md) names the pieces. This page follows three real commands through them,
function by function, from the command line to the bytes that go over ssh. Open the files as you
read: every name below is the real name in the source, and every link goes to the file.

The three commands, on the lab (`outpost lab up`):

1. `outpost fetch`: the laptop downloads the box. No server is touched.
2. `outpost gitea setup`: Gitea is installed on `lab-gitea` and the server is sealed.
3. `outpost infra setup dev`: the Compose node `lab-node-1` is configured, sealed, given Docker from
   Gitea, and verified.

The [code map](code-map.md) lists every module with one line each, if you want the whole tree first.

## What every command shares

Every command starts the same way, in three files.

**[`outpost/cli/main.py`](../../outpost/cli/main.py).** `main()` calls `build_parser()`, which asks
each module in `COMMANDS` to add its subcommand (`add_parser(commands)`). Each one sets `args.run` to
its own `run` function. `main()` calls `args.run(args)` and turns the errors it expects
(`EXPECTED_ERRORS`: `ConfigError`, `RuntimeError`, `SshError`, `HttpError`, `ValueError`) into one
line on stderr, `error: <what to do>`, and exit code 1. Ctrl-C is exit code 130.

**[`outpost/system.py`](../../outpost/system.py).** The command's `run` calls
`AirGappedSystem.load(args.dir)`. That opens the workspace (`Workspace.open`, which raises
`ConfigError` when there is no `servers.yml`), reads `servers.yml` (`load_servers` in
[`config/servers.py`](../../outpost/config/servers.py)), and chooses the ssh config file
(`choose_config_file` in [`ssh/options.py`](../../outpost/ssh/options.py): `ssh_config:` in
`servers.yml`, else the `OUTPOST_SSH_CONFIG` variable, else ssh's own `~/.ssh/config`; the lab's
`servers.yml` says `ssh_config: lab/ssh_config`). The system object
then hands out what the steps need: `system.servers` (the config), `system.mirrors` (read on first
use), `system.state("gitea")` and `system.secret("gitea-token")` (read from disk on every call),
and `system.host(alias)`, `system.gitea_host` and `system.nodes("dev")`, which make one `Host` per
alias and keep it.

**[`outpost/cli/output.py`](../../outpost/cli/output.py).** Commands print with `say()`. The
modules below the CLI do not print their messages: they get `log=say` as an argument and call
`log(...)` (only `http.py` writes download progress and retries to stderr itself). The
dashboard runs the same commands and streams the same lines.

### How a Host reaches a server

Everything that happens on a server goes through four methods of `Host` in
[`outpost/ssh/host.py`](../../outpost/ssh/host.py). Two private methods start the only ssh and scp
processes in Outpost:

| method | what goes over ssh |
|---|---|
| `run(script)` | `ssh <options> <alias> '<wrapped "bash -s">'`, with `set -euo pipefail` and the script on stdin |
| `write(path, content)` | `ssh ... 'bash -c "mkdir -p; umask 077; cat > tmp; replace path if its sha256 differs; chmod mode; stat"'`, with the content on stdin; returns whether the file changed |
| `put(local, remote)` | a `run` that makes a private folder in `/tmp` (or `via=`) with `mktemp -d` for the ssh user, `scp` into it, then a `run` that makes the file `root:root` with its mode, moves it into place and removes the folder |
| `get(remote, local)` | `scp <alias>:<remote> <local>` |

`<options>` come from `ssh_options()`: `BatchMode=yes` (never ask for a password),
`ConnectTimeout`, `LogLevel=ERROR`, and `-F <file>` when a config file was chosen.
`wrap_with_markers()` in [`ssh/markers.py`](../../outpost/ssh/markers.py) wraps every command:

```
echo 'outpost-ssh: connected' >&2
if [ "$(id -u)" = 0 ]; then bash -s; else sudo -n bash -s; fi
code=$?
echo "outpost-ssh: exit $code" >&2
exit $code
```

So a command runs as root, directly or with `sudo -n` (no password prompt, ever). When ssh returns,
`_run_with_ssh` reads the markers back: no "connected" line means ssh never logged in
(`Unreachable`), no "exit" line means the connection broke halfway (`Unreachable`), and otherwise
the number is the command's real exit code, in a `Result`. With `raise_on_failure=True`, a failed
command raises `CommandFailed`.

`Tunnel` in [`ssh/tunnel.py`](../../outpost/ssh/tunnel.py) is the fifth way: a background
`ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:<free port>:127.0.0.1:443 <alias>`, open while a
`with` block runs. Gitea's API is reached only through it.

## 1. `outpost fetch`

```mermaid
sequenceDiagram
    participant CLI as cli/fetch.py
    participant N as needs/
    participant F as fetch/
    participant K as fetch/<kind>.py
    participant B as box.py
    participant W as state/fetch.json

    CLI->>N: all_needs(system)
    N-->>CLI: Needs (needs files + pinned files + tinyproxy)
    CLI->>F: fetch_into_box(system, needs, only, log)
    loop files, images, pypi, npm, apt, apk, rpm
        F->>K: fetch(needs.<kind>, box, mirrors, arch)
        K-->>F: counts and a failed list
    end
    F->>B: write_manifest(box)
    F->>W: system.write_state("fetch", results)
    F-->>CLI: results
    CLI->>CLI: say the box size, list failures, exit 0 or 1
```

`run` in [`cli/fetch.py`](../../outpost/cli/fetch.py) loads the system and turns `--only` into a set
of kinds.

**The needs.** `all_needs(system)` in [`needs/pinned.py`](../../outpost/needs/pinned.py) builds one
`Needs` ([`needs/model.py`](../../outpost/needs/model.py)) from three sources:

1. `load_needs(workspace.needs_dir)` in [`needs/needs_file.py`](../../outpost/needs/needs_file.py)
   reads every `needs/*.yml` and merges them. A `file:` under `pypi` is read by
   `read_python_lockfile` ([`python_lockfiles.py`](../../outpost/needs/python_lockfiles.py):
   requirements, poetry, uv, Pipfile); a `file:` under `npm` by `read_js_lockfile`
   ([`js_lockfiles.py`](../../outpost/needs/js_lockfiles.py): package-lock, pnpm, yarn).
2. `versions.pinned_files(mirrors, infra_types, arch)` in
   [`versions.py`](../../outpost/versions.py) adds the pinned downloads: Gitea always; CoreDNS and
   the runner when `servers.yml` has an infrastructure; Docker, Compose and buildx for compose and
   swarm; k3s, its airgap images and its installer for k3s. `add_pinned_files` puts them in
   `needs.files`.
3. With an `egress_proxy` in `servers.yml`, `add_proxy_package` adds `tinyproxy` to the apt or rpm
   needs of the proxy host's distro.

**The kinds.** `fetch_into_box` in [`fetch/__init__.py`](../../outpost/fetch/__init__.py) calls
`fetch_all`, which runs one function per kind, in this order: files, images, pypi, npm, apt, apk,
rpm. A kind that raises is recorded as `{"error": ...}` and the next kind still runs. Inside a kind,
one item that fails goes into its `failed` list and the rest still run.

| kind | module | how |
|---|---|---|
| files | [`fetch/files.py`](../../outpost/fetch/files.py) | plain HTTP downloads (`outpost/http.py`) into `box/files/<name>/<version>/` |
| images | [`fetch/images.py`](../../outpost/fetch/images.py) | `oci.Registry(...).pull(ref, dest, arch)`: the registry API over HTTP, no Docker; an image with an `index.json` in the box is skipped |
| pypi | [`fetch/pypi.py`](../../outpost/fetch/pypi.py) | `pip download` with `--only-binary=:all:`, the needs file's Python version and the manylinux tags for the arch; one by one with sdist fallback if that fails |
| npm | [`fetch/npm.py`](../../outpost/fetch/npm.py) | the tarball URL from the lockfile (or the registry), checked against its `integrity` |
| apt, apk, rpm | [`fetch/apt.py`](../../outpost/fetch/apt.py), [`apk.py`](../../outpost/fetch/apk.py), [`rpm.py`](../../outpost/fetch/rpm.py) | `fetch_os_packages` in [`in_container.py`](../../outpost/fetch/in_container.py): `docker run --rm --platform linux/<arch> -v box/<kind>/<distro>:/out <distro image> <shell> -c <script>`, where the distro's own apt, apk or dnf resolves the whole tree |

This is the only command that needs the internet, and the OS package kinds are the only part that
needs Docker on the laptop.

**The manifest and the state.** `box.write_manifest(box)` in [`box.py`](../../outpost/box.py) lists
every file under the kind folders with its size and sha256 in `box/manifest.json`, and removes an
old `manifest.sig` (it signed another manifest). `fetch_into_box` writes the results per kind to
`state/fetch.json`. Back in `cli/fetch.py`, `fetch.failures(results)` collects every problem; any
problem means exit code 1.

Nothing went over ssh. Running `fetch` again downloads only what is missing.

## 2. `outpost gitea setup`

```mermaid
sequenceDiagram
    participant CLI as cli/gitea.py
    participant S as gitea/setup/
    participant P as pki.py (openssl)
    participant H as Host lab-gitea (ssh)
    participant T as Tunnel + GiteaClient

    CLI->>S: gitea.setup(system, log)
    S->>S: check_box_has_gitea
    S->>H: [1/7] facts(): os, arch, ip
    S->>P: [2/7] ensure_ca, ensure_gitea_cert
    S->>H: [3/7] binary (scp), git, user git, certificate, /etc/hosts
    S->>H: [4/7] app.ini, gitea.service, restart, wait
    S->>H: [5/7] admin user, API token (gitea admin CLI)
    S->>T: [6/7] ensure_org, version (through the tunnel)
    S->>H: [7/7] install_seal, seal_host
    S->>H: inspect_and_record
    S-->>CLI: name, ip, version
```

`run` in [`cli/gitea.py`](../../outpost/cli/gitea.py) sends `setup` to `_setup`, which calls
`gitea.setup(system, log=say)` in [`gitea/setup/__init__.py`](../../outpost/gitea/setup/__init__.py).
That function reads as the seven steps it logs (`==> [n/7]`; the dashboard shows them as progress).
Before step 1, `check_box_has_gitea` in [`setup/binary.py`](../../outpost/gitea/setup/binary.py)
looks for `box/files/gitea/<versions.GITEA>/gitea` and stops with "run `outpost fetch --only files`"
when it is missing.

**[1/7] connecting.** `connect_and_check_arch` in [`setup/server.py`](../../outpost/gitea/setup/server.py)
calls `host.facts()`: one `run` of a script that prints `id=`, `codename=`, `arch=`, `ip=` and more
(`PRINT_FACTS` in [`ssh/commands.py`](../../outpost/ssh/commands.py)). The IP is `gitea.ip` from
`servers.yml`, else the one the server reports. `versions.check_server_arch` stops when the server's
CPU type is not the box's.

**[2/7] certificates.** `ensure_certificates` runs on the laptop only. `pki.ensure_ca` in
[`pki.py`](../../outpost/pki.py) makes `pki/ca.crt` and `secrets/ca.key` with `openssl req -x509`
unless both exist. `pki.ensure_gitea_cert` issues `pki/gitea.crt` and `secrets/gitea.key` for the
Gitea name and IP, and keeps an existing one only when it names exactly those.

**[3/7] the binary.** `install_binary` asks `installed_version(host)`
([`gitea/service.py`](../../outpost/gitea/service.py): `gitea --version`). The same version: nothing to
do. A newer one: a `RuntimeError` that says what to do, and nothing changes, because Gitea cannot run
an older binary on a database the newer one migrated. An older one: `backup(system)` from
[`gitea/backup.py`](../../outpost/gitea/backup.py) first, because Gitea migrates its database on the
next start. `version_numbers` compares them as tuples of integers. Then `systemctl stop gitea` and
`host.put(binary, "/usr/local/bin/gitea", mode="0755")`, which is an scp plus a move as root.
`ensure_git` installs git with apt-get or dnf if it is missing.
`make_git_user_and_folders` in [`setup/service_config.py`](../../outpost/gitea/setup/service_config.py)
creates the system user `git` and `/var/lib/gitea/{custom,data,log}`. `write_certificate` writes
`/etc/gitea/gitea.crt` and `gitea.key` (mode 0640) with `host.write`.
`hostsfile.keep_names(host, [(ip, name)])` in [`hostsfile.py`](../../outpost/hostsfile.py) writes
`/usr/local/sbin/outpost-hosts` and `outpost-hosts.service` and runs the script once, so the server
knows its own name now and at every boot.

**[4/7] configuration and service.** `write_app_ini` writes `/etc/gitea/app.ini` from `APP_INI` in
[`setup/files.py`](../../outpost/gitea/setup/files.py), only when the file does not exist yet. Its
secrets (`SECRET_KEY`, `INTERNAL_TOKEN`, `JWT_SECRET`, `LFS_JWT_SECRET`) are generated on the server
by `gitea generate secret` and put in with `sed`, so they never leave it. `start_gitea` fixes owners,
writes `/etc/systemd/system/gitea.service` (`UNIT`), runs `systemctl daemon-reload`, `enable` and
`restart`, and `wait_for_gitea` polls `https://127.0.0.1/api/v1/version` on the server until it
answers (or shows the end of the journal).

**[5/7] admin user and token.** In [`setup/admin.py`](../../outpost/gitea/setup/admin.py),
`ensure_admin_user` lists admins with Gitea's own CLI (`GITEA_CLI`: `runuser -u git -- /usr/local/bin/gitea
--config /etc/gitea/app.ini`). A missing user is created with `--random-password`; the password Gitea prints
goes into `secrets/gitea-admin-password`. When that file already held a password (the server was
reinstalled), it is set back through the admin API by a `curl -K -` that reads its whole request
from a here-document, so no password is on a command line. `ensure_api_token` first asks
`token_works(host, token)`: a `curl -H @-` with the token on stdin, from the server to its own API.
Only when Gitea does not accept it is a new one made (`generate-access-token --scopes TOKEN_SCOPES
--raw`) and saved in `secrets/gitea-token`. Then `_record_gitea` writes `state/gitea.json` (name,
ip, org, user, version, host): the API steps after this need it.

**[6/7] organisation.** `ensure_org` is the first call over the API.
`gitea.connect(system)` in [`gitea/connect.py`](../../outpost/gitea/connect.py) opens a `Tunnel`
to the server's port 443 and builds an `Http` ([`http.py`](../../outpost/http.py)) for
`https://127.0.0.1:<port>` that trusts `pki/ca.crt`, sends `Host: <gitea name>` and logs in with
the admin user and the token. `GiteaClient.ensure_org` in [`gitea/client.py`](../../outpost/gitea/client.py)
creates the organisation if it is not there, and `client.version()` asks Gitea's version. The tunnel
closes at the end of the `with`.

**[7/7] seal.** `seal_gitea_server` in [`setup/seal.py`](../../outpost/gitea/setup/seal.py) calls
`egress.install_seal(host, ip, gitea.allow, proxy_user=...)` in [`egress.py`](../../outpost/egress.py):
`host.write` of `/usr/local/sbin/outpost-egress` (the text of `seal_script()`) and of
`outpost-egress.service`, then `systemctl enable`. The proxy user's exception goes in only when
`state/proxy.json` says the egress proxy runs on this server; otherwise an old exception is removed.
`egress.seal_host(host, "gitea setup")` runs `outpost-egress seal 'gitea setup'`, which builds the
`OUTPOST` chains, hooks them and logs the line in `/var/log/outpost-egress.log`. It prints `sealed`.

**After the steps.** `inspect_and_record(system, host)` in [`hosts/cache.py`](../../outpost/hosts/cache.py)
runs one more script (`inspect_server` in [`hosts/inspect.py`](../../outpost/hosts/inspect.py)) and
caches what the server runs in `state/hosts/lab-gitea.json`, for `outpost hosts`, the report and the
dashboard. `_setup` prints the URL and "Next: outpost upload".

Run it again and every step checks before it acts: the same binary is not sent, `app.ini` is kept,
the admin exists, the token works, the organisation is there, and the seal script is rewritten with
the same text.

## 3. `outpost infra setup dev`

`dev` is a Compose infrastructure with one node, `lab-node-1`. This command needs `gitea setup` and
`upload` to have run: it reads `state/gitea.json`, `pki/ca.crt` and `state/upload.json`, and installs
everything from Gitea.

```mermaid
sequenceDiagram
    participant CLI as cli/infra.py
    participant I as infra/setup.py
    participant C as infra/compose.py
    participant N as infra/node/
    participant H as Host lab-node-1 (ssh)
    participant G as Gitea (from the node)

    CLI->>I: set_up_infra(system, infra, log)
    I->>I: node_context(system, infra)
    I->>C: compose.setup(ctx, nodes, log)
    C->>N: prepare_node(host, ctx)
    N->>H: names, client files, trust
    H->>G: curl /api/v1/version
    N->>H: package sources, then seal
    N->>H: CoreDNS
    H->>G: download coredns (sealed)
    C->>N: install_docker(host, ctx, facts["ip"])
    H->>G: download docker, compose, buildx (sealed)
    I->>H: runner.install_runner_for
    I->>I: write state/infra-dev.json
    I->>H: run_verifications (one script)
    I->>I: write state/verify-dev.json
```

`run` in [`cli/infra.py`](../../outpost/cli/infra.py) loads the system, finds the infrastructure with
`system.infra("dev")` (a `ConfigError` names the ones that exist), and calls
`set_up_infra(system, infra, log=say)` in [`infra/setup.py`](../../outpost/infra/setup.py). It
returns `True` when every verification passed; the command exits 0 or 1 on that.

**The context.** `node_context(system, infra)` in [`infra/context.py`](../../outpost/infra/context.py)
works out, once, what every step needs, in a `NodeContext`:

- `gitea`: a `GiteaEndpoint` from `gitea_endpoint(system)` in [`endpoints.py`](../../outpost/endpoints.py),
  made from `servers.yml` and `state/gitea.json`: the name, the IP, the organisation and the URL of
  every registry. It raises when Gitea is not set up yet.
- `ca_pem`: the text of `pki/ca.crt`.
- `distros`, `apk_branches`, `rpm_distros`: what Gitea serves, as the last upload recorded it (`state/upload.json`).
- `allow`: the infrastructure's `allow:` list, the other nodes' IPs (one `host.ip()` each when there
  is more than one node), and the egress proxy's address when it runs on its own server.
- `proxy`: the egress proxy, or `None`.

**The type.** `TYPES["compose"]` is [`infra/compose.py`](../../outpost/infra/compose.py). Its `setup`
calls, for each node, `node.prepare_node(host, ctx)` and then `node.install_docker(host, ctx, ip)`
with the node's address from its facts.

**Steps 1 to 6: `prepare_node`** in [`infra/node/__init__.py`](../../outpost/infra/node/__init__.py).
It first calls `host.facts()` and `versions.check_server_arch`, then:

1. **Names.** `write_hosts_entries` in [`node/names.py`](../../outpost/infra/node/names.py) runs
   `hostsfile.rewrite_script(entries)` (the Gitea line in `/etc/hosts`, rewritten in place) and
   `hostsfile.keep_names` (the boot script and `outpost-hosts.service`).
2. **Client files.** `write_client_files` in [`node/trust.py`](../../outpost/infra/node/trust.py)
   asks [`client_config`](../../outpost/client_config/__init__.py) for the files, as text:
   `client_files()` (`/etc/pip.conf`, the npmrc files, `/etc/outpost/ca.crt`, apt's CA setting, and
   so on) and `node_files()` (`/etc/docker/certs.d/<gitea>/ca.crt`, the Corefile,
   `/etc/outpost/resolv.conf`, `/etc/profile.d/outpost.sh`). Each one is a
   `host.write`, which leaves a file with the same content alone. `merge_proxy_settings` ([`node/proxy_settings.py`](../../outpost/infra/node/proxy_settings.py))
   merges the egress proxy's settings into the Docker client config and `/etc/environment`; without
   an egress proxy it removes what it wrote before and leaves `/etc/outpost/proxy.env` as a comment.
   `trust_ca` copies the CA into the system trust store and runs `update-ca-certificates` (or
   `update-ca-trust` on the RHEL family).
3. **Gitea answers.** `check_reaches_gitea` runs `curl --cacert /etc/outpost/ca.crt -fsS
   https://<gitea>/api/v1/version` on the node. It fails here, with curl's error, when the node
   cannot reach Gitea.
4. **OS packages.** `configure_os_packages` in [`node/os_packages.py`](../../outpost/infra/node/os_packages.py)
   picks the family from the facts (`os_family` in [`distros.py`](../../outpost/distros.py)) and
   calls `configure_apt_sources`, `configure_apk_sources` or `configure_rpm_sources`. For apt, one
   script downloads Gitea's signing key, moves the stock sources to `/etc/apt/sources.disabled/`, and
   writes `outpost.list` with one line for each suite Gitea answers (a GET of `dists/<suite>/Release`).
5. **Seal.** `seal_node` in [`node/seal.py`](../../outpost/infra/node/seal.py) calls
   `egress.install_seal(host, gitea.ip, ctx.allow, ...)` and `egress.seal_host(host, "setup dev")`,
   the same two functions as on the Gitea server. **From here on, the node reaches nothing but Gitea,
   the private networks and DNS.**
6. **Node DNS.** `install_node_dns` in [`node/dns.py`](../../outpost/infra/node/dns.py) downloads
   CoreDNS from Gitea's generic registry unless the pinned version is there
   (`download_from_gitea` in [`node/download.py`](../../outpost/infra/node/download.py) is the one
   `curl --cacert ... -fsSL <url> -o <file>` every node download uses), unpacks it into
   `/usr/local/bin`, writes `outpost-dns.service` and starts it.

**Docker.** `install_docker` in [`node/docker.py`](../../outpost/infra/node/docker.py) reads the
client's version (`docker --version`) and the daemon's (`docker info`) and compares them with
`versions.DOCKER`. When the client differs, one script downloads `docker-<version>.tgz` from Gitea
and unpacks it into `/usr/local/bin`. Then `daemon.json` (the node's IP as DNS) and `docker.service`
are written, and Docker is restarted when the binaries were replaced, the daemon runs another version
(binaries replaced without a restart, or a stopped daemon), or either file changed; `host.write` says
whether it did. A second script installs the Compose and buildx plugins into
`/usr/local/lib/docker/cli-plugins/` (each unless it is at its pinned version) and waits until
`docker info` answers. Every download already runs sealed, so a successful setup proves the box held
what the node needed.

**The runner.** Back in `set_up_infra`, `runner.install_runner_for(system, ctx, nodes[0])` in
[`infra/runner.py`](../../outpost/infra/runner.py) opens the tunnel (`gitea.connect`) to ask for a
runner registration token and the names of the runners Gitea knows. `install` downloads
`gitea-runner` from Gitea (unless the pinned version is there), writes `/etc/outpost/runner.yaml`, registers the runner
only if Gitea does not know it or `.runner` is missing (the token goes in an environment variable,
not on the command line), writes `outpost-runner.service` with the labels from `labels_for`
(`dev:host` and `docker:host` here) and starts it.

**The state.** `set_up_infra` writes `state/infra-dev.json`: the type, the facts of each node, and
the runner's node and labels.

**The verification.** `_verify` builds the list with `verifications_for("compose", ctx)`:
`node_verifications(ctx)` from [`infra/verify.py`](../../outpost/infra/verify.py), then
`proxy_verifications(ctx)` from [`infra/proxy/verify.py`](../../outpost/infra/proxy/verify.py)
(none without an egress proxy), then `compose.verifications(ctx)`, then `runner.verifications()`.
Each is a `(name, shell command)` pair. `run_verifications(host, verifications)` sends them all as
one script (`verification_script`, with `set +e` so one failure does not stop the rest) in a single
`host.run`. Each command prints a line `CHECK|<name>|OK|<detail>` or `CHECK|<name>|FAIL|<detail>`,
and `parse_verifications` reads them back. `log_verifications` prints the table you see at the end
of setup. `inspect_and_record` caches what the node runs in `state/hosts/lab-node-1.json`, and the
whole table goes into `state/verify-dev.json` with `"result": "ok"` or `"problems"`.

`outpost infra verify dev` is only this last part: `verify_infra` builds the same context and calls
the same `_verify`. It never changes anything on the node.

## What to notice

- **One path to a server.** Every step above ends in `Host.run`, `write`, `put`, or the `Tunnel`.
  That is why tests can replace `outpost.system.Host` with `FakeHost` (tests/conftest.py) and check
  the scripts each command sends, in order, with no server.
- **Text is built in one place and written in another.** `client_config` builds files, `egress`
  builds the seal script, `hostsfile` builds the boot script; `infra` and `gitea` only write them.
  The same `client_config` files go into the `config` image at upload.
- **Check, then act.** Each step compares a version, tests a file, or asks the server before it
  changes anything. Running a command twice changes nothing the second time.
- **Seal first, install after.** In `prepare_node` the seal is step 5; CoreDNS, Docker and the runner
  come after it, from Gitea.
