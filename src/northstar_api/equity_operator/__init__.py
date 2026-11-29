"""The EI-7G synthetic journey operator (EI7-CF7-1 to EI7-CF7-10), outside the E1 read package.

``northstar-equity-operator journey build --database PATH`` builds one fixed
SYNTHETIC modeled-issuance journey into an explicit development file through
the accepted Application writers. It is a separately governed writer: the
read-only ``northstar_api.equity`` package never imports it, and no HTTP route
reaches it. Importing this package builds, opens and reads nothing.
"""

from __future__ import annotations

from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Console entry point; the writer modules load only when the command runs."""
    from northstar_api.equity_operator.cli import main as run

    return run(argv)


__all__ = ["main"]
