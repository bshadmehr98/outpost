"""Back up and restore the Gitea server: its SQLite database, repositories, packages and config.

    backup(system, out_dir=None, keep_on_server=False, log=print)   -> backups/gitea-<name>-<stamp>.tar.gz
    restore(system, archive, log=print)

  outpost gitea backup [--out DIR]       stop Gitea for the few seconds a tar takes, archive
                                         /var/lib/gitea/data and /etc/gitea, start it again,
                                         copy the archive to the laptop, remove it from the server
  outpost gitea restore <archive>        check the archive (its sha256, `tar -tzf`), copy it up,
                                         stop Gitea, keep the current data and config aside, extract,
                                         start, check the stored token still works; when a step after
                                         the data was moved aside fails, put the old data back

The archive is plain tar+gzip of two folders, so it can also be opened by hand. Gitea is stopped
during the archive step because SQLite must not be copied while it is written to. On a server
with a few gigabytes of packages the pause is under a minute. `gitea setup` takes a backup by
itself before it upgrades Gitea to a new version.
"""

import time
from pathlib import Path

from outpost.gitea.service import CONF_DIR, DATA_DIR, installed_version, token_works, wait_for_gitea
from outpost.http import sha256_file
from outpost.ssh import ONLY_OWNER_FOR_NEW_FILES, SSH_USER, CommandFailed, SshError
from outpost.system import AirGappedSystem
from outpost.workspace import GITEA_TOKEN, STATE_BACKUP, STATE_GITEA

REMOTE_DIR = "/var/tmp/outpost-backups"  # on disk, only the ssh user may enter, cleaned after the copy
MAKE_PRIVATE_REMOTE_DIR = f"mkdir -p {REMOTE_DIR} && chown {SSH_USER} {REMOTE_DIR} && chmod 700 {REMOTE_DIR}"
RESTORE_ARCHIVE = f"{REMOTE_DIR}/restore.tar.gz"
ARCHIVE_TIMEOUT = 7200  # seconds for a tar of a big Gitea


def backup(system: AirGappedSystem, out_dir: Path | None = None, keep_on_server: bool = False, log=print) -> Path:
    """Archive the Gitea server's data and config, and copy the archive to the laptop.

    Args:
        out_dir: where the archive goes (default: backups/ in the workspace).
        keep_on_server: also leave the archive in /var/tmp/outpost-backups on the server, where only
            root and the ssh user may read it.

    Returns:
        The archive on the laptop.

    Raises:
        RuntimeError: Gitea is not installed on the server.
    """
    gitea, host = system.servers.gitea, system.gitea_host
    version = installed_version(host)
    if not version:
        raise RuntimeError(f"[{gitea.host}] Gitea is not installed there; nothing to back up.")
    name = f"gitea-{gitea.name}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    remote = f"{REMOTE_DIR}/{name}"
    log(f"[{gitea.host}] pausing Gitea {version} and archiving {DATA_DIR} and {CONF_DIR}")
    started = time.time()
    _archive_on_server(host, remote)
    wait_for_gitea(host)
    size = int(host.run(f"stat -c %s {remote}", raise_on_failure=True).stdout.strip() or 0)
    log(f"[{gitea.host}] Gitea is back; archive is {size / 1e6:.0f} MB, took {int(time.time() - started)}s")
    out_dir = out_dir or system.workspace.backups_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    local = out_dir / name
    log(f"copying to {local}")
    host.get(remote, local)
    local.chmod(0o600)  # a secret on the laptop too
    if not keep_on_server:
        host.run(f"rm -f {remote}", raise_on_failure=True)
    system.write_state(
        STATE_BACKUP,
        {
            "file": str(local),
            "bytes": local.stat().st_size,
            "sha256": sha256_file(local),
            "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "gitea": version,
            "host": gitea.host,
        },
    )
    log(f"backup done: {local} ({local.stat().st_size / 1e6:.0f} MB). Keep it somewhere that is not this laptop.")
    return local


def restore(system: AirGappedSystem, archive: Path, log=print) -> None:
    """Put a backup back on the Gitea server. The data and config it replaces are kept beside them, renamed.

    The archive is checked before Gitea is stopped. When anything fails after the data was moved
    aside, the data and config from before are put back and Gitea is started on them.

    Raises:
        RuntimeError: the archive does not exist, differs from the backup state/backup.json records,
            or cannot be read; Gitea is not installed on the server; or Gitea did not start on the
            restored data (the data from before is then back).
    """
    gitea, host = system.servers.gitea, system.gitea_host
    if not archive.exists():
        raise RuntimeError(f"{archive} does not exist")
    _check_recorded_sha256(system, archive)
    if not installed_version(host):
        raise RuntimeError(
            f"[{gitea.host}] Gitea is not installed there. Run `outpost gitea setup` first, then restore."
        )
    _copy_archive_up(host, archive, log)
    _check_server_can_read_archive(host, archive)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log(f"[{gitea.host}] stopping Gitea, keeping the current data and config at *.before-restore-{stamp}")
    _swap_data(host, stamp)
    _start_on_restored_data(system, host, stamp, log)
    version = installed_version(host)
    log(f"[{gitea.host}] Gitea {version} is up with the restored data")
    _check_token(system, host, log)
    _record_restore(system, version, archive)
    log(
        f"done. When everything looks right, remove {DATA_DIR}.before-restore-{stamp} and "
        f"{CONF_DIR}.before-restore-{stamp} on the server."
    )


def swap_data_script(stamp: str) -> str:
    """Stop Gitea, keep its data and config aside as <folder>.before-restore-<stamp>, and extract the archive.

    When a step fails (a tar that stops half way, a full disk), the trap puts the old data and config
    back and starts Gitea, as the backup's trap starts it again.
    """
    on_exit_remove_archive_and_put_back_on_failure = (
        f"trap 'status=$?; rm -f {RESTORE_ARCHIVE}; if [ $status -ne 0 ]; then put_back_old_data; fi' EXIT\n"
    )
    swap = (
        "systemctl stop gitea\n"
        f"cp -a {CONF_DIR} {CONF_DIR}.before-restore-{stamp}\n"
        f"if [ -d {DATA_DIR} ]; then mv {DATA_DIR} {DATA_DIR}.before-restore-{stamp}; fi\n"
        f"tar -xzf {RESTORE_ARCHIVE} -C /\n"
        f"chown -R git:git /var/lib/gitea && chown git:git {CONF_DIR}/app.ini && chmod 640 {CONF_DIR}/app.ini\n"
    )
    return put_back_old_data_script(stamp) + on_exit_remove_archive_and_put_back_on_failure + swap


def put_back_old_data_script(stamp: str) -> str:
    """Defines put_back_old_data: stop Gitea, move the folders kept aside back in place, start Gitea."""
    return (
        "put_back_old_data() {\n"
        "  systemctl stop gitea 2>/dev/null || true\n"
        f"  if [ -d {DATA_DIR}.before-restore-{stamp} ]; then rm -rf {DATA_DIR} && mv {DATA_DIR}.before-restore-{stamp} {DATA_DIR}; fi\n"
        f"  if [ -d {CONF_DIR}.before-restore-{stamp} ]; then rm -rf {CONF_DIR} && mv {CONF_DIR}.before-restore-{stamp} {CONF_DIR}; fi\n"
        "  systemctl start gitea\n"
        "}\n"
    )


# -- backup steps -----------------------------------------------------------------------------


def _archive_on_server(host, remote: str) -> None:
    """Stop Gitea, tar its data and config into remote, and start it again, even when the tar fails.

    The archive holds every secret Gitea has, so it is 600 from its first byte, in a folder only the
    ssh user can enter; it belongs to the ssh user, because scp (host.get) reads it as that user.
    """
    host.run(
        f"{MAKE_PRIVATE_REMOTE_DIR}\n"
        f"{ONLY_OWNER_FOR_NEW_FILES}\n"
        "trap 'systemctl start gitea' EXIT\n"
        "systemctl stop gitea\n"
        f"tar -C / -cf - {DATA_DIR[1:]} {CONF_DIR[1:]} | gzip -1 > {remote}\n"
        f"chown {SSH_USER} {remote}\n",
        timeout=ARCHIVE_TIMEOUT,
        raise_on_failure=True,
    )


# -- restore steps ----------------------------------------------------------------------------


def _check_recorded_sha256(system: AirGappedSystem, archive: Path) -> None:
    """Refuse the archive when state/backup.json records a file of its name with another sha256.

    Raises:
        RuntimeError: the sha256 differs: the archive was changed or cut short since the backup.
    """
    recorded = system.state(STATE_BACKUP) or {}
    if Path(recorded.get("file", "")).name != archive.name or not recorded.get("sha256"):
        return
    if sha256_file(archive) != recorded["sha256"]:
        raise RuntimeError(
            f"{archive} is not the archive `gitea backup` made: its sha256 differs from the one in "
            "state/backup.json, so it was changed or cut short when copied. Gitea was not touched. "
            "Copy the archive again from where you keep backups."
        )


def _copy_archive_up(host, archive: Path, log) -> None:
    log(f"[{host.alias}] copying {archive.name} ({archive.stat().st_size / 1e6:.0f} MB) to the server")
    host.run(MAKE_PRIVATE_REMOTE_DIR, raise_on_failure=True)
    host.put(archive, RESTORE_ARCHIVE, mode="0600", via="/var/tmp")


def _check_server_can_read_archive(host, archive: Path) -> None:
    """Read the whole archive with `tar -tzf` on the server, before Gitea is stopped.

    Raises:
        RuntimeError: tar cannot read it (corrupt, cut short, not a tar.gz); the copy is removed.
    """
    listed = host.run(f"tar -tzf {RESTORE_ARCHIVE} >/dev/null", timeout=ARCHIVE_TIMEOUT)
    if not listed.ok:
        host.run(f"rm -f {RESTORE_ARCHIVE}")
        raise RuntimeError(
            f"[{host.alias}] {archive.name} cannot be read as a tar.gz: {listed.stderr.strip()[-300:]}. "
            "Gitea was not touched."
        )


def _swap_data(host, stamp: str) -> None:
    """Run swap_data_script on the server.

    Raises:
        RuntimeError: a step failed; the script's trap put the data and config from before back.
    """
    try:
        host.run(swap_data_script(stamp), timeout=ARCHIVE_TIMEOUT, raise_on_failure=True)
    except CommandFailed as e:
        raise RuntimeError(
            f"[{host.alias}] extracting the archive failed, so the data and config from before are put back "
            f"and Gitea runs on them again.\n{e}"
        ) from e


def _start_on_restored_data(system: AirGappedSystem, host, stamp: str, log) -> None:
    """Put the laptop's certificate back and wait for Gitea; when it does not start, put the old data back.

    Raises:
        RuntimeError: Gitea did not start on the restored data; it runs on the data from before again.
    """
    try:
        _put_back_laptop_certificate(system, host)
        wait_for_gitea(host)
    except (RuntimeError, SshError) as e:
        log(f"[{host.alias}] Gitea did not start on the restored data; putting the data from before back")
        host.run(put_back_old_data_script(stamp) + "put_back_old_data\n", raise_on_failure=True)
        raise RuntimeError(
            f"[{host.alias}] Gitea did not start on the restored data, so the data and config from before are "
            f"put back and Gitea runs on them again. An archive from a newer Gitea needs that version.\n{e}"
        ) from e


def _put_back_laptop_certificate(system: AirGappedSystem, host) -> None:
    """Write the laptop's Gitea certificate over the archive's, then start Gitea.

    The certificate on the laptop is the one every node trusts; an archive may carry an older one.
    """
    cert, key = system.workspace.gitea_cert, system.workspace.gitea_key
    if cert.exists() and key.exists():
        host.write(f"{CONF_DIR}/gitea.crt", cert.read_text())
        host.write(f"{CONF_DIR}/gitea.key", key.read_text(), mode="0640")
    host.run(f"chown root:git {CONF_DIR}/gitea.key {CONF_DIR}/gitea.crt; systemctl start gitea", raise_on_failure=True)


def _check_token(system: AirGappedSystem, host, log) -> None:
    """Say so when the restored Gitea does not know secrets/gitea-token."""
    token = system.secret(GITEA_TOKEN)
    if not token or not token_works(host, token):
        log(
            "the token in secrets/gitea-token does not belong to this data; run `outpost gitea setup` to make a new one"
        )


def _record_restore(system: AirGappedSystem, version: str, archive: Path) -> None:
    gitea = system.servers.gitea
    system.write_state(
        STATE_GITEA,
        {
            **(system.state(STATE_GITEA) or {}),
            "name": gitea.name,
            "host": gitea.host,
            "version": version,
            "restored_from": archive.name,
            "restored_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )
