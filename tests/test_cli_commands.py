"""The command table in outpost/cli, the backup folder default, and upload's signature warnings."""

import logging
import re
import tarfile
from pathlib import Path

import pytest

import outpost.cli
from outpost.cli import build_parser, main
from outpost.cli.main import COMMANDS
from outpost.workspace import STATE_GITEA, Workspace
from tests.conftest import FakeHost


def test_every_command_module_declares_its_parser_and_run():
    names = []
    for command in COMMANDS:
        assert callable(command.add_parser) and callable(command.run) and command.__doc__
        names.append(command.__name__.rsplit(".", 1)[1])
    subparsers = build_parser()._subparsers  # argparse keeps the commands here; there is no public name for it
    assert subparsers is not None
    choices = subparsers._group_actions[0].choices
    assert choices is not None
    assert list(choices) == names  # the parser lists the commands in COMMANDS' order
    for name in names:
        assert build_parser().parse_args(_smallest_command_line(name)).run.__module__ == f"outpost.cli.{name}"


def test_the_help_lists_the_flow_in_the_order_of_the_docstring():
    listed = re.findall(r"^  outpost (\w+)", outpost.cli.__doc__ or "", re.M)
    assert set(listed) == {command.__name__.rsplit(".", 1)[1] for command in COMMANDS}
    assert build_parser().description == outpost.cli.__doc__


def _smallest_command_line(name: str) -> list[str]:
    needs_more = {
        "gitea": ["info"],
        "infra": ["list"],
        "check": ["--infra", "dev"],
        "demo": ["status"],
        "egress": ["gitea", "status"],
        "proxy": ["verify"],
        "lab": ["down"],
        "pki": ["rotate"],
    }
    return [name, *needs_more.get(name, [])]


@pytest.mark.parametrize("out", [None, "elsewhere"])
def test_gitea_backup_goes_to_the_workspace_backups_by_default(workspace_dir, tmp_path, monkeypatch, out):
    import outpost.system

    gitea_server = FakeHost("gitea-1", responses=[(r"gitea --version", "gitea version 28.2.0 built with go")])
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: gitea_server)
    monkeypatch.chdir(tmp_path)  # not the workspace: the default must not depend on where outpost runs
    argv = ["--dir", str(workspace_dir), "gitea", "backup"] + (["--out", out] if out else [])
    assert main(argv) == 0
    expected = Workspace(workspace_dir).backups_dir if out is None else tmp_path / out
    assert Path(gitea_server.gets[0][1]).parent.resolve() == expected.resolve()


def test_upload_of_the_own_box_goes_on_unsigned(workspace_dir, capsys):
    """box/ was fetched on this laptop and never left it: no signature is needed."""
    workspace = Workspace(workspace_dir)
    workspace.box_dir.mkdir()
    for argv in (["upload"], ["upload", str(workspace.box_dir)]):
        assert main(["--dir", str(workspace_dir), *argv]) == 1  # Gitea is not set up; the signature comes first
        captured = capsys.readouterr()
        assert "is this workspace's own and not signed" in captured.out and "gitea setup" in captured.err
    workspace.write_state(STATE_GITEA, {"ip": "10.0.0.5"})  # still no token: fails after the signature
    assert main(["--dir", str(workspace_dir), "upload"]) == 1


def _box_from_elsewhere(tmp_path: Path, signed: bool) -> Path:
    box = tmp_path / "usb" / "box"
    box.mkdir(parents=True)
    (box / "manifest.json").write_text('{"items": []}')
    if signed:
        (box / "manifest.sig").write_bytes(b"sig")
    return box


def test_upload_refuses_an_unsigned_box_from_elsewhere(workspace_dir, tmp_path, capsys):
    box = _box_from_elsewhere(tmp_path, signed=False)
    archive = tmp_path / "box-manifest-2026-11-29.tar.xz"
    with tarfile.open(archive, "w:xz") as tar:
        tar.add(box / "manifest.json", arcname="manifest.json")
    for source in (box, archive):
        assert main(["--dir", str(workspace_dir), "upload", str(source)]) == 1
        err = capsys.readouterr().err
        assert "is not signed" in err and "outpost pack" in err and "--allow-unsigned" in err
        assert "gitea setup" not in err  # it stopped before anything else


def test_upload_refuses_a_box_it_cannot_check(workspace_dir, tmp_path, capsys):
    box = _box_from_elsewhere(tmp_path, signed=True)
    assert main(["--dir", str(workspace_dir), "upload", str(box)]) == 1
    err = capsys.readouterr().err
    assert "pki/box.pub is missing" in err and "--allow-unsigned" in err


def test_allow_unsigned_uploads_with_a_warning(workspace_dir, tmp_path, capsys):
    for signed in (False, True):
        box = _box_from_elsewhere(tmp_path / str(signed), signed=signed)
        assert main(["--dir", str(workspace_dir), "upload", "--allow-unsigned", str(box)]) == 1
        captured = capsys.readouterr()
        assert "warning:" in captured.out and "--allow-unsigned" in captured.out
        assert "gitea setup" in captured.err  # it went on, to the next step


@pytest.fixture
def outpost_logger():
    """The `outpost` logger, put back as it was after the test (main() may add a handler to it)."""
    logger = logging.getLogger("outpost")
    handlers, level = list(logger.handlers), logger.level
    yield logger
    logger.handlers, logger.level = handlers, level


@pytest.mark.parametrize("turn_on", [["--debug"], "OUTPOST_DEBUG"])
def test_debug_flag_and_variable_show_the_debug_logs(workspace_dir, monkeypatch, capsys, outpost_logger, turn_on):
    argv = ["--dir", str(workspace_dir), "needs"]
    if turn_on == "OUTPOST_DEBUG":
        monkeypatch.setenv("OUTPOST_DEBUG", "1")
    else:
        argv = turn_on + argv
    assert main(argv) == 0
    logging.getLogger("outpost.ssh.host").debug("[%s] %s: command exit %d", "dev-1", "true", 0)
    line = capsys.readouterr().err.strip().splitlines()[-1]
    assert re.fullmatch(r"\d\d:\d\d:\d\d outpost\.ssh\.host \[dev-1\] true: command exit 0", line)
    assert main(argv) == 0
    assert len(outpost_logger.handlers) == 1  # a second run adds no second handler


def test_without_debug_no_debug_line_is_shown(workspace_dir, capsys, outpost_logger, monkeypatch):
    monkeypatch.delenv("OUTPOST_DEBUG", raising=False)
    assert main(["--dir", str(workspace_dir), "needs"]) == 0
    logging.getLogger("outpost.ssh.host").debug("hidden")
    assert "hidden" not in capsys.readouterr().err
