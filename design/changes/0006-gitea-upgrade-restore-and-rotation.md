# 0006: Gitea never downgrades, a failed restore puts the old data back, rotation reaches the proxy host

## Status

`implemented, unreleased` (asked for by the maintainer and merged in pull request #6, 2026-11-29).

## Context

Three bugs in the life of a Gitea server after its first setup: the upgrade in `gitea setup`, the
restore of a backup, and `pki rotate`. Each was confirmed by reading the code; each has a unit test
that failed before the fix.

## 1. `gitea setup` can downgrade Gitea

### Problem

[outpost/gitea/setup/binary.py](../../outpost/gitea/setup/binary.py) `install_binary` compared
`installed == versions.GITEA`. Any other version, older or newer, was backed up and replaced by the
pinned binary. A newer Gitea (installed by hand, or by a newer Outpost from another laptop) has
already migrated the database to its own schema. Gitea does not migrate down: the older binary
refuses to start ("database version is newer than this Gitea"), or worse, runs on a schema it does
not know.

Scenario: the server runs Gitea 29.0.0 (put there by a newer Outpost). This Outpost pins 28.2.0.
`outpost gitea setup` backs up, stops Gitea, uploads 28.2.0, restarts, and Gitea does not come up.

### Options

1. **Leave it.** The backup is taken first, so the data can be restored by hand. The user still
   loses Gitea until they find out what happened.
2. **Compare versions and refuse a downgrade** with a message that says what to do. Equal does
   nothing; older is upgraded as today, backup first.
3. **Compare, and on a newer version keep it and go on** with the rest of the setup. The rest of
   the setup (the `app.ini`, the token scopes) is written for the pinned version, so it would run
   untested combinations silently.

### Decision

Option 2. A small `_version_numbers("28.2.0+dev") -> (28, 2, 0)` reads the leading dotted numbers
(no dependency), so `1.22.3`, `28.2.0` and `28.2.0+dev` compare as numbers. A newer installed
version raises `RuntimeError`:

```
[gitea-1] Gitea 29.0.0 runs there, newer than the 28.2.0 this Outpost pins. Gitea cannot go back to
an older version on a migrated database, so it is left as it is. Pin 29.0.0 as GITEA in
outpost/versions.py (then fetch and upload), or, to go back on purpose, restore a backup made with
28.2.0 or remove /usr/local/bin/gitea first.
```

An unreadable installed version (no leading number) counts as older, and is upgraded with a backup
first, as before.

## 2. A failed restore leaves Gitea stopped

### Problem

[outpost/gitea/backup.py](../../outpost/gitea/backup.py) `_swap_data` ran
`systemctl stop gitea`, moved `/var/lib/gitea/data` aside, and ran `tar -xzf`. With no trap, a
failing `tar` (a corrupt or truncated archive, a full disk) stopped the script under `set -e`:
Gitea stayed stopped, its data moved aside, and a half-extracted folder in its place. Restore also
never checked the archive's sha256, although `gitea backup` records it in `state/backup.json`.
And when the restored data did not start (an archive from a newer Gitea), nothing put the old data
back either.

Scenario: the archive was cut short when copied to a USB stick. `outpost gitea restore` copies it
up, stops Gitea, moves the data aside, and `tar` fails on "unexpected end of file". Gitea is down
until someone moves the folder back by hand.

### Options

1. **Leave it.** The old data is still on the server, renamed, so it can be put back by hand.
2. **Check the archive before stopping anything, and put the old data back on any failure after
   it was moved aside.** Checks: when `state/backup.json` names a file of the same name, its sha256
   must match the archive's (computed on the laptop); after the copy, `tar -tzf` must read the
   archive on the server. The swap script gets a trap, like the backup's
   `trap 'systemctl start gitea' EXIT`, that puts the old data and config back and starts Gitea
   when it fails. When the restored Gitea then does not start, the same put-back runs.
3. **Extract to a staging folder and swap folders with `mv` at the end.** Safer still against a
   full disk mid-extraction, but it needs twice the space and changes the layout `tar` writes into.

### Decision

Option 2. What lands on the server:

- before the swap, `/etc/gitea` is copied to `/etc/gitea.before-restore-<stamp>` (`cp -a`, so its
  modes and owners stay), beside the data's `/var/lib/gitea/data.before-restore-<stamp>`: the
  archive overwrites `/etc/gitea`, and the old data needs its own `app.ini` secrets to be put back;
- the swap script's `trap ... EXIT` runs the put-back when the script fails: stop Gitea, put both
  folders back, start Gitea;
- when Gitea does not start on the restored data, `restore` runs the same put-back and raises
  `RuntimeError` saying so.

A restore that succeeds leaves both `*.before-restore-<stamp>` folders, and says to remove them when
everything looks right. `_put_back_laptop_certificate` and the token check stay as they were.

## 3. `pki rotate` misses an egress proxy on its own host

### Problem

[outpost/rotate_ca.py](../../outpost/rotate_ca.py) rotated the CA, set Gitea up again, pushed the
config image and set every set-up infrastructure up again. `proxy setup`
([outpost/infra/proxy/setup.py](../../outpost/infra/proxy/setup.py) `point_packages_at_gitea`)
writes the CA to the proxy host: on its own host through `node.prepare_node` (`/etc/outpost/ca.crt`
and the system trust store), on the Gitea server `/etc/outpost/ca.crt` and apt's `CaInfo`. When the
proxy host is not a node of a set-up infrastructure, rotation never touched it: it kept the old CA,
and apt or dnf against Gitea, and its own probes, failed with a certificate error after rotation.
On the Gitea server the same stale `/etc/outpost/ca.crt` breaks apt from Gitea there.

Scenario: `egress_proxy.host: proxy-1`, a server of its own. After `outpost pki rotate`,
`apt-get update` on proxy-1 fails ("certificate verify failed"), and so does the next
`outpost proxy setup` step that installs from Gitea, until the user thinks of running it.

### Options

1. **Leave it** and document "run `outpost proxy setup` after `pki rotate`".
2. **Only re-trust the CA on the proxy host** (write `/etc/outpost/ca.crt`, update the trust
   store). Smaller on the server, but a second code path that must follow `point_packages_at_gitea`.
3. **Run `proxy setup` again as part of rotation** when `servers.yml` has an `egress_proxy` and
   `state/proxy.json` says it was set up, wherever the proxy runs. One path, already idempotent;
   it also verifies the proxy, as `outpost proxy setup` does.

### Decision

Option 3. Rotation has four steps when the proxy was set up, three otherwise:

```
==> [1/4] old CA and certificate moved to ...; making new ones and installing them on Gitea
==> [2/4] config image with the new CA
==> [3/4] egress proxy on proxy-1: trust the new CA
==> [4/4] nodes of dev, prod: trust the new CA
```

The proxy goes before the infrastructures, so the nodes' proxy verifications run against a proxy
that trusts the new CA. `rotate` returns False when the proxy's verifications fail too. On the
Gitea server, running it again is cheap and fixes the stale `/etc/outpost/ca.crt` there; on a node
of an infrastructure it repeats what the infrastructure's setup does, which is idempotent.

## Consequences

- G-19 now also says Gitea is never downgraded, and that a restore checks its archive first and
  puts the old data back when it fails. A new guarantee, G-30: `pki rotate` reaches every server
  that holds the CA (Gitea, the set-up nodes, the egress proxy host).
- `gitea setup` on a server with a newer Gitea now exits 1 instead of replacing it.
- `gitea restore` refuses an archive whose sha256 differs from the one `state/backup.json` records
  for the same file name, and one `tar -tzf` cannot read; Gitea is not stopped in either case.
- `pki rotate` takes longer when the proxy was set up: the proxy host is set up and verified again.

## Migration and compatibility

- Servers set up by the previous version need nothing: the changes are in what `gitea setup`,
  `gitea restore` and `pki rotate` do when they run. A proxy host that kept the old CA after an
  earlier rotation is fixed by `outpost proxy setup` (or the next `pki rotate`).
- `state/backup.json` and `state/proxy.json` are read as they are today; nothing new is written.
- Archives made by earlier versions restore as before; one not named in `state/backup.json` is only
  checked with `tar -tzf`.

## Risks

- **The seal**: no change to the seal script. `proxy setup` again during rotation reinstalls the
  proxy host's seal with the same exception it has today.
- **Idempotence**: the version check does nothing on an equal version. The restore's put-back runs
  only on failure. `proxy setup` was already safe to run again.
- **Secrets**: `/etc/gitea.before-restore-<stamp>` holds `app.ini` and `gitea.key`; `cp -a` keeps
  their modes (640, `root:git`), the same as the folder it copies. Nothing new on a command line or
  in a log.
- **Air gap**: nothing new is needed on any server.
- **A smaller option**: for bug 3, re-trusting the CA alone (option 2) is smaller on the server but
  not in code.

## Tests

- `tests/test_gitea_setup.py::test_setup_refuses_to_downgrade_a_newer_gitea`,
  `test_setup_leaves_the_same_version_with_a_build_suffix`,
  `test_gitea_versions_compare_as_numbers`.
- `tests/test_day_two.py::test_restore_refuses_an_archive_tar_cannot_read`,
  `test_restore_refuses_an_archive_whose_sha256_differs_from_the_backup`,
  `test_restore_says_the_old_data_is_back_when_extracting_fails`,
  `test_restore_swap_puts_the_old_data_back_when_extracting_fails` (the swap script run by real
  bash on folders under `tmp_path`, with a fake `systemctl`),
  `test_restore_puts_the_old_data_back_when_gitea_does_not_start`,
  `test_restore_moves_current_data_aside_and_checks_the_token` (kept, now also checks the order).
- `tests/test_day_two.py::test_rotate_sets_up_a_proxy_on_its_own_host_again`,
  `test_rotate_without_a_proxy_has_three_steps`.
- Integration: `tests/integration/test_full_flow.py::test_2b_backup_and_restore` still covers the
  happy path; the maintainer runs it in CI.
