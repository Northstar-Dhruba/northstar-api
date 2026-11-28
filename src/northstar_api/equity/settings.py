"""The one Equity read setting and its path safety (EI-7E E1; EI7-CF5, EI7E-D04).

``NORTHSTAR_EQUITY_SQLITE_PATH`` names the dedicated Equity SQLite file. It is
read only here, only from the mapping it is given, and never falls back to,
shares or discovers the Futures file ``NORTHSTAR_DATABASE``.

Three outcomes
--------------
- **Not configured** (``None``): the setting is unset, empty or whitespace
  only. The Equity application then answers every Equity route with
  ``EQUITY_NOT_CONFIGURED`` (HTTP 503, not retryable; EI7-CF5-D); nothing is
  opened and no fallback exists.
- **Configured** (a ``Path``): an absolute path. Whether that file exists or is
  a usable Equity store is a *dependency* question answered at request time
  by the read-only readers (a missing file is retryable unavailability; a
  damaged or foreign file is the permanent storage contract), never here.
- **Refused** (``EquityConfigurationError``): a configured value that cannot
  be used safely -- a relative path, which would be resolved against an
  arbitrary working directory; a path that cannot be resolved; or the same
  file as ``NORTHSTAR_DATABASE`` when that setting is also present. The
  Equity process refuses to start. The message names the setting, never the
  path.

Nothing here opens, creates or writes a file. Path resolution and same-file
comparison only consult file metadata.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

EQUITY_SQLITE_PATH_VARIABLE = "NORTHSTAR_EQUITY_SQLITE_PATH"
FUTURES_DATABASE_VARIABLE = "NORTHSTAR_DATABASE"


class EquityConfigurationError(ValueError):
    """The Equity setting is present but unusable; the message names no path."""


def _refuse(reason: str) -> EquityConfigurationError:
    return EquityConfigurationError(f"{EQUITY_SQLITE_PATH_VARIABLE} {reason}.")


def _resolved(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except (OSError, ValueError, RuntimeError) as exc:
        raise _refuse("cannot be resolved safely") from exc


def _same_file(equity: Path, futures: Path) -> bool:
    if _resolved(equity) == _resolved(futures):
        return True
    try:
        if equity.exists() and futures.exists():
            return os.path.samefile(equity, futures)
    except (OSError, ValueError) as exc:
        raise _refuse("cannot be compared safely with the Futures database") from exc
    return False


def load_equity_database_path(env: Mapping[str, str]) -> Path | None:
    """Return the configured absolute Equity path, None when not configured, or refuse."""
    text = env.get(EQUITY_SQLITE_PATH_VARIABLE, "").strip()
    if not text:
        return None
    if "\x00" in text:  # no file has such a name; resolution may not refuse it everywhere
        raise _refuse("is not a valid path")
    path = Path(text)
    if not path.is_absolute():
        raise _refuse("must be an absolute path")
    _resolved(path)
    futures_text = env.get(FUTURES_DATABASE_VARIABLE, "").strip()
    if futures_text and _same_file(path, Path(futures_text)):
        raise _refuse("must not name the Futures database")
    return path
