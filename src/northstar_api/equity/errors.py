"""The Equity HTTP error vocabulary and its safe envelopes (EI-7E E1; EI7-CF2, EI7E-D07B).

Every recognized Equity failure is answered with the approved envelope::

    {"contract_id": "northstar.equity-private-read/1",
     "error": {"code", "message", "retryable", "scope": "response"}}

The code, HTTP status and retryability are the approved mapping of the EI-7
Decision Register, section 13.3, with EI7-CF5-D. The message is always one
fixed, API-owned sentence from ``_ERRORS``: never an exception string, a
cause, a SQLite name, a path, a table name or request input.

The Application classifies every read failure (``EquityReadQueryRefusedError``,
EI-7C and SI-A); this module only maps its ``reason`` to HTTP. Two conditions
originate here: ``EQUITY_NOT_CONFIGURED`` (a runtime condition, never a query
refusal) and ``UNSUPPORTED_SCOPE`` for request values the API decodes before
calling the Application. The health probe's two typed outcomes (EI-7E P1) map
to ``DEPENDENCY_UNAVAILABLE`` and ``PERSISTED_AUTHORITY_INVALID``.

An unexpected, unclassified failure is not a member of this vocabulary
(EI7E-D07B): it is answered by ``unexpected_failure_response`` -- HTTP 500 with
one fixed plain-text line, no code, no envelope and no detail.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi.responses import JSONResponse, PlainTextResponse

CONTRACT_ID = "northstar.equity-private-read/1"


@dataclass(frozen=True, slots=True)
class _Error:
    status: int
    retryable: bool
    message: str


_ERRORS: dict[str, _Error] = {
    "ISSUANCE_NOT_FOUND": _Error(404, False, "No issuance with this identity is recorded."),
    "WATERMARK_AHEAD": _Error(
        409, False, "The requested watermark is beyond the recording position."
    ),
    "DISCOVERY_LIMIT_EXCEEDED": _Error(
        409,
        False,
        "More than 50 recorded issuances in this session; no partial list is returned.",
    ),
    "EVIDENCE_CLASS_UNSUPPORTED": _Error(
        409, False, "The response cites evidence that is not SYNTHETIC; nothing is shown."
    ),
    "UNSUPPORTED_SCOPE": _Error(422, False, "The request is malformed or outside the scope."),
    "PERSISTED_AUTHORITY_INVALID": _Error(
        500, False, "The persisted authority could not be verified; nothing is shown."
    ),
    "LIFECYCLE_HISTORY_INVALID": _Error(
        500, False, "The persisted lifecycle history could not be verified; nothing is shown."
    ),
    "DEPENDENCY_UNAVAILABLE": _Error(
        503, True, "The Equity read dependency is unavailable; retry later."
    ),
    "EQUITY_NOT_CONFIGURED": _Error(503, False, "The Equity read runtime is not configured."),
}
"""The approved public error vocabulary: code -> HTTP status, retryability, fixed message."""

UNEXPECTED_FAILURE_TEXT = "Internal Server Error"
"""The fixed body of the non-contract fallback (EI7E-D07B)."""


class EquityRequestRejectedError(Exception):
    """A request value the API decodes is malformed or unsupported: UNSUPPORTED_SCOPE.

    It carries no detail: the rejected input is never repeated anywhere.
    """

    def __init__(self) -> None:
        super().__init__("UNSUPPORTED_SCOPE")


class EquityNotConfiguredError(Exception):
    """The Equity read runtime is not configured: EQUITY_NOT_CONFIGURED."""

    def __init__(self) -> None:
        super().__init__("EQUITY_NOT_CONFIGURED")


def error_codes() -> frozenset[str]:
    """Return the approved public error codes."""
    return frozenset(_ERRORS)


def error_response(code: str) -> JSONResponse:
    """The approved envelope for ``code``, with its fixed status, retryability and message."""
    error = _ERRORS[code]
    return JSONResponse(
        status_code=error.status,
        content={
            "contract_id": CONTRACT_ID,
            "error": {
                "code": code,
                "message": error.message,
                "retryable": error.retryable,
                "scope": "response",
            },
        },
    )


def unexpected_failure_response() -> PlainTextResponse:
    """The non-contract fallback for an unclassified failure (EI7E-D07B)."""
    return PlainTextResponse(UNEXPECTED_FAILURE_TEXT, status_code=500)
