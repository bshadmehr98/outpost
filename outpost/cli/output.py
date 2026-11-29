"""The command line's output. Commands print through say(); the modules below them get it as `log`.

With `outpost --debug` (or OUTPOST_DEBUG=1), show_debug_logs() also sends the DEBUG lines every module
logs (each ssh, scp, HTTP, openssl and docker call) to stderr.
"""

import logging
import sys

DEBUG_HANDLER = "outpost-debug"  # the name of the handler show_debug_logs() adds, so it is added once


def say(message: str = "") -> None:
    """Print one line for the user, right away (the dashboard streams it)."""
    print(message, flush=True)


def say_error(message: str) -> None:
    """Print `error: <message>` on stderr."""
    print(f"error: {message}", file=sys.stderr)


def show_debug_logs() -> None:
    """Send the `outpost` loggers' DEBUG lines to stderr, one line each: time, logger name, message."""
    logger = logging.getLogger("outpost")
    logger.setLevel(logging.DEBUG)
    if any(handler.get_name() == DEBUG_HANDLER for handler in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.set_name(DEBUG_HANDLER)
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S"))
    logger.addHandler(handler)
