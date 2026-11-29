"""The seal's boot unit: when it starts at boot."""

from outpost import egress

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
