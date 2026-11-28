"""EI-7E E1: the five Equity route families over real SQLite, end to end in-process.

The dedicated application composed by ``build_equity_runtime`` -- the EI-7C use
cases over the EI-7D read-only readers and the EI-7E P2 probe -- reads
disposable synthetic worlds built by the accepted Infrastructure chain
(equity_api_fixtures.build_worlds). It proves the wire contract of every
family, the N and W distinction and both session orders, the bound of 50, the
verified detail with its lifecycle and evidence panels, research states,
the SI-A and SI-B permanent and transient storage outcomes through HTTP, the
health probe's four outcomes, non-mutation and a fresh-process restart.

Worlds (2026-08-19, NSE): ``session`` -- declared through b (1), TCS issued
under the acceptance strategy (2, CLOSED_TARGET), ``ei7d-orb-01`` (3, ACTIVE),
``ei7d-orb-02`` (4, RECORDED, no event), declared through 09:44 IST (5); INFY
with a committed CANDIDATE timeline and no issuance. ``crowded`` -- 51
issuances (2..52). Derived worlds hold one deliberate change each, made in
setup only. Each database is read in place, or copied when a test damages it.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import (
    API_ROOT,
    assert_contract_body,
    assert_error,
    call,
    file_state,
    isolated_copy,
    zero_row_schema,
)
from equity_api_fixtures import build_worlds as _build_worlds
from northstar_application.ports import (
    EquityCandleEvidenceUnavailableError,
    EquityReadStorageIntegrityCondition,
    EquityReadStorageIntegrityError,
)
from northstar_infrastructure.persistence import (
    SQLiteReadOnlyEquityCandleEvidenceSnapshotReader,
    SQLiteReadOnlyEquityRecommendationLifecycleReader,
)
from northstar_infrastructure.persistence import sqlite_equity_read_only as read_only

from northstar_api.equity.app import create_equity_app
from northstar_api.equity.runtime import build_equity_runtime

DAY = "2026-08-19"
_FORBIDDEN_KEYS = (
    "fill", "filled", "executed", "execution", "pnl", "profit", "win_rate", "return",
    "broker", "order", "recorded_at", "last_monitored", "monitored_at", "explanation",
    "rationale", "sql", "path", "traceback",
)  # fmt: skip


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _build_worlds(tmp_path_factory.mktemp("ei7e-e1-worlds"))


def _app(database: str | Path) -> Any:
    return create_equity_app(build_equity_runtime(Path(database)))


def _segment(identity: str) -> str:
    return base64.urlsafe_b64encode(identity.encode("utf-8")).decode("ascii").rstrip("=")


def _ids(worlds: dict[str, Any]) -> dict[str, str]:
    terminal, active, quiet = (row[0] for row in worlds["session"]["issuances"])
    return {"terminal": terminal, "active": active, "quiet": quiet}


def _keys(tree: Any) -> set[str]:
    if isinstance(tree, dict):
        return set(tree) | {k for value in tree.values() for k in _keys(value)}
    if isinstance(tree, list):
        return {k for item in tree for k in _keys(item)}
    return set()


def _ok(response: Any) -> dict[str, Any]:
    assert response.status == 200, (response.status, response.body)
    body = assert_contract_body(response)
    assert body.get("evidence_class", "SYNTHETIC") == "SYNTHETIC"
    keys = _keys(body)
    assert not [
        k for k in keys if any(word == k or k.startswith(word + "_") for word in _FORBIDDEN_KEYS)
    ]
    return body


def _damage_root_page(database: Path, table: str) -> None:
    """TEST-ONLY: overwrite one table's root b-tree page in a disposable copy."""
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        (root,) = connection.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
    with database.open("r+b") as handle:
        handle.seek((root - 1) * page_size)
        handle.write(b"\xa5" * page_size)


def _every_route(worlds: dict[str, Any]) -> list[tuple[str, str]]:
    ids, strategy = _ids(worlds), _segment(worlds["strategy"])
    return [
        ("/equity/health", ""),
        (f"/equity/sessions/NSE/{DAY}/recommendations", ""),
        (f"/equity/sessions/NSE/{DAY}/recorded-issuances", "watermark=4"),
        (f"/equity/recommendations/{ids['terminal']}", ""),
        (f"/equity/research/{strategy}/NSE/TCS/{DAY}", ""),
        (f"/equity/research/{strategy}/NSE/INFY/{DAY}", ""),
    ]


# ======================================================================
# Health: the P1/P2 probe through HTTP (EI7E-D02)
# ======================================================================


def test_h01_a_readable_database_is_readable_and_nothing_more(
    worlds: dict[str, Any], tmp_path: Path
) -> None:
    for database in (zero_row_schema(tmp_path / "empty" / "equity.sqlite3"),
                     Path(worlds["session"]["path"])):  # fmt: skip
        before = file_state(database)
        response = call(_app(database), "/equity/health")
        assert _ok(response) == {
            "contract_id": "northstar.equity-private-read/1",
            "status": "READABLE",
        }
        assert file_state(database) == before


def test_h02_unavailable_storage_is_retryable(worlds: dict[str, Any], tmp_path: Path) -> None:
    missing_table = zero_row_schema(tmp_path / "table" / "equity.sqlite3")
    with closing(sqlite3.connect(missing_table)) as connection:
        connection.execute("DROP TABLE equity_candle_journal")
        connection.commit()
    wal = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "wal")
    with closing(sqlite3.connect(wal)) as connection:
        assert connection.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    for database in (
        tmp_path / "missing" / "equity.sqlite3",
        missing_table,
        wal,
        Path(worlds["crash"]),  # a hot rollback journal: never recovered
    ):
        exists = database.exists()
        before = file_state(database) if exists else None
        assert_error(call(_app(database), "/equity/health"), "DEPENDENCY_UNAVAILABLE", 503, True)
        assert database.exists() is exists and (not exists or file_state(database) == before)


def test_h03_permanent_storage_failures_are_not_retryable(tmp_path: Path) -> None:
    corrupt = zero_row_schema(tmp_path / "corrupt" / "equity.sqlite3")
    data = corrupt.read_bytes()
    corrupt.write_bytes(data[:100] + b"\xa5" * (4096 - 100) + data[4096:])  # schema page
    foreign = tmp_path / "foreign" / "equity.sqlite3"
    foreign.parent.mkdir()
    foreign.write_bytes(b"not a database, plainly. " * 40)
    for database in (corrupt, foreign):
        before = file_state(database)
        response = call(_app(database), "/equity/health")
        assert_error(response, "PERSISTED_AUTHORITY_INVALID", 500, False)
        assert "sqlite" not in response.text.lower() and str(database) not in response.text
        assert file_state(database) == before


# ======================================================================
# Session discovery (EI7-CF1, EI7E-D06)
# ======================================================================


def test_s01_the_recorded_view_lists_by_recording_sequence_with_n_w_and_coverage(
    worlds: dict[str, Any],
) -> None:
    session = worlds["session"]
    body = _ok(call(_app(session["path"]), f"/equity/sessions/NSE/{DAY}/recorded-issuances"))
    assert (body["recording_position"], body["recording_watermark"]) == ("5", "5")
    assert body["declaration"] == {"status": "DECLARED", "complete_through": "2026-08-19T04:14:00Z"}
    assert [i["recording_sequence"] for i in body["items"]] == ["2", "3", "4"]
    assert [i["issuance_id"] for i in body["items"]] == [row[0] for row in session["issuances"]]
    assert [i["strategy"] for i in body["items"]] == [row[2] for row in session["issuances"]]
    assert all(i["covered_by_declaration"] is True for i in body["items"])
    for item in body["items"]:
        assert set(item) == {
            "issuance_id", "recording_sequence", "strategy", "listing", "trading_date",
            "issued_at", "issuance_kind", "actionable", "covered_by_declaration",
        }  # fmt: skip
        assert (item["issuance_kind"], item["actionable"]) == ("MODELED", False)
        assert item["listing"] == {"symbol": "TCS", "exchange_code": "NSE"}


def test_s02_the_declared_view_keeps_the_ei6a_issued_at_then_identity_order(
    worlds: dict[str, Any],
) -> None:
    app = _app(worlds["session"]["path"])
    declared = _ok(call(app, f"/equity/sessions/NSE/{DAY}/recommendations"))
    recorded = _ok(call(app, f"/equity/sessions/NSE/{DAY}/recorded-issuances"))
    ids = [i["issuance_id"] for i in declared["items"]]
    assert ids == sorted(ids)  # one issued_at instant: identity order
    assert ids != [i["issuance_id"] for i in recorded["items"]]  # the orders differ here
    assert {i["issuance_id"] for i in declared["items"]} == {
        i["issuance_id"] for i in recorded["items"]
    }
    assert not any("covered_by_declaration" in i or "lifecycle" in i for i in declared["items"])


def test_s03_recorded_before_the_covering_declaration_n07(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    recorded = _ok(call(app, f"/equity/sessions/NSE/{DAY}/recorded-issuances", "watermark=4"))
    declared = _ok(call(app, f"/equity/sessions/NSE/{DAY}/recommendations", "watermark=4"))
    for body in (recorded, declared):
        assert (body["recording_position"], body["recording_watermark"]) == ("5", "4")
        assert body["declaration"]["status"] == "DECLARED"
    assert [i["covered_by_declaration"] for i in recorded["items"]] == [False, False, False]
    assert declared["items"] == []  # recorded, but not yet covered


def test_s04_watermark_replay_is_exact_and_ahead_or_malformed_values_are_refused(
    worlds: dict[str, Any],
) -> None:
    app = _app(worlds["session"]["path"])
    path = f"/equity/sessions/NSE/{DAY}/recorded-issuances"
    sequences = {}
    for w in range(6):
        body = _ok(call(app, path, f"watermark={w}"))
        sequences[w] = [i["recording_sequence"] for i in body["items"]]
    assert sequences == {
        0: [],
        1: [],
        2: ["2"],
        3: ["2", "3"],
        4: ["2", "3", "4"],
        5: ["2", "3", "4"],
    }
    assert _ok(call(app, path, "watermark=0"))["declaration"] == {
        "status": "NONE",
        "complete_through": None,
    }
    for ahead in ("6", "9223372036854775807", "9223372036854775808", "1" + "0" * 400):
        assert_error(call(app, path, f"watermark={ahead}"), "WATERMARK_AHEAD", 409, False)
    for malformed in ("-1", "01", "1.0", "+1", "", "1e2"):
        assert_error(call(app, path, f"watermark={malformed}"), "UNSUPPORTED_SCOPE", 422, False)


def test_s05_an_undeclared_session_is_a_result_never_an_error(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    for route in ("recommendations", "recorded-issuances"):
        body = _ok(call(app, f"/equity/sessions/NSE/2026-08-20/{route}"))
        assert body["declaration"] == {"status": "NONE", "complete_through": None}
        assert (body["recording_position"], body["recording_watermark"], body["items"]) == (
            "5",
            "5",
            [],
        )


def test_s06_an_unsupported_exchange_is_unsupported_scope(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    assert_error(
        call(app, f"/equity/sessions/BSE/{DAY}/recommendations"), "UNSUPPORTED_SCOPE", 422, False
    )


def test_s07_fifty_succeed_and_fifty_one_refuse_both_views(worlds: dict[str, Any]) -> None:
    app = _app(worlds["crowded"])
    for route in ("recommendations", "recorded-issuances"):
        path = f"/equity/sessions/NSE/{DAY}/{route}"
        error = assert_error(call(app, path), "DISCOVERY_LIMIT_EXCEEDED", 409, False)
        assert "50" in error["message"]
    recorded = _ok(call(app, f"/equity/sessions/NSE/{DAY}/recorded-issuances", "watermark=51"))
    assert (recorded["recording_position"], recorded["recording_watermark"]) == ("52", "51")
    assert [i["recording_sequence"] for i in recorded["items"]] == [str(s) for s in range(2, 52)]


def test_s08_session_lists_make_no_lifecycle_read(
    worlds: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a V1 session list must not read a lifecycle (EI7E-D06)")

    monkeypatch.setattr(SQLiteReadOnlyEquityRecommendationLifecycleReader, "load_lifecycle", refuse)
    app = _app(worlds["session"]["path"])
    for route in ("recommendations", "recorded-issuances"):
        body = _ok(call(app, f"/equity/sessions/NSE/{DAY}/{route}"))
        assert "lifecycle" not in _keys(body)


# ======================================================================
# Verified detail (EI7-CF4, EI7-EC1)
# ======================================================================


def test_d01_the_terminal_detail_is_complete_and_exact(worlds: dict[str, Any]) -> None:
    ids, session = _ids(worlds), worlds["session"]
    body = _ok(call(_app(session["path"]), f"/equity/recommendations/{ids['terminal']}"))
    assert set(body) == {
        "contract_id", "evidence_class", "issuance", "subject", "timing", "levels", "sizing",
        "versions", "research_reference", "not_assessed", "provenance_limits", "lifecycle",
        "evidence",
    }  # fmt: skip
    assert body["issuance"]["issuance_id"] == ids["terminal"]
    assert body["issuance"]["recording_sequence"] == "2"
    assert (body["issuance"]["issuance_kind"], body["issuance"]["actionable"]) == ("MODELED", False)
    assert body["subject"] == {
        "strategy": worlds["strategy"],
        "listing": {"symbol": "TCS", "exchange_code": "NSE"},
        "trading_date": DAY,
        "direction": "LONG",
    }
    levels = body["levels"]
    assert levels["entry_zone"] == {"low": "252.25", "high": "253.5"}
    assert (levels["stop"], levels["target"], levels["currency"]) == ("249", "262.5", "INR")
    assert (levels["worst_entry"], levels["risk_per_share"], levels["reward_per_share"]) == (
        "253.5",
        "4.5",
        "9",
    )
    assert body["sizing"]["quantity"] == "493" and body["sizing"]["price_increment"] == "0.05"
    assert body["provenance_limits"] == {
        "policy_publication_established": False,
        "research_candidate_rehydrated": False,
    }
    lifecycle = body["lifecycle"]
    assert (lifecycle["state"], lifecycle["is_terminal"], lifecycle["outcome_class"]) == (
        "CLOSED_TARGET",
        True,
        "RESOLVED",
    )
    assert lifecycle["position"] == "3"
    assert [e["sequence"] for e in lifecycle["events"]] == ["1", "2", "3"]
    assert [e["kind"] for e in lifecycle["events"]] == [
        "ENTRY_WINDOW_OPENED",
        "ENTRY_ACTIVATED",
        "TARGET_REACHED",
    ]
    for instant in (body["timing"]["issued_at"], lifecycle["events"][0]["evaluated_at"]):
        assert instant.endswith("Z")
    panels = {p["snapshot_id"]: p for p in body["evidence"]}
    candidate = session["research_snapshots"][1]
    assert set(panels) == {candidate, *session["cited_terminal"]}
    assert panels[candidate]["roles"] == ["CANDIDATE"]
    for panel in panels.values():
        assert (panel["status"], panel["reason"]) == ("AVAILABLE", None)
        assert panel["snapshot"]["evidence_class"] == "SYNTHETIC"
        assert "observations" not in panel["snapshot"]  # no raw journal record


def test_d02_open_and_eventless_lifecycles(worlds: dict[str, Any]) -> None:
    ids, app = _ids(worlds), _app(worlds["session"]["path"])
    active = _ok(call(app, f"/equity/recommendations/{ids['active']}"))["lifecycle"]
    assert (active["state"], active["is_terminal"], active["outcome_class"]) == (
        "ACTIVE",
        False,
        None,
    )
    quiet = _ok(call(app, f"/equity/recommendations/{ids['quiet']}"))["lifecycle"]
    assert quiet == {
        "state": "RECORDED",
        "is_terminal": False,
        "outcome_class": None,
        "position": "0",
        "events": [],
    }


def test_d03_terminal_incomplete_evidence_n09(worlds: dict[str, Any]) -> None:
    body = _ok(
        call(_app(worlds["incomplete"]), f"/equity/recommendations/{worlds['base']['issuance_id']}")
    )
    lifecycle = body["lifecycle"]
    assert (lifecycle["state"], lifecycle["outcome_class"]) == ("INCOMPLETE_EVIDENCE", "UNRESOLVED")
    assert lifecycle["events"][-1]["kind"] == "EVIDENCE_INCOMPLETE"
    assert lifecycle["events"][-1]["deficiencies"]


def test_d04_unknown_and_malformed_identities(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    unknown = "eiris1-sha256:" + "0" * 64
    assert_error(call(app, f"/equity/recommendations/{unknown}"), "ISSUANCE_NOT_FOUND", 404, False)
    for malformed in ("lookup", "eiris1-sha256:XYZ", "eiris1-sha256:" + "A" * 64):
        assert_error(
            call(app, f"/equity/recommendations/{malformed}"), "UNSUPPORTED_SCOPE", 422, False
        )


def test_d05_missing_and_invalid_optional_evidence_degrade_only_their_panels(
    worlds: dict[str, Any],
) -> None:
    ids, cited = _ids(worlds), worlds["session"]["cited_terminal"]
    for world, snapshot, expected in (
        ("panel_missing", cited[0], ("UNAVAILABLE", "EVIDENCE_NOT_FOUND")),
        ("panel_invalid", cited[1], ("INVALID", "EVIDENCE_INVALID")),
    ):
        body = _ok(call(_app(worlds[world]), f"/equity/recommendations/{ids['terminal']}"))
        panel = next(p for p in body["evidence"] if p["snapshot_id"] == snapshot)
        assert (panel["status"], panel["reason"], panel["snapshot"]) == (*expected, None)
        assert body["lifecycle"]["state"] == "CLOSED_TARGET"  # required facts intact


def test_d06_a_snapshot_outage_is_a_panel_but_permanent_storage_fails_the_detail(
    worlds: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _ids(worlds)
    path = f"/equity/recommendations/{ids['terminal']}"

    def outage(self: object, snapshot_id: str) -> None:
        raise EquityCandleEvidenceUnavailableError("database is locked")

    monkeypatch.setattr(SQLiteReadOnlyEquityCandleEvidenceSnapshotReader, "get_snapshot", outage)
    body = _ok(call(_app(worlds["session"]["path"]), path))
    assert {(p["status"], p["reason"]) for p in body["evidence"]} == {
        ("UNAVAILABLE", "DEPENDENCY_UNAVAILABLE")
    }

    def permanent(self: object, snapshot_id: str) -> None:
        raise EquityReadStorageIntegrityError(EquityReadStorageIntegrityCondition.CORRUPT)

    monkeypatch.setattr(SQLiteReadOnlyEquityCandleEvidenceSnapshotReader, "get_snapshot", permanent)
    assert_error(
        call(_app(worlds["session"]["path"]), path), "PERSISTED_AUTHORITY_INVALID", 500, False
    )


def test_d07_a_non_synthetic_cited_snapshot_refuses_the_whole_detail_n14(
    worlds: dict[str, Any],
) -> None:
    response = call(
        _app(worlds["production_detail"]),
        f"/equity/recommendations/{worlds['base']['issuance_id']}",
    )
    assert_error(response, "EVIDENCE_CLASS_UNSUPPORTED", 409, False)
    assert "PRODUCTION" not in response.text


# ======================================================================
# Research (EI7-CF4, EI7-P3, EI7E-D07A)
# ======================================================================


def test_r01_issued_research_is_proposed_and_issued_with_the_decoded_identity(
    worlds: dict[str, Any],
) -> None:
    ids = _ids(worlds)
    segment = _segment(worlds["strategy"])
    body = _ok(call(_app(worlds["session"]["path"]), f"/equity/research/{segment}/NSE/TCS/{DAY}"))
    assert body["strategy"] == worlds["strategy"] != segment
    assert body["timeline"]["status"] == "STORED"
    assert [e["role"] for e in body["timeline"]["entries"]] == [
        "NO_SIGNAL",
        "CANDIDATE",
        "REPEAT_QUALIFYING",
    ]
    assert body["timeline"]["entries"][0]["reasons"] == ["NO_POST_OPENING_RANGE_INTERVAL"]
    assert body["generation"]["status"] == "PROPOSED"
    assert body["generation"]["not_queryable_reason"] is None
    assert body["issuance"] == {
        "status": "ISSUED",
        "issuance_id": ids["terminal"],
        "recording_sequence": "2",
        "issuance_kind": "MODELED",
        "actionable": False,
    }


def test_r02_unissued_and_unknown_research_are_data_states_never_errors(
    worlds: dict[str, Any],
) -> None:
    app = _app(worlds["session"]["path"])
    infy = _ok(call(app, f"/equity/research/{_segment(worlds['strategy'])}/NSE/INFY/{DAY}"))
    assert (infy["timeline"]["status"], infy["generation"]["status"]) == ("STORED", "NOT_QUERYABLE")
    assert infy["generation"] == {
        "status": "NOT_QUERYABLE",
        "not_queryable_reason": "NO_RECORDED_ISSUANCE",
        "generation_key": None,
    }
    assert infy["issuance"]["status"] == "NOT_RECORDED"
    unknown = _ok(call(app, f"/equity/research/{_segment('desk/unknown/v1')}/NSE/TCS/{DAY}"))
    assert unknown["strategy"] == "desk/unknown/v1"
    assert unknown["timeline"] == {"status": "UNKNOWN", "configuration": None, "entries": []}
    assert unknown["generation"]["not_queryable_reason"] == "NO_RESEARCH_TIMELINE"


def test_r03_a_non_synthetic_research_snapshot_refuses_before_any_outcome_n14(
    worlds: dict[str, Any],
) -> None:
    segment = _segment(worlds["strategy"])
    response = call(
        _app(worlds["production_research"]), f"/equity/research/{segment}/NSE/INFY/{DAY}"
    )
    assert_error(response, "EVIDENCE_CLASS_UNSUPPORTED", 409, False)
    assert "REJECTED" not in response.text


def test_r04_non_canonical_strategy_segments_are_refused(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    canonical = _segment(worlds["strategy"])
    for segment in (canonical + "=", _segment(" " + worlds["strategy"]), canonical[:-1] + "+"):
        response = call(app, f"/equity/research/{segment}/NSE/TCS/{DAY}")
        assert_error(response, "UNSUPPORTED_SCOPE", 422, False)
        assert segment not in response.text


# ======================================================================
# SI-A / SI-B through HTTP; transient outages; non-mutation
# ======================================================================


def test_p01_damaged_or_foreign_storage_is_permanent_on_every_route(
    worlds: dict[str, Any], tmp_path: Path
) -> None:
    damaged = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "damaged")
    _damage_root_page(damaged, "equity_recommendation_issuances")
    foreign = tmp_path / "foreign" / "session.sqlite3"
    foreign.parent.mkdir()
    foreign.write_bytes(b"\x00 definitely not sqlite " * 64)
    for database, routes in (
        (damaged, _every_route(worlds)[1:4]),  # each reads the damaged issuances page
        (foreign, _every_route(worlds)),
    ):
        before = file_state(database)
        for path, query in routes:
            response = call(_app(database), path, query)
            assert_error(response, "PERSISTED_AUTHORITY_INVALID", 500, False)
            assert "sqlite" not in response.text.lower() and str(tmp_path) not in response.text
        assert file_state(database) == before


def test_p02_missing_or_locked_storage_is_retryable_on_every_route(
    worlds: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for path, query in _every_route(worlds):
        response = call(_app(tmp_path / "absent" / "equity.sqlite3"), path, query)
        assert_error(response, "DEPENDENCY_UNAVAILABLE", 503, True)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(read_only, "READ_ONLY_BUSY_TIMEOUT_SECONDS", 0.05)
    locked = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "locked")
    holder = sqlite3.connect(locked, isolation_level=None)
    try:
        holder.execute("BEGIN EXCLUSIVE")
        for path, query in _every_route(worlds):
            assert_error(call(_app(locked), path, query), "DEPENDENCY_UNAVAILABLE", 503, True)
    finally:
        holder.execute("ROLLBACK")
        holder.close()


def test_p03_no_route_changes_the_database_or_creates_a_file_n17(
    worlds: dict[str, Any], tmp_path: Path
) -> None:
    database = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "sealed")
    before = file_state(database)
    app = _app(database)
    for path, query in _every_route(worlds):
        _ok(call(app, path, query))
    assert file_state(database) == before
    assert sorted(p.name for p in database.parent.iterdir()) == [database.name]


def test_p04_repeated_reads_at_one_watermark_are_identical_n21(worlds: dict[str, Any]) -> None:
    app = _app(worlds["session"]["path"])
    path = f"/equity/sessions/NSE/{DAY}/recorded-issuances"
    assert call(app, path, "watermark=3").body == call(app, path, "watermark=3").body


_FRESH = """
import asyncio, json, os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "tests"))
from equity_api_fixtures import call
from northstar_api.equity.app import create_equity_app_from_environment
app = create_equity_app_from_environment()
print(json.dumps([[path, query, call(app, path, query).body.decode()] for path, query
                  in json.loads(sys.argv[1])]))
"""


def test_x01_a_fresh_process_answers_identically_from_the_setting_alone_n20(
    worlds: dict[str, Any], tmp_path: Path
) -> None:
    database = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "fresh")
    routes = _every_route(worlds)
    here = [
        [path, query, call(_app(database), path, query).body.decode()] for path, query in routes
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith("NORTHSTAR_")}
    env["NORTHSTAR_EQUITY_SQLITE_PATH"] = str(database)
    before = file_state(database)
    completed = subprocess.run(  # the test's own interpreter, running fixed code only
        [sys.executable, "-c", _FRESH, json.dumps(routes)],
        cwd=API_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == here
    assert file_state(database) == before


def test_x02_the_worlds_were_built_outside_the_application(worlds: dict[str, Any]) -> None:
    """Fixture provenance: the builders ran in another interpreter, never in this process."""
    assert all(Path(p).exists() for p in (worlds["crowded"], worlds["incomplete"]))
    assert "tests.equity_read_only_fixtures" not in sys.modules
    assert "equity_read_only_fixtures" not in sys.modules
