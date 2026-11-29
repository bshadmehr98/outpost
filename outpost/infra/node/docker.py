"""Docker from Gitea, for compose and swarm nodes: the static binaries, the compose and buildx plugins.

Docker's daemon gets no proxy settings and no registry mirrors (client_config): images are named by
their Gitea name, so a bare Docker Hub pull fails at the seal. dockerd reads daemon.json and its unit
only when it starts, so it is restarted when either changed or the binaries were replaced, and
otherwise left running with its containers.
"""

from outpost import client_config, versions
from outpost.client_config import PATH_CA, PATH_DOCKER_DAEMON_CONFIG
from outpost.infra.context import NodeContext
from outpost.infra.node.download import download_from_gitea
from outpost.ssh import Host

DOCKER_UNIT_PATH = "/etc/systemd/system/docker.service"
CLI_PLUGINS = "/usr/local/lib/docker/cli-plugins"

DOCKER_UNIT = """[Unit]
Description=Docker (static binaries installed by Outpost)
After=network-online.target outpost-egress.service
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/dockerd
ExecReload=/bin/kill -s HUP $MAINPID
LimitNOFILE=1048576
LimitNPROC=infinity
LimitCORE=infinity
TasksMax=infinity
Delegate=yes
KillMode=process
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
"""

# restart, not `enable --now`: an already running daemon would keep the old binary
RESTART_DOCKER = "systemctl daemon-reload && systemctl enable docker >/dev/null 2>&1; systemctl restart docker"

# the ssh user that ran `sudo` may use docker without sudo
UNPACK_DOCKER = (
    "tar -xzf /tmp/docker.tgz -C /usr/local/bin --strip-components=1 && rm -f /tmp/docker.tgz\n"
    "groupadd -f docker\n"
    'if [ -n "${SUDO_USER:-}" ]; then usermod -aG docker "$SUDO_USER"; fi\n'
)

WAIT_FOR_DOCKER = (
    "for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 1; done\n"
    "docker info --format '{{.ServerVersion}}' >/dev/null"
)


# the client's version line, and the version the daemon runs (empty when it does not answer)
DOCKER_VERSIONS = (
    'echo "client=$(docker --version 2>/dev/null || true)"\n'
    'echo "daemon=$(v=$(docker info --format \'{{.ServerVersion}}\' 2>/dev/null) && echo "$v")"'
)


def install_docker(host: Host, ctx: NodeContext, node_ip: str, log=print) -> None:
    """Install Docker at the pinned version (replacing another version), write its config, restart it
    when any of that changed or the daemon runs another version, then install the plugins and wait until
    the daemon answers.

    The binaries decide whether to install, the daemon whether to restart: binaries replaced without a
    restart leave the old daemon running, and `docker --version` (the client) looks right.

    Args:
        node_ip: the node's address, where its DNS server answers; daemon.json hands it to containers.
    """
    client, daemon = _docker_versions(host)
    binaries_replaced = versions.DOCKER not in client
    if binaries_replaced:
        _install_docker_binaries(host, ctx, client, log)
    elif daemon != versions.DOCKER:
        log(
            f"  [{host.alias}] docker {versions.DOCKER} installed, the daemon runs {daemon or 'nothing'}; restarting it"
        )
    else:
        log(f"  [{host.alias}] docker {versions.DOCKER} already installed")
    config_changed = host.write(PATH_DOCKER_DAEMON_CONFIG, client_config.docker_daemon_config(node_ip))
    unit_changed = host.write(DOCKER_UNIT_PATH, DOCKER_UNIT)
    if binaries_replaced or daemon != versions.DOCKER or config_changed or unit_changed:
        host.run(RESTART_DOCKER, raise_on_failure=True)
    host.run(_install_plugins_and_wait(ctx), raise_on_failure=True)
    log(f"  [{host.alias}] docker ready, compose {versions.COMPOSE}, buildx {versions.BUILDX}")


def registry_verification(ctx: NodeContext) -> str:
    """A command that passes when Docker has the CA for Gitea's registry and the registry answers /v2/
    (200, or 401 asking for a token). It pulls nothing, so it holds on a sealed node with an empty registry."""
    g = ctx.gitea
    return (
        f"test -s /etc/docker/certs.d/{g.name}/ca.crt && "
        f"code=$(curl --cacert {PATH_CA} -sS --max-time 10 -o /dev/null -w '%{{http_code}}' {g.url}/v2/) && "
        f'{{ [ "$code" = 200 ] || [ "$code" = 401 ]; }} && echo "/v2/ -> $code"'
    )


def _install_docker_binaries(host: Host, ctx: NodeContext, replacing: str, log) -> None:
    log(f"==> {host.alias}: installing Docker {versions.DOCKER} from Gitea")
    if replacing:
        log(f"  [{host.alias}] replacing {replacing}; running containers restart with the daemon")
    url = ctx.gitea.generic("docker", versions.DOCKER, f"docker-{versions.DOCKER}.tgz")
    host.run(f"{download_from_gitea(url, '/tmp/docker.tgz')}\n{UNPACK_DOCKER}", raise_on_failure=True)


def _docker_versions(host: Host) -> tuple[str, str]:
    """(the client's `docker --version` line, the daemon's version); each empty when there is none."""
    lines = host.run(DOCKER_VERSIONS, raise_on_failure=True).stdout.splitlines()
    found = dict(line.split("=", 1) for line in lines if "=" in line)
    return found.get("client", "").strip(), found.get("daemon", "").strip()


def _install_plugins_and_wait(ctx: NodeContext) -> str:
    """Shell: the compose and buildx plugins, each unless it is at the pinned version, then wait for the daemon."""
    g = ctx.gitea
    plugins = [
        ("compose", versions.COMPOSE, g.generic("docker-compose", versions.COMPOSE, "docker-compose")),
        ("buildx", versions.BUILDX, g.generic("docker-buildx", versions.BUILDX, "docker-buildx")),
    ]
    install_unless_pinned = "".join(
        f"if ! docker {name} version 2>/dev/null | grep -q {version}; then "
        f"{download_from_gitea(url, f'{CLI_PLUGINS}/docker-{name}')} && chmod 755 {CLI_PLUGINS}/docker-{name}; fi\n"
        for name, version, url in plugins
    )
    return f"mkdir -p {CLI_PLUGINS}\n{install_unless_pinned}{WAIT_FOR_DOCKER}"
