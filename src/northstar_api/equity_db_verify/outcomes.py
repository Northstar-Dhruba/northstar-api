"""Typed verification outcomes and their process exit codes (EI7E-D05D; D05-T1).

Every run ends in exactly one outcome. ``VERIFIED`` is the only success and the
only outcome with exit code 0; every other outcome is a refusal, and nothing
success-shaped (no manifest) is emitted with it. The names are this verifier's
own: they are not EI-7 HTTP error codes and are never served by E1.
"""

from __future__ import annotations

from enum import Enum


class VerificationOutcome(Enum):
    """``(name, exit code)``: the stable public result contract of the verifier."""

    VERIFIED = ("VERIFIED", 0)
    INTERNAL_ERROR = ("INTERNAL_ERROR", 1)
    USAGE_ERROR = ("USAGE_ERROR", 2)
    PATH_REFUSED = ("PATH_REFUSED", 3)
    DATABASE_UNAVAILABLE = ("DATABASE_UNAVAILABLE", 4)
    NOT_SQLITE_DATABASE = ("NOT_SQLITE_DATABASE", 5)
    JOURNAL_INVALID = ("JOURNAL_INVALID", 6)
    INTEGRITY_INVALID = ("INTEGRITY_INVALID", 7)
    FOREIGN_KEY_INVALID = ("FOREIGN_KEY_INVALID", 8)
    SCHEMA_INVALID = ("SCHEMA_INVALID", 9)
    DOMAIN_EVIDENCE_INVALID = ("DOMAIN_EVIDENCE_INVALID", 10)
    MANIFEST_INVALID = ("MANIFEST_INVALID", 11)
    MANIFEST_MISMATCH = ("MANIFEST_MISMATCH", 12)
    DATABASE_CHANGED = ("DATABASE_CHANGED", 13)

    @property
    def code(self) -> str:
        return self.value[0]

    @property
    def exit_code(self) -> int:
        return self.value[1]


class VerificationRefusedError(Exception):
    """Verification did not succeed; ``outcome`` says why. Nothing was written.

    ``detail`` is a fixed, safe description: it never carries a filesystem path,
    a stored row, a SQLite message or a credential.
    """

    def __init__(self, outcome: VerificationOutcome, detail: str) -> None:
        if outcome is VerificationOutcome.VERIFIED:
            raise ValueError("A refusal is never VERIFIED.")
        if not isinstance(detail, str) or not detail:
            raise ValueError("A refusal states what failed.")
        super().__init__(f"{outcome.code}: {detail}")
        self.outcome = outcome
        self.detail = detail


def refuse(outcome: VerificationOutcome, detail: str) -> VerificationRefusedError:
    return VerificationRefusedError(outcome, detail)
