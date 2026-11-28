"""``northstar-equity-api``: serve only the dedicated Equity read application (EI-7E E1).

The listener defaults to host loopback, ``127.0.0.1``, on port 8001 -- never
``0.0.0.0`` (EI7-CF3-B; EI-7 Decision Register, section 8.3) and never the
Futures API's port 8000. ``--host`` and ``--port`` override them explicitly;
the India deployment's port and listener belong to the separately authorized
D1 slice (EI7E-D03). The existing ``northstar-api`` command is unchanged.

The application is built by uvicorn from ``NORTHSTAR_EQUITY_SQLITE_PATH``
through the factory ``create_equity_app_from_environment``; nothing is built
or read at import. Running this process is not, by itself, private: privacy
is the deployment boundary of EI7-CF3 (SSH tunnel, Caddy basic
authentication, default-deny allow-list), which this command does not
provide.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8001
APP_FACTORY = "northstar_api.equity.app:create_equity_app_from_environment"


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Return the listener options; the defaults are host loopback and port 8001."""
    parser = argparse.ArgumentParser(
        prog="northstar-equity-api",
        description="Serve the private, read-only Northstar Equity API.",
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="listener address (default 127.0.0.1)")
    parser.add_argument(
        "--port", default=DEFAULT_PORT, type=int, help="listener port (default 8001)"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Run the Equity application via uvicorn."""
    import uvicorn

    options = parse_arguments(argv)
    uvicorn.run(APP_FACTORY, factory=True, host=options.host, port=options.port, reload=False)
