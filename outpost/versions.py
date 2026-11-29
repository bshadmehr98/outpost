"""Pinned versions of the pieces Outpost installs, where to download them, and the CPU type.

These are the only things Outpost needs that are not in your own needs files. Bump a version
here, run `outpost fetch`, `outpost upload`, and re-run the setup.

    arch_names("arm64")["docker"]                       # aarch64: the CPU type as Docker's downloads name it
    check_server_arch("dev-1", host.facts(), "arm64")   # RuntimeError when the server is of another CPU type
    pinned_files(mirrors, {"compose", "k3s"}, "amd64")  # [{"name": "gitea", "version": ..., "sha256": ..., ...}, ...]

Each download has its sha256 in PINNED_SHA256, and fetch checks it, so a mirror or a changed release
cannot put another file in the box. Bump a version, bump its checksums with it.

The CPU type is never a global: `arch:` in servers.yml is read into Servers.arch, and the system
(AirGappedSystem.arch) passes it to every function that needs it.
"""

from typing import TYPE_CHECKING
from urllib.parse import quote

if TYPE_CHECKING:  # config/servers.py imports this module
    from outpost.config import Mirrors

# One box serves one CPU type. `arch:` in servers.yml picks it (default amd64), and each
# download below is named for it.
ARCHES = {
    "amd64": {
        "uname": "x86_64",
        "docker": "x86_64",
        "compose": "x86_64",
        "k3s": "k3s",
        "pip": ["manylinux2014_x86_64", "manylinux_2_28_x86_64", "manylinux_2_17_x86_64", "linux_x86_64"],
    },
    "arm64": {
        "uname": "aarch64",
        "docker": "aarch64",
        "compose": "aarch64",
        "k3s": "k3s-arm64",
        "pip": ["manylinux2014_aarch64", "manylinux_2_28_aarch64", "manylinux_2_17_aarch64", "linux_aarch64"],
    },
}
ALIASES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
DEFAULT_ARCH = "amd64"  # when servers.yml has no `arch:`

GITEA = "28.2.0"
DOCKER = "29.9.2"
COMPOSE = "5.6.1"
BUILDX = "0.38.1"
COREDNS = "1.15.0"
K3S = "v1.37.1+k3s1"
RUNNER = "5.2.2"  # Gitea Actions runner, installed on the first node of each infrastructure

# The sha256 of each pinned download, per CPU type, copied on 2026-11-29 from each project's published
# checksum file: gitea-<v>-linux-<arch>.sha256 on dl.gitea.com, checksums.txt of the runner, compose and
# buildx releases, coredns_<v>_linux_<arch>.tgz.sha256 and k3s's sha256sum-<arch>.txt on GitHub.
# k3s publishes no checksum for its installer: that one is the sha256 of install.sh at the git tag K3S.
K3S_INSTALLER_SHA256 = "ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b"
PINNED_SHA256 = {
    "amd64": {
        "gitea": "15681fc615d56611c274f52803fef4d6d5316b620f93b677dd4b831a74e50b9f",
        "coredns": "2495c5b8f3fab6d0a336c397f1227b75406d86e6ec7125744a29df9e936ab8cd",
        "gitea-runner": "5a2639fd2a57feeba29a9b1fb0e941489f092a4fa681c7c333c0372731248b63",
        "docker-compose": "47737f4236e6d3ccea7291995203f8f018058783b4c3a9469119811a0b5db8c0",
        "docker-buildx": "e25d5cd675092bb5d1d03632fdc46cdf3fede7b514dc5f023a105e00d3ce5ad4",
        "k3s": "92b94582eb7b34a8cf532e6006842b9ed215a6783cf56a3dd6271fd35243b2c0",
        "k3s-airgap-images": "b4fc2c9bd131aaa390c5dfbe1bfcddf99a24c9a4809f004b71743e6bb9011204",
        "k3s-install": K3S_INSTALLER_SHA256,
    },
    "arm64": {
        "gitea": "829d86679e412327c00234948fc812bff28a5800d6b3451beb18e6fd5c501ebe",
        "coredns": "73a5bf107c9791d57741ccd59ad138ab00bcd5bb3f62e2e28c999f5c047334a4",
        "gitea-runner": "254e40fed19e562ef10092f2bf800f3301e6bc3e1e05c625a9990342c32141e0",
        "docker-compose": "42cfa75f51ad0ccf290bad37899e0038a8c10a0069e85233ecc1d53e3ff1347d",
        "docker-buildx": "3b83b3731916ba433feccaaa689fe5bcdc81c641d92c8e6c2ea865dfa141c97a",
        "k3s": "a1561ca4aef8b99f5588a840d4468ac39c8c1cd92470bbcb9634823fa221741a",
        "k3s-airgap-images": "d26ded86189def652dba00532a5b3cd866800e6a450bf194e1431027b6d0aafc",
        "k3s-install": K3S_INSTALLER_SHA256,
    },
}
# Docker publishes docker-<v>.tgz.sha256 only from 29.10.0 on; pin it when DOCKER is bumped to one of those.
UNPINNED = {"docker"}


def normalize_arch(arch: str) -> str:
    """x86_64 or amd64 -> amd64; aarch64 or arm64 -> arm64.

    Raises:
        ValueError: an arch Outpost does not support.
    """
    key = ALIASES.get(str(arch).lower())
    if not key:
        raise ValueError(f"unknown arch {arch!r}; use one of {', '.join(sorted(set(ALIASES)))}")
    return key


def arch_names(arch: str) -> dict:
    """How each download and tool names the CPU type arch (amd64 or arm64): uname, docker, compose,
    k3s, and pip's platform tags."""
    return ARCHES[arch]


def check_server_arch(alias: str, facts: dict, arch: str) -> None:
    """Stop when a server's CPU type (facts["arch"], from uname) is not arch, the one the box is built for.

    Raises:
        RuntimeError: the server is of another CPU type. Facts without an arch pass.
    """
    wanted = arch_names(arch)["uname"]
    if facts.get("arch") and facts["arch"] != wanted:
        raise RuntimeError(
            f"[{alias}] is {facts['arch']} but this workspace is built for {wanted} (arch: {arch} in servers.yml)."
        )


def pinned_files(mirrors: "Mirrors", infra_types: set[str], arch: str) -> list[dict]:
    """The pinned downloads the system needs, for the CPU type arch, as dicts with name, version, url,
    filename and sha256 (None for the UNPINNED ones).

    Gitea always; coredns and the Actions runner for any infrastructure; Docker, compose and buildx
    for compose and swarm; k3s, its images and its installer for k3s.
    """
    files = _gitea_files(mirrors, arch)
    if infra_types:
        files += _node_files(mirrors, arch)
    if infra_types & {"compose", "swarm"}:
        files += _docker_files(mirrors, arch)
    if "k3s" in infra_types:
        files += _k3s_files(mirrors, arch)
    return files


def _gitea_files(mirrors: "Mirrors", arch: str) -> list[dict]:
    return [_file("gitea", GITEA, f"{mirrors.gitea_dl}/{GITEA}/gitea-{GITEA}-linux-{arch}", "gitea", arch)]


def _node_files(mirrors: "Mirrors", arch: str) -> list[dict]:
    coredns = f"coredns_{COREDNS}_linux_{arch}.tgz"
    return [
        _file(
            "coredns",
            COREDNS,
            f"{mirrors.github}/coredns/coredns/releases/download/v{COREDNS}/{coredns}",
            coredns,
            arch,
        ),
        _file(
            "gitea-runner",
            RUNNER,
            f"{mirrors.gitea_runner_dl}/v{RUNNER}/gitea-runner-{RUNNER}-linux-{arch}",
            "gitea-runner",
            arch,
        ),
    ]


def _docker_files(mirrors: "Mirrors", arch: str) -> list[dict]:
    docker_static = mirrors.docker_static
    if not docker_static.endswith(("/x86_64", "/aarch64")):  # older mirrors.yml files name the arch themselves
        docker_static = f"{docker_static}/{arch_names(arch)['docker']}"
    releases = f"{mirrors.github}/docker"
    return [
        _file("docker", DOCKER, f"{docker_static}/docker-{DOCKER}.tgz", f"docker-{DOCKER}.tgz", arch),
        _file(
            "docker-compose",
            COMPOSE,
            f"{releases}/compose/releases/download/v{COMPOSE}/docker-compose-linux-{arch_names(arch)['compose']}",
            "docker-compose",
            arch,
        ),
        _file(
            "docker-buildx",
            BUILDX,
            f"{releases}/buildx/releases/download/v{BUILDX}/buildx-v{BUILDX}.linux-{arch}",
            "docker-buildx",
            arch,
        ),
    ]


def _k3s_files(mirrors: "Mirrors", arch: str) -> list[dict]:
    tag = quote(K3S, safe="")  # v1.37.1%2Bk3s1: "+" in a URL path would read as a space on some servers
    release = f"{mirrors.github}/k3s-io/k3s/releases/download/{tag}"
    images = f"k3s-airgap-images-{arch}.tar.gz"
    # the installer of the pinned tag (GitHub redirects /raw/ to raw.githubusercontent.com), unless
    # mirrors.yml names one; either way it must match the pin
    installer = mirrors.k3s_install or f"{mirrors.github}/k3s-io/k3s/raw/{tag}/install.sh"
    return [
        _file("k3s", K3S, f"{release}/{arch_names(arch)['k3s']}", "k3s", arch),
        _file("k3s-airgap-images", K3S, f"{release}/{images}", images, arch),
        _file("k3s-install", K3S, installer, "install.sh", arch),
    ]


def _file(name: str, version: str, url: str, filename: str, arch: str) -> dict:
    sha256 = PINNED_SHA256[arch].get(name)
    return {"name": name, "version": version, "url": url, "filename": filename, "sha256": sha256}
