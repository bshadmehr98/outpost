"""The shell commands outpost.ssh sends, run here with bash against a fake `ip` program."""

import subprocess

import pytest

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
