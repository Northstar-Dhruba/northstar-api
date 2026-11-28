"""EI-7E E1: strict decoding of Equity request values (EI7-CF2, EI7-CF3-F, EI7E-D07A, EI7-P7).

Unit tests of ``northstar_api.equity.codec``: the canonical base64url strategy
segment, canonical exchange, date and symbol spellings, the watermark syntax
and its bounded hand-off of values beyond SQLite's range, and the refusal of
unknown or repeated query parameters. Every refusal is
``EquityRequestRejectedError`` and carries no input.
"""

from __future__ import annotations

import base64
from datetime import date

import pytest
from northstar_application.ports import EQUITY_RECORDING_POSITION_MAXIMUM
from northstar_core.strategy import StrategyIdentity
from starlette.datastructures import QueryParams

from northstar_api.equity import codec
from northstar_api.equity.errors import EquityRequestRejectedError

_SECRET = "C:/secret/northstar-equity.sqlite3"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _rejected(call, *args) -> EquityRequestRejectedError:
    with pytest.raises(EquityRequestRejectedError) as raised:
        call(*args)
    assert str(raised.value) == "UNSUPPORTED_SCOPE" and raised.value.args == ("UNSUPPORTED_SCOPE",)
    return raised.value


# ======================================================================
# Strategy identity: canonical unpadded base64url (EI7E-D07A)
# ======================================================================


@pytest.mark.parametrize(
    "identity",
    [
        "ei4e-acceptance-orb-vwap-volume",
        "desk/orb/v2",  # '/' is a valid identity character (EI7-CF3-F)
        "a+b=c%d",
        "strategy with inner  spaces",
        "Ünïcödé 策略 ✓",
        "x",
        "x" * 3000,  # no domain maximum; transport limits only
    ],
)
def test_s01_a_valid_identity_round_trips_through_one_canonical_segment(identity: str) -> None:
    segment = codec.encode_strategy(StrategyIdentity(identity))
    assert segment == _b64url(identity.encode("utf-8"))
    assert "=" not in segment and set(segment) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    )
    assert codec.decode_strategy(segment) == StrategyIdentity(identity)
    assert codec.decode_strategy(segment).identity == identity


def test_s02_a_slash_identity_never_needs_a_path_separator() -> None:
    segment = codec.encode_strategy(StrategyIdentity("a/b/c"))
    assert "/" not in segment and "%" not in segment


@pytest.mark.parametrize(
    "segment",
    [
        "",  # empty
        _b64url(b"ab") + "=",  # padded
        base64.urlsafe_b64encode(b"a").decode(),  # 'YQ==' padded
        "YQ==",
        "ab+c",  # standard alphabet
        "ab/c",
        "a b",  # whitespace
        "abc%2F",  # an encoded separator survives as literal '%'
        "%252F",  # double encoding
        "Y",  # length 1 mod 4 cannot be canonical
        "YR",  # 'a' with non-canonical trailing bits (canonical is 'YQ')
        "YWJjZA=",
        "....",
    ],
)
def test_s03_non_canonical_or_foreign_segments_are_refused(segment: str) -> None:
    _rejected(codec.decode_strategy, segment)


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff\xfe",  # invalid UTF-8
        b"\xc3",  # truncated sequence
        b"\xed\xa0\x80",  # an encoded surrogate
        b"   ",  # empty after Core strips
        b" padded ",  # surrounding whitespace names another identity
        b"\tleading-tab",
        b"trailing-newline\n",
    ],
)
def test_s04_bytes_that_are_not_a_canonical_identity_are_refused(raw: bytes) -> None:
    _rejected(codec.decode_strategy, _b64url(raw))


def test_s05_refusals_never_repeat_the_input() -> None:
    error = _rejected(codec.decode_strategy, _b64url(_SECRET.encode()) + "=")
    assert _SECRET not in repr(error) and "=" not in str(error)


# ======================================================================
# Exchange, date and symbol: canonical spellings only
# ======================================================================


def test_e01_the_canonical_exchange_is_accepted() -> None:
    assert codec.decode_exchange("NSE").value == "NSE"


@pytest.mark.parametrize("text", ["nse", "Nse", " NSE", "NSE ", "N", "NS E", "", "..", "NSE/BSE"])
def test_e02_non_canonical_or_invalid_exchanges_are_refused(text: str) -> None:
    _rejected(codec.decode_exchange, text)


def test_d01_a_canonical_calendar_date_is_accepted() -> None:
    assert codec.decode_trading_date("2026-08-19") == date(2026, 8, 19)
    assert codec.decode_trading_date("2024-02-29") == date(2024, 2, 29)


@pytest.mark.parametrize(
    "text",
    [
        "20260819",
        "2026-8-19",
        "2026-08-19T00:00:00",
        "2026-02-30",
        "2025-02-29",
        "2026-13-01",
        " 2026-08-19",
        "2026-08-19 ",
        "２０２６-08-19",  # non-ASCII digits
        "",
    ],
)
def test_d02_other_date_spellings_are_refused(text: str) -> None:
    _rejected(codec.decode_trading_date, text)


@pytest.mark.parametrize("text", ["TCS", "M&M", "BAJAJ-AUTO", "NIFTY_50", "A.B"])
def test_y01_canonical_symbols_are_accepted(text: str) -> None:
    assert codec.decode_symbol(text).value == text


@pytest.mark.parametrize("text", ["tcs", " TCS", "TCS ", "T C S", "", "A" * 33, "TCS/INFY"])
def test_y02_non_canonical_or_invalid_symbols_are_refused(text: str) -> None:
    _rejected(codec.decode_symbol, text)


# ======================================================================
# Watermark syntax (EI7-P7)
# ======================================================================


@pytest.mark.parametrize(
    ("text", "value"),
    [("0", 0), ("1", 1), ("50", 50), (str(EQUITY_RECORDING_POSITION_MAXIMUM), 2**63 - 1)],
)
def test_w01_canonical_watermarks_are_exact(text: str, value: int) -> None:
    assert codec.decode_watermark(text) == value


@pytest.mark.parametrize(
    "text",
    ["9223372036854775808", "99999999999999999999", "1" + "0" * 4999],
)
def test_w02_values_beyond_sqlite_are_handed_on_as_ahead_without_conversion(text: str) -> None:
    decoded = codec.decode_watermark(text)
    assert decoded > EQUITY_RECORDING_POSITION_MAXIMUM
    if len(text) > 19:
        assert decoded == EQUITY_RECORDING_POSITION_MAXIMUM + 1  # never int() of the text


@pytest.mark.parametrize(
    "text",
    ["", "-1", "+1", "01", "00", " 1", "1 ", "1.0", "1e3", "0x10", "١", "1_000", "NaN"],
)
def test_w03_malformed_watermarks_are_refused(text: str) -> None:
    _rejected(codec.decode_watermark, text)


# ======================================================================
# Query parameters: only the allowed ones, each exactly once
# ======================================================================


def test_q01_allowed_parameters_are_returned() -> None:
    assert codec.require_query(QueryParams("watermark=3"), {"watermark"}) == {"watermark": "3"}
    assert codec.require_query(QueryParams(""), {"watermark"}) == {}
    assert codec.require_query(QueryParams(""), set()) == {}


@pytest.mark.parametrize(
    ("query", "allowed"),
    [
        ("watermark=1&watermark=2", {"watermark"}),
        ("watermark=1&bogus=2", {"watermark"}),
        ("bogus=1", {"watermark"}),
        ("watermark=1", set()),
        ("WATERMARK=1", {"watermark"}),
        ("watermark", set()),
        ("secret=" + _SECRET, {"watermark"}),
    ],
)
def test_q02_unknown_or_repeated_parameters_are_refused(query: str, allowed: set[str]) -> None:
    error = _rejected(codec.require_query, QueryParams(query), allowed)
    assert _SECRET not in repr(error)
