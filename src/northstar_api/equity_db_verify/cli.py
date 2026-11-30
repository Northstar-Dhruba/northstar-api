"""``northstar-equity-db-verify``: the read-only sealed Equity database verifier (D05-T1).

Governed by EI7E-D05 (EI7E-D05D, D05E, D05F; owner decisions Z1 and Z4 of
2026-11-30). It is not the synthetic journey operator and not the E1 read
application: it creates, writes, repairs, recovers, migrates and serves nothing,
runs no arbitrary SQL and prints no stored row.

Commands::

    northstar-equity-db-verify candidate --database PATH
    northstar-equity-db-verify verify --database PATH --manifest PATH [--full]

``candidate`` runs every check and, only if all pass, writes the candidate
manifest's exact canonical bytes to stdout. A candidate manifest is an
observation, never an approval.

``verify`` checks the database against an independently approved manifest:
pre-serve checks by default (identity, header, journal, SHA-256, schema), or,
with ``--full``, every candidate check plus byte equality with the approved
manifest (sealing review and restore).

Every run except ``--help`` ends with exactly one machine-readable result line
on stderr (after argparse's usage text, for a usage error)::

    {"detail":"...","mode":"candidate|verify|verify-full|usage","result":"<OUTCOME>"}

Exit codes (``outcomes.VerificationOutcome``): 0 VERIFIED; 1 INTERNAL_ERROR;
2 USAGE_ERROR; 3 PATH_REFUSED; 4 DATABASE_UNAVAILABLE; 5 NOT_SQLITE_DATABASE;
6 JOURNAL_INVALID; 7 INTEGRITY_INVALID; 8 FOREIGN_KEY_INVALID; 9 SCHEMA_INVALID;
10 DOMAIN_EVIDENCE_INVALID; 11 MANIFEST_INVALID; 12 MANIFEST_MISMATCH;
13 DATABASE_CHANGED. Only 0 is success; no manifest is written with any other.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import BinaryIO, TextIO

from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import VerificationRefusedError
from northstar_api.equity_db_verify.verifier import verify_approved, verify_candidate

PROG = "northstar-equity-db-verify"
_CANDIDATE_NOTE = (
    "every check passed; the candidate manifest is on stdout. It is an observation, not an "
    "approval, and authorizes nothing."
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Verify a sealed SYNTHETIC Equity database read-only (EI7E-D05). Creates, writes, "
            "repairs and serves nothing."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="{candidate,verify}")
    candidate = commands.add_parser(
        "candidate", help="run every check; on success print the candidate manifest"
    )
    candidate.add_argument("--database", required=True, metavar="PATH", help="absolute path")
    verify = commands.add_parser("verify", help="check a database against an approved manifest")
    verify.add_argument("--database", required=True, metavar="PATH", help="absolute path")
    verify.add_argument(
        "--manifest", required=True, metavar="PATH", help="absolute path of the approved manifest"
    )
    verify.add_argument(
        "--full", action="store_true", help="also rerun every candidate check (sealing, restore)"
    )
    return parser


def _result(err: TextIO, outcome: O, mode: str, detail: str) -> int:
    line = {"result": outcome.code, "mode": mode, "detail": detail}
    err.write(json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n")
    err.flush()
    return outcome.exit_code


def run(argv: Sequence[str] | None, out: BinaryIO, err: TextIO) -> int:
    """Run the verifier; return the exit code. ``out`` receives only a manifest's bytes."""
    try:
        options = _parser().parse_args(argv)
    except SystemExit as exc:  # --help exits 0; argparse has already written its usage
        if exc.code == 0:
            return 0
        return _result(err, O.USAGE_ERROR, "usage", "the command line is not a supported command.")
    mode = "candidate"
    try:
        if options.command == "candidate":
            manifest = verify_candidate(options.database)
            out.write(manifest)
            out.flush()
            return _result(err, O.VERIFIED, mode, _CANDIDATE_NOTE)
        mode = "verify-full" if options.full else "verify"
        verify_approved(options.database, options.manifest, full=options.full)
        return _result(err, O.VERIFIED, mode, "the database matches the approved manifest.")
    except VerificationRefusedError as exc:
        return _result(err, exc.outcome, mode, exc.detail)
    except Exception as exc:  # noqa: BLE001 -- fail closed, typed, without a traceback
        return _result(err, O.INTERNAL_ERROR, mode, f"unexpected failure ({type(exc).__name__}).")


def main(argv: Sequence[str] | None = None) -> int:
    """The console entry point; returns the process exit code."""
    return run(argv, sys.stdout.buffer, sys.stderr)
