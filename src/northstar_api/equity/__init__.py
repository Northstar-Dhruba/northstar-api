"""The dedicated private, read-only Equity API (EI-7E E1; EI7E-D01).

Its own FastAPI application and its own process (``northstar-equity-api``),
never part of the existing Futures application. Importing this package builds
and reads nothing.
"""

from __future__ import annotations

from northstar_api.equity.cli import main

__all__ = ["main"]
