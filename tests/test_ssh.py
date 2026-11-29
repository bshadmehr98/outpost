"""The shell commands outpost.ssh sends, run here with bash against a fake `ip` program; and what Host does
when ssh or scp hangs."""

import subprocess

import pytest

from outpost.ssh import CommandFailed, Host, Unreachable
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


# -- timeouts: a hung ssh or scp ends as an SshError, never as subprocess.TimeoutExpired ----------


def _hangs(seen: list):
    """A subprocess.run that records its call and times out, as a hung ssh or scp would."""

    def run(command, **kwargs):
        seen.append((command, kwargs))
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout") or 0)

    return run


def test_a_hung_ssh_command_is_unreachable_with_the_label_and_timeout(monkeypatch):
    seen = []
    monkeypatch.setattr("outpost.ssh.host.subprocess.run", _hangs(seen))
    with pytest.raises(Unreachable, match=r"\[dev-1\] `systemctl restart gitea` did not finish within 600s"):
        Host("dev-1").run("systemctl restart gitea\nsleep 1", timeout=600)
    assert seen[0][1]["timeout"] == 600


def test_a_hung_scp_is_a_command_failed(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr("outpost.ssh.host.subprocess.run", _hangs(seen))
    with pytest.raises(CommandFailed, match=r"\[dev-1\] scp /var/backups/x.tar.gz did not finish within"):
        Host("dev-1").get("/var/backups/x.tar.gz", tmp_path / "x.tar.gz")
    assert seen[0][0][0] == "scp" and seen[0][1]["timeout"] > 0


def test_scp_timeout_grows_with_the_file(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr("outpost.ssh.host.subprocess.run", _hangs(seen))
    small, big = tmp_path / "small", tmp_path / "big"
    small.write_bytes(b"x")
    with open(big, "wb") as file:
        file.truncate(1_000_000_000)  # a sparse 1 GB file: its size is all scp_timeout looks at
    for local in (small, big):
        with pytest.raises(CommandFailed):
            Host("dev-1").put(local, "/var/tmp/" + local.name)
    small_timeout, big_timeout = seen[0][1]["timeout"], seen[1][1]["timeout"]
    assert small_timeout >= 600 and big_timeout >= small_timeout + 9000  # 1 GB at 100 kB/s is 10000 s


def test_a_hung_server_is_unreachable_in_hosts_and_the_others_go_on(workspace_dir, monkeypatch, capsys):
    from outpost.cli import main

    monkeypatch.setattr("outpost.ssh.host.subprocess.run", _hangs([]))
    assert main(["--dir", str(workspace_dir), "hosts", "--refresh"]) == 0
    out = capsys.readouterr().out
    assert "did not finish within 90s" in out and "Traceback" not in out
