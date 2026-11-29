# 0009: Upload only what was signed, timeouts that end cleanly, debug logs, and pinned checksums

## Status

`accepted` (asked for by the maintainer 2026-11-29). Implemented on the branch `fix/cli-and-supply-chain`.

## Context

A review of the command line and of what `fetch` trusts found four groups of gaps. Each was
confirmed by reading the code and, where it can be done without Docker, by a small experiment or a
unit test that failed before the fix:

1. `upload` sends files the manifest does not list.
2. A hung `ssh` command ends `outpost` with a Python traceback.
3. The DEBUG logs that every module writes cannot be turned on from the command line.
4. The supply chain: the pinned downloads carry no sha256, the k3s installer is not pinned, Python
   lockfile hashes are dropped, and a box from elsewhere is uploaded unsigned with only a warning.

The box ([design §2.4](../current.md#24-the-box-and-the-kinds), [§4.4](../current.md#44-upload-step-by-step))
and the guarantee G-15 ("a box is checked before anything is uploaded") are what most of this
tightens.

## 1. Upload sends files the manifest does not list

**Problem.** [box.py](../../outpost/box.py) `verify_manifest` checks every file the manifest lists
(present, same sha256). The uploaders in [gitea/upload.py](../../outpost/gitea/upload.py)
(`_upload_files`, `_upload_pypi`, `_upload_apt`, ...) upload every matching file *in each kind's
folder*, listed or not. So a file copied into `box/files/` after `fetch`, or an extra file in one of
the `tar.xz` archives, passes the check and is uploaded unchecked, although the manifest (and its
signature) says nothing about it. Failing scenario: `outpost pack` on the fetch machine; someone adds
`pypi/evil-1.0-py3-none-any.whl` to `box-pypi-*.tar.xz`; `outpost upload dist/*.tar.xz` says
"Signature OK" and uploads `evil` into Gitea's PyPI registry.

**Options.**

1. Leave it. The signature then covers less than it seems to.
2. Upload only listed files, and say which unlisted ones were skipped. Friendlier, but the box that
   is uploaded is no longer the box that was given, and a warning in a long log is easy to miss.
3. Refuse a box with unlisted files, naming each one and the fix.

**Decision: 3.** `verify_manifest` also reports `not in the manifest: <path>` for every file under a
kind's folder (`images/`, `pypi/`, ... `files/`) that the manifest does not list, and `upload` stops
before anything is sent. The error says what to do: run `outpost fetch` (which writes the manifest
again) or `outpost pack`, or remove the file. The manifest already lists every file under the kind
folders, dot files included: pip's `pypi/.requirements-*.txt` are listed (`write_manifest` walks
with `rglob("*")`), so a fetched box passes unchanged. Files outside the kind folders (a `README`
next to `manifest.json`) are not uploaded and are not checked.

## 2. A hung ssh command ends `outpost` with a traceback

**Problem.** [ssh/host.py](../../outpost/ssh/host.py) `_run_with_ssh` passes `timeout=` to
`subprocess.run`, which raises `subprocess.TimeoutExpired` when it runs out. Nothing catches it: it
is not an `SshError`, so it is not in `EXPECTED_ERRORS` ([cli/main.py](../../outpost/cli/main.py)),
and `hosts/inspect.py` catches only `SshError`. A node that hangs during `infra verify`
(`timeout=600`) or `outpost hosts --refresh` (`timeout=90`) ends the command with a traceback, and
`hosts` loses the other servers' facts. `_copy_with_scp` (`put`, `get`) has no timeout at all, so a
hung scp waits forever.

**Options.**

1. Leave it.
2. A new `SshError` subclass `TimedOut`, listed in [ssh/errors.py](../../outpost/ssh/errors.py).
3. Raise `Unreachable`, which already means "ssh failed: the command did not run, or did not
   finish", with a message that says it timed out.

**Decision: 3.** No caller needs to tell a timeout from a broken connection; both mean "the command
did not finish, and we do not know how far it got". The message names the server, the command's
label and the timeout, such as ``[dev-1] `systemctl restart gitea` did not finish within 600s; the
server may be overloaded or the connection hung. Run it again, or log in and look.`` (the label is
the script's first line, see 3). `except SshError` callers (`hosts`, the dashboard's reach check) now see it, and
`main()` prints it as one line, exit 1.

scp gets a timeout too, raised as `CommandFailed` like every scp failure (scp cannot tell its
failures apart, see the docstring). `put` knows the size: 10 minutes plus one second per 100 kB, a
slow 100 kB/s link (a 1 GB backup gets about 3 hours). `get` does not know the size before the copy,
so it waits up to 6 hours, enough for a large Gitea backup over a slow link. The aim is that a hung
copy ends some day, not a tight limit.

`docker run` in [fetch/in_container.py](../../outpost/fetch/in_container.py) keeps no timeout. It
runs on the laptop, a whole distro's packages can take a long time on a slow mirror, its output
shows it working, and Ctrl-C ends it (exit 130). There is no value that is both safe and useful.

## 3. Debug logs cannot be turned on from the command line

**Problem.** [style.md](../../docs/development/style.md) asks every module to log each ssh, scp,
HTTP, openssl and subprocess call at DEBUG, and they do, but nothing configures `logging`, so
nobody sees them. The `debug-failure` skill suggested a `python -c 'import logging; ...'` workaround.

**Options.**

1. Leave it, with the workaround.
2. A global flag `outpost --debug <command>`.
3. The flag, and the environment variable `OUTPOST_DEBUG=1` for runs where the command line is not
   yours (the dashboard runs the CLI; a CI job).

**Decision: 3.** `outpost --debug <command>` or `OUTPOST_DEBUG=1 outpost <command>` sends the
`outpost` loggers to stderr at DEBUG, one line each: time, logger name, message. The dashboard does
not pass the flag; a dashboard started with `OUTPOST_DEBUG=1` passes the variable to its runs, and
their logs show the lines.

**Secrets in those logs.** Every `logger.debug` call was read:

- `outpost.http` logs the method, the URL without its query (`_no_query`), the status, the size and
  the time. Headers are never logged, so the `Authorization` header (Basic or Bearer) is not.
- `outpost.pki` logs `openssl` and its first argument; Outpost's openssl calls take no password.
- `outpost.fetch.pypi` logs `python -m pip`; `outpost.fetch.in_container` the image and the label.
- `outpost.ssh.host` logs the server, the label and the exit code. The label of `Host.run` is the
  script's first non-empty line, cut to 70 characters, and it is also in the `Unreachable` message.
  Every script that carries a secret was read: `register_script` (the runner token is in a variable
  on its fourth line), `token_works` (the token is in the here-document, after the first line), the
  admin password change (`curl -K -` here-document), the k3s install script (`K3S_TOKEN` on a later
  line). One first line did carry a secret: **`docker swarm join --token SWMTKN-...`**
  ([infra/swarm.py](../../outpost/infra/swarm.py)), so the label held the first 44 characters of the
  swarm join token. Fixed: that script starts with a comment line, `# join the swarm as a worker of
  <manager ip>`, which becomes its label. A test checks the first line of every script above.
- The swarm join token is still on `docker swarm join`'s command line on the joining worker, visible
  to `ps` there while the command runs: Docker reads the token only from `--token`. This breaks G-13
  and is recorded as a known limit ([limits.md](../../docs/reference/limits.md)); a fix would need
  the Docker API (`POST /swarm/join`) over the socket.

## 4. Supply chain

### 4a. The pinned downloads carry no sha256

**Problem.** [versions.py](../../outpost/versions.py) names a version and a URL for each pinned
download; [fetch/files.py](../../outpost/fetch/files.py) calls `http.download` without `sha256=`
(which it supports), so `fetch` stores whatever the URL or a mirror in `mirrors.yml` serves.

**Options.** 1. Leave it (trust HTTPS and the mirror). 2. Download the projects' checksum files at
fetch time (the same server that serves the file serves its checksum: no gain against a bad
mirror). 3. **Pin the sha256 in `versions.py`**, from each project's published checksum file, and
check every download against it.

**Decision: 3.** `versions.PINNED_SHA256[arch][name]`, read on 2026-11-29 from:

| file | checksum source |
|---|---|
| gitea 28.2.0 | `dl.gitea.com/gitea/28.2.0/gitea-28.2.0-linux-<arch>.sha256` |
| coredns 1.15.0 | the GitHub release's `coredns_1.15.0_linux_<arch>.tgz.sha256` |
| gitea-runner 5.2.2 | the release's `checksums.txt` on gitea.com |
| docker-compose 5.6.1 | the GitHub release's `checksums.txt` |
| docker-buildx 0.38.1 | the GitHub release's `checksums.txt` |
| k3s, k3s-airgap-images v1.37.1+k3s1 | the GitHub release's `sha256sum-<arch>.txt` |
| k3s installer | no published checksum; the sha256 of `install.sh` at the git tag `v1.37.1+k3s1`, which does not change while the tag stays |
| **docker 29.9.2 (static tgz)** | **none**: `download.docker.com/linux/static/stable/<arch>/` publishes `.sha256` files only from 29.10.0. Left unpinned, with a comment; pinned when Docker is bumped to 29.10 or later |

`fetch` passes the pin to `http.download`, which removes the download and raises on a mismatch (the
file fails, the others go on, G-22). A file already in the box whose sha256 differs from its pin is
downloaded again. A test fails when a new pinned file has no pin and is not in the named unpinned
set, so a version bump must bring its checksums.

Needs files get the same: an optional `sha256:` on a `files:` entry (`FileNeed.sha256`), checked
the same way. Cheap, and it lets a project pin its own downloads.

### 4b. The k3s installer is not pinned

**Problem.** The installer came from `https://get.k3s.io` (mirrors key `k3s_install`), the current
installer on the day of the fetch, stored as if it belonged to the pinned k3s.

**Options.** 1. Leave it. 2. A new mirrors key `github_raw` for `raw.githubusercontent.com`. 3. **The
installer of the pinned tag through the `github` mirror**:
`<github>/k3s-io/k3s/raw/v1.37.1%2Bk3s1/install.sh` (GitHub redirects it to
`raw.githubusercontent.com`; checked with a GET on 2026-11-29: 302 then 200), with its sha256 pin.

**Decision: 3.** `k3s_install` stays a mirrors key, but its default is empty, which means the pinned
URL above. A `mirrors.yml` that sets it (a mirror that does not serve GitHub's `/raw/` paths) keeps
working: that URL is used, and the download must still match the pin, so it must serve the installer
of the pinned tag. One that still says `k3s_install: https://get.k3s.io` now fails that file's
fetch with a sha256 mismatch; the fix is to remove the line ([distribution.md](../../docs/reference/distribution.md)).

### 4c. Python lockfile hashes are dropped

**Problem.** `uv.lock`, `poetry.lock`, `Pipfile.lock` and `--hash=` lines in requirements files
carry sha256 hashes; [needs/python_lockfiles.py](../../outpost/needs/python_lockfiles.py) keeps only
`name==version`.

**Options.** 1. **Leave it, as a known limit.** 2. Pass them to `pip download --require-hashes`.
pip then needs a hash for *every* requirement, dependencies included, and refuses the whole run
otherwise; Outpost downloads per spec with `--platform`/`--only-binary` and falls back to an sdist
per package (G-22), so a lockfile hashed for one platform, or a requirement without its dependencies
listed, would fail the kind. 3. Check the hashes after the download, file by file: a new matcher of
wheel file names to lockfile entries.

**Decision: 1**, recorded in [limits.md](../../docs/reference/limits.md). What pip downloads is still
recorded in the manifest and signed by `pack`. Option 3 is the way if it becomes needed.

### 4d. An unsigned box is uploaded with only a warning

**Problem.** `_check_signature` in [gitea/upload.py](../../outpost/gitea/upload.py) logs a
`warning:` and goes on when the box has no `manifest.sig`, or when there is no `pki/box.pub` to
check it with, whatever the box's origin. A box downloaded from a release or carried on a USB stick
can be swapped for an unsigned one, and the upload goes on.

**Options.** 1. Leave it. 2. Always require a signature: breaks the plain flow `fetch` then
`upload` on one laptop, where the box never left the machine. 3. **Require it for a box from
elsewhere**, with a flag to override.

**Decision: 3.**

- The workspace's own `box/` (no source given, or the source is that folder): a missing signature is
  fine and said in one line; an invalid one stops.
- Any other folder or `tar.xz` files: the signature must be valid. Unsigned, or signed but with no
  `pki/box.pub` to check it, stops the upload with what to do (run `outpost pack` where the box was
  fetched; copy `pki/box.pub` from that workspace), unless the new flag **`--allow-unsigned`** is
  given, which uploads with a `warning:` line. An invalid signature stops even with the flag.

```
outpost upload dist/*.tar.xz                    # must be signed, checked against pki/box.pub
outpost upload --allow-unsigned /media/usb/box  # you trust where it came from
```

## Consequences

- `upload` refuses more boxes: one with files the manifest does not list, and an unsigned box from
  elsewhere. Both errors say how to go on.
- `outpost --debug` and `OUTPOST_DEBUG=1` exist ([cli.md](../../docs/reference/cli.md)).
- A hung ssh or scp ends as one `error:` line and exit 1; `outpost hosts` shows the hung server as
  unreachable and goes on with the others.
- A version bump in `versions.py` must update `PINNED_SHA256` (a unit test says so).
- G-15 is tightened (below); G-14 gets a test for the ssh labels; a new G-28 says pinned downloads
  are checked against their sha256.

New and changed guarantees ([design/current.md §9](../current.md#9-guarantees)):

- **G-15. A box is checked before anything is uploaded.** Every file under a kind's folder must be
  listed in the manifest with its sha256; a `manifest.sig` that does not match `pki/box.pub` stops
  the upload; a box from elsewhere must carry a valid signature unless `--allow-unsigned`; a new
  manifest drops an old signature; an archive cannot write outside its folder.
- **G-28. Pinned downloads are checked against a known sha256.** Every file in `versions.py` but
  the Docker static tgz (no checksum published for 29.9.2) has a sha256 pin, checked by `fetch`
  before the file lands in the box; so is a needs file's `sha256:`.

## Risks

- **The seal**: not touched. Nothing new runs on a server, and no traffic can leave a node that
  could not before.
- **Idempotence**: a second `fetch` skips files that match their pin and downloads again those that
  do not; a second `upload` of the same box does what it did. The swarm join script changes only by
  its comment line.
- **Secrets**: no new secret anywhere. The debug logs were checked call by call (section 3); the
  swarm join token leaves the ssh label. It stays on `docker swarm join`'s command line on the worker
  (known limit).
- **Air gap**: nothing new is needed on a node. `fetch` needs the same URLs, the k3s installer now
  from the `github` mirror.
- **Compatibility**: servers set up by the previous version keep working; nothing lands differently
  on them. The k3s installer in a new box is the tagged one rather than get.k3s.io's of that day;
  it installs the same pinned k3s, and nodes get it on the next `infra setup` only when they install
  k3s (an installed k3s at the pinned version is not reinstalled). Existing boxes: a fetched `box/`
  passes; a box with hand-added files must be fetched or packed again; an unsigned box from
  elsewhere needs `outpost pack` or `--allow-unsigned`. An old pinned file in `box/files/` that does
  not match its new pin is downloaded again by the next `fetch`. `mirrors.yml` with
  `k3s_install: https://get.k3s.io` must drop that line. No state file changes shape.
- **A smaller option**: for 1, skipping unlisted files; for 2, catching `TimeoutExpired` in the CLI
  only (but then `hosts` still stops at the first hung server); for 4d, a louder warning. Each leaves
  the box able to differ from what was signed or checked.

## Tests

- `tests/test_box.py::test_verify_names_files_the_manifest_does_not_list`,
  `test_a_fetched_pypi_folder_lists_its_requirements_files`.
- `tests/test_gitea_client.py::test_upload_box_refuses_a_file_the_manifest_does_not_list` (nothing is
  sent to `FakeGitea`).
- `tests/test_cli_commands.py::test_upload_of_the_own_box_goes_on_unsigned`,
  `test_upload_refuses_an_unsigned_box_from_elsewhere`, `test_upload_refuses_a_box_it_cannot_check`,
  `test_allow_unsigned_uploads_with_a_warning`, `test_debug_flag_and_variable_show_the_debug_logs`,
  `test_without_debug_no_debug_line_is_shown`.
- `tests/test_ssh.py::test_a_hung_ssh_command_is_unreachable_with_the_label_and_timeout`,
  `test_a_hung_scp_is_a_command_failed`, `test_scp_timeout_grows_with_the_file`,
  `test_a_hung_server_is_unreachable_in_hosts_and_the_others_go_on`.
- `tests/test_infra.py::test_no_script_that_carries_a_secret_shows_it_in_its_label`.
- `tests/test_day_two.py::test_explain_knows_the_common_failures` (the dashboard explains the new
  manifest and timeout errors).
- `tests/test_fetch.py::test_pinned_files_are_checked_against_their_sha256`,
  `test_a_file_in_the_box_that_does_not_match_its_pin_is_fetched_again`.
- `tests/test_needs.py::test_files_entries_take_an_optional_sha256`,
  `test_every_pinned_download_has_a_sha256_but_the_named_ones`,
  `test_the_k3s_installer_is_the_one_of_the_pinned_tag`.
- No integration test is added; the existing full flow (own `box/`, unsigned) still passes the
  signature rule, and fetches the pinned files against their pins.
