"""`outpost pki rotate`: a new CA and Gitea certificate, pushed everywhere the old one went.

    rotate(system, log=print)

Logged as `==> [1/n]` to `[n/n]`: move the old CA aside and set Gitea up again (which makes a new
CA and certificate), build the config image with the new CA, set up and verify the egress proxy
again when `proxy setup` has run (it holds the CA too), and set up every infrastructure again so
its nodes trust the new CA. n is 4 with the proxy, 3 without.
"""

import shutil
import time

from outpost import gitea
from outpost.endpoints import gitea_endpoint, proxy_endpoint_or_none
from outpost.infra import set_up_infra
from outpost.infra.proxy import set_up_egress_proxy, verify_egress_proxy
from outpost.system import AirGappedSystem
from outpost.workspace import CA_CERT, CA_KEY, GITEA_CERT, GITEA_KEY, STATE_PROXY, STATE_UPLOAD

RESTART_RUNNER = "systemctl try-restart outpost-runner 2>/dev/null || true"


def rotate(system: AirGappedSystem, log=print) -> bool:
    """Rotate the CA and the Gitea certificate. True when every infrastructure (and the proxy) verified afterwards.

    Raises:
        RuntimeError: Gitea has not been set up, so there is nothing to rotate.
    """
    if not system.gitea_is_set_up():
        raise RuntimeError("Gitea has not been set up; there is nothing to rotate. Run `outpost gitea setup`.")
    proxy_is_set_up = bool(system.servers.egress_proxy and system.state(STATE_PROXY))
    steps = 4 if proxy_is_set_up else 3
    stamp = _archive_old_ca(system)
    log(
        f"==> [1/{steps}] old CA and certificate moved to pki/archive/{stamp} and secrets/archive/{stamp}; "
        "making new ones and installing them on Gitea"
    )
    gitea.setup(system, log=log)
    log(f"==> [2/{steps}] config image with the new CA")
    _push_config_image(system, log)
    all_verified = True
    if proxy_is_set_up:
        all_verified &= _set_up_proxy_again(system, f"[3/{steps}]", log)
    all_verified &= _set_up_infras_again(system, f"[{steps}/{steps}]", log)
    log(
        "rotation done. Images built before today still work; rebuild anything that baked the old pki/ca.crt into itself."
    )
    return all_verified


def _archive_old_ca(system: AirGappedSystem) -> str:
    """Move the CA and Gitea's certificate and keys to pki/archive/<stamp> and secrets/archive/<stamp>."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    pki_dir, secrets_dir = system.workspace.pki_dir, system.workspace.secrets_dir
    old_pki, old_secrets = pki_dir / "archive" / stamp, secrets_dir / "archive" / stamp
    old_pki.mkdir(parents=True, exist_ok=True)
    old_secrets.mkdir(parents=True, exist_ok=True)
    for name, folder, archive in (
        (CA_CERT, pki_dir, old_pki),
        (GITEA_CERT, pki_dir, old_pki),
        (CA_KEY, secrets_dir, old_secrets),
        (GITEA_KEY, secrets_dir, old_secrets),
    ):
        if (folder / name).exists():
            shutil.move(folder / name, archive / name)
    return stamp


def _push_config_image(system: AirGappedSystem, log) -> None:
    uploaded = system.state(STATE_UPLOAD) or {}
    with gitea.connect(system) as client:
        endpoint = gitea_endpoint(system)
        gitea.push_config_image(
            client,
            endpoint,
            system.ca_pem(),
            system.arch,
            uploaded.get("distros", []),
            apk_branches=uploaded.get("apk_branches", []),
            rpm_distros=uploaded.get("rpm_distros", []),
            log=log,
            proxy=proxy_endpoint_or_none(system, endpoint, log),
        )


def _set_up_proxy_again(system: AirGappedSystem, step: str, log) -> bool:
    """Run `proxy setup` and `proxy verify` again: the proxy host keeps the CA in /etc/outpost/ca.crt
    (and, on its own host, in the system trust store), and no other step reaches a proxy host that is
    no node of an infrastructure."""
    proxy = system.servers.egress_proxy
    assert proxy is not None  # rotate checked it
    log(f"==> {step} egress proxy on {proxy.host}: trust the new CA")
    set_up_egress_proxy(system, log=log)
    return verify_egress_proxy(system, log=log)


def _set_up_infras_again(system: AirGappedSystem, step: str, log) -> bool:
    infras = system.set_up_infras()
    log(f"==> {step} nodes of {', '.join(infra.name for infra in infras) or 'no infrastructure yet'}: trust the new CA")
    all_verified = True
    for infra in infras:
        all_verified &= set_up_infra(system, infra, log=log)
        for node in system.nodes(infra.name):  # Docker and containerd read the CA file when they next connect
            node.run(RESTART_RUNNER)  # the runner needs a restart
    return all_verified
