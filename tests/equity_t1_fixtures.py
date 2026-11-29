"""TEST-ONLY builder of the EI-7 T1 world: a genuinely persisted REJECTED research timeline.

The world is written by the accepted EI-3C chain on real SQLite, exactly as
the northstar-infrastructure research timeline tests write theirs
(``tests/equity_intraday_research_timeline_fixtures.py``): synthetic candles
and finality from SyntheticEquityCandleEventSource journaled by EI-2C
ingestion, EI-2B snapshots issued by the EI-2C workflow under EI-1C-3
eligibility (the accepted production NSE venue reference with explicitly
synthetic M&M applicability, so every snapshot is SYNTHETIC), and the merged
EI-3C advancement use case over the accepted write-capable SQLite timeline
store. Nothing is planted with raw SQL, and the REJECTED outcome is the
evaluator's own:

- bar 2 is never journaled, so it is MISSING; bar 3 is observed but not yet
  final at 09:31 IST. The 09:31 snapshot is therefore REJECTED with the
  reasons ``UNFINALIZED_CANDLE`` and ``MISSING_CANDLE``, in the domain's
  precedence order;
- bar 3's finality is then journaled, and the 09:36 snapshot is REJECTED with
  ``MISSING_CANDLE`` alone.

The timeline has no CANDIDATE entry, and nothing is ever issued. The other
Equity tables (generation, issuance, lifecycle) are created empty by their
accepted schema initializers, in setup only, so the read path has every table
the E1 research query reads. The builder runs in a separate interpreter whose
working directory is the sibling northstar-infrastructure checkout, as
``equity_api_fixtures.build_worlds`` does; it reports the facts of the write
path, which the tests compare with what the read-only readers and HTTP return.

Every value is synthetic. Nothing opens a network connection, reads the
system clock (the journal uses the fixtures' fixed clock) or touches an
operational database.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from equity_api_fixtures import INFRA_ROOT

_BUILDER = r"""
import json, sqlite3, sys
from contextlib import closing
from pathlib import Path

from tests.equity_intraday_research_timeline_fixtures import (
    CONFIG, DAY, M_AND_M, MORNING, Clock, Harness, events, interval_end,
)
from northstar_infrastructure.persistence import (
    initialize_equity_recommendation_generation_schema,
    initialize_equity_recommendation_issuance_schema,
    initialize_equity_recommendation_lifecycle_schema,
)

database = Path(sys.argv[1])
harness = Harness(database, Clock())
source = events()
records = []
for index, prices in sorted(MORNING.items()):
    if index == 2:
        continue  # never journaled: MISSING
    end = interval_end(index)
    records.append(source.observation(end, prices=prices))
    if index != 3:
        records.append(source.finality(end))  # bar 3 is observed, not yet final
harness.ingest(records)

(s31,) = harness.at(31)
first = harness.advance([s31])
harness.ingest([source.finality(interval_end(3))])
(s36,) = harness.at(36)
second = harness.advance([s36])
for result in (first, second):
    assert result.status.value == "COMMITTED" and result.commit_confirmed, result.status
timeline = second.timeline
assert timeline is not None and timeline.candidate is None
del harness  # every adapter opens and closes its own connection per operation

with closing(sqlite3.connect(database)) as connection:  # setup only: empty accepted tables
    for initialize in (
        initialize_equity_recommendation_generation_schema,
        initialize_equity_recommendation_issuance_schema,
        initialize_equity_recommendation_lifecycle_schema,
    ):
        initialize(connection)
    connection.commit()
    (journal_mode,) = connection.execute("PRAGMA journal_mode").fetchone()

configuration = CONFIG  # the configuration the writer advanced the timeline with
print(json.dumps({
    "database": str(database),
    "journal_mode": journal_mode,
    "strategy": CONFIG.strategy.identity,
    "symbol": M_AND_M.symbol.value,
    "exchange": M_AND_M.exchange_code.value,
    "day": DAY.isoformat(),
    "snapshots": [s31.snapshot_id, s36.snapshot_id],
    "configuration": {
        "strategy": configuration.strategy.identity,
        "version": configuration.version,
        "opening_range_bars": str(configuration.opening_range_bars),
        "volume_multiplier": str(configuration.volume_multiplier),
        "minimum_baseline_bars": str(configuration.minimum_baseline_bars),
        "timeframe": configuration.timeframe.value,
        "window_policy_version": configuration.window_policy_version,
    },
    "entries": [
        {
            "sequence": str(entry.sequence),
            "role": entry.role.value,
            "outcome": entry.decision.outcome.value,
            "reasons": [reason.value for reason in entry.decision.reasons],
            "decision_instant": entry.decision_instant.value,
            "snapshot_id": entry.snapshot_id,
            "manifest_fingerprint": entry.manifest_fingerprint,
            "watermark": str(entry.watermark),
            "research_window_closes_at": entry.research_window_closes_at.value,
            "decision_fingerprint": entry.decision.fingerprint,
            "entry_fingerprint": entry.fingerprint,
        }
        for entry in timeline.entries
    ],
}))
"""


def build_rejected_world(out: Path) -> dict[str, Any]:
    """Build the T1 world in a fresh disposable file; return the write path's facts."""
    assert (INFRA_ROOT / "tests" / "equity_intraday_research_timeline_fixtures.py").is_file(), (
        "the northstar-infrastructure checkout must sit beside northstar-api"
    )
    database = out / "rejected" / "rejected.sqlite3"
    database.parent.mkdir(parents=True)
    completed = subprocess.run(  # the test's own interpreter, running fixed code only
        [sys.executable, "-c", _BUILDER, str(database)],
        cwd=INFRA_ROOT,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])
