"""The shell commands outpost.ssh sends, run here with bash against fake programs (`ip`, `chown`, `cat`)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from outpost.ssh import CommandFailed, Host, Result
from outpost.ssh.commands import ADDRESS_ON_DEFAULT_ROUTE


@pytest.mark.parametrize(
    "route",
    [
        "1.0.0.0 via 10.0.0.1 dev eth0 src 10.0.0.5 uid 0",  # through a gateway
        "1.0.0.0 dev eth0 src 10.0.0.5 uid 0",  # no gateway: the network is directly attached
    ],
)
def test_address_on_default_route_is_the_word_after_src(tmp_path, route):
    fake_ip = tmp_path / "ip"
    fake_ip.write_text(f"#!/bin/sh\necho '{route}'\n")
    fake_ip.chmod(0o755)
    printed = subprocess.run(
        ["bash", "-c", ADDRESS_ON_DEFAULT_ROUTE],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert printed.stdout == "10.0.0.5\n"


# -- the shell Host sends, run here with bash ------------------------------------------------


class LocalHost(Host):
    """A Host whose ssh and scp run here: ssh's command goes to bash under umask 022 (a usual server's),
    as the ssh user "alice" logged in through sudo; scp is cp. `fake_bin` comes first on PATH."""

    def __init__(self, fake_bin: Path, scp_fails: bool = False):
        super().__init__("local")
        self.fake_bin = fake_bin
        self.scp_fails = scp_fails
        self.scp_targets: list[tuple[str, int]] = []  # (target, the mode of its folder when scp wrote it)

    def _run_with_ssh(self, command: str, stdin: bytes, label: str, timeout: int | None = None) -> Result:
        completed = subprocess.run(
            ["bash", "-c", f"umask 022; {command}"],
            input=stdin,
            capture_output=True,
            env={"PATH": f"{self.fake_bin}:/usr/bin:/bin", "SUDO_USER": "alice"},
        )
        return Result(completed.returncode, completed.stdout.decode(), completed.stderr.decode())

    def _copy_with_scp(self, source: str, target: str, label: str) -> None:
        target = target.removeprefix(f"{self.alias}:")
        self.scp_targets.append((target, Path(target).parent.stat().st_mode & 0o777))
        if self.scp_fails:
            raise CommandFailed("scp failed", Result(1, "", "scp failed"))
        shutil.copy(source, target)


@pytest.fixture
def fake_bin(tmp_path):
    """A `chown` that only writes its arguments to chown.log (the tests are not root), and a `cat` that
    writes to cat.log the permissions its output file had when it started."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "chown").write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/chown.log\n')
    (folder / "cat").write_text(f'#!/bin/bash\nstat -L -c %a /proc/$$/fd/1 >> {tmp_path}/cat.log\nexec /bin/cat "$@"\n')
    for program in folder.iterdir():
        program.chmod(0o755)
    return folder


def test_write_never_creates_the_file_more_open_than_600(tmp_path, fake_bin):
    secret = tmp_path / "etc" / "gitea" / "app.ini"
    LocalHost(fake_bin).write(str(secret), "SECRET_KEY = x\n", mode="0640")
    modes = (tmp_path / "cat.log").read_text().split()
    assert modes and set(modes) == {"600"}, "a file was more open while the content was written into it"
    assert secret.read_text() == "SECRET_KEY = x\n" and secret.stat().st_mode & 0o777 == 0o640


def test_put_stages_in_a_private_folder_and_installs_owned_by_root(tmp_path, fake_bin):
    local, via, target = tmp_path / "gitea", tmp_path / "var-tmp", tmp_path / "usr" / "local" / "bin" / "gitea"
    local.write_text("binary")
    via.mkdir()
    host = LocalHost(fake_bin)
    host.put(local, str(target), mode="0755", via=str(via))
    host.put(local, str(target), mode="0755", via=str(via))
    (first, first_mode), (second, _) = host.scp_targets
    staging = Path(first).parent
    assert staging.parent == via and staging.name.startswith("outpost-") and first_mode == 0o700
    assert first != second, "the staging folder has a new random name each time"
    chowned = (tmp_path / "chown.log").read_text().splitlines()
    assert f"alice {staging}" in chowned, "the staging folder belongs to the ssh user, for scp"
    assert f"root:root {first}" in chowned, "the file belongs to root before it is moved into place"
    assert target.read_text() == "binary" and target.stat().st_mode & 0o777 == 0o755
    assert list(via.iterdir()) == [], "the staging folders are removed"


def test_put_removes_the_staging_folder_when_scp_fails(tmp_path, fake_bin):
    local, via = tmp_path / "gitea", tmp_path / "var-tmp"
    local.write_text("binary")
    via.mkdir()
    with pytest.raises(CommandFailed):
        LocalHost(fake_bin, scp_fails=True).put(local, str(tmp_path / "gitea-installed"), via=str(via))
    assert list(via.iterdir()) == []


def test_a_write_replaces_the_file_only_when_its_content_differs(tmp_path):
    """Host.write's script answers "changed" for a new or different file and "unchanged" for the same
    content, so a step can restart a service only when its config changed."""
    from outpost.ssh.commands import replace_with_stdin_if_different

    file = tmp_path / "daemon.json"

    def write(content: str) -> str:
        script = replace_with_stdin_if_different(str(file))
        return subprocess.run(["bash", "-c", script], input=content, capture_output=True, text=True, check=True).stdout

    assert write('{"dns": ["10.0.0.11"]}\n') == "changed\n" and file.read_text() == '{"dns": ["10.0.0.11"]}\n'
    inode = file.stat().st_ino
    assert write('{"dns": ["10.0.0.11"]}\n') == "unchanged\n"
    assert write('{"dns": ["10.0.0.12"]}\n') == "changed\n" and file.read_text() == '{"dns": ["10.0.0.12"]}\n'
    assert file.stat().st_ino == inode  # written in place: a bind-mounted file keeps working
    assert list(tmp_path.iterdir()) == [file]
