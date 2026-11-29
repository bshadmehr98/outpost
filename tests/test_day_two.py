"""Backup and restore, the host facts cache, upgrades, error translation, the report, and architectures."""

import hashlib
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

import outpost.gitea
import outpost.system
from outpost import gitea, hosts, report, versions
from outpost.cli import build_parser, main
from outpost.config import ConfigError, Mirrors, load_servers
from outpost.gitea.backup import swap_data_script
from outpost.http import Http
from outpost.infra.upgrade import upgrade_nodes
from outpost.ssh import Result
from outpost.system import AirGappedSystem
from outpost.ui import explain, status
from outpost.workspace import Workspace
from tests.conftest import FakeHost, explained

HOST_FACTS = """id=ubuntu
codename=noble
pretty=Ubuntu 24.04.5 LTS
hostname=node-1
ip=10.0.0.11
arch=x86_64
uptime=3 days, 2 hours
disk_free=23G
disk_pct=61
egress=sealed
egress_boot=enabled
gitea=
docker=29.9.2
compose=5.6.1
buildx=0.38.1
k3s=
coredns=1.15.0
runner=5.2.2
svc_docker=active
svc_outpost-dns=active
containers=2
compose_projects=demo-dev
swarm=active true
stacks=demo-prod
swarm_services=demo-prod_web 2/2,
deployments=
pods=0
"""


# -- backup and restore -----------------------------------------------------------


def test_backup_pauses_gitea_archives_and_copies_home(workspace_dir, monkeypatch):
    host = FakeHost(
        "gitea-1",
        responses=[
            (r"gitea --version", "gitea version 28.2.0 built with go"),
            (r"stat -c %s", "4096"),
            (r"curl -sk", ""),
        ],
    )
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
    system = AirGappedSystem.load(workspace_dir)
    workspace = system.workspace
    local = gitea.backup(system, log=lambda *_: None)
    assert local.parent == workspace.backups_dir  # the workspace's backups/, wherever outpost runs
    assert local.exists() and local.name.startswith("gitea-gitea.internal-") and local.suffix == ".gz"
    archive = next(s for s in host.scripts if "tar -C /" in s)
    assert (
        "systemctl stop gitea" in archive
        and "trap 'systemctl start gitea' EXIT" in archive
        and "var/lib/gitea/data etc/gitea" in archive
    )
    assert host.gets[0][0].startswith("/var/tmp/outpost-backups/") and any(
        s.startswith("rm -f /var/tmp/outpost-backups/") for s in host.scripts
    )
    assert workspace.read_state("backup")["gitea"] == "28.2.0" and workspace.read_state("backup")["bytes"] == len(
        b"archive-bytes"
    )
    assert workspace.read_state("backup")["sha256"] == hashlib.sha256(b"archive-bytes").hexdigest()


def test_backup_folder_and_archive_are_private_to_the_ssh_user(workspace_dir, monkeypatch):
    """The archive holds app.ini's secrets, gitea.key and the database: only root and the ssh user (for scp)
    may read it, from its first byte, and kept on the server with --keep-on-server."""
    host = FakeHost("gitea-1", responses=[(r"gitea --version", "gitea version 28.2.0 built with go")])
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
    local = gitea.backup(AirGappedSystem.load(workspace_dir), keep_on_server=True, log=lambda *_: None)
    assert local.stat().st_mode & 0o777 == 0o600, "the laptop's copy is a secret too"
    archive_script = next(s for s in host.scripts if "tar -C /" in s)
    folder = "/var/tmp/outpost-backups"
    assert f'chown "${{SUDO_USER:-root}}" {folder} && chmod 700 {folder}' in archive_script
    assert archive_script.index("umask 077") < archive_script.index("tar -C /"), "the archive is 600 when made"
    remote = host.gets[0][0]
    assert f'chown "${{SUDO_USER:-root}}" {remote}' in archive_script, "scp reads it as the ssh user"
    assert "755" not in archive_script and "644" not in archive_script
    assert not any(s.startswith("rm -f") for s in host.scripts), "--keep-on-server keeps it"


def test_backup_hashes_the_archive_in_chunks_whatever_its_size(workspace_dir, monkeypatch):
    """The sha256 is read in chunks, so a 3 GB archive is hashed too (it was skipped above 2 GB, and read whole below)."""
    host = FakeHost(
        "gitea-1", responses=[(r"gitea --version", "gitea version 28.2.0 built with go"), (r"stat -c %s", "3000000000")]
    )
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("the archive must not be read whole"))
    system = AirGappedSystem.load(workspace_dir)
    gitea.backup(system, log=lambda *_: None)
    assert system.state("backup")["sha256"] == hashlib.sha256(b"archive-bytes").hexdigest()


def test_backup_needs_an_installed_gitea(workspace_dir, monkeypatch):
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: FakeHost(alias))
    with pytest.raises(RuntimeError, match="not installed"):
        gitea.backup(AirGappedSystem.load(workspace_dir), log=lambda *_: None)


def test_restore_moves_current_data_aside_and_checks_the_token(workspace_dir, tmp_path, monkeypatch):
    system = AirGappedSystem.load(workspace_dir)
    workspace = system.workspace
    archive = tmp_path / "gitea-x.tar.gz"
    archive.write_bytes(b"tar")
    workspace.write_secret("gitea-token", "tok")
    host = FakeHost(
        "gitea-1", responses=[(r"gitea --version", "gitea version 28.2.0 built with go"), (r"api/v1/user", "401")]
    )
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
    messages = []
    gitea.restore(system, archive, log=messages.append)
    joined = "\n".join(host.scripts)
    assert host.puts == [(str(archive), "/var/tmp/outpost-backups/restore.tar.gz")]
    assert host.put_modes["/var/tmp/outpost-backups/restore.tar.gz"] == "0600", "only root may read the archive"
    assert 'chown "${SUDO_USER:-root}" /var/tmp/outpost-backups && chmod 700 /var/tmp/outpost-backups' in joined
    assert (
        "mv /var/lib/gitea/data /var/lib/gitea/data.before-restore-" in joined
        and "tar -xzf /var/tmp/outpost-backups/restore.tar.gz -C /" in joined
    )
    assert "chown -R git:git /var/lib/gitea" in joined and "systemctl start gitea" in joined
    assert "tar -tzf /var/tmp/outpost-backups/restore.tar.gz" in joined
    assert "cp -a /etc/gitea /etc/gitea.before-restore-" in joined
    assert joined.index("tar -tzf") < joined.index("systemctl stop gitea")  # checked before anything stops
    assert any("does not belong to this data" in m for m in messages)
    assert workspace.read_state("gitea")["restored_from"] == "gitea-x.tar.gz"


@pytest.fixture
def restoring(workspace_dir, tmp_path, monkeypatch):
    """A system, an archive on the laptop, and the Gitea server it is restored to."""
    system = AirGappedSystem.load(workspace_dir)
    archive = tmp_path / "gitea-x.tar.gz"
    archive.write_bytes(b"tar")
    host = FakeHost("gitea-1", responses=[(r"gitea --version", "gitea version 28.2.0 built with go")])
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
    return system, archive, host


def test_restore_refuses_an_archive_tar_cannot_read(restoring):
    """A cut-short or corrupt archive is found before Gitea is stopped."""
    system, archive, host = restoring
    host.responses.insert(0, (r"tar -tzf", Result(2, "", "gzip: stdin: unexpected end of file")))
    with pytest.raises(RuntimeError, match="cannot be read") as raised:
        gitea.restore(system, archive, log=lambda *_: None)
    assert "unexpected end of file" in str(raised.value) and "Gitea was not touched" in str(raised.value)
    assert not host.ran("systemctl stop gitea") and not host.ran("mv /var/lib/gitea/data")
    assert host.ran("rm -f /var/tmp/outpost-backups/restore.tar.gz")


def test_restore_refuses_an_archive_whose_sha256_differs_from_the_backup(restoring):
    system, archive, host = restoring
    system.write_state("backup", {"file": f"/elsewhere/{archive.name}", "sha256": "0" * 64})
    with pytest.raises(RuntimeError, match="sha256"):
        gitea.restore(system, archive, log=lambda *_: None)
    assert host.puts == [] and not host.ran("systemctl stop gitea")
    system.write_state("backup", {"file": f"/elsewhere/{archive.name}", "sha256": hashlib.sha256(b"tar").hexdigest()})
    gitea.restore(system, archive, log=lambda *_: None)  # the same bytes restore
    assert host.ran("tar -xzf")


def test_restore_puts_the_old_data_back_when_gitea_does_not_start(restoring):
    """An archive from a newer Gitea extracts, but Gitea does not start on it: the data from before goes back."""
    system, archive, host = restoring
    host.responses.insert(0, (r"api/v1/version", Result(1, "database is newer than this Gitea", "")))
    with pytest.raises(RuntimeError, match="put back") as raised:
        gitea.restore(system, archive, log=lambda *_: None)
    assert "database is newer" in str(raised.value)
    put_back = next(s for s in host.scripts if s.rstrip().endswith("put_back_old_data"))
    assert "mv /var/lib/gitea/data.before-restore-" in put_back and "mv /etc/gitea.before-restore-" in put_back
    assert host.scripts.index(put_back) > next(i for i, s in enumerate(host.scripts) if "tar -xzf" in s)
    assert "restored_from" not in (system.state("gitea") or {})


def test_restore_says_the_old_data_is_back_when_extracting_fails(restoring):
    system, archive, host = restoring
    host.responses.insert(0, (r"tar -xzf", Result(2, "", "tar: write error: No space left on device")))
    with pytest.raises(RuntimeError, match="data and config from before are put back") as raised:
        gitea.restore(system, archive, log=lambda *_: None)
    assert "No space left" in str(raised.value) and "restored_from" not in (system.state("gitea") or {})


def test_restore_swap_puts_the_old_data_back_when_extracting_fails(tmp_path):
    """The swap script, run by bash on folders in tmp_path: a tar that fails leaves the old data and config in place."""
    root = tmp_path / "server"
    (root / "var/lib/gitea/data").mkdir(parents=True)
    (root / "var/lib/gitea/data/gitea.db").write_text("old")
    (root / "etc/gitea").mkdir(parents=True)
    (root / "etc/gitea/app.ini").write_text("old ini")
    (root / "var/tmp/outpost-backups").mkdir(parents=True)
    (root / "var/tmp/outpost-backups/restore.tar.gz").write_bytes(b"not gzip")
    script = swap_data_script("20261129-120000")
    for path in ("/var/lib/gitea", "/etc/gitea", "/var/tmp/outpost-backups"):
        script = script.replace(path, f"{root}{path}")
    script = script.replace(" -C /\n", f" -C {root}\n")
    fake_commands = f'systemctl() {{ echo "systemctl $*" >> {tmp_path}/calls; }}\nchown() {{ :; }}\n'
    ran = subprocess.run(
        ["bash", "-c", "set -euo pipefail\n" + fake_commands + script], capture_output=True, text=True, check=False
    )
    assert ran.returncode != 0
    assert (root / "var/lib/gitea/data/gitea.db").read_text() == "old"
    assert (root / "etc/gitea/app.ini").read_text() == "old ini"
    assert not list((root / "var/lib/gitea").glob("data.before-restore-*")) and not list(root.glob("etc/gitea.*"))
    assert not (root / "var/tmp/outpost-backups/restore.tar.gz").exists()
    assert (tmp_path / "calls").read_text().splitlines()[-1] == "systemctl start gitea"


# -- upgrades ---------------------------------------------------------------------


def test_gitea_setup_backs_up_before_upgrading(workspace_dir, monkeypatch):
    from contextlib import contextmanager

    binary = workspace_dir / "box" / "files" / "gitea" / versions.GITEA / "gitea"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"ELF")
    host = FakeHost(
        "gitea-1",
        facts={"id": "ubuntu", "codename": "noble", "arch": "x86_64", "ip": "10.0.0.5"},
        responses=[
            (r"gitea --version", "gitea version 28.1.0 built with go"),
            (r"stat -c %s", "7"),
            (r"generate-access-token", "tok\n"),
            (r"admin user list", ""),
            (r"admin user create", "generated random password is 'pw'\n"),
            (r"api/v1/user", "200"),
            (r"test -s /etc/gitea/app.ini", Result(1, "", "")),
        ],
    )
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)

    class Client:
        def ensure_org(self, name):
            return False

        def version(self):
            return versions.GITEA

    @contextmanager
    def fake_connect(system):
        yield Client()

    monkeypatch.setattr(outpost.gitea, "connect", fake_connect)
    gitea.setup(AirGappedSystem.load(workspace_dir), log=lambda *_: None)
    tar = next(i for i, s in enumerate(host.scripts) if "tar -C /" in s)
    stop = next(i for i, s in enumerate(host.scripts) if s.startswith("systemctl stop gitea 2>/dev/null"))
    assert (
        tar < stop and host.puts and (workspace_dir / "backups").exists()
    )  # backup first, then the binary is replaced


def test_infra_upgrade_runs_apt_from_gitea_and_reports_failures(workspace_dir):
    system = AirGappedSystem.load(workspace_dir)
    good = FakeHost(
        "dev-1",
        responses=[
            (r"apt-get upgrade", "3 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.\nREBOOT-REQUIRED"),
            (r"egress_boot", HOST_FACTS),
        ],
    )
    messages = []
    assert upgrade_nodes(system, [good], log=messages.append)
    assert "apt-get update" in good.scripts[0] and "apt-get upgrade -y" in good.scripts[0]
    assert (
        any("reboot is required" in m for m in messages) and (system.workspace.hosts_state_dir / "dev-1.json").exists()
    )
    bad = FakeHost("dev-1", responses=[(r"apt-get upgrade", "E: Unable to locate package foo")])
    assert not upgrade_nodes(system, [bad], log=messages.append)


def test_infra_upgrade_runs_apk_or_dnf_on_other_families(workspace_dir):
    """One script decides on the node from /etc/os-release, so the same command works on Alpine and Rocky nodes."""
    system = AirGappedSystem.load(workspace_dir)
    quiet = lambda *_: None  # noqa: E731
    alpine_facts = HOST_FACTS.replace("id=ubuntu", "id=alpine\nid_like=\nversion_id=3.20.3")
    host = FakeHost("alp-1", responses=[(r"apk upgrade", "OK: 12 MiB in 20 packages"), (r"egress_boot", alpine_facts)])
    assert upgrade_nodes(system, [host], log=quiet)
    script = host.scripts[0]
    assert (
        script.startswith(". /etc/os-release")
        and "*alpine*)" in script
        and "apk update" in script
        and "apk upgrade" in script
    )
    assert "dnf makecache" in script and "dnf upgrade -y" in script and "needs-restarting -r" in script
    assert "apt-get update -qq" in script and "apt-get upgrade -y" in script  # the Debian branch is still there
    assert json.loads((system.workspace.hosts_state_dir / "alp-1.json").read_text())["id_like"] == ""
    rocky = FakeHost("rocky-1", responses=[(r"dnf upgrade", "Error: Unable to find a match: foo")])
    assert not upgrade_nodes(system, [rocky], log=quiet)


def test_docker_install_restarts_the_daemon_on_a_version_change():
    from outpost.endpoints import GiteaEndpoint
    from outpost.infra import node
    from outpost.infra.context import NodeContext

    ctx = NodeContext(gitea=GiteaEndpoint("gitea.internal", "10.0.0.5", "pkgs"), ca_pem="CA", arch="amd64")
    host = FakeHost(responses=[(r"docker --version", "client=Docker version 29.0.0, build x\ndaemon=29.0.0")])
    node.install_docker(host, ctx, "10.0.0.11", log=lambda *_: None)
    assert any("systemctl restart docker" in s for s in host.scripts) and not any(
        "enable --now docker" in s for s in host.scripts
    )


def test_docker_install_restarts_a_daemon_that_runs_other_binaries():
    """The binaries were at the pinned version, the daemon still ran the old ones (replaced without a
    restart): install_docker read `docker --version`, the client, said "already installed" and left it."""
    from outpost.endpoints import GiteaEndpoint
    from outpost.infra import node
    from outpost.infra.context import NodeContext

    ctx = NodeContext(gitea=GiteaEndpoint("gitea.internal", "10.0.0.5", "pkgs"), ca_pem="CA", arch="amd64")
    for daemon in ("29.0.0", ""):  # an old daemon, or none answering
        answer = f"client=Docker version {versions.DOCKER}, build x\ndaemon={daemon}"
        host = FakeHost(responses=[(r"docker --version", answer)])
        node.install_docker(host, ctx, "10.0.0.11", log=lambda *_: None)
        assert host.ran("systemctl restart docker") and not host.ran("docker.tgz"), daemon
        assert "ExecStart=/usr/local/bin/dockerd" in host.files["/etc/systemd/system/docker.service"]


# -- pki rotate -------------------------------------------------------------------


@pytest.fixture
def rotating(workspace_dir, monkeypatch):
    """A system whose Gitea and dev infrastructure are set up; the steps of rotate record their order."""
    from outpost import rotate_ca

    (workspace_dir / "servers.yml").write_text(
        "gitea: {host: gitea-1, name: gitea.internal, ip: 10.0.0.5}\n"
        "infrastructures:\n  dev: {type: compose, nodes: [dev-1]}\n"
        "egress_proxy: {host: proxy-1, allow: [api.twilio.com]}\n"
    )
    system = AirGappedSystem.load(workspace_dir)
    system.write_state("gitea", {"name": "gitea.internal", "ip": "10.0.0.5"})
    system.write_state("infra-dev", {"type": "compose"})
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: FakeHost(alias))
    ran = []
    monkeypatch.setattr(rotate_ca.gitea, "setup", lambda system, log=print: ran.append("gitea setup"))
    monkeypatch.setattr(rotate_ca, "_push_config_image", lambda system, log: ran.append("config image"))
    monkeypatch.setattr(rotate_ca, "set_up_infra", lambda system, infra, log=print: ran.append(infra.name) or True)
    monkeypatch.setattr(rotate_ca, "set_up_egress_proxy", lambda system, log=print: ran.append("proxy setup"))
    monkeypatch.setattr(rotate_ca, "verify_egress_proxy", lambda system, log=print: ran.append("proxy verify") or True)
    return system, ran


def test_rotate_sets_up_a_proxy_on_its_own_host_again(rotating):
    """proxy setup wrote the old CA to proxy-1, which is no node of an infrastructure: rotation must reach it."""
    from outpost.rotate_ca import rotate

    system, ran = rotating
    system.write_state("proxy", {"host": "proxy-1", "ip": "10.0.0.40"})
    messages = []
    assert rotate(system, log=messages.append)
    assert ran == ["gitea setup", "config image", "proxy setup", "proxy verify", "dev"]
    steps = [m for m in messages if isinstance(m, str) and m.startswith("==> ")]
    assert [s.split()[1] for s in steps] == ["[1/4]", "[2/4]", "[3/4]", "[4/4]"]
    assert "egress proxy on proxy-1" in steps[2]


def test_rotate_without_a_proxy_has_three_steps(rotating):
    """No state/proxy.json: proxy setup never ran, so there is nothing of it to rotate."""
    from outpost.rotate_ca import rotate

    system, ran = rotating
    messages = []
    assert rotate(system, log=messages.append)
    assert ran == ["gitea setup", "config image", "dev"]
    steps = [m.split()[1] for m in messages if isinstance(m, str) and m.startswith("==> ")]
    assert steps == ["[1/3]", "[2/3]", "[3/3]"]


# -- host facts -------------------------------------------------------------------


def test_inspect_parses_facts_services_and_workloads():
    data = hosts.inspect_server(FakeHost(responses=[(r"egress_boot", HOST_FACTS)]))
    assert data["reachable"] and data["pretty"] == "Ubuntu 24.04.5 LTS" and data["egress"] == "sealed"
    assert data["installed"]["docker"] == "29.9.2" and data["installed"]["gitea"] == ""
    assert data["services"] == {"docker": "active", "outpost-dns": "active"}
    assert data["workloads"]["compose_projects"] == ["demo-dev"] and data["workloads"]["stacks"] == ["demo-prod"]
    assert data["workloads"]["services"] == ["demo-prod_web 2/2"] and data["workloads"]["containers"] == 2
    assert hosts.version_drift(data) == []
    data["installed"]["docker"] = "29.0.0"
    assert hosts.version_drift(data) == [f"docker 29.0.0 (pinned {versions.DOCKER})"]


def test_facts_read_dockers_daemon_and_a_silent_daemon_is_drift():
    """The facts read `docker --version`, the client: new binaries over a daemon still running the old
    ones showed no drift."""
    assert "docker=$(v=$(docker info --format '{{.ServerVersion}}'" in hosts.FACTS_SCRIPT
    data = hosts.inspect_server(
        FakeHost(
            responses=[(r"egress_boot", HOST_FACTS.replace("docker=29.9.2", "docker=29.0.0\ndocker_client=29.9.2"))]
        )
    )
    assert data["installed"]["docker"] == "29.0.0" and data["docker_client"] == "29.9.2"
    assert hosts.version_drift(data) == [f"docker 29.0.0 (pinned {versions.DOCKER})"]
    data = hosts.inspect_server(
        FakeHost(responses=[(r"egress_boot", HOST_FACTS.replace("docker=29.9.2", "docker=\ndocker_client=29.9.2"))])
    )
    assert hosts.version_drift(data) == ["docker daemon not answering (client 29.9.2)"]
    gitea_server = hosts.inspect_server(
        FakeHost(responses=[(r"egress_boot", HOST_FACTS.replace("docker=29.9.2", "docker=\ndocker_client="))])
    )
    assert hosts.version_drift(gitea_server) == []  # no Docker at all is not drift


def test_inspect_reports_an_unreachable_host_and_refresh_caches(workspace_dir):
    assert hosts.inspect_server(FakeHost()) == {"reachable": False, "error": "no answer"}
    system = AirGappedSystem.load(workspace_dir)
    workspace, servers = system.workspace, system.servers
    out = hosts.refresh_facts(
        system, log=lambda *_: None, make_host=lambda a: FakeHost(a, responses=[(r"egress_boot", HOST_FACTS)])
    )
    assert set(out) == {"gitea-1", "dev-1"} and hosts.cached_facts(workspace)["dev-1"]["ip"] == "10.0.0.11"
    assert hosts.server_roles(servers) == {"gitea-1": ["gitea"], "dev-1": ["dev: compose"]}


# -- translations and summaries ---------------------------------------------------


def test_explain_knows_the_common_failures():
    assert explained("x\nssh: connect to host dev-1 port 22: Connection timed out\nerror: boom")["title"].startswith(
        "The server did not answer"
    )
    assert "passwordless sudo" in explained("sudo: a password is required")["fix"]
    assert (
        explained("error: [dev-1] cannot reach https://gitea.internal: curl: (7)")["title"]
        == "A node cannot reach Gitea."
    )
    assert explained("pip: No matching distribution found for flassk==1")["title"].startswith("A Python package")
    assert explained("error: The box does not match its manifest:\n  not in the manifest: pypi/x.whl")["title"] == (
        "The box holds files its manifest does not list."
    )
    assert "did not finish in time" in explained("error: [dev-1] `true` did not finish within 600s; ...")["title"]
    assert explain.explain("everything fine") is None
    assert explained("error: something odd")["title"] == "The command stopped with an error."


def test_summaries_read_like_history():
    assert (
        explain.summarize(
            ["upload"], "    files: 3 uploaded, 10 already there\n    pypi: 0 uploaded, 5 already there\n", 0
        )
        == "Uploaded 3 new files to Gitea, 15 were already there"
    )
    assert (
        explain.summarize(["fetch"], "Box: 62 files, 666 MB in /x\n", 0)
        == "Fetched everything; the box has 62 files, 666 MB"
    )
    assert (
        explain.summarize(["infra", "setup", "dev"], "  dev-1: all good\n", 0)
        == "Set up and verified dev: 1 node all good"
    )
    assert explain.summarize(["check", "--infra", "dev"], "1/1 checks passed\n", 0) == "Smoke checks on dev: 1/1 passed"
    assert explain.summarize(["egress", "dev", "open"], "", 0) == "Switched the internet ON for dev"
    assert explain.summarize(["fetch"], "error: No space left on device", 1) == "failed: A disk is full."
    assert explain.summarize(["fetch"], "", None) == "was cut short"


def test_steps_and_box_changes(tmp_path):
    log = "$ outpost gitea setup\n==> [1/3] connecting\nhello\n==> [2/3] certificates\n"
    assert status.steps(log) == [
        {"text": "connecting", "n": 1, "of": 3, "done": True},
        {"text": "certificates", "n": 2, "of": 3, "done": False},
    ]
    assert status.steps(log + "[outpost exit 0 after 3s]\n")[-1]["done"] is True
    from outpost.needs import Needs, NpmNeed

    p = Workspace(tmp_path)
    (p.box_dir / "npm").mkdir(parents=True)
    (p.box_dir / "npm" / "chalk-5.3.0.tgz").write_bytes(b"x")
    (p.box_dir / "npm" / "old-1.0.0.tgz").write_bytes(b"xx")
    (p.box_dir / "images" / "redis_7").mkdir(parents=True)
    c = status.box_changes(p, Needs(npm=[NpmNeed("chalk", "5.3.0")]))
    assert c["new_files"] == 2 and c["unneeded"] == ["image redis_7", "npm old-1.0.0.tgz"]
    p.write_state("upload", {})
    assert status.box_changes(p, Needs(npm=[NpmNeed("chalk", "5.3.0")]))["new_files"] == 0


# -- the report -------------------------------------------------------------------


def test_report_says_what_is_proven(workspace_dir):
    workspace, servers = Workspace(workspace_dir), load_servers(workspace_dir / "servers.yml")
    data = report.report_data(workspace, servers)
    assert report.verdict(data)["ok"] is False and "Not fully proven" in report.render_html(data)
    workspace.write_state("gitea", {"name": "gitea.internal", "ip": "10.0.0.5", "host": "gitea-1", "version": "28.2.0"})
    workspace.write_state(
        "verify-dev", {"result": "ok", "nodes": {"dev-1": [{"name": "egress sealed", "ok": True, "detail": ""}]}}
    )
    hosts.record_facts(
        workspace, "gitea-1", {**hosts.inspect_server(FakeHost(responses=[(r"egress_boot", HOST_FACTS)]))}
    )
    hosts.record_facts(workspace, "dev-1", {**hosts.inspect_server(FakeHost(responses=[(r"egress_boot", HOST_FACTS)]))})
    data = report.report_data(workspace, servers)
    v = report.verdict(data)
    assert v["ok"] and v["sealed"] == ["dev-1", "gitea-1"] and v["verified"] == ["dev"]
    html = report.render_html(data)
    assert "Sealed and verified" in html and "egress sealed" in html and "switched off" in html
    out = report.write_report(workspace)
    assert out == workspace.state_dir / "report.html" and out.read_text().startswith("<!doctype html>")
    assert main(["--dir", str(workspace_dir), "report"]) == 0


def test_report_is_not_proven_with_an_unreachable_server_or_drift(workspace_dir):
    """The verdict said "Sealed and verified" while a server had not answered when last inspected,
    or ran another version than the pinned one."""
    workspace, servers = Workspace(workspace_dir), load_servers(workspace_dir / "servers.yml")
    workspace.write_state(
        "verify-dev", {"result": "ok", "nodes": {"dev-1": [{"name": "egress sealed", "ok": True, "detail": ""}]}}
    )
    sealed = hosts.inspect_server(FakeHost(responses=[(r"egress_boot", HOST_FACTS)]))
    hosts.record_facts(workspace, "gitea-1", sealed)
    hosts.record_facts(workspace, "dev-1", {"reachable": False, "error": "timed out"})
    data = report.report_data(workspace, servers)
    assert report.verdict(data)["ok"] is False and report.verdict(data)["unreachable"] == ["dev-1"]
    assert "not reachable when last inspected: dev-1" in report.render_html(data)

    old_docker = hosts.inspect_server(
        FakeHost(responses=[(r"egress_boot", HOST_FACTS.replace("docker=29.9.2", "docker=29.0.0"))])
    )
    hosts.record_facts(workspace, "dev-1", old_docker)
    data = report.report_data(workspace, servers)
    v = report.verdict(data)
    assert v["ok"] is False and v["drift"] == {"dev-1": [f"docker 29.0.0 (pinned {versions.DOCKER})"]}
    assert "not at the pinned version: dev-1" in report.render_html(data)
    assert main(["--dir", str(workspace_dir), "report"]) == 0  # the report is a document, not a gate

    hosts.record_facts(workspace, "dev-1", sealed)
    hosts.record_facts(workspace, "old-1", {"reachable": False, "error": "gone"})  # no longer in servers.yml
    assert report.verdict(report.report_data(workspace, servers))["ok"] is True


# -- architectures ----------------------------------------------------------------


def test_arm64_changes_every_download_name():
    arch = versions.normalize_arch("aarch64")
    urls = {f["name"]: f["url"] for f in versions.pinned_files(Mirrors(), {"compose", "k3s"}, arch)}
    assert (
        urls["gitea"].endswith("linux-arm64")
        and urls["coredns"].endswith("linux_arm64.tgz")
        and urls["gitea-runner"].endswith("linux-arm64")
    )
    assert urls["docker"] == f"https://download.docker.com/linux/static/stable/aarch64/docker-{versions.DOCKER}.tgz"
    assert urls["docker-compose"].endswith("docker-compose-linux-aarch64") and urls["docker-buildx"].endswith(
        "linux-arm64"
    )
    assert urls["k3s"].endswith("/k3s-arm64") and urls["k3s-airgap-images"].endswith("k3s-airgap-images-arm64.tar.gz")
    assert "manylinux2014_aarch64" in versions.arch_names(arch)["pip"]
    assert versions.pinned_files(Mirrors(), set(), "amd64")[0]["url"].endswith("linux-amd64")
    with pytest.raises(ValueError):
        versions.normalize_arch("mips")


def test_servers_yml_arch_key(workspace_dir):
    f = workspace_dir / "servers.yml"
    f.write_text(f.read_text() + "\narch: aarch64\n")
    assert load_servers(f).arch == "arm64"
    f.write_text(f.read_text().replace("arch: aarch64", "arch: sparc"))
    with pytest.raises(ConfigError, match="unknown arch"):
        load_servers(f)


def test_setup_refuses_a_node_of_the_wrong_architecture():
    from outpost.endpoints import GiteaEndpoint
    from outpost.infra import compose
    from outpost.infra.context import NodeContext

    ctx = NodeContext(gitea=GiteaEndpoint("gitea.internal", "10.0.0.5", "pkgs"), ca_pem="CA", arch="amd64")
    with pytest.raises(RuntimeError, match="aarch64 but this workspace is built for x86_64"):
        compose.setup(ctx, [FakeHost(facts={"ip": "10.0.0.11", "arch": "aarch64"})], log=lambda *_: None)


# -- retries ----------------------------------------------------------------------


def test_http_retries_reads_on_network_errors(monkeypatch):
    http = Http("http://127.0.0.1:9")
    calls = []

    class Resp:
        status, headers = 200, {}

        def read(self):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def open_(req, timeout):
        calls.append(req.full_url)
        if len(calls) < 3:
            raise urllib.error.URLError("connection reset")
        return Resp()

    monkeypatch.setattr(http, "_opener", type("O", (), {"open": staticmethod(open_)})())
    monkeypatch.setattr(Http, "_sleep", staticmethod(lambda s: None))
    assert http.get("/x", ok=(200,)).body == b"ok" and len(calls) == 3
    calls.clear()
    with pytest.raises(urllib.error.URLError):
        http.request("POST", "/x", data=b"1")
    assert len(calls) == 1  # writes are not retried on network errors


# -- the command line -------------------------------------------------------------


def test_new_commands_parse_and_explain_themselves(workspace_dir, capsys):
    p = build_parser()
    assert p.parse_args(["gitea", "backup", "--out", "b"]).out == "b"
    assert p.parse_args(["gitea", "restore", "backups/x.tar.gz"]).archive == "backups/x.tar.gz"
    assert p.parse_args(["infra", "upgrade", "dev"]).action == "upgrade"
    assert p.parse_args(["pki", "rotate"]).action == "rotate" and p.parse_args(["hosts", "--refresh"]).refresh
    assert main(["--dir", str(workspace_dir), "gitea", "restore"]) == 1
    assert "needs the archive" in capsys.readouterr().err
    assert main(["--dir", str(workspace_dir), "pki", "rotate"]) == 1
    assert "nothing to rotate" in capsys.readouterr().err
