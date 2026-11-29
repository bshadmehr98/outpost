# 19 · Day two: backups, upgrades and rotation

## What you will learn

- What "day two" means, and why it is where systems usually fail
- Consistent backups: why a live copy of a SQLite file can be broken, the ways to get a good one, and
  "stop, archive, start" with a shell `trap`
- Restore as a swap: keep the old data beside the new, and check what depends on it
- Why anything you store about a server must be checkable against the server
- Upgrades with pinned versions, the backup-first rule, and why a database migration is one way
- Drift: noticing that a server runs something other than what you pinned
- Operating-system updates on servers that never see the internet
- Rotating a certificate authority, and what it breaks for a while
- Facts cached as files, and a report as evidence

## Why Outpost needs it

Day one is the install: it is done once, watched closely, and fixed on the spot. Day two is everything
after: months of running, with nobody watching. Disks fill, versions age, a key may leak, a server is
rebuilt. An air-gapped system makes each of those harder, because nothing on the inside can fetch a fix.

For an Outpost system the Gitea server is the single store of every package, image and repository the
nodes depend on. If it is lost without a backup, every node is stuck with what it has. So day two in
Outpost is a small set of commands, listed in `outpost --help` under "Day two", and each is built so it
can be run without fear.

## The idea

### A backup is only as good as its consistency

A backup must be a copy of the data *as it was at one moment*. Copy a file while a program writes to
it, and the copy can hold the first half from before a change and the second half from after. For a
text log that is a torn last line. For a database it can be a file the database refuses to open, or
worse, one that opens and is subtly wrong.

SQLite, the database Gitea uses in Outpost (`DB_TYPE = sqlite3` in `app.ini`), keeps a database in one
file, and writes changes in pages. A plain `cp` that runs while a transaction commits can capture some
pages old and some new. In WAL mode (write-ahead logging) recent commits live in a second file,
`<db>-wal`, until a checkpoint copies them into the main file; a copy of the main file alone misses
them. The safe ways to back up a live SQLite database go through SQLite itself:

- the online backup API (the `sqlite3` shell's `.backup`, Python's `Connection.backup`), which copies
  pages under SQLite's own locks;
- `VACUUM INTO 'file'`, which writes a clean copy;
- or stopping every writer, after which the files on disk are simply consistent.

There is a second consistency problem that SQLite cannot solve for you. Gitea's database *refers* to
files outside it: git repositories and package blobs on disk. A perfect database snapshot taken a
second before a repository copy can still disagree with it. Stopping the application gives one moment
that is consistent for *all* of its data.

### Stop, archive, start, and always start again

"Stop the service, archive, start it" has one dangerous failure: the archive step fails, the script
stops, and the service stays down. A shell **trap** on `EXIT` runs a command when the shell exits,
however it exits: at the end, at an error, or on a signal such as `SIGTERM`. Only `kill -9` (`SIGKILL`),
which no program can catch, skips it:

```bash
set -euo pipefail
trap 'systemctl start gitea' EXIT   # runs on success, and on an error that set -e stops at
systemctl stop gitea
tar -C / -cf - var/lib/gitea/data etc/gitea | gzip -1 > /var/tmp/backup.tar.gz
```

With `pipefail`, a failing `tar` on the left of the pipe fails the whole pipeline, even though `gzip`
succeeded (chapter [02](02-shell-scripts.md)). With `set -e`, that failure ends the script, and the trap
starts Gitea anyway. `gzip -1` is the fastest compression level: the pause is what matters.

### Restore as a swap

A restore replaces live data. Do it so that it can be undone: stop the service, *move* the current
data aside under a new name, extract the archive in its place, start. If the result is wrong, the old
data is one `mv` away. Delete the old copy only when you are sure.

Then check what *depends* on the data. Restored data comes with its own users, tokens and keys. A
client that kept a token from after the backup now holds a token the restored server never issued.

### Pinned versions, upgrades and the backup-first rule

A **pinned version** is a version written down in one place and installed everywhere. Pins make a
system reproducible (the same input gives the same servers) and make change a deliberate act: to
upgrade, you change the pin, and everything follows.

Upgrading a server application often means a **schema migration**: on its first start the new version
rewrites the database into its new format. Migrations are usually one way. The old binary cannot read
the new schema, so "downgrade the binary" is not a rollback. The rollback is the data from before the
migration. Hence the rule: **take a backup immediately before every upgrade**, by the upgrade itself, so
nobody can forget it.

### Drift

**Drift** is the gap between what you pinned and what runs: someone upgraded Docker by hand, a setup
failed half way, a node was restored from an old image. Detecting drift means asking each server what
it runs and comparing with the pins. Two things make that honest. Ask the *running* thing, not a file on
disk: a binary replaced on disk while the old process keeps running reports the new version but behaves
like the old one. And record when you asked, because a fact goes stale.

### OS updates without the internet

A sealed server cannot reach its distribution's archive. Its security updates must come the same way as
everything else: fetched outside, carried in, served from inside. A full distribution mirror is tens
to hundreds of gigabytes; the packages that face the network or hold trust (OpenSSL, the C library, ssh, sudo, CA
certificates) are a few hundred megabytes. The upgrade then runs the distribution's own tool, pointed at
the inside server, so the dependency rules are the distribution's.

Some updates only take effect after a restart: a new kernel, a new C library that running processes
still have mapped. Ubuntu writes `/var/run/reboot-required` when an update needs a reboot (on Debian,
only some packages do); on the RHEL family `needs-restarting -r` (from `dnf-utils`) answers the same
question.

### Rotating a certificate authority

Every node trusts your private CA (chapter [10](10-tls-and-pki.md)). If the CA's private key may have
leaked, anyone holding it can make a certificate that every node trusts. **Rotation** makes a new CA
and moves everyone to it: a new server certificate signed by the new CA, and the new CA certificate in
every trust store. Between those two steps there is a window: the server already shows the new
certificate, and a client that still trusts only the old CA refuses it. And anything that baked the old
CA into itself (a container image) keeps the old trust until it is rebuilt.

### Facts as files, and evidence

Asking every server what it runs takes an ssh round trip each. Keeping the last answer as a file, with
the time it was taken, means a dashboard and a report can show it instantly, offline, and it can be
committed and diffed. A report built only from such files is **evidence**: it says what each check
found and when, rather than what someone believes now.

## Where it is in the code

### Backup: `gitea/backup.py`

[`_archive_on_server`](../../outpost/gitea/backup.py) is the stop, archive, start with a trap:

```python
    host.run(
        f"mkdir -p {REMOTE_DIR} && chmod 755 {REMOTE_DIR}\n"
        "trap 'systemctl start gitea' EXIT\n"
        "systemctl stop gitea\n"
        f"tar -C / -cf - {DATA_DIR[1:]} {CONF_DIR[1:]} | gzip -1 > {remote}\n"
        f"chmod 644 {remote}\n",
        timeout=ARCHIVE_TIMEOUT,
        raise_on_failure=True,
    )
```

`Host.run` puts `set -euo pipefail` on top, so a failing `tar` stops the script and the trap starts
Gitea. `DATA_DIR[1:]` is `var/lib/gitea/data`, so the paths in the archive are relative and `tar -xzf
... -C /` puts them back. `ARCHIVE_TIMEOUT` is 7200 seconds, for a big Gitea. The archive is made
readable (`chmod 644`) because `scp` logs in as your ssh user, not root ([chapter 01](01-ssh.md)), and
must be able to read it.

`backup()` then waits for Gitea to answer, copies the archive to `backups/` on the laptop with
`host.get`, removes it from the server unless `--keep-on-server`, and records `state/backup.json` with
the file, its size, its sha256, the time and the Gitea version. The sha256 is computed with
`sha256_file`, in chunks, so a 3 GB archive is never read into memory whole
(`test_backup_hashes_the_archive_in_chunks_whatever_its_size` in
[`tests/test_day_two.py`](../../tests/test_day_two.py)).

### Restore: the swap

[`_swap_data`](../../outpost/gitea/backup.py) moves the data aside, by date, and extracts:

```python
    host.run(
        "systemctl stop gitea\n"
        f"if [ -d {DATA_DIR} ]; then mv {DATA_DIR} {DATA_DIR}.before-restore-{stamp}; fi\n"
        f"tar -xzf {RESTORE_ARCHIVE} -C /\n"
        f"rm -f {RESTORE_ARCHIVE}\n"
        f"chown -R git:git /var/lib/gitea && chown git:git {CONF_DIR}/app.ini && chmod 640 {CONF_DIR}/app.ini\n",
        timeout=ARCHIVE_TIMEOUT,
        raise_on_failure=True,
    )
```

Then `_put_back_laptop_certificate` writes `pki/gitea.crt` and `secrets/gitea.key` over the archive's
copy, because the certificate on the laptop is the one every node trusts and an old archive may hold an
older one. Last, `_check_token` asks the restored Gitea whether `secrets/gitea-token` still works, and
says so when it does not. `restore` never deletes the old data; its last line tells you to remove
`data.before-restore-<stamp>` yourself when everything looks right.

### The token outlives the server

[`ensure_api_token`](../../outpost/gitea/setup/admin.py) does not trust the file on the laptop:

```python
    token = system.secret(GITEA_TOKEN)
    if token and token_works(host, token):
        return
    if token:
        log(f"[{host.alias}] this Gitea does not accept secrets/gitea-token (reinstalled?); making a new one")
```

`token_works` in [`gitea/service.py`](../../outpost/gitea/service.py) asks Gitea on the server itself
(`curl https://127.0.0.1/api/v1/user`, with the token on stdin; chapter [20](20-security.md) explains
why). And `outpost lab up`, which makes brand-new servers, deletes the token, the admin password and
the cached facts (`_forget_old_servers` in [`lab.py`](../../outpost/lab.py)), because all of them
describe servers that no longer exist.

### Pins and the backup-first upgrade

The pins are constants in [`versions.py`](../../outpost/versions.py):

```python
GITEA = "28.2.0"
DOCKER = "29.9.2"
COMPOSE = "5.6.1"
BUILDX = "0.38.1"
COREDNS = "1.15.0"
K3S = "v1.37.1+k3s1"
RUNNER = "5.2.2"  # Gitea Actions runner, installed on the first node of each infrastructure
```

They change with Outpost releases. The upgrade path is in the
[maintenance reference](../reference/maintenance.md): `fetch --only files`, `upload`, `gitea setup`,
`infra setup <name>`.

[`install_binary`](../../outpost/gitea/setup/binary.py) is where the backup-first rule lives:

```python
    installed = installed_version(host)
    if installed == versions.GITEA:
        return
    if installed:
        log(f"[{host.alias}] gitea {installed} is installed; backing it up before upgrading to {versions.GITEA}")
        backup(system, log=log)
```

Note the test is `==`, not "older than": any installed version other than the pin is replaced, after a
backup. Gitea migrates its database when the new binary starts. `test_gitea_setup_backs_up_before_upgrading`
in [`tests/test_day_two.py`](../../tests/test_day_two.py) asserts the `tar` comes before the
`systemctl stop` that precedes the new binary; `test_2a` and `test_2` in
[`tests/integration/test_full_flow.py`](../../tests/integration/test_full_flow.py) install the previous
release, create a repository, upgrade, and check a backup exists and the repository survived.

For Docker, the restart is explicit. From [`infra/node/docker.py`](../../outpost/infra/node/docker.py):

```python
# restart, not `enable --now`: an already running daemon would keep the old binary
RESTART_DOCKER = "systemctl daemon-reload && systemctl enable docker >/dev/null 2>&1; systemctl restart docker"
```

and the compose and swarm verifications ask the *daemon* its version,
`docker info --format '{{.ServerVersion}}'`, not the client. `install_docker` asks both: the binaries
decide whether to install, the daemon whether to restart.

```python
    client, daemon = _docker_versions(host)
    if versions.DOCKER not in client:
        _install_docker_binaries(host, ctx, client, log)
    elif daemon != versions.DOCKER:
```

Binaries at the pinned version under a daemon that runs another one (or none) get a restart, not a
second download.

### Drift: `hosts/`

[`hosts/inspect.py`](../../outpost/hosts/inspect.py) has one script, `FACTS_SCRIPT`, that prints a
`key=value` line per fact: OS, address, uptime, disk, the seal, each pinned piece's version, services and
workloads. `inspect_server` turns it into a dict and never raises: an unreachable server comes back as
`{"reachable": False, "error": ...}`. [`hosts/drift.py`](../../outpost/hosts/drift.py) compares:

```python
    for name, installed in (facts.get("installed") or {}).items():
        wanted = pinned.get(name)
        if wanted and installed and not _same_version(name, installed, wanted):
            drift.append(f"{name} {installed} (pinned {wanted})")
```

k3s counts as the same when only the `+k3sN` suffix differs. tinyproxy is not pinned (it is the
distro's package), so it never drifts. `FACTS_SCRIPT` reads Docker's version from the daemon, and
keeps the binary's beside it:

```bash
echo "docker=$(v=$(docker info --format '{{.ServerVersion}}' 2>/dev/null) && echo "$v")"
echo "docker_client=$(docker --version 2>/dev/null | sed -E 's/.*version ([^,]+),.*/\1/')"
```

`v=$(...) && echo "$v"` prints only when `docker info` succeeded, so a daemon that does not answer
gives an empty `docker=`, and `version_drift` reports `docker daemon not answering (client 29.9.2)`
instead of nothing.

[`hosts/cache.py`](../../outpost/hosts/cache.py) writes each answer to `state/hosts/<alias>.json`
with a `seen` time, and `cached_facts` reads them back without any ssh. `gitea setup`, `infra setup`,
`infra verify`, `infra upgrade`, `proxy setup` and `proxy verify` record the hosts they touch; `outpost hosts --refresh` asks every
server again.

### OS upgrades from Gitea: `infra/upgrade.py`

[`UPGRADE_SCRIPT`](../../outpost/infra/upgrade.py) reads `/etc/os-release` on the node and picks the
tool:

```bash
case " ${ID:-} ${ID_LIKE:-} " in
  *alpine*)
    apk update 2>&1 | tail -3
    apk upgrade 2>&1 | tail -25
    ;;
```

and so on for dnf and apt. `${ID_LIKE:-}` matters: `Host.run` turns on `set -u`, and Debian and Alpine
have no `ID_LIKE`. The script runs the distribution's own tool, so the seal stays on throughout: the
node's package sources already point at Gitea (chapter [12](12-package-managers.md)). After each node
it prints `REBOOT-REQUIRED` if apt's or dnf's check says so, and `_upgrade_node` turns that into a sentence.
A node fails if the script failed or its output contains one of the error markers of apt, apk or
dnf (`E:`, `ERROR:`, `Error:`). The packages to keep current are a needs file; the workspace template ships
`needs/os-updates.yml.example`.

### CA rotation: `rotate_ca.py`

[`rotate`](../../outpost/rotate_ca.py) has three steps. It moves the old CA and Gitea certificate and
keys to `pki/archive/<stamp>` and `secrets/archive/<stamp>`, so nothing is lost, then simply runs
`gitea.setup`, which finds no CA and makes a new one (`pki.ensure_ca`) and a new certificate. Then it
pushes a new `config` image with the new CA, then runs `set_up_infra` for every infrastructure that was
set up, which rewrites the CA on every node, and restarts the runner. Its last log line is the honest
part:

```python
    log(
        "rotation done. Images built before today still work; rebuild anything that baked the old pki/ca.crt into itself."
    )
```

Between step 1 and step 3, nodes still trust only the old CA, so their pulls from Gitea fail until
their infrastructure is set up again. Rotation is a maintenance window, not a background task.

### The report: `report/`

[`report/data.py`](../../outpost/report/data.py) reads only `state/`, `state/hosts/` and
`servers.yml`. [`report/verdict.py`](../../outpost/report/verdict.py) gives the one-line answer:

```python
        "ok": not open_ and not unreachable and not drift and not problems and not leaks and bool(verified),
```

OK means sealed and verified, and nothing known to be wrong: every server in `servers.yml` answered
when last asked and none is open, none runs another version than the pinned one, every verification
passed, no deployed demo reports internet access, and at least one infrastructure was verified.
`outpost report` exits 0 whatever the verdict: the report is a document; `infra verify` is the gate. The page shows when each verification and
smoke check ran and when each server was last asked, so a reader sees how old each piece of evidence
is.

## Try it

On the laptop:

```
.venv/bin/python -m pytest -q tests/test_day_two.py -v
.venv/bin/python -m pytest -q tests/test_gitea_setup.py -k token -v
```

On the lab, after `outpost lab up`, `outpost fetch`, `outpost gitea setup` and `outpost upload`
([guide chapter 10](../guide/10-day-two.md) walks the same ground):

```
outpost gitea backup                          # watch the pause; the archive lands in backups/
cat state/backup.json
tar -tzf backups/gitea-gitea.lab-*.tar.gz | head
outpost gitea restore backups/gitea-gitea.lab-<stamp>.tar.gz
ssh -F lab/ssh_config lab-gitea 'ls -d /var/lib/gitea/data*'    # the old data, kept beside
```

Make a token that no longer belongs, and watch setup notice:

```
echo stale > secrets/gitea-token
outpost gitea setup                           # "this Gitea does not accept secrets/gitea-token ..."
```

See what each node runs, from the daemon and from the cache:

```
outpost infra setup dev
ssh -F lab/ssh_config lab-node-1 'systemctl is-active docker; docker info --format "{{.ServerVersion}}"'
outpost hosts --refresh
outpost report                                # state/report.html
```

## What went wrong here

**Back up by stopping Gitea, not by `gitea dump`.** Gitea has its own `gitea dump`, which writes the
database as SQL. Restoring that needs the `sqlite3` command-line tool on the server, which a minimal
host does not have. Stopping Gitea for the seconds a `tar` takes gives an archive that is restored with
`tar` alone, and is consistent across the database, the repositories and the packages. The pause is
announced and short; the simplicity is worth it. And an upgrade takes the backup by itself first.

**Tokens outlive servers.** Recreating the lab, or reinstalling Gitea, left a stored token the new
server did not know, and every API call failed with 401. Fix: check the token on use and replace it.
Lesson: anything stored about a server should be verifiable against the server.

**`systemctl enable --now` does not restart a running daemon.** The Docker install used it. Bumping the
pinned Docker replaced the binaries on disk while the old daemon kept running, and `verify` was happy
because `docker --version` is the client. Fixed with an explicit restart and a check of the daemon's
version in `verify`. Lesson: verify the server side of everything, not the client.

**The lesson was learned once, in one place.** The verification asked the daemon, but the facts
(`outpost hosts`, the dashboard, the report) and `install_docker`'s "already installed" still read
`docker --version`. Binaries replaced without a restart showed no drift, and setting up again said
"already installed" and left the old daemon running. Both ask the daemon now
([design/changes/0008](../../design/changes/0008-verifications-and-report.md)). Lesson: when a lesson
is learned, grep for every other place that makes the same mistake.

**A verdict that says OK too easily.** `verdict()` used to ignore servers that were unreachable when
last asked, and drift: with one node down, nobody knew whether it was sealed, and the first line of
the report said it was. A proof says "not proven" for what it has not seen.

**Facts about machines are cached as files.** `state/hosts/<alias>.json` is written by every command
that touches a host and by `outpost hosts --refresh`. The Machines page and the report read the files,
so they are instant and work offline, and the only ssh the dashboard does by itself is an optional
five-minute heartbeat. Files are the state, again.

## Exercises

1. **Check the archive before restoring.** `state/backup.json` records the sha256 of the last backup,
   but `restore` does not use it. Make `restore` refuse an archive whose sha256 does not match the one
   recorded for the same file name. Test it in [`tests/test_day_two.py`](../../tests/test_day_two.py)
   next to `test_restore_moves_current_data_aside_and_checks_the_token`.
2. **A restore that fails half way.** Unlike the backup, `_swap_data` has no trap: if `tar -xzf` fails,
   Gitea stays stopped with its data moved aside. Decide what a failed restore should leave behind
   (the old data back in place, and Gitea started?), write it with a trap, and test the script with real
   bash and a fake `tar`, as exercise 2 of chapter [18](18-testing-infrastructure-code.md) does.
3. **Ask the daemon, everywhere.** `FACTS_SCRIPT` and `install_docker` now read the daemon's version
   ([design/changes/0008](../../design/changes/0008-verifications-and-report.md), section 1). Do the
   same review for k3s: `FACTS_SCRIPT` reads `k3s --version`, the binary. What does a node report
   after the k3s binary is replaced and the service not restarted? Find a command that asks the
   running server (the `kubectl get nodes` output has a version column) and decide whether it is worth
   a change.
4. **No accidental downgrade.** `install_binary` replaces any version that is not the pin, after a
   backup, even one that is *newer*. Gitea will not start on a database migrated by a newer release.
   Make setup stop with a clear error when the installed version is newer than `versions.GITEA`.
   Compare versions as tuples of integers, not strings (`"28.10.0" < "28.9.0"` as strings). Add a test
   to [`tests/test_day_two.py`](../../tests/test_day_two.py).
5. **Think.** `verdict()` now says "Not fully proven" while a server is unreachable or drifted, and
   `outpost report` still exits 0 (read why in
   [design/changes/0008](../../design/changes/0008-verifications-and-report.md), section 5). A stale
   verification is the next gap: `state/verify-prod.json` from three months ago still counts. Should
   the verdict look at `verified_at`? What age would you pick, and what would the page say?

## Further reading

- SQLite: [How To Corrupt An SQLite Database File](https://www.sqlite.org/howtocorrupt.html), section
  "Backup or restore while a transaction is active"
- SQLite: [The Online Backup API](https://www.sqlite.org/backup.html) and
  [`VACUUM INTO`](https://www.sqlite.org/lang_vacuum.html#vacuuminto)
- SQLite: [Write-Ahead Logging](https://www.sqlite.org/wal.html)
- Gitea: [Backup and Restore](https://docs.gitea.com/administration/backup-and-restore)
- Bash manual: [`trap`](https://www.gnu.org/software/bash/manual/html_node/Bourne-Shell-Builtins.html#index-trap)
- `man 1 needs-restarting` (dnf-utils, on the RHEL family)
- Google SRE book: [Data Integrity: What You Read Is What You Wrote](https://sre.google/sre-book/data-integrity/)
