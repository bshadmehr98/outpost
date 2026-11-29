"""outpost upload: push the box into Gitea's registries."""

from pathlib import Path

from outpost import gitea
from outpost.cli.output import say
from outpost.system import AirGappedSystem


def add_parser(commands) -> None:
    parser = commands.add_parser("upload", help="push the box into Gitea")
    parser.add_argument("source", nargs="*", help="box folder or tar.xz files (default: box/)")
    parser.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="upload a box from elsewhere that is not signed, or whose signature cannot be checked",
    )
    parser.set_defaults(run=run)


def run(args) -> int:
    system = AirGappedSystem.load(args.dir)
    gitea.upload(system, sources=[Path(source) for source in args.source], log=say, allow_unsigned=args.allow_unsigned)
    say("Next: outpost infra setup <name>")
    return 0
