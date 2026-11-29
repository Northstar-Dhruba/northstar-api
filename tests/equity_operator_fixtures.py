"""Test helpers for the EI-7G G2 synthetic journey operator (tests only).

The operator under test is the production package ``northstar_api.equity_operator``;
nothing here is imported by it. Helpers run the command in-process (``build``)
or as a separate operating-system process (``run_operator``), read a database's
logical state through a ``mode=ro`` connection, and read the built world back
through the real E1 read application in-process.

Every database lives in a pytest temporary directory.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from equity_api_fixtures import assert_contract_body, call

from northstar_api.equity.app import create_equity_app
from northstar_api.equity.codec import encode_strategy
from northstar_api.equity.runtime import build_equity_runtime
from northstar_api.equity_operator import world as W
from northstar_api.equity_operator.cli import build as cli_build

API_ROOT = Path(__file__).resolve().parents[1]
DAY = W.TRADING_DATE.isoformat()
STRATEGY = W.CONFIGURATION.strategy.identity
SEGMENT = encode_strategy(W.CONFIGURATION.strategy)
B = "2026-08-19T04:13:29.999999Z"
T = "2026-08-19T04:13:30Z"
LATER = "2026-08-19T04:14:00Z"
MONITORING = "2026-08-19T04:22:00Z"
FIRST_WRITES = [
    "APPENDED", "ISSUED", "COMMITTED", "PUBLISHED", "DECLARED", "COMMITTED", "ISSUED",
    "DECLARED", "APPENDED",
]  # fmt: skip
REPEATS = [
    "IDEMPOTENT_RETRY", "ISSUED", "NOTHING_TO_COMMIT", "EQUIVALENT_PUBLISHED",
    "SUPERSEDED_BY_LATER_DECLARATION", "VERIFIED_STORED", "EQUIVALENT",
    "DECLARATION_EQUIVALENT", "NO_ELIGIBLE_SNAPSHOT",
]  # fmt: skip
ROW_COUNTS = {
    "equity_candle_journal": 14,
    "equity_candle_evidence_snapshots": 5,
    "equity_candle_evidence_snapshot_entries": 70,
    "equity_intraday_research_timelines": 1,
    "equity_intraday_research_timeline_entries": 3,
    "equity_synthetic_policy_definitions": 5,
    "equity_synthetic_policy_sets": 1,
    "equity_synthetic_policy_publications": 1,
    "equity_recommendation_generation_attempts": 1,
    "equity_recommendation_generation_dispositions": 1,
    "equity_recommendation_issuance_declarations": 2,
    "equity_recommendation_issuance_ledger": 3,
    "equity_recommendation_issuances": 1,
    "equity_recommendation_lifecycle_events": 2,
}


@dataclass(frozen=True)
class Run:
    code: int
    out: str
    err: str

    def outcomes(self) -> list[str]:
        return [
            line.split(": ", 1)[1]
            for line in self.out.splitlines()
            if line.startswith("stage ") and ": " in line
        ]

    def facts(self) -> dict[str, str]:
        """Every '  key: value' fact line of the summary (outcome-independent identities)."""
        found: dict[str, str] = {}
        for line in self.out.splitlines():
            if line.startswith("  ") and ": " in line:
                key, value = line.strip().split(": ", 1)
                found[key] = value
        return found


def build(database: Path | str, environ: Mapping[str, str] | None = None) -> Run:
    """Run ``journey build`` in this process; return the exit code and both streams."""
    out, err = io.StringIO(), io.StringIO()
    code = cli_build(str(database), dict(environ or {}), out, err)
    return Run(int(code), out.getvalue(), err.getvalue())


_ENTRY = (
    "import sys\nfrom northstar_api.equity_operator import main\nsys.exit(main(sys.argv[1:]))\n"
)


def operator_environment(**extra: str) -> dict[str, str]:
    environment = {
        k: v
        for k, v in os.environ.items()
        if k not in {"NORTHSTAR_DATABASE", "NORTHSTAR_EQUITY_SQLITE_PATH", "PYTHONPATH"}
    }
    environment.update(extra)
    return environment


def run_operator(
    *arguments: str, cwd: Path, environ: Mapping[str, str] | None = None, timeout: int = 300
) -> Run:
    """Run the operator entry point in a separate interpreter (another OS process)."""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _ENTRY, *arguments],
        cwd=cwd,
        env=dict(environ) if environ is not None else operator_environment(),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return Run(completed.returncode, completed.stdout, completed.stderr)


def logical_state(database: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every table, in rowid order, read through a read-only connection."""
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as raw:
        tables = [
            r[0]
            for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY 1")
        ]
        return {t: raw.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}  # noqa: S608


def row_counts(database: Path) -> dict[str, int]:
    return {t: len(rows) for t, rows in logical_state(database).items() if t != "sqlite_sequence"}


def siblings(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def e1(database: Path) -> Any:
    """The real dedicated E1 read application over ``database``."""
    return create_equity_app(build_equity_runtime(database))


def e1_paths(issuance_id: str) -> dict[str, str]:
    return {
        "health": "/equity/health",
        "recorded": f"/equity/sessions/NSE/{DAY}/recorded-issuances",
        "declared": f"/equity/sessions/NSE/{DAY}/recommendations",
        "detail": f"/equity/recommendations/{issuance_id}",
        "research": f"/equity/research/{SEGMENT}/NSE/TCS/{DAY}",
    }


def e1_bodies(database: Path, issuance_id: str) -> dict[str, Any]:
    app = e1(database)
    bodies = {}
    for name, path in e1_paths(issuance_id).items():
        response = call(app, path)
        assert response.status == 200, (name, response.status, response.body)
        bodies[name] = assert_contract_body(response)
    return bodies


_E1_READER = r"""
import json, sys
sys.path.insert(0, sys.argv[2])
from equity_api_fixtures import call
from northstar_api.equity.app import create_equity_app_from_environment
app = create_equity_app_from_environment({"NORTHSTAR_EQUITY_SQLITE_PATH": sys.argv[1]})
print(json.dumps({p: [call(app, p).status, call(app, p).text] for p in sys.argv[3:]}))
"""


def e1_in_another_process(database: Path, *paths: str) -> dict[str, list[Any]]:
    """Read ``paths`` through a fresh E1 runtime built from its setting, in another process."""
    completed = subprocess.run(
        [sys.executable, "-c", _E1_READER, str(database), str(API_ROOT / "tests"), *paths],
        cwd=database.parent,
        env=operator_environment(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]
