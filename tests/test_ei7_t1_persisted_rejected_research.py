"""EI-7 T1 (EI7F-D14): persisted REJECTED research, from real SQLite to the E1 HTTP response.

Closes the EI7-N02 backend evidence gap: the Application proves REJECTED
research with in-memory doubles (``test_read_equity_research_timeline.py``,
``test_r04``), and the E1 real-SQLite suite holds no persisted REJECTED entry
(its research world is NO_SIGNAL, CANDIDATE, REPEAT_QUALIFYING).

The world (``equity_t1_fixtures.build_rejected_world``) is written by the
accepted EI-3C chain on a disposable file, in another interpreter, and the
writer's connections are closed before any read. Here only read-only paths
run: the EI-7D read-only readers, opened independently, and the dedicated E1
application composed by ``build_equity_runtime`` (EI-7C research use case over
the EI-7D readers), called in-process through the raw ASGI client. The request
is an in-process ASGI call, not a separately hosted service; the running
process and the browser are EI-7H's.

M&M, NSE, 2026-08-12, strategy ``ei3c-sqlite-orb-vwap-volume``:
  1  REJECTED  (UNFINALIZED_CANDLE, MISSING_CANDLE)  snapshot 09:31 IST
  2  REJECTED  (MISSING_CANDLE)                      snapshot 09:36 IST
No CANDIDATE entry and no issuance.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import assert_contract_body, call, file_state, isolated_copy
from equity_t1_fixtures import build_rejected_world
from northstar_core.domain.value_objects import ListingReference
from northstar_core.foundation.value_objects import ExchangeCode, Symbol
from northstar_core.strategy import StrategyIdentity
from northstar_infrastructure.persistence import (
    SQLiteReadOnlyEquityCandleEvidenceSnapshotReader,
    SQLiteReadOnlyEquityIntradayResearchTimelineReader,
    SQLiteReadOnlyEquityRecommendationIssuanceReader,
)

from northstar_api.equity.app import create_equity_app, create_equity_app_from_environment
from northstar_api.equity.codec import encode_strategy
from northstar_api.equity.runtime import build_equity_runtime

REJECTED_REASONS = [["UNFINALIZED_CANDLE", "MISSING_CANDLE"], ["MISSING_CANDLE"]]
_FORBIDDEN_KEYS = (
    "fill", "filled", "executed", "execution", "pnl", "profit", "return", "broker", "order",
    "lifecycle", "levels", "sizing", "recorded_at", "monitored_at", "explanation", "rationale",
)  # fmt: skip


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return build_rejected_world(tmp_path_factory.mktemp("ei7-t1"))


def _app(database: str | Path) -> Any:
    return create_equity_app(build_equity_runtime(Path(database)))


def _identity(world: dict[str, Any]) -> tuple[StrategyIdentity, ListingReference, date]:
    listing = ListingReference(Symbol(world["symbol"]), ExchangeCode(world["exchange"]))
    return StrategyIdentity(world["strategy"]), listing, date.fromisoformat(world["day"])


def _path(world: dict[str, Any], strategy: str | None = None, symbol: str | None = None) -> str:
    segment = encode_strategy(StrategyIdentity(strategy or world["strategy"]))
    return f"/equity/research/{segment}/NSE/{symbol or world['symbol']}/{world['day']}"


def _research(world: dict[str, Any], database: str | Path | None = None) -> dict[str, Any]:
    response = call(_app(database or world["database"]), _path(world))
    assert response.status == 200, (response.status, response.body)
    return assert_contract_body(response)  # top-level contract_id; no JSON number anywhere


def _keys(tree: Any) -> set[str]:
    if isinstance(tree, dict):
        return set(tree) | {k for value in tree.values() for k in _keys(value)}
    if isinstance(tree, list):
        return {k for item in tree for k in _keys(item)}
    return set()


def test_t1_01_persisted_rejected_research_is_returned_by_the_e1_route_as_stored(
    world: dict[str, Any],
) -> None:
    """Case A and B: the full path, with the exact stored roles, outcomes and reasons."""
    assert world["journal_mode"] == "delete"  # the rollback-journal model E1 serves
    body = _research(world)

    assert body["evidence_class"] == "SYNTHETIC"
    assert body["strategy"] == world["strategy"]  # the decoded identity, never the segment
    assert body["listing"] == {"symbol": "M&M", "exchange_code": "NSE"}
    assert body["trading_date"] == "2026-08-12"

    timeline = body["timeline"]
    assert timeline["status"] == "STORED"
    assert timeline["configuration"] == world["configuration"]
    entries = timeline["entries"]
    assert [e["sequence"] for e in entries] == ["1", "2"]
    assert [e["role"] for e in entries] == ["REJECTED", "REJECTED"]
    assert [e["outcome"] for e in entries] == ["REJECTED", "REJECTED"]
    assert [e["reasons"] for e in entries] == REJECTED_REASONS
    assert entries == world["entries"]  # every served field equals the write path's fact

    # The source's own consequence of a timeline without a CANDIDATE entry (EI7-P3).
    assert body["generation"] == {
        "status": "NOT_QUERYABLE",
        "not_queryable_reason": "NO_CANDIDATE_ENTRY",
        "generation_key": None,
    }
    assert body["issuance"] == {
        "status": "NOT_RECORDED",
        "issuance_id": None,
        "recording_sequence": None,
        "issuance_kind": None,
        "actionable": None,
    }
    assert not [
        k for k in _keys(body) if any(k == w or k.startswith(w + "_") for w in _FORBIDDEN_KEYS)
    ]
    assert set(body) == {
        "contract_id", "evidence_class", "strategy", "listing", "trading_date",
        "timeline", "generation", "issuance",
    }  # fmt: skip


def test_t1_02_the_route_is_the_canonical_base64url_research_path(world: dict[str, Any]) -> None:
    """EI7E-D07A: the canonical unpadded segment of the UTF-8 identity reaches the entry."""
    segment = base64.urlsafe_b64encode(world["strategy"].encode("utf-8")).decode().rstrip("=")
    assert segment == "ZWkzYy1zcWxpdGUtb3JiLXZ3YXAtdm9sdW1l"
    assert _path(world) == f"/equity/research/{segment}/NSE/M&M/2026-08-12"
    response = call(_app(world["database"]), _path(world), method="GET")
    assert response.status == 200 and response.json["strategy"] == world["strategy"]


def test_t1_03_an_independent_read_only_reader_recovers_the_committed_entries(
    world: dict[str, Any],
) -> None:
    """The reader boundary: committed rows, read on a fresh connection, carry the stored reasons."""
    strategy, listing, trading_date = _identity(world)
    stored = SQLiteReadOnlyEquityIntradayResearchTimelineReader(Path(world["database"])).load(
        strategy, listing, trading_date
    )
    assert stored is not None
    assert [(e.sequence, e.role, e.decision_outcome) for e in stored.entries] == [
        (1, "REJECTED", "REJECTED"),
        (2, "REJECTED", "REJECTED"),
    ]
    documents = [json.loads(e.decision_document) for e in stored.entries]
    assert [d["outcome"] for d in documents] == ["REJECTED", "REJECTED"]
    assert [d["reasons"] for d in documents] == REJECTED_REASONS  # persisted, not re-derived
    served = _research(world)["timeline"]["entries"]
    assert [
        (str(e.sequence), e.snapshot_id, e.manifest_fingerprint, e.decision_instant.value,
         str(e.watermark), e.decision_fingerprint, e.entry_fingerprint)
        for e in stored.entries
    ] == [
        (s["sequence"], s["snapshot_id"], s["manifest_fingerprint"], s["decision_instant"],
         s["watermark"], s["decision_fingerprint"], s["entry_fingerprint"])
        for s in served
    ]  # fmt: skip
    assert stored.entries[1].previous_fingerprint == stored.entries[0].entry_fingerprint


def test_t1_04_the_cited_evidence_is_genuine_synthetic_snapshots_of_the_listing(
    world: dict[str, Any],
) -> None:
    """Case C: each entry cites a stored SYNTHETIC snapshot of M&M on that date, unchanged."""
    reader = SQLiteReadOnlyEquityCandleEvidenceSnapshotReader(Path(world["database"]))
    served = _research(world)["timeline"]["entries"]
    assert [e["snapshot_id"] for e in served] == world["snapshots"]
    for entry in served:
        snapshot = reader.get_snapshot(entry["snapshot_id"])
        assert snapshot is not None
        assert snapshot.evidence_class.value == "SYNTHETIC"
        assert (snapshot.listing.symbol.value, snapshot.trading_date.isoformat()) == (
            "M&M",
            "2026-08-12",
        )
        assert snapshot.manifest_fingerprint == entry["manifest_fingerprint"]
        assert snapshot.as_of.value == entry["decision_instant"]


def test_t1_05_rejected_research_fabricates_no_issuance_and_the_get_writes_nothing(
    world: dict[str, Any], tmp_path: Path
) -> None:
    """Case D and J: no issuance exists anywhere for the session, and reads change no byte."""
    database = isolated_copy(Path(world["database"]), tmp_path / "sealed")
    before = file_state(database)
    app = _app(database)
    research = call(app, _path(world))
    recorded = call(app, f"/equity/sessions/NSE/{world['day']}/recorded-issuances")
    assert (research.status, recorded.status) == (200, 200)
    assert research.json["issuance"]["status"] == "NOT_RECORDED"
    session = assert_contract_body(recorded)
    assert (session["recording_position"], session["items"]) == ("0", [])
    assert session["declaration"] == {"status": "NONE", "complete_through": None}
    strategy, listing, trading_date = _identity(world)
    issuances = SQLiteReadOnlyEquityRecommendationIssuanceReader(database)
    assert issuances.load_session_issuance(strategy, listing, trading_date) is None
    assert file_state(database) == before
    assert sorted(p.name for p in database.parent.iterdir()) == [database.name]
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as raw:
        (rows,) = raw.execute("SELECT count(*) FROM equity_recommendation_issuances").fetchone()
    assert rows == 0


def test_t1_06_repeated_and_fresh_runtime_reads_are_identical(world: dict[str, Any]) -> None:
    """Case I: identical bytes from two apps and from a runtime built from the setting alone."""
    path = _path(world)
    first = call(_app(world["database"]), path)
    again = call(_app(world["database"]), path)
    fresh = call(
        create_equity_app_from_environment({"NORTHSTAR_EQUITY_SQLITE_PATH": world["database"]}),
        path,
    )
    assert first.status == again.status == fresh.status == 200
    assert first.body == again.body == fresh.body


def test_t1_07_rejected_is_a_stored_outcome_not_an_absence(world: dict[str, Any]) -> None:
    """Case G: the same database answers UNKNOWN where nothing is stored, never REJECTED."""
    app = _app(world["database"])
    for path in (_path(world, strategy="desk/unknown/v1"), _path(world, symbol="RELIANCE")):
        response = call(app, path)
        assert response.status == 200, (response.status, response.body)
        body = assert_contract_body(response)
        assert body["timeline"] == {"status": "UNKNOWN", "configuration": None, "entries": []}
        assert body["generation"]["not_queryable_reason"] == "NO_RESEARCH_TIMELINE"
        assert "REJECTED" not in response.text
