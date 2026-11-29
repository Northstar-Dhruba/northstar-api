"""``northstar-equity-operator journey build --database PATH`` (EI-7G G2; EI7-CF7-3).

The only operator command. It builds the one fixed synthetic modeled-issuance
journey (``journey.py``) into one explicit, protected development file
(``target.py``), under a database-scoped operator lock (``lock.py``):

1. parse the arguments; ``--database`` is required and nothing is defaulted;
2. resolve and inspect the target read-only, refusing anything that is not
   absent, empty or wholly the journey's own;
3. take the lock beside the canonical file (never waiting), inspect again,
   create a missing file exclusively and pin its identity;
4. run the nine stages through the accepted writers, re-confirming the file's
   identity before each;
5. print each stage's accepted outcome and identities; release everything.

Everything it writes is SYNTHETIC; the issuance is MODELED: never an order, a
fill or a trading instruction. It starts no server, scheduler or background
task, reads no clock, provider, broker or network, and is never reached
through HTTP. It is a development tool: running it on a deployment machine
grants no authority over any database there (EI7-CF7-2; EI7E-D05).

There is deliberately no ``journey status``, ``--force``, delete, repair or
recovery option.

Summaries go to stdout; errors go to stderr, as one line without a traceback.

Exit codes:

    0  SUCCESS        the journey is built (or was already built: nothing new)
    1  INTERNAL       unexpected failure
    2  INPUT          the arguments could not be parsed
    3  TARGET         the database was refused before anything was written, including a
                      directory or lock file that denies writes
    4  JOURNEY        a stage answered an outcome the journey does not accept, or an
                      accepted dependency was unavailable; earlier stages stay as
                      recorded and a later build continues from them
    5  STATE          another operator run holds the lock, or the recorded state is
                      not one this journey wrote (nothing was changed)
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from enum import IntEnum
from pathlib import Path
from typing import TextIO

from northstar_api.equity_operator import world as W
from northstar_api.equity_operator.journey import (
    IncompatibleJourneyStateError,
    JourneyReport,
    JourneyStageError,
    SyntheticJourney,
)
from northstar_api.equity_operator.lock import (
    OperatorDatabaseLock,
    OperatorLockFileDeniedError,
    OperatorLockHeldError,
)
from northstar_api.equity_operator.target import (
    TargetRefusal,
    TargetRefusedError,
    establish_target,
    inspect_target,
    resolve_target,
)

PROG = "northstar-equity-operator"


class ExitCode(IntEnum):
    SUCCESS = 0
    INTERNAL = 1
    INPUT = 2
    TARGET = 3
    JOURNEY = 4
    STATE = 5


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Build the one fixed SYNTHETIC Equity modeled-issuance journey into an explicit "
            "development database. Development use only."
        ),
    )
    commands = parser.add_subparsers(dest="group", required=True, metavar="journey")
    journey = commands.add_parser("journey", help="the fixed synthetic journey")
    actions = journey.add_subparsers(dest="action", required=True, metavar="build")
    build = actions.add_parser(
        "build",
        help="build the journey (an equivalent rerun records nothing new)",
        description=(
            "Build the fixed SYNTHETIC journey into DATABASE, an absolute path to a new, empty "
            "or previously built operator file. Nothing is defaulted."
        ),
    )
    build.add_argument("--database", required=True, metavar="PATH", help="absolute path")
    return parser


def _render(report: JourneyReport, database: Path, out: TextIO) -> None:
    wrote = report.wrote
    lines = [
        f"{PROG} journey build: SYNTHETIC evidence; MODELED issuance (not an order or fill)",
        f"database: {database}",
        f"session: {W.NSE.value} {W.TRADING_DATE.isoformat()}  listing: "
        f"{W.LISTING.symbol.value}  strategy: {W.CONFIGURATION.strategy.identity}",
    ]
    for stage in report.stages:
        lines.append(f"stage {stage.number} {stage.name}: {stage.outcome}")
        lines += [f"  {key}: {value}" for key, value in stage.facts]
    if not wrote:
        lines.append("result: ALREADY_BUILT (no stage recorded anything new)")
    else:
        lines.append(
            "result: BUILT (stages recording new facts: " + ",".join(map(str, wrote)) + ")"
        )
    out.write("\n".join(lines) + "\n")


def _classify(exc: BaseException) -> ExitCode:
    """Accepted adapters' permanent stored-state errors are STATE; their outages are JOURNEY."""
    name = type(exc).__name__
    if ("Invalid" in name and "Stored" in name) or name.endswith("ConflictError"):
        return ExitCode.STATE
    if name.endswith("UnavailableError") or name == "OperationalError":
        return ExitCode.JOURNEY
    return ExitCode.INTERNAL


def build(database_text: str, environ: Mapping[str, str], out: TextIO, err: TextIO) -> ExitCode:
    """Run ``journey build`` against ``database_text``; return the exit code."""
    try:
        database = resolve_target(database_text, environ)
        inspect_target(database)  # before the lock, so nothing is created beside a refused file
        with OperatorDatabaseLock(database):
            target = establish_target(database, environ)
            try:
                report = SyntheticJourney(database).build(before_each_stage=target.confirm)
            finally:
                target.close()
    except TargetRefusedError as exc:
        err.write(f"{PROG}: database refused ({exc.refusal.value}): {exc}\n")
        return ExitCode.TARGET
    except OperatorLockFileDeniedError as exc:  # the first write beside the target is denied
        err.write(f"{PROG}: database refused ({TargetRefusal.NOT_WRITABLE.value}): {exc}\n")
        return ExitCode.TARGET
    except OperatorLockHeldError as exc:
        err.write(f"{PROG}: {exc}\n")
        return ExitCode.STATE
    except IncompatibleJourneyStateError as exc:
        err.write(f"{PROG}: incompatible recorded state; nothing was changed: {exc}\n")
        return ExitCode.STATE
    except JourneyStageError as exc:
        err.write(f"{PROG}: journey stopped: {exc}\n")
        return ExitCode.JOURNEY
    except Exception as exc:  # noqa: BLE001 -- classified, reported without a traceback
        code = _classify(exc)
        detail = str(exc) if code is not ExitCode.INTERNAL else "see the exception type"
        err.write(f"{PROG}: {code.name.lower()} failure ({type(exc).__name__}): {detail}\n")
        return code
    _render(report, database, out)
    return ExitCode.SUCCESS


def main(argv: Sequence[str] | None = None) -> int:
    """The console entry point; returns the process exit code."""
    try:
        options = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse: --help exits 0, a usage error exits 2
        return int(exc.code or 0)
    return int(build(options.database, os.environ, sys.stdout, sys.stderr))
