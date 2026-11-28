"""Strict decoding of Equity request values (EI-7E E1; EI7-CF2, EI7-CF3-F, EI7E-D07A).

Every path segment and query value of the five Equity route families arrives
as raw text and is decoded here, or rejected with ``EquityRequestRejectedError``
(HTTP 422 ``UNSUPPORTED_SCOPE``), whose message never repeats the input. The
existing Core value objects are the only identity authorities, and a value is
accepted only in its canonical spelling, so one resource has exactly one URL:

- exchange: ``ExchangeCode(text).value == text`` (``nse`` is refused);
- trading date: ``YYYY-MM-DD`` that is a real calendar date;
- symbol: ``Symbol(text).value == text``;
- strategy: the unpadded RFC 4648 section 5 base64url encoding of the
  canonical ``StrategyIdentity`` UTF-8 bytes (EI7E-D07A), strictly decoded and
  re-encoded, then ``StrategyIdentity(text).identity == text``;
- watermark: ``0`` or a non-zero digit followed by digits (EI7-P7).

The issuance identity's shape is checked by the Application's detail query
itself (``UNSUPPORTED_SCOPE``), so it is passed through unchanged.

A syntactically valid watermark longer than 19 digits exceeds every SQLite
INTEGER (2**63 - 1 has 19 digits). It is handed to the Application as
``EQUITY_RECORDING_POSITION_MAXIMUM + 1`` without converting the text, so the
Application states ``WATERMARK_AHEAD`` and no unbounded integer conversion
ever runs.

No maximum identity length is imposed: transport limits bound a request; no
domain restriction is added (EI7E-D07A).
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Collection
from datetime import date

from northstar_application.ports import EQUITY_RECORDING_POSITION_MAXIMUM
from northstar_core.foundation.value_objects import ExchangeCode, Symbol
from northstar_core.strategy import StrategyIdentity
from starlette.datastructures import QueryParams

from northstar_api.equity.errors import EquityRequestRejectedError

WATERMARK_PARAMETER = "watermark"
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")
_TRADING_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CANONICAL_INTEGER = re.compile(r"0|[1-9][0-9]*")
_SQLITE_INTEGER_DIGITS = len(str(EQUITY_RECORDING_POSITION_MAXIMUM))


def _reject() -> EquityRequestRejectedError:
    return EquityRequestRejectedError()


def decode_exchange(text: str) -> ExchangeCode:
    """Return the canonical ExchangeCode, or reject."""
    try:
        exchange = ExchangeCode(text)
    except (TypeError, ValueError):
        raise _reject() from None
    if exchange.value != text:
        raise _reject()
    return exchange


def decode_trading_date(text: str) -> date:
    """Return the calendar date of a canonical ``YYYY-MM-DD``, or reject."""
    if _TRADING_DATE.fullmatch(text) is None:
        raise _reject()
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _reject() from None


def decode_symbol(text: str) -> Symbol:
    """Return the canonical Symbol, or reject."""
    try:
        symbol = Symbol(text)
    except (TypeError, ValueError):
        raise _reject() from None
    if symbol.value != text:
        raise _reject()
    return symbol


def encode_strategy(strategy: StrategyIdentity) -> str:
    """Return the canonical route segment of a StrategyIdentity (unpadded base64url)."""
    if not isinstance(strategy, StrategyIdentity):
        raise TypeError("strategy must be a StrategyIdentity.")
    encoded = base64.urlsafe_b64encode(strategy.identity.encode("utf-8"))
    return encoded.decode("ascii").rstrip("=")


def decode_strategy(segment: str) -> StrategyIdentity:
    """Return the StrategyIdentity of a canonical segment, or reject (EI7E-D07A, steps 1-10)."""
    if _BASE64URL.fullmatch(segment) is None:  # alphabet only; padding and empty refused
        raise _reject()
    padded = segment + "=" * (-len(segment) % 4)
    try:
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        raise _reject() from None
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != segment:
        raise _reject()  # non-canonical trailing bits or length
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise _reject() from None
    try:
        strategy = StrategyIdentity(text)
    except (TypeError, ValueError):
        raise _reject() from None
    if strategy.identity != text:  # surrounding whitespace would name another identity
        raise _reject()
    return strategy


def decode_watermark(text: str) -> int:
    """Return the requested watermark; a value beyond SQLite's range is ahead (EI7-P7)."""
    if _CANONICAL_INTEGER.fullmatch(text) is None:
        raise _reject()
    if len(text) > _SQLITE_INTEGER_DIGITS:
        return EQUITY_RECORDING_POSITION_MAXIMUM + 1
    return int(text)


def require_query(query: QueryParams, allowed: Collection[str]) -> dict[str, str]:
    """Return the query values, refusing any unknown or repeated parameter."""
    keys = list(query.keys())
    values = {}
    for key in keys:
        if key not in allowed or len(query.getlist(key)) != 1:
            raise _reject()
        values[key] = query[key]
    return values
