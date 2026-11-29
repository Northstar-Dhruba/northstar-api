"""EI-7H H1: local integrated acceptance over real processes and real loopback HTTP.

The path under test (design section 27.9; register section 17.10):

    northstar-equity-operator (its own process) -> disposable SQLite
    -> northstar-equity-api (its own process, 127.0.0.1 only) -> HTTP

Worlds:

- the EI-7G journey database, built by the installed operator command (twice,
  in two processes) -- normal browsing and EI7-N22;
- the authorized disposable test-built worlds, for states the journey does not
  hold (EI7F-D13): E1's worlds (``equity_api_fixtures.build_worlds``) and T1's
  persisted REJECTED world (``equity_t1_fixtures.build_rejected_world``);
- two further test-built worlds from the same accepted Infrastructure chain: a
  live writer process that appends issuance, declaration and lifecycle authority
  between barrier-ordered E1 reads (EI7-N21), and the accepted Infrastructure
  N11 lifecycle construction (EI7-N11, ``LIFECYCLE_HISTORY_INVALID``).

Every E1 here is a separately started ``northstar-equity-api`` process whose only
Northstar setting is ``NORTHSTAR_EQUITY_SQLITE_PATH``; every request crosses the
operating system's TCP stack. The Web and the real browser are covered by the
structured checklist in ``tests/EI7H_H1_LOCAL_ACCEPTANCE.md``, not here: these
tests prove nothing about rendering, and nothing about Caddy, basic
authentication, read-only container mounts or deployment restart (D1, V1).
"""

from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import stat
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import CONTRACT_ID, build_worlds, isolated_copy, zero_row_schema
from equity_h1_fixtures import (
    READY_SECONDS,
    E1Server,
    build_lifecycle_invalid_world,
    clean_environment,
    e1_server,
    manifest,
    n21_writer,
    operator_build,
    start_e1,
    stop,
)
from equity_operator_fixtures import (
    FIRST_WRITES,
    LATER,
    REPEATS,
    ROW_COUNTS,
    SEGMENT,
    STRATEGY,
    B,
    Run,
    T,
    logical_state,
    row_counts,
)
from equity_t1_fixtures import build_rejected_world
from northstar_core.strategy import StrategyIdentity

from northstar_api.equity.codec import encode_strategy

DAY = "2026-08-19"
ISSUANCE_ID = "eiris1-sha256:450d39807bbc6075f5bf9803c97c9e9524aa5fd6946b33d1b571b7e208cdb2b7"
GENERATION_KEY = "eirk1-sha256:13e21b6eaace351e877fd85808bfc6bcfe06906409cd61f691a17bc593ef05e9"
POLICY_SET_FINGERPRINT = (
    "eirs1-sha256:a514c5c01af0e59f980945331c4f2cfa29330d091824c298cbea9e47fff5c9f8"
)
_FORBIDDEN_KEYS = (
    "fill", "filled", "executed", "execution", "pnl", "profit", "return", "returns", "broker",
    "order", "win_rate", "sharpe", "performance",
)  # fmt: skip


def _paths(issuance_id: str = ISSUANCE_ID) -> dict[str, str]:
    return {
        "health": "/equity/health",
        "declared": f"/equity/sessions/NSE/{DAY}/recommendations",
        "recorded": f"/equity/sessions/NSE/{DAY}/recorded-issuances",
        "detail": f"/equity/recommendations/{issuance_id}",
        "research": f"/equity/research/{SEGMENT}/NSE/TCS/{DAY}",
    }


def _keys(tree: Any) -> set[str]:
    if isinstance(tree, dict):
        return set(tree) | {k for value in tree.values() for k in _keys(value)}
    if isinstance(tree, list):
        return {k for item in tree for k in _keys(item)}
    return set()


def _ok(server: E1Server, path: str) -> dict[str, Any]:
    reply = server.get(path)
    assert reply.status == 200, (path, reply.status, reply.text)
    assert reply.headers.get("content-type", "").startswith("application/json")
    body = reply.json
    assert body["contract_id"] == CONTRACT_ID
    assert body.get("evidence_class", "SYNTHETIC") == "SYNTHETIC"
    bad = [k for k in _keys(body) if any(k == w or k.startswith(w + "_") for w in _FORBIDDEN_KEYS)]
    assert not bad, (path, bad)
    return body  # type: ignore[no-any-return]


def _error(server: E1Server, path: str, code: str, status: int, retryable: bool) -> dict[str, Any]:
    reply = server.get(path)
    assert reply.status == status, (path, reply.status, reply.text)
    body = reply.json
    assert body["contract_id"] == CONTRACT_ID
    assert (body["error"]["code"], body["error"]["retryable"]) == (code, retryable), body
    lowered = reply.text.lower()
    assert "sqlite" not in lowered and "traceback" not in lowered
    return body["error"]  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# Worlds (each built by an accepted writer, in another process)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def journey(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The installed operator builds the journey, then an independent process rebuilds it."""
    directory = tmp_path_factory.mktemp("ei7h-journey")
    database = directory / "journey.sqlite3"
    first = operator_build(database)
    after_first = logical_state(database)
    second = operator_build(database)
    return {
        "database": database,
        "logs": tmp_path_factory.mktemp("ei7h-logs"),
        "first": Run(first.code, first.out, first.err),
        "second": Run(second.code, second.out, second.err),
        "after_first": after_first,
        "after_second": logical_state(database),
    }


@pytest.fixture(scope="module")
def served(journey: dict[str, Any]) -> Any:
    """One real E1 process over the journey database, for the module."""
    before = manifest(journey["database"].parent)
    with e1_server(journey["logs"], journey["database"]) as server:
        yield server
    assert manifest(journey["database"].parent) == before  # startup to shutdown: no byte


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return build_worlds(tmp_path_factory.mktemp("ei7h-e1-worlds"))


@pytest.fixture(scope="module")
def rejected(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return build_rejected_world(tmp_path_factory.mktemp("ei7h-t1"))


# ---------------------------------------------------------------------------
# P -- processes and runtime
# ---------------------------------------------------------------------------


def test_h1_p01_the_operator_process_builds_and_an_independent_process_adds_nothing(
    journey: dict[str, Any],
) -> None:
    """EI7-N22: an explicit CLI builds the journey; a rerun in another process adds nothing."""
    first, second = journey["first"], journey["second"]
    assert (first.code, first.err) == (0, ""), first.err
    assert first.outcomes() == FIRST_WRITES
    assert "result: BUILT (stages recording new facts: 1,2,3,4,5,6,7,8,9)" in first.out
    assert "SYNTHETIC evidence; MODELED issuance (not an order or fill)" in first.out
    assert (second.code, second.err) == (0, ""), second.err
    assert second.outcomes() == REPEATS
    assert "result: ALREADY_BUILT (no stage recorded anything new)" in second.out
    assert journey["after_second"] == journey["after_first"]  # every row of every table
    assert row_counts(journey["database"]) == ROW_COUNTS
    assert sorted(p.name for p in journey["database"].parent.iterdir()) == [
        "journey.sqlite3", "journey.sqlite3.equity-operator.lock",
    ]  # fmt: skip
    facts = first.facts()
    assert (facts["issuance_id"], facts["generation_key"]) == (ISSUANCE_ID, GENERATION_KEY)
    assert second.facts()["issuance_id"] == ISSUANCE_ID


def test_h1_p02_e1_runs_as_its_own_loopback_process_over_the_built_database(
    served: E1Server,
) -> None:
    assert served.process.poll() is None
    assert f"Uvicorn running on http://127.0.0.1:{served.port}" in served.log_text()
    assert _ok(served, "/equity/health") == {"contract_id": CONTRACT_ID, "status": "READABLE"}
    address = socket.gethostbyname(socket.gethostname())
    if not address.startswith("127."):  # the same port on a non-loopback address is closed
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(2.0)
            assert probe.connect_ex((address, served.port)) != 0


def test_h1_p03_every_get_family_answers_the_journey_exactly(served: E1Server) -> None:
    paths = _paths()
    recorded, declared = _ok(served, paths["recorded"]), _ok(served, paths["declared"])
    for body in (recorded, declared):
        assert (body["recording_position"], body["recording_watermark"]) == ("3", "3")
        assert body["declaration"] == {"status": "DECLARED", "complete_through": LATER}
        assert body["authority_reference"] == "northstar.equity-recommendation-issuance-authority/1"
    (item,) = recorded["items"]
    assert item == {
        "issuance_id": ISSUANCE_ID,
        "recording_sequence": "2",
        "strategy": STRATEGY,
        "listing": {"symbol": "TCS", "exchange_code": "NSE"},
        "trading_date": DAY,
        "issued_at": T,
        "issuance_kind": "MODELED",
        "actionable": False,
        "covered_by_declaration": True,
    }
    assert declared["items"] == [{k: v for k, v in item.items() if k != "covered_by_declaration"}]
    detail = _ok(served, paths["detail"])
    assert detail["issuance"]["issuance_id"] == ISSUANCE_ID
    assert detail["issuance"]["generation_key"] == GENERATION_KEY
    assert (detail["issuance"]["issuance_kind"], detail["issuance"]["actionable"]) == (
        "MODELED",
        False,
    )
    assert detail["subject"] == {
        "strategy": STRATEGY,
        "listing": {"symbol": "TCS", "exchange_code": "NSE"},
        "trading_date": DAY,
        "direction": "LONG",
    }
    assert detail["timing"] == {
        "decision_as_of": "2026-08-19T04:11:00Z",
        "issued_at": T,
        "eligible_from": "2026-08-19T04:15:00Z",
        "latest_entry_bar_opens_at": "2026-08-19T05:15:00Z",
        "modeled_exit_at": "2026-08-19T08:30:00Z",
        "timing_policy_version": "synthetic-ei7g-timing/1",
    }
    levels = detail["levels"]
    assert (levels["entry_zone"], levels["stop"], levels["target"]) == (
        {"low": "252.25", "high": "253.5"},
        "249",
        "262.5",
    )
    assert (levels["worst_entry"], levels["risk_per_share"], levels["reward_per_share"]) == (
        "253.5",
        "4.5",
        "9",
    )
    assert detail["sizing"]["quantity"] == "493" and detail["sizing"]["risk_budget"] == "2500"
    versions = detail["versions"]
    assert versions["policy_set_fingerprint"] == POLICY_SET_FINGERPRINT
    assert versions["listing_eligibility_version"] == "synthetic-ei7g-eligibility/1"
    assert versions["evaluator_version"] == "northstar.equity-recommendation-evaluator/2"
    lifecycle = detail["lifecycle"]
    assert (lifecycle["state"], lifecycle["is_terminal"], lifecycle["position"]) == (
        "ACTIVE",
        False,
        "2",
    )
    assert [(e["kind"], e["evaluated_at"]) for e in lifecycle["events"]] == [
        ("ENTRY_WINDOW_OPENED", "2026-08-19T04:16:00Z"),
        ("ENTRY_ACTIVATED", "2026-08-19T04:21:00Z"),
    ]
    research = _ok(served, paths["research"])
    assert research["strategy"] == STRATEGY  # the decoded identity, never the segment
    entries = research["timeline"]["entries"]
    assert [(e["role"], e["outcome"]) for e in entries] == [
        ("NO_SIGNAL", "NO_SIGNAL"),
        ("CANDIDATE", "LONG_CANDIDATE"),
        ("REPEAT_QUALIFYING", "LONG_CANDIDATE"),
    ]
    assert entries[0]["reasons"] == ["NO_POST_OPENING_RANGE_INTERVAL"]  # EI7-N01
    assert research["generation"]["status"] == "PROPOSED"
    assert research["generation"]["generation_key"] == GENERATION_KEY
    assert research["issuance"]["issuance_id"] == ISSUANCE_ID


def test_h1_j01_identities_agree_across_endpoints_and_with_the_operator(
    served: E1Server, journey: dict[str, Any]
) -> None:
    facts = journey["first"].facts()
    paths = _paths()
    detail, research = _ok(served, paths["detail"]), _ok(served, paths["research"])
    candidate = next(e for e in research["timeline"]["entries"] if e["role"] == "CANDIDATE")
    assert candidate["entry_fingerprint"] == facts["candidate_entry_fingerprint"]
    assert candidate["snapshot_id"] == facts["candidate_snapshot"]
    assert candidate["decision_instant"] == detail["timing"]["decision_as_of"]
    assert detail["issuance"]["proposal_fingerprint"] == facts["proposal_fingerprint"]
    assert detail["issuance"]["assessment_fingerprint"] == facts["assessment_fingerprint"]
    assert detail["versions"]["policy_set_fingerprint"] == facts["policy_set_fingerprint"]
    cited = {e["evidence"]["snapshot_id"] for e in detail["lifecycle"]["events"]}
    assert cited <= {v for k, v in facts.items() if k.startswith("snapshot ")}
    assert {p["snapshot_id"] for p in detail["evidence"]} >= cited
    assert all(p["status"] == "AVAILABLE" for p in detail["evidence"])


def test_h1_j02_historical_watermarks_over_the_journey_keep_n_and_w_distinct(
    served: E1Server,
) -> None:
    """EI7-N07, N15: before the covering declaration the issuance is recorded, not declared."""
    recorded, declared = _paths()["recorded"], _paths()["declared"]
    expected = {
        0: ("NONE", None, [], []),
        1: ("DECLARED", B, [], []),
        2: ("DECLARED", B, [("2", False)], []),
        3: ("DECLARED", LATER, [("2", True)], [ISSUANCE_ID]),
    }
    for w, (status, through, rows, listed) in expected.items():
        r = _ok(served, f"{recorded}?watermark={w}")
        d = _ok(served, f"{declared}?watermark={w}")
        for body in (r, d):
            assert (body["recording_position"], body["recording_watermark"]) == ("3", str(w))
            assert body["declaration"] == {"status": status, "complete_through": through}
        assert [(i["recording_sequence"], i["covered_by_declaration"]) for i in r["items"]] == rows
        assert [i["issuance_id"] for i in d["items"]] == listed
        assert _ok(served, f"{recorded}?watermark={w}") == r  # repeatable at one W (N21)
    for ahead in ("4", "9223372036854775808"):
        _error(served, f"{recorded}?watermark={ahead}", "WATERMARK_AHEAD", 409, False)
    for malformed in ("-1", "01", "1.0", "x"):
        _error(served, f"{declared}?watermark={malformed}", "UNSUPPORTED_SCOPE", 422, False)


def test_h1_j03_the_operator_refuses_the_database_a_configured_e1_serves(
    served: E1Server, journey: dict[str, Any]
) -> None:
    """The protection is exercised as configured, never disabled (EI7-CF7-2)."""
    database = journey["database"]
    before = manifest(database.parent)
    refused = operator_build(
        database, environ=clean_environment(NORTHSTAR_EQUITY_SQLITE_PATH=str(database))
    )
    assert refused.code == 3 and refused.out == ""
    assert "database refused (OPERATIONAL_DATABASE)" in refused.err
    assert manifest(database.parent) == before
    assert _ok(served, "/equity/health")["status"] == "READABLE"


def test_h1_p04_a_fresh_e1_process_answers_byte_identically(
    served: E1Server, journey: dict[str, Any]
) -> None:
    """EI7-N20: a restarted E1 returns the same identities, events, order and bytes."""
    routes = [*_paths().values(), f"{_paths()['recorded']}?watermark=2"]
    here = {route: served.get(route).body for route in routes}
    before = manifest(journey["database"].parent)
    with e1_server(journey["logs"], journey["database"]) as fresh:
        assert fresh.port != served.port and fresh.process.pid != served.process.pid
        assert {route: fresh.get(route).body for route in routes} == here
    assert manifest(journey["database"].parent) == before


def test_h1_p05_startup_failure_is_bounded_and_the_unconfigured_runtime_is_explicit(
    tmp_path: Path,
) -> None:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    try:
        port = holder.getsockname()[1]
        process = start_e1(tmp_path / "logs", None, port)
        try:
            process.wait(READY_SECONDS)
        finally:
            stop(process)
        assert process.returncode != 0
    finally:
        holder.close()
    with e1_server(tmp_path / "logs", None) as unconfigured:
        for path in _paths().values():
            _error(unconfigured, path, "EQUITY_NOT_CONFIGURED", 503, False)
    assert sorted(p.suffix for p in (tmp_path / "logs").iterdir()) == [".log", ".log"]


# ---------------------------------------------------------------------------
# R -- read-only and negative behaviour
# ---------------------------------------------------------------------------


def test_h1_r01_reads_change_no_byte_and_create_no_file(
    served: E1Server, journey: dict[str, Any]
) -> None:
    """EI7-N17 locally: GETs over the built database change no byte and leave no sidecar."""
    database = journey["database"]
    before = manifest(database.parent)
    for _ in range(3):
        for path in _paths().values():
            assert served.get(path).status == 200
    assert manifest(database.parent) == before
    assert logical_state(database) == journey["after_first"]


def test_h1_r02_e1_serves_a_read_only_file(tmp_path: Path, journey: dict[str, Any]) -> None:
    database = isolated_copy(journey["database"], tmp_path / "readonly")
    os.chmod(database, stat.S_IREAD)
    try:
        before = manifest(database.parent)
        with e1_server(tmp_path / "logs", database) as server:
            for path in _paths().values():
                _ok(server, path)
        assert manifest(database.parent) == before
    finally:
        os.chmod(database, stat.S_IREAD | stat.S_IWRITE)


def test_h1_r03_storage_failures_are_classified_and_never_repaired(
    tmp_path: Path, worlds: dict[str, Any]
) -> None:
    """EI7-N11, N12 over real processes: retryable outages, permanent damage, nothing written."""
    missing_table = zero_row_schema(tmp_path / "table" / "equity.sqlite3")
    with closing(sqlite3.connect(missing_table)) as connection:
        connection.execute("DROP TABLE equity_candle_journal")
        connection.commit()
    wal = isolated_copy(Path(worlds["session"]["path"]), tmp_path / "wal")
    with closing(sqlite3.connect(wal)) as connection:
        assert connection.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    crash = tmp_path / "crash"
    shutil.copytree(Path(worlds["crash"]).parent, crash)
    foreign = tmp_path / "foreign" / "equity.sqlite3"
    foreign.parent.mkdir()
    foreign.write_bytes(b"not a database, plainly. " * 40)
    every = list(_paths().values())
    # Every route for an absent or foreign file (E1 p01, p02); the health probe for the
    # storage conditions only it inspects (E1 h02).
    cases = (
        (tmp_path / "missing" / "equity.sqlite3", "DEPENDENCY_UNAVAILABLE", 503, True, every),
        (missing_table, "DEPENDENCY_UNAVAILABLE", 503, True, every[:1]),
        (wal, "DEPENDENCY_UNAVAILABLE", 503, True, every[:1]),
        (crash / Path(worlds["crash"]).name, "DEPENDENCY_UNAVAILABLE", 503, True, every[:1]),
        (foreign, "PERSISTED_AUTHORITY_INVALID", 500, False, every),
    )
    for database, code, status, retryable, paths in cases:
        directory = database.parent
        before = manifest(directory) if directory.exists() else None
        with e1_server(tmp_path / "logs", database) as server:
            for path in paths:
                _error(server, path, code, status, retryable)
        if before is None:
            assert not directory.exists()
        else:
            assert manifest(directory) == before, database


def test_h1_r04_unsupported_scope_and_unknown_identities(served: E1Server) -> None:
    """EI7-N05, N13 over HTTP: typed not-found and unsupported scope, nothing invented."""
    _error(served, "/equity/recommendations/eiris1-sha256:" + "0" * 64, "ISSUANCE_NOT_FOUND", 404,
           False)  # fmt: skip
    for malformed in ("lookup", "eiris1-sha256:XYZ"):
        _error(served, f"/equity/recommendations/{malformed}", "UNSUPPORTED_SCOPE", 422, False)
    _error(served, f"/equity/sessions/BSE/{DAY}/recommendations", "UNSUPPORTED_SCOPE", 422, False)
    for segment in (SEGMENT + "=", SEGMENT[:-1] + "+"):
        _error(served, f"/equity/research/{segment}/NSE/TCS/{DAY}", "UNSUPPORTED_SCOPE", 422, False)
    # A lowercase manual lookup reaches E1 and is refused under its contract (the D1
    # gateway's own treatment of lowercase is a separate deployment item).
    _error(served, f"/equity/research/{SEGMENT}/NSE/tcs/{DAY}", "UNSUPPORTED_SCOPE", 422, False)
    undeclared = _ok(served, "/equity/sessions/NSE/2026-08-20/recommendations")
    assert undeclared["declaration"] == {"status": "NONE", "complete_through": None}
    assert undeclared["items"] == []  # an undeclared session is a result, never "closed"


def test_h1_r05_session_world_coverage_watermarks_and_discovery_bound(
    tmp_path: Path, worlds: dict[str, Any]
) -> None:
    """EI7-N07, N15, N16 on the test-built session and crowded worlds."""
    with e1_server(tmp_path / "logs", Path(worlds["session"]["path"])) as server:
        recorded = _ok(server, f"/equity/sessions/NSE/{DAY}/recorded-issuances?watermark=4")
        declared = _ok(server, f"/equity/sessions/NSE/{DAY}/recommendations?watermark=4")
        assert (recorded["recording_position"], recorded["recording_watermark"]) == ("5", "4")
        assert [i["covered_by_declaration"] for i in recorded["items"]] == [False, False, False]
        assert declared["items"] == []
        current = _ok(server, f"/equity/sessions/NSE/{DAY}/recommendations")
        assert [i["issuance_id"] for i in current["items"]] == sorted(
            (i["issuance_id"] for i in current["items"]),
            key=lambda x: (next(r["issued_at"] for r in current["items"]
                                if r["issuance_id"] == x), x),
        )  # fmt: skip
    with e1_server(tmp_path / "logs", Path(worlds["crowded"])) as crowded:
        for route in ("recommendations", "recorded-issuances"):
            error = _error(crowded, f"/equity/sessions/NSE/{DAY}/{route}",
                           "DISCOVERY_LIMIT_EXCEEDED", 409, False)  # fmt: skip
            assert "50" in error["message"]
        bounded = _ok(crowded, f"/equity/sessions/NSE/{DAY}/recorded-issuances?watermark=51")
        assert len(bounded["items"]) == 50


def test_h1_r06_rejected_unknown_and_no_signal_stay_distinct(
    tmp_path: Path, rejected: dict[str, Any]
) -> None:
    """EI7-N02, N04: persisted REJECTED is a stored outcome; UNKNOWN is the absence of one."""
    segment = encode_strategy(StrategyIdentity(rejected["strategy"]))
    base = f"/equity/research/{segment}/NSE/M&M/{rejected['day']}"
    database = Path(rejected["database"])
    before = manifest(database.parent)
    with e1_server(tmp_path / "logs", database) as server:
        body = _ok(server, base)
        entries = body["timeline"]["entries"]
        assert [(e["role"], e["outcome"]) for e in entries] == [("REJECTED", "REJECTED")] * 2
        assert [e["reasons"] for e in entries] == [
            ["UNFINALIZED_CANDLE", "MISSING_CANDLE"], ["MISSING_CANDLE"],
        ]  # fmt: skip
        assert body["generation"] == {
            "status": "NOT_QUERYABLE",
            "not_queryable_reason": "NO_CANDIDATE_ENTRY",
            "generation_key": None,
        }
        assert body["issuance"]["status"] == "NOT_RECORDED"
        unknown_segment = encode_strategy(StrategyIdentity("desk/unknown/v1"))
        unknown = server.get(f"/equity/research/{unknown_segment}/NSE/M&M/{rejected['day']}")
        assert unknown.status == 200 and "REJECTED" not in unknown.text
        assert unknown.json["timeline"] == {"status": "UNKNOWN", "configuration": None,
                                            "entries": []}  # fmt: skip
        assert unknown.json["generation"]["not_queryable_reason"] == "NO_RESEARCH_TIMELINE"
        session = _ok(server, f"/equity/sessions/NSE/{rejected['day']}/recorded-issuances")
        assert session["items"] == []  # no fabricated recommendation
    assert manifest(database.parent) == before


def test_h1_r07_lifecycle_and_evidence_states_over_real_processes(
    tmp_path: Path, worlds: dict[str, Any]
) -> None:
    """EI7-N06, N08, N09, N10, N11, N14 on the test-built worlds."""
    terminal, active, quiet = (row[0] for row in worlds["session"]["issuances"])
    cited = worlds["session"]["cited_terminal"]
    logs = tmp_path / "logs"
    with e1_server(logs, Path(worlds["session"]["path"])) as server:
        closed = _ok(server, f"/equity/recommendations/{terminal}")["lifecycle"]
        assert (closed["state"], closed["is_terminal"]) == ("CLOSED_TARGET", True)
        assert _ok(server, f"/equity/recommendations/{active}")["lifecycle"]["state"] == "ACTIVE"
        assert _ok(server, f"/equity/recommendations/{quiet}")["lifecycle"] == {
            "state": "RECORDED", "is_terminal": False, "outcome_class": None, "position": "0",
            "events": [],
        }  # fmt: skip
    base_id = worlds["base"]["issuance_id"]
    with e1_server(logs, Path(worlds["incomplete"])) as server:
        lifecycle = _ok(server, f"/equity/recommendations/{base_id}")["lifecycle"]
        assert (lifecycle["state"], lifecycle["outcome_class"]) == (
            "INCOMPLETE_EVIDENCE", "UNRESOLVED",
        )  # fmt: skip
        assert lifecycle["events"][-1]["deficiencies"]
    for world, snapshot, expected in (
        ("panel_missing", cited[0], ("UNAVAILABLE", "EVIDENCE_NOT_FOUND")),
        ("panel_invalid", cited[1], ("INVALID", "EVIDENCE_INVALID")),
    ):
        with e1_server(logs, Path(worlds[world])) as server:
            body = _ok(server, f"/equity/recommendations/{terminal}")
            panel = next(p for p in body["evidence"] if p["snapshot_id"] == snapshot)
            assert (panel["status"], panel["reason"]) == expected
            assert body["lifecycle"]["state"] == "CLOSED_TARGET"  # the timeline stays visible
    with e1_server(logs, Path(worlds["production_detail"])) as server:
        reply = server.get(f"/equity/recommendations/{base_id}")
        assert reply.status == 409 and reply.json["error"]["code"] == "EVIDENCE_CLASS_UNSUPPORTED"
        assert "PRODUCTION" not in reply.text
    strategy = encode_strategy(StrategyIdentity(worlds["strategy"]))
    with e1_server(logs, Path(worlds["production_research"])) as server:
        _error(server, f"/equity/research/{strategy}/NSE/INFY/{DAY}",
               "EVIDENCE_CLASS_UNSUPPORTED", 409, False)  # fmt: skip


def test_h1_r08_no_write_method_no_documentation_and_no_futures_route_on_e1(
    served: E1Server, journey: dict[str, Any]
) -> None:
    """EI7-N17, N18 (local part), N23: GET only; nothing else is served; nothing changes."""
    before = manifest(journey["database"].parent)
    for path in _paths().values():
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert served.get(path, method).status == 405, (method, path)
    for path in ("/docs", "/redoc", "/openapi.json", "/analyze", "/futures/dashboard", "/health"):
        assert served.get(path).status == 404, path
    assert manifest(journey["database"].parent) == before


def _without_position(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != "recording_position"}


def test_h1_n21_a_live_writer_appends_and_every_earlier_watermark_keeps_its_prefix(
    tmp_path: Path,
) -> None:
    """EI7-N21 over real processes: prefix stability across a live writer, not atomicity.

    One writer process (the accepted Infrastructure chain) and one E1 process share
    a disposable file. The writer commits a step only when the test releases it,
    so every observation is ordered by an explicit barrier, never by timing; E1 is
    never restarted between steps and opens one read per request.
    """
    database = tmp_path / "n21" / "n21.sqlite3"
    logs = tmp_path / "logs"
    with n21_writer(logs, database) as writer:
        tcs = writer.expect("BUILT")["issuance_id"]
        paths = _paths(tcs)
        recorded, declared, detail = paths["recorded"], paths["declared"], paths["detail"]
        with e1_server(logs, database) as server:
            # 1. N = W = 2: TCS recorded under the declaration through b, not covered; ACTIVE.
            written = manifest(database.parent)
            first = {path: _ok(server, path) for path in (recorded, declared)}
            for body in first.values():
                assert (body["recording_position"], body["recording_watermark"]) == ("2", "2")
            assert [(i["issuance_id"], i["recording_sequence"], i["covered_by_declaration"])
                    for i in first[recorded]["items"]] == [(tcs, "2", False)]  # fmt: skip
            assert first[declared]["items"] == []
            listed = _ok(server, detail)["lifecycle"]  # read after the list, as the Web does
            assert listed["state"] == "ACTIVE" and listed["events"]
            assert manifest(database.parent) == written  # E1 wrote nothing
            assert writer.process.poll() is None  # the writer is live throughout

            # 2. The writer records a second issuance through the real issuer.
            writer.send("ISSUE")
            issued = writer.expect("ISSUED")
            assert issued["recording_sequence"] == 3
            written = manifest(database.parent)
            second = _ok(server, recorded)
            assert (second["recording_position"], second["recording_watermark"]) == ("3", "3")
            assert [(i["issuance_id"], i["recording_sequence"]) for i in second["items"]] == [
                (tcs, "2"), (issued["issuance_id"], "3"),
            ]  # fmt: skip
            assert second["items"][0] == first[recorded]["items"][0]  # the prefix row as before
            for path, body in first.items():  # W = 2 answers as before; only N has moved
                again = _ok(server, f"{path}?watermark=2")
                assert again["recording_position"] == "3"
                assert _without_position(again) == _without_position(body)
            assert manifest(database.parent) == written

            # 3. The writer declares through 09:44 (sequence 4) and appends TCS's target event.
            writer.send("DECLARE_AND_APPEND")
            appended = writer.expect("APPENDED")
            assert (appended["declaration_sequence"], appended["state"]) == (4, "CLOSED_TARGET")
            written = manifest(database.parent)
            third = {path: _ok(server, path) for path in (recorded, declared)}
            for body in third.values():
                assert (body["recording_position"], body["recording_watermark"]) == ("4", "4")
            assert [(i["recording_sequence"], i["covered_by_declaration"])
                    for i in third[recorded]["items"]] == [("2", True), ("3", True)]  # fmt: skip
            assert sorted(i["issuance_id"] for i in third[declared]["items"]) == sorted(
                [tcs, issued["issuance_id"]]
            )
            for w, earlier in (("2", first), ("3", {recorded: second})):
                for path, body in earlier.items():
                    again = _ok(server, f"{path}?watermark={w}")
                    assert again["recording_position"] == "4"
                    assert _without_position(again) == _without_position(body), (path, w)
            # A list read earlier and a detail read now differ by the appended event only.
            now = _ok(server, detail)["lifecycle"]
            assert now["events"][: len(listed["events"])] == listed["events"]
            assert len(now["events"]) == len(listed["events"]) + 1
            assert (now["state"], now["is_terminal"]) == ("CLOSED_TARGET", True)
            assert manifest(database.parent) == written
            settled = [(p, server.get(p).body) for p in (
                recorded, declared, f"{recorded}?watermark=2", f"{declared}?watermark=3", detail,
            )]  # fmt: skip
    # 4. After the writer has exited, a fresh E1 process gives the same bytes (N20 with N21).
    with e1_server(logs, database) as fresh:
        for path, body in settled:
            assert fresh.get(path).body == body, path
    assert manifest(database.parent) == written


def test_h1_n11_an_invalid_lifecycle_history_fails_the_detail_closed_and_is_never_repaired(
    tmp_path: Path,
) -> None:
    """EI7-N11, LIFECYCLE_HISTORY_INVALID, over a real E1 process.

    The world is the accepted Infrastructure N11 lifecycle construction (one stored
    lifecycle event of the terminal issuance no longer replays). The detail fails
    whole and closed, repeatably; nothing of the lifecycle is presented; other
    issuances and the lists (which read no lifecycle, EI7E-D06) are unaffected;
    the file is never repaired.
    """
    database = tmp_path / "n11" / "n11.sqlite3"
    ids = build_lifecycle_invalid_world(database)
    before = manifest(database.parent)
    invalid = f"/equity/recommendations/{ids['terminal']}"
    strategy = encode_strategy(StrategyIdentity(ids["strategy"]))
    with e1_server(tmp_path / "logs", database) as server:
        replies = [server.get(invalid) for _ in range(3)]
        assert len({(r.status, r.body) for r in replies}) == 1  # stable across reads
        error = _error(server, invalid, "LIFECYCLE_HISTORY_INVALID", 500, False)
        assert set(replies[0].json) == {"contract_id", "error"}  # no partial detail
        assert not {"lifecycle", "issuance", "events", "state"} & _keys(replies[0].json)
        assert ids["terminal"] not in replies[0].text and error["code"] in replies[0].text
        assert _ok(server, f"/equity/recommendations/{ids['active']}")["lifecycle"]["state"] == (
            "ACTIVE"
        )
        for path in (_paths()["recorded"], _paths()["declared"]):
            items = _ok(server, path)["items"]
            assert ids["terminal"] in {i["issuance_id"] for i in items}
            assert not {"lifecycle", "state"} & _keys(items)
        research = _ok(server, f"/equity/research/{strategy}/NSE/TCS/{DAY}")
        assert research["timeline"]["status"] == "STORED"
    assert manifest(database.parent) == before  # nothing repaired, nothing written


def test_h1_r09_no_test_process_outlives_its_test(tmp_path: Path, journey: dict[str, Any]) -> None:
    with e1_server(tmp_path / "logs", journey["database"]) as server:
        process, port = server.process, server.port
    assert process.poll() is not None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                break
        time.sleep(0.1)
    else:
        raise AssertionError(f"port {port} still accepts connections after shutdown")
