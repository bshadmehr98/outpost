# CLI reference

Every command reads and writes the workspace it is run in. `--dir <folder>` selects
another one. `outpost <command> --help` prints the options; `outpost --version` prints the version.
`outpost --debug <command>` also prints every ssh, scp, HTTP and openssl call on stderr (see
[Debug logs](#debug-logs)).

| command | what it does | needs |
|---|---|---|
| `outpost init [folder]` | create a workspace (default: the current folder): `servers.yml`, `needs/demo.yml`, `needs/os-updates.yml.example`, `checks/`, `demo/`, `mirrors.yml`, `README.md`, `.gitignore`; does nothing where a `servers.yml` exists | nothing |
| `outpost needs` | print the merged needs, including the pinned downloads (and tinyproxy for the proxy host when `servers.yml` has `egress_proxy`) | nothing |
| `outpost fetch [--only kinds]` | download everything into `box/`; incremental; failures listed at the end. Kinds: `images`, `pypi`, `npm`, `apt`, `apk`, `rpm`, `files` | internet; Docker for apt, apk and rpm; pip for pypi |
| `outpost pack [--out dist]` | one `tar.xz` per kind plus a signed manifest, for releases or USB; makes `secrets/box.key` and `pki/box.pub` the first time | openssl |
| `outpost gitea setup` | install or upgrade Gitea on its server (a backup is taken before an upgrade), make certificates, admin, token, org; seal it | ssh, openssl |
| `outpost gitea info` | print `state/gitea.json` (name, address, organisation, user, version) and the seal status | ssh |
| `outpost gitea backup [--out folder] [--keep-on-server]` | pause Gitea, archive its data and config, copy the archive to `backups/` in the workspace (or `--out`), record its sha256 in `state/backup.json`; `--keep-on-server` also leaves it in `/var/tmp/outpost-backups` | ssh |
| `outpost gitea restore <archive>` | put a backup back on the Gitea server, keeping the current data and config aside; checks the archive first and puts the old data back if a step fails | ssh |
| `outpost upload [source ...] [--allow-unsigned]` | push a box folder or `tar.xz` files (default: `box/`) into Gitea; build the config image. Every file must be in the manifest, with its sha256. A box other than the workspace's own `box/` must be signed and checked against `pki/box.pub`; `--allow-unsigned` uploads one that is not, or cannot be checked, with a warning | ssh |
| `outpost infra setup <name>` | prepare, seal, install the runtime and the runner on the nodes; verify | ssh |
| `outpost infra verify <name>` | run the verifications only (they change nothing), print the table, write `state/verify-<name>.json` | ssh |
| `outpost infra upgrade <name>` | `apt-get upgrade`, `apk upgrade` or `dnf upgrade` on every node (by its family), answered by Gitea; see [maintenance](maintenance.md) | ssh |
| `outpost infra list` | infrastructures in `servers.yml`: type, nodes and the last verify result | nothing |
| `outpost check [name] --infra <name>` | run the smoke checks (or the one named) on the infrastructure's first node; writes `state/check-<infra>.json`; checks that need the egress proxy are skipped without one | ssh |
| `outpost demo push` | write the workflow, create the repo and secret, commit `demo/`; Actions deploys | ssh |
| `outpost demo status` | workflow runs and jobs, and what each node serves; writes `state/demo-status.json` | ssh |
| `outpost egress <target> seal\|open\|status [--reason]` | seal, open or show the seal on `gitea`, every node of an infrastructure, or one server by its SSH alias; `--reason` goes into the server's egress log; on the proxy host the seal keeps the proxy's exception | ssh |
| `outpost proxy setup` | with `egress_proxy` in `servers.yml`: install tinyproxy from Gitea on the proxy host, write the allow list, run it as `outpost-proxy`, seal the host with the one exception for that user; bring already set-up nodes up to date (proxy settings, the k3s ConfigMap); verify; writes `state/proxy.json`. See [named exceptions](../architecture/proxy.md) | ssh |
| `outpost proxy verify` | the egress proxy's verifications only: service, package from Gitea, allow list, seal and exception, an allowed name reached, another refused with 403 | ssh |
| `outpost ui [--port 8484]` | the dashboard on 127.0.0.1, opened in your browser | nothing |
| `outpost lab up [--small]` / `down` | throwaway servers in Docker; `up` writes `servers.yml` and `lab/ssh_config` for them, `--small` skips the k3s server; `down` removes them and keeps those files | Docker |
| `outpost hosts [--refresh]` | what every server runs: OS, seal, versions, workloads, from `state/hosts/`; `--refresh` (or an empty cache) asks over SSH | ssh for `--refresh` |
| `outpost pki rotate` | new CA and Gitea certificate, pushed to Gitea, the config image, the egress proxy host and every node | ssh, openssl |
| `outpost report [--out file]` | the proof report as one HTML page (default: `state/report.html`), from `state/` and `servers.yml` only; prints the verdict | nothing |

## Exit codes and output

Commands print one line per step as they go. They exit 0 on success; 1 on a failure, with
`error: <what to do>` on stderr or the failed step in the output; 2 when the command line is wrong
(also `infra setup`, `verify` or `upgrade` without a name); 130 on Ctrl-C. The dashboard runs the
same commands and appends `[outpost exit N after Ss]` to each log.

## Environment variables

| variable | effect |
|---|---|
| `OUTPOST_SSH_CONFIG` | ssh config file to use instead of `~/.ssh/config`. See the rules below |
| `OUTPOST_DEBUG=1` | the same as `--debug`; a dashboard started with it passes it to the commands it runs |
| `OUTPOST_INTEGRATION=1` | lets the integration tests run |
| `OUTPOST_BOX`, `OUTPOST_RIG_DIR`, `OUTPOST_KEEP_RIG`, `OUTPOST_PREVIOUS_GITEA` | integration test knobs; see [testing](../development/testing.md) |

## Debug logs

```
outpost --debug hosts --refresh
OUTPOST_DEBUG=1 outpost infra verify dev
```

Each line is the time, the module and what happened, with its exit code or status and how long it
took:

```
14:02:11 outpost.ssh.host [dev-1] uptime: command exit 0 (0.4s)
14:02:12 outpost.http GET https://127.0.0.1:41234/api/v1/version: HTTP 200, 32 bytes (0.1s)
```

The lines hold no token or password: HTTP lines drop the query and never show headers, and a script
is named by its first line, which never carries a secret. A command that does not finish in time
(an ssh script past its timeout, or a hung scp) ends as `error: [dev-1] ... did not finish within
600s`, exit 1.

## Which ssh config file

Every ssh and scp call uses the same config file, chosen once when `servers.yml` is read:

1. `ssh_config:` in `servers.yml`, a path relative to the workspace (`lab up` writes `lab/ssh_config`);
2. else `OUTPOST_SSH_CONFIG` (a relative path is read from the folder you run `outpost` in);
3. else ssh's own `~/.ssh/config`.

Both 1 and 2 may be set only if they name the same file; two different files are an error. A
file that does not exist is an error too, at once, before any ssh call (ssh would only fail later,
with exit 255, which looks like a server that is down). The dashboard shows either error as a
message on the page.

## The order you use them

```
init → needs → fetch → gitea setup → upload → infra setup → check → demo push
```

and on day two: edit needs, `fetch`, `upload`, and `infra setup` again when something about
the servers changed; `gitea backup` after an upload; `hosts`, `infra upgrade`, `pki rotate` and
`report` as described in [maintenance](maintenance.md). Everything is safe to re-run.
