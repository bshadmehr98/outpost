"""The seal script and its boot unit: when it starts at boot, IPv6 without ip6tables, and what status reports.

The script runs for real, under bash, with stub iptables and ip6tables on PATH that remember the rules
they were given, and a fake /proc/sys/net/ipv6/conf.
"""

import shutil
import subprocess
from pathlib import Path

from outpost import egress
from outpost.endpoints import GiteaEndpoint
from outpost.infra import verify
from outpost.infra.context import NodeContext

CTX = NodeContext(
    gitea=GiteaEndpoint(name="gitea.internal", ip="10.0.0.5", org="pkgs"),
    ca_pem="-----BEGIN CERTIFICATE-----\nca\n",
    arch="amd64",
    distros=["bookworm"],
    allow=[],
    infra_name="dev",
)

# Remembers each rule in $RULES as "<tool> <table> <chain> <rule>", answers -C from it, and logs every call.
STUB_IPTABLES = """#!/bin/bash
tool=$(basename "$0")
echo "$tool $*" >> "$CALLS"
table=filter
if [ "$1" = -t ]; then table=$2; shift 2; fi
op=$1 chain=$2
shift 2
if [ "$op" = -I ] && [ "$1" = 1 ]; then shift; fi
rule="$tool $table $chain $*"
touch "$RULES"
case $op in
  -I|-A) echo "$rule" >> "$RULES" ;;
  -C) grep -qxF -- "$rule" "$RULES" ;;
  -D) grep -vxF -- "$rule" "$RULES" > "$RULES.new"; mv "$RULES.new" "$RULES" ;;
esac
"""


def run_script(
    tmp_path: Path, script: str, action: str, tools=("iptables", "ip6tables"), ipv6: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Run the seal script with only `tools` on PATH (and what the script needs besides), and IPv6 set per
    interface as in `ipv6` ({"eth0": "0"}; None: a kernel without IPv6)."""
    bin_dir = tmp_path / "bin"
    if not bin_dir.exists():
        bin_dir.mkdir()
        for program in ("basename", "cat", "date", "grep", "id", "mv", "tail", "touch"):
            found = shutil.which(program)
            assert found, program
            (bin_dir / program).symlink_to(found)
        for tool in tools:
            (bin_dir / tool).write_text(STUB_IPTABLES)
            (bin_dir / tool).chmod(0o755)
    conf = tmp_path / "ipv6-conf"
    for interface, disabled in (ipv6 or {}).items():
        (conf / interface).mkdir(parents=True, exist_ok=True)
        (conf / interface / "disable_ipv6").write_text(disabled + "\n")
    text = script.replace(f"LOG={egress.LOG_PATH}", f"LOG={tmp_path}/egress.log").replace(
        "IPV6_CONF=/proc/sys/net/ipv6/conf", f"IPV6_CONF={conf}"
    )
    assert text != script
    path = tmp_path / "outpost-egress"
    path.write_text(text)
    env = {"PATH": str(bin_dir), "CALLS": str(tmp_path / "calls"), "RULES": str(tmp_path / "rules")}
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(path), action, "test"], capture_output=True, text=True, env=env
    )


def calls(tmp_path: Path) -> list[str]:
    return (tmp_path / "calls").read_text().splitlines()


PLAIN = egress.seal_script("10.0.0.5", [])
ON_PROXY_HOST = egress.seal_script("10.0.0.5", [], proxy_user="outpost-proxy")


# -- the boot unit -----------------------------------------------------------------------


def test_seal_unit_starts_before_the_network():
    """The pattern of Debian's netfilter-persistent.service: no default dependencies, before network-pre."""
    lines = egress.UNIT.splitlines()
    assert "DefaultDependencies=no" in lines
    assert "Wants=network-pre.target local-fs.target systemd-modules-load.service" in lines
    assert "Before=network-pre.target shutdown.target" in lines and "Conflicts=shutdown.target" in lines
    assert "Before=docker.service k3s.service k3s-agent.service" in lines
    after = " ".join(line.removeprefix("After=") for line in lines if line.startswith("After="))
    assert "network.target" not in after and "network-online" not in after
    # after what ran before the seal under the old unit, and comes before the network itself
    for unit in ("local-fs.target", "cloud-init-local.service", "firewalld.service", "nftables.service"):
        assert unit in after.split()
    assert "WantedBy=multi-user.target" in lines and f"ExecStart={egress.SCRIPT_PATH} seal boot" in lines


# -- IPv6 without ip6tables --------------------------------------------------------------


def test_seal_without_ip6tables_fails_when_ipv6_is_on_and_keeps_ipv4_sealed(tmp_path):
    out = run_script(
        tmp_path, PLAIN, "seal", tools=("iptables",), ipv6={"all": "0", "default": "0", "lo": "0", "eth0": "0"}
    )
    assert out.returncode == 1 and out.stdout == ""
    assert "IPv6 is on but ip6tables is missing" in out.stderr and "disable_ipv6=1" in out.stderr
    for hook in (
        "-t filter -I OUTPUT 1 -j OUTPOST",
        "-t filter -I FORWARD 1 -j OUTPOST",
        "-t security -I OUTPUT 1 -j OUTPOST",
    ):
        assert f"iptables {hook}" in calls(tmp_path)  # IPv4 is sealed before the refusal
    assert "IPv6" in (tmp_path / "egress.log").read_text()
    assert run_script(tmp_path, PLAIN, "status").stdout == "partly sealed\n"


def test_seal_without_ip6tables_is_sealed_when_ipv6_is_off(tmp_path):
    only_lo = {"all": "1", "default": "1", "lo": "0", "eth0": "1"}
    out = run_script(tmp_path, PLAIN, "seal", tools=("iptables",), ipv6=only_lo)
    assert (out.returncode, out.stdout) == (0, "sealed\n"), out.stderr
    assert run_script(tmp_path, PLAIN, "status").stdout == "sealed\n"
    no_ipv6_in_the_kernel = tmp_path / "no-ipv6"
    no_ipv6_in_the_kernel.mkdir()
    out = run_script(no_ipv6_in_the_kernel, PLAIN, "seal", tools=("iptables",), ipv6=None)
    assert (out.returncode, out.stdout) == (0, "sealed\n"), out.stderr


def test_seal_with_ip6tables_seals_ipv6_whatever_its_setting(tmp_path):
    out = run_script(tmp_path, PLAIN, "seal", ipv6={"all": "0", "eth0": "0"})
    assert (out.returncode, out.stdout) == (0, "sealed\n"), out.stderr
    assert "ip6tables -t security -I FORWARD 1 -j OUTPOST" in calls(tmp_path)


# -- status ------------------------------------------------------------------------------


def test_status_needs_every_hook(tmp_path):
    for script, output_target in ((PLAIN, "OUTPOST"), (ON_PROXY_HOST, "OUTPOST-OUT")):
        folder = tmp_path / output_target
        folder.mkdir()
        assert run_script(folder, script, "status").stdout == "open\n"
        assert run_script(folder, script, "seal").stdout == "sealed\n"
        assert run_script(folder, script, "status").stdout == "sealed\n"
        rules = folder / "rules"
        for hook in (
            f"ip6tables security OUTPUT -j {output_target}",
            "iptables security FORWARD -j OUTPOST",
            "iptables filter FORWARD -j OUTPOST",
        ):
            kept = rules.read_text()
            rules.write_text(kept.replace(hook + "\n", ""))
            assert run_script(folder, script, "status").stdout == "partly sealed\n", hook
            rules.write_text(kept)
        assert run_script(folder, script, "open").stdout == "open\n"
        assert run_script(folder, script, "status").stdout == "open\n"


def test_status_is_open_only_when_no_hook_is_left(tmp_path):
    """A hook left behind anywhere (IPv6 only, or FORWARD or DOCKER-USER only) is "partly sealed", not
    "open": "open" means the seal is entirely off, and only `open` makes it so."""
    for script, output_target in ((PLAIN, "OUTPOST"), (ON_PROXY_HOST, "OUTPOST-OUT")):
        for left in (
            f"ip6tables filter OUTPUT -j {output_target}",
            "ip6tables security FORWARD -j OUTPOST",
            "iptables filter FORWARD -j OUTPOST",
            "iptables security FORWARD -j OUTPOST",
            "iptables filter DOCKER-USER -j OUTPOST",
        ):
            folder = tmp_path / output_target / left.replace(" ", "_")
            folder.mkdir(parents=True)
            (folder / "rules").write_text(left + "\n")
            assert run_script(folder, script, "status").stdout == "partly sealed\n", left


def test_the_current_script_check_matches_only_the_new_script():
    """The verification "egress script is the current one" greps for a line only this version has."""
    assert "ipv6_left_open" in PLAIN and "ipv6_left_open" in ON_PROXY_HOST
    checks = dict(verify.node_verifications(CTX))
    assert checks["egress script is the current one"] == f"grep -q ipv6_left_open {egress.SCRIPT_PATH}"
    starts_early = checks["egress seal starts before the network"]
    assert "systemctl show -p Before --value outpost-egress.service" in starts_early
    assert "network-pre.target" in starts_early


# -- the verification "ipv6 sealed too" ---------------------------------------------------


def run_verification(tmp_path: Path, name: str) -> dict:
    """Run one node verification under bash, with the stubs and the fake IPv6 settings of run_script."""
    command = dict(verify.node_verifications(CTX))[name]
    command = command.replace("/proc/sys/net/ipv6/conf", str(tmp_path / "ipv6-conf"))
    env = {"PATH": str(tmp_path / "bin"), "CALLS": str(tmp_path / "calls"), "RULES": str(tmp_path / "rules")}
    script = "set -euo pipefail\n" + verify.verification_script([(name, command)])
    bash = shutil.which("bash") or "/bin/bash"
    out = subprocess.run([bash, "-c", script], capture_output=True, text=True, env=env)
    [result] = verify.parse_verifications(out.stdout)
    return result


def test_ipv6_verification_passes_only_when_ipv6_is_sealed_or_off(tmp_path):
    for script, folder in ((PLAIN, tmp_path / "plain"), (ON_PROXY_HOST, tmp_path / "proxy-host")):
        folder.mkdir()
        run_script(folder, script, "open", ipv6={"eth0": "0"})
        assert not run_verification(folder, "ipv6 sealed too")["ok"]  # ip6tables, but nothing hooked
        run_script(folder, script, "seal")
        assert run_verification(folder, "ipv6 sealed too")["ok"]
    without_ip6tables = tmp_path / "without"
    without_ip6tables.mkdir()
    run_script(without_ip6tables, PLAIN, "seal", tools=("iptables",), ipv6={"lo": "0", "eth0": "0"})
    result = run_verification(without_ip6tables, "ipv6 sealed too")
    assert not result["ok"] and "ip6tables is missing" in result["detail"]
    (without_ip6tables / "ipv6-conf" / "eth0" / "disable_ipv6").write_text("1\n")
    assert run_verification(without_ip6tables, "ipv6 sealed too") == {
        "name": "ipv6 sealed too",
        "ok": True,
        "detail": "no ip6tables, and IPv6 is off",
    }
