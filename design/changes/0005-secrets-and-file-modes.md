# 0005: Secrets and file modes: backups, the registry token, new files, the laptop's proxy, put

## Status

`implemented, unreleased` (asked for by the maintainer and merged in pull request #5, 2026-11-29).

## Context

A review of how secrets move found five places where a secret, or a file that holds one, is open to
more than it should be. Each is small; together they decide whether "only root and the ssh user can
read it" is true. All five were confirmed by reading the code, and each has a unit test that failed
before its fix.

The ssh user is the user ssh logs in as. `Host.run` runs every script as root: directly when the ssh
user is root, through `sudo -n` otherwise (`outpost/ssh/markers.py`, `as_root`). `sudo` sets
`SUDO_USER` to the ssh user, so on the server `${SUDO_USER:-root}` names the ssh user in both cases.
scp has no sudo: it reads and writes files as the ssh user. The ssh user may use sudo without a
password, so it can already do anything root can; protecting a file from it is not a goal. Protecting
a file from every *other* user on the server is.

## 1. Gitea backups are readable by every user on the Gitea server

**Problem.** `outpost/gitea/backup.py`, `_archive_on_server`, makes `/var/tmp/outpost-backups` mode
755 and the archive 644, so that `host.get` (scp, as the ssh user) can read it. The archive holds
`app.ini` (Gitea's secret key, internal token, JWT secret), `gitea.key` and the SQLite database (every
user's password hash and token hash). While scp copies it, and for good with `--keep-on-server`, any
local user can `cat /var/tmp/outpost-backups/gitea-*.tar.gz`. `restore` stages its archive in the same
folder, made 755, and `put` leaves it 644.

**Options.**
1. Leave it. The Gitea server is usually a dedicated machine with few users. But a compromised service
   account (a runner, a monitoring agent) gets every secret Gitea has.
2. Make the folder 700 and owned by root, and copy the archive with `sudo cat` over ssh instead of
   scp. Works, but adds a second way to download a file next to `Host.get`.
3. Make the folder 700 and give it to the ssh user (`chown "${SUDO_USER:-root}"`); write the archive
   under `umask 077` and give it to the ssh user too. scp can still read it; nobody else can even list
   the folder.

**Decision.** Option 3. The archive is written under `umask 077`, so it is 600 from its first byte,
then given to the ssh user. The restore archive goes through `put` (see 5), which leaves it
`root:root 0600` in the same private folder. The laptop's copy in `backups/` is made 0600 as well
(scp already copies the server's 600; the `chmod` makes it so whatever wrote the file).

## 2. The registry token leaks into later Gitea API calls

**Problem.** `GiteaPackages.registry()` returned `oci.Registry(self.http, ...)`, sharing the client's
`Http`. `Registry._authorize` sets `self.http.bearer = token` and never clears it, and `Http._headers`
sends a bearer token before Basic auth. So after the first image push every later call on the client
sends the registry token instead of the API token: in `push_config_image` the signing keys are read
after the images are pushed (`debian_key`, `alpine_key`, `rpm_key`), and `ensure_org` runs before the
config image's push but after the box's images. Gitea treats an unknown bearer token as anonymous on
public routes, which is why nothing broke yet; a route that needs the API token would answer 401, and
the registry token is sent to API endpoints it was never meant for.

**Options.**
1. Leave it. Works today by luck.
2. Make `_authorize` save and restore the bearer around each request. Every call path would need it.
3. Give the registry its own `Http`: a shallow copy of the client's, with the same base, CA, Host
   header and Basic auth. The bearer it sets stays on the copy.

**Decision.** Option 3, `copy.copy(self.http)` in `registry()`. One line, and the client's `Http`
never holds a bearer token.

## 3. Secrets are briefly readable when written

**Problem.** `Host.write` ran `cat > file && chmod MODE file`. A new file is made by the shell with
the default umask (often 022, so 644) and only then made 600 or 640. `app.ini`, `gitea.key` and the
proxy settings pass through that moment. On the laptop, `Workspace.write_secret` wrote the file with
`Path.write_text` (644 under the usual umask) and only then `os.chmod(path, 0o600)`.

**Options.**
1. Leave it. The window is milliseconds, but a user watching with inotify wins it every time.
2. On the server, `install -m MODE /dev/null file` before `cat`. One more command, and `install` on
   busybox differs.
3. On the server, `umask 077` before `cat`, so a new file is made 600; `chmod MODE` then opens it to
   what was asked, never the other way. On the laptop, `os.open(path, O_WRONLY|O_CREAT|O_TRUNC, 0o600)`
   and `os.fchmod(fd, 0o600)` for a file that already existed wider, before writing.

**Decision.** Option 3. `Host.write` still logs the owner and permissions it ended with. A file
that already exists keeps its mode until `chmod`; it only ever had an older content written by Outpost
with that same mode.

## 4. The laptop's HTTPS_PROXY catches the tunnel calls

**Problem.** `Http` built its opener with `urllib.request.build_opener(HTTPSHandler(...))`, which adds
urllib's default `ProxyHandler`. It reads `HTTPS_PROXY` and `HTTP_PROXY` from the environment, and only
`NO_PROXY` exempts a host: without it, `https://127.0.0.1:<port>` (the ssh tunnel to Gitea) is sent to
the corporate proxy, which cannot reach the laptop's loopback. `outpost upload` fails behind a proxy
with a confusing 502 or a timeout, and the request (with its Basic auth header) goes to the proxy.

**Options.**
1. Leave it, and document "set `NO_PROXY=127.0.0.1,localhost`". Easy to forget, and the failure does
   not say why.
2. Never use a proxy in `Http`. Breaks `fetch` behind a corporate proxy, which works today because
   `Http()` (and pip, npm and the container that fetches packages) honour the laptop's proxy.
3. An `Http` whose base is this machine (`localhost`, or a loopback address) never uses a proxy;
   every other `Http` keeps honouring the environment's proxy variables.

**Decision.** Option 3. `Http.__init__` adds `ProxyHandler({})` (no proxies) when the base's host is
this machine. `fetch` is unchanged: its `Http()` has no base and keeps the default handler.

## 5. `Host.put` leaves files owned by the ssh user, through a predictable path

**Problem.** `put` copied the file with scp to `/tmp/outpost-<name>` and then, as root, `mv`d it
into place and `chmod`ed it. scp writes as the ssh user and `mv` keeps the owner, so with a sudo user
`/usr/local/bin/gitea` ends up owned by that user, not root as the docstring says. The staged path is
predictable: another local user can create `/tmp/outpost-gitea` first (a symlink, or a file they own
and can rewrite between scp and `mv`), and the file root installs as a program is theirs.

**Options.**
1. Leave it. Most labs log in as root, where both problems vanish.
2. Only add `chown root:root` after the move. Fixes the owner, not the predictable path.
3. Stage in a fresh private folder: root runs `mktemp -d <via>/outpost-XXXXXXXX` (random name, mode
   700) and gives it to the ssh user; scp copies into it; root then makes the staged file
   `root:root` with its mode, moves it into place and removes the folder. If scp fails, the folder is
   removed.

**Decision.** Option 3. The file is given its owner and mode while it is still in the private folder,
so at `remote` it has them from the moment it appears (a `mv` across filesystems copies as root and
keeps them). It costs one more ssh call per `put`. The shell for the folder is
`commands.make_private_folder_for_ssh_user`, and `${SUDO_USER:-root}` is `outpost.ssh.SSH_USER`, so
backups use the same words.

## 6. Credentials follow a redirect to another host

Found by the integration suite on this branch, not in the first list. `Http._build_request` put the
`Authorization` header among the ordinary headers, and urllib copies ordinary headers onto a redirect.
Docker Hub answers a blob GET with a 307 to its storage; with the registry token carried along, S3
answered `400 InvalidArgument: Only one auth mechanism allowed`, so `outpost fetch` failed for every
image whenever Docker Hub chose that storage, and the token was sent to a host it was not for.

Options: leave it (fetch fails at random, and the token travels); drop the token in a custom
redirect handler; send `Authorization` as an *unredirected* header, which urllib keeps for the first
request only. **Decision:** the unredirected header, one line in `_build_request`. The Basic auth of
the Gitea client is unredirected too; Gitea's API does not redirect, and if it did, the credentials
should not follow anyway.

Test: `tests/test_http.py::test_the_token_is_not_sent_on_to_where_a_redirect_points` (a GET and a
download through a real 307 to a second server, which must see no `Authorization`).

## Consequences

- On the Gitea server, `/var/tmp/outpost-backups` is `<ssh user> 0700` after the next backup or
  restore, and archives in it are 0600. Files `put` installs (`/usr/local/bin/gitea`, a check's
  `context.tgz`, the restore archive) are `root:root`.
- Files `write` creates are never more open than 600 before their `chmod`.
- `secrets/` files are 600 from their creation.
- The Gitea client's `Http` keeps Basic auth for its whole life; the registry's copy holds the
  bearer token.
- `outpost upload`, `gitea setup` and `demo push` work behind a laptop proxy without `NO_PROXY`;
  `fetch` still goes through it.
- G-14 now has a test for the creation moment; a new guarantee, G-29, covers file modes on servers.

## Risks

- **The seal**: not touched. No traffic can leave a node that could not before; the proxy change is
  on the laptop only and only removes a proxy for loopback.
- **Idempotence**: a second backup re-applies `chown`/`chmod 700` to the folder; a second `put`
  makes a new staging folder and removes it. A server set up by the previous version has a 755 root
  folder with maybe 644 archives (`--keep-on-server`): the next backup or restore makes the folder
  700, which closes the old archives too.
- **Secrets**: no secret goes on a command line; `SUDO_USER` is a user name. The fixes narrow who
  can read four secrets.
- **Air gap**: nothing new on any node.
- **Compatibility**: no change to `servers.yml`, `state/` or the workspace. `mktemp`, `chown`, `umask`
  exist on every supported distro (GNU coreutils and busybox).
- **A smaller option**: for 1 and 5, a `chmod` alone was smaller but left the files to other users
  (1) or to a pre-made path (5); for 4, documenting `NO_PROXY` was smaller but fails silently.

## Migration and compatibility

Nothing to do for workspaces. On servers: files already installed by `put` keep their old owner until
they are installed again: run `outpost gitea setup` (re-installs the Gitea binary only when its
version changes; otherwise `chown root:root /usr/local/bin/gitea` by hand) and the next
`outpost gitea backup` fixes the backup folder. Archives left by `--keep-on-server` in the old folder
are closed by the folder's new mode; remove them by hand if they are not needed.

## Tests

- 1: `tests/test_day_two.py::test_backup_folder_and_archive_are_private_to_the_ssh_user`,
  `test_restore_moves_current_data_aside_and_checks_the_token` (the private folder, `put` with 0600).
- 2: `tests/test_gitea_client.py::test_api_calls_after_an_image_push_keep_basic_auth`.
- 3: `tests/test_ssh.py::test_write_never_creates_the_file_more_open_than_600`;
  `tests/test_workspace.py::test_a_secret_is_600_before_its_value_is_written`.
- 4: `tests/test_http.py::test_the_tunnel_on_this_machine_never_goes_through_the_laptops_proxy`,
  `test_mirrors_go_through_the_laptops_proxy`.
- 5: `tests/test_ssh.py::test_put_stages_in_a_private_folder_and_installs_owned_by_root`,
  `test_put_removes_the_staging_folder_when_scp_fails`.

The `tests/test_ssh.py` tests run the real shell that `Host` sends with bash on this machine, with
fake `chown` and `scp` (no ssh, no root). The integration suite (`test_2b_backup_and_restore`,
`test_2_gitea_setup`) runs the same code on real servers.
