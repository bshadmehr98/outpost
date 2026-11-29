# The workspace

Everything Outpost knows about one setup is in one directory, created by `outpost init`.
It is meant to be committed to git, minus the two folders that must not be.

```
my-workspace/
  servers.yml            which servers play which role                        commit
  mirrors.yml            where to download from, if the defaults are blocked  commit
  needs/*.yml            what your projects need                              commit
  checks/                smoke checks and their folders                       commit
  demo/                  the demo project (delete when you have your own)     commit
  README.md              what this folder is                                  commit
  pki/                   ca.crt, gitea.crt, box.pub: public                   commit
  secrets/               ca.key, gitea.key, box.key, gitea-token,             NEVER commit
                         gitea-admin-password, gitea-package-token
  state/                 what Outpost did last, one JSON per step             commit or ignore
  state/hosts/           what each server ran when last asked                 commit or ignore
  state/runs/            logs of dashboard runs                               ignored
  backups/               Gitea backups (they hold Gitea's keys)               NEVER commit
  box/                   the downloaded files                                 ignored (large)
  dist/                  packed boxes                                         ignored
  lab/                   ssh key and config for the lab servers               ignored
```

The `.gitignore` that `init` writes excludes `secrets/`, `box/`, `dist/`, `backups/`, `state/runs/`
and `lab/`. `outpost pki rotate` moves the old CA and certificate to `pki/archive/<date>/` and
`secrets/archive/<date>/`.

## State files

| file | written by | content |
|---|---|---|
| `state/fetch.json` | fetch | per kind: counts, failures; the box's size under `manifest` |
| `state/gitea.json` | gitea setup, restore | name, ip, org, user, version, host; after a restore also `restored_from` and `restored_at` |
| `state/backup.json` | gitea backup | the last archive: file, bytes, sha256, when, Gitea version, host |
| `state/upload.json` | upload | stats per kind; the apt distros, apk branches and rpm distros Gitea serves (from the last record and the box, each confirmed by Gitea: the config image's sources, and what node setup tries); source |
| `state/infra-<name>.json` | infra setup | type, nodes with their facts (ip, distro), manager or server, runner |
| `state/verify-<name>.json` | infra setup, verify | `result` (`ok` or `problems`), every verification per node |
| `state/proxy.json` | proxy setup, verify | the egress proxy: host, ip, port, name, url, allow list, tinyproxy version, the host's distro, when, and the last `verify` result (its verifications under `checks`) |
| `state/check-<infra>.json` | check | `results`: each smoke check's node, steps and output |
| `state/demo.json` | demo push | commit, repository, Actions URL, per-infrastructure URLs |
| `state/demo-status.json` | demo status | workflow runs and what each node serves |
| `state/hosts/<alias>.json` | hosts --refresh; gitea setup, infra setup, verify and upgrade, proxy setup and verify | what the server runs: OS, address, seal, versions, services, workloads |
| `state/report.html` | report | the proof report |

The dashboard reads these, together with file modification times, to say what is stale: needs
newer than the box, box newer than the upload, upload newer than a verification.

## Secrets

All files in `secrets/` are written with mode 600. If the Gitea server is reinstalled, run
`gitea setup` again: it keeps the admin password, and replaces the tokens the new server does
not accept. Losing `secrets/ca.key` means a new CA and therefore running `gitea setup`,
`upload` and every `infra setup` again; keep a backup of `secrets/` somewhere safe.
