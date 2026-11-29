"""EI-7G G2 SJ: the fixed synthetic journey, built by the operator through accepted writers.

Every database is a disposable file under pytest's temporary directory. The
journey is built by the production command (``northstar_api.equity_operator``);
these tests read the result back through the accepted read-only Infrastructure
readers and through the real E1 read application (in-process ASGI). The running
E1 process and the browser belong to EI-7H.

SJ evidence for EI7-N22 at the implementation layer; EI7-N22 is not accepted here.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import file_state, isolated_copy
from equity_operator_fixtures import (
    DAY,
    FIRST_WRITES,
    LATER,
    MONITORING,
    REPEATS,
    ROW_COUNTS,
    STRATEGY,
    B,
    T,
    build,
    e1_bodies,
    logical_state,
    row_counts,
    siblings,
)
from northstar_application.application_services import (
    EquityRecommendationGenerationVerifier,
    VerifyStoredEquityRecommendationGenerationUseCase,
)
from northstar_core.strategy import StrategyIdentity
from northstar_infrastructure.market_data import SyntheticListingEligibilitySource
from northstar_infrastructure.persistence import (
    SQLiteReadOnlyEquityCandleEvidenceSnapshotReader,
    SQLiteReadOnlyEquityIntradayResearchTimelineReader,
    SQLiteReadOnlyEquityRecommendationGenerationReader,
    SQLiteReadOnlyEquityRecommendationIssuanceReader,
    SQLiteReadOnlyEquityRecommendationLifecycleReader,
)

from northstar_api.equity_operator import world as W
from northstar_api.equity_operator.journey import JourneyStageError, SyntheticJourney

ISSUANCE_ID = "eiris1-sha256:450d39807bbc6075f5bf9803c97c9e9524aa5fd6946b33d1b571b7e208cdb2b7"
GENERATION_KEY = "eirk1-sha256:13e21b6eaace351e877fd85808bfc6bcfe06906409cd61f691a17bc593ef05e9"


def _refuse_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any connection attempt while a journey is built (E1 reads are not wrapped: the
    Windows asyncio loop of the in-process client uses a loopback socket pair)."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the synthetic journey must not open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    _refuse_network(monkeypatch)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One journey built by the command in this process, then rebuilt."""
    directory = tmp_path_factory.mktemp("ei7g-sj")
    database = directory / "journey.sqlite3"
    with pytest.MonkeyPatch.context() as patch:
        _refuse_network(patch)
        first = build(database)
        after_first = logical_state(database)
        second = build(database)
    return {
        "database": database,
        "first": first,
        "second": second,
        "after_first": after_first,
        "after_second": logical_state(database),
    }


def _readers(database: Path) -> dict[str, Any]:
    return {
        "issuances": SQLiteReadOnlyEquityRecommendationIssuanceReader(database),
        "generations": SQLiteReadOnlyEquityRecommendationGenerationReader(database),
        "timelines": SQLiteReadOnlyEquityIntradayResearchTimelineReader(database),
        "snapshots": SQLiteReadOnlyEquityCandleEvidenceSnapshotReader(database),
        "lifecycles": SQLiteReadOnlyEquityRecommendationLifecycleReader(database),
    }


def test_sj01_a_fresh_build_runs_all_nine_stages_in_order(built: dict[str, Any]) -> None:
    run = built["first"]
    assert run.code == 0 and run.err == ""
    assert run.outcomes() == FIRST_WRITES
    assert [
        line.split(" ", 2)[1] for line in run.out.splitlines() if line.startswith("stage ")
    ] == [str(n) for n in range(1, 10)]
    assert "result: BUILT (stages recording new facts: 1,2,3,4,5,6,7,8,9)" in run.out
    assert row_counts(built["database"]) == ROW_COUNTS
    assert siblings(built["database"].parent) == [
        "journey.sqlite3", "journey.sqlite3.equity-operator.lock",
    ]  # fmt: skip


def test_sj02_research_reaches_a_genuine_first_candidate(built: dict[str, Any]) -> None:
    readers = _readers(built["database"])
    stored = readers["timelines"].load(W.CONFIGURATION.strategy, W.LISTING, W.TRADING_DATE)
    assert stored is not None
    assert [(e.sequence, e.role, e.decision_outcome) for e in stored.entries] == [
        (1, "NO_SIGNAL", "NO_SIGNAL"),
        (2, "CANDIDATE", "LONG_CANDIDATE"),
        (3, "REPEAT_QUALIFYING", "LONG_CANDIDATE"),
    ]
    assert [e.decision_instant.value for e in stored.entries] == [
        "2026-08-19T04:06:00Z", "2026-08-19T04:11:00Z", "2026-08-19T04:16:00Z",
    ]  # fmt: skip
    for entry in stored.entries:  # each cites a stored SYNTHETIC snapshot of TCS that day
        snapshot = readers["snapshots"].get_snapshot(entry.snapshot_id)
        assert snapshot is not None and snapshot.evidence_class.value == "SYNTHETIC"
        assert snapshot.manifest_fingerprint == entry.manifest_fingerprint
    assert stored.entries[1].previous_fingerprint == stored.entries[0].entry_fingerprint


def test_sj03_the_merged_g1_eligibility_source_supplies_the_listing_reference(
    built: dict[str, Any],
) -> None:
    journey = SyntheticJourney(built["database"])
    assert type(journey.eligibility) is SyntheticListingEligibilitySource
    assert (
        journey.eligibility.eligibility(W.ELIGIBILITY_VERSION, W.LISTING, W.TRADING_DATE)
        is W.ELIGIBILITY
    )
    disposition = _readers(built["database"])["generations"].load_disposition(GENERATION_KEY)
    assert disposition is not None
    assessment = json.loads(disposition.assessment_document)
    text = json.dumps(assessment)
    assert "synthetic-ei7g-eligibility/1" in text and "synthetic-ei7g-journey-eligibility" in text
    assert W.ELIGIBILITY.is_production_authority is False


def test_sj04_policies_are_published_before_generation_and_recording_never_publishes(
    tmp_path: Path, no_network: None
) -> None:
    journey = SyntheticJourney(tmp_path / "unpublished.sqlite3")
    journey.confirm_session()
    journey.ingest(), journey.issue_snapshots(), journey.advance_research()
    journey.declare_boundary()  # stage 4 deliberately skipped
    with pytest.raises(JourneyStageError, match="POLICY") as refused:
        journey.generate_and_record()
    assert refused.value.stage == 6
    counts = row_counts(tmp_path / "unpublished.sqlite3")
    assert counts["equity_recommendation_generation_dispositions"] == 0
    assert counts.get("equity_synthetic_policy_publications", 0) == 0  # nothing published


def test_sj05_the_pre_generation_declaration_is_exactly_t_minus_one_microsecond(
    built: dict[str, Any],
) -> None:
    issuances = _readers(built["database"])["issuances"]
    first = issuances.session_view_at(W.NSE, W.TRADING_DATE, 1)
    assert first is not None and first.complete_through.value == B
    assert first.recommendations == () and first.recording_watermark == 1
    issued = issuances.load_session_issuance(W.CONFIGURATION.strategy, W.LISTING, W.TRADING_DATE)
    assert issued is not None and issued.recommendation.issued_at.value == T
    assert W.HISTORY_BOUNDARY.value == B and W.MODELED_ISSUANCE.value == T


def test_sj06_version_two_generation_is_recorded_once_and_reverifies(
    built: dict[str, Any],
) -> None:
    database = built["database"]
    generations = _readers(database)["generations"]
    disposition = generations.load_disposition(GENERATION_KEY)
    assert disposition is not None
    assert disposition.kind.value == "PROPOSED"
    assert disposition.evaluator_version == "northstar.equity-recommendation-evaluator/2"
    from northstar_infrastructure.persistence import (
        SQLiteEquityCandleEvidenceSnapshotStore,
        SQLiteEquityIntradayResearchTimelineStore,
        SQLiteEquityRecommendationGenerationStore,
    )

    verified = VerifyStoredEquityRecommendationGenerationUseCase(
        SQLiteEquityRecommendationGenerationStore(isolated_copy(database, database.parent / "v")),
        EquityRecommendationGenerationVerifier(
            SQLiteEquityIntradayResearchTimelineStore(database.parent / "v" / database.name),
            SQLiteEquityCandleEvidenceSnapshotStore(database.parent / "v" / database.name),
        ),
    ).execute(GENERATION_KEY)
    assert verified is not None
    assert verified.source_integrity_verified and verified.evaluation_reproduced
    assert row_counts(database)["equity_recommendation_generation_attempts"] == 1


def test_sj07_the_modeled_issuance_is_the_recorded_generation(built: dict[str, Any]) -> None:
    issued = _readers(built["database"])["issuances"].load_issuance(ISSUANCE_ID)
    assert issued is not None and issued.recording_sequence == 2
    recommendation = issued.recommendation
    assert recommendation.generation_key == GENERATION_KEY
    assert recommendation.issuance_kind.value == "MODELED"
    assert recommendation.strategy == StrategyIdentity(STRATEGY)
    assert (recommendation.listing, recommendation.trading_date) == (W.LISTING, W.TRADING_DATE)


def test_sj08_the_post_issuance_declaration_covers_the_issuance(built: dict[str, Any]) -> None:
    view = _readers(built["database"])["issuances"].session_view(W.NSE, W.TRADING_DATE)
    assert view is not None
    assert view.complete_through.value == LATER
    assert view.recording_watermark == 3  # declaration 1, issuance 2, declaration 3
    assert [r.issued_at.value for r in view.recommendations] == [T]


def test_sj09_monitoring_at_the_fixed_instant_records_what_core_decides(
    built: dict[str, Any],
) -> None:
    lifecycle = _readers(built["database"])["lifecycles"].load_lifecycle(ISSUANCE_ID)
    assert lifecycle is not None
    events = lifecycle.lifecycle.events
    assert [(e.sequence, e.kind.value) for e in events] == [
        (1, "ENTRY_WINDOW_OPENED"), (2, "ENTRY_ACTIVATED"),
    ]  # fmt: skip
    assert lifecycle.lifecycle.state.value == "ACTIVE"
    assert all(e.evaluated_at.compare(W.MONITORING_INSTANT) <= 0 for e in events)
    assert W.MONITORING_INSTANT.value == MONITORING


def test_sj10_e1_reads_the_built_world_as_synthetic_modeled_and_non_actionable(
    built: dict[str, Any],
) -> None:
    bodies = e1_bodies(built["database"], ISSUANCE_ID)
    assert bodies["health"] == {
        "contract_id": "northstar.equity-private-read/1",
        "status": "READABLE",
    }
    for name in ("recorded", "declared", "detail", "research"):
        assert bodies[name]["evidence_class"] == "SYNTHETIC", name
    recorded, declared = bodies["recorded"], bodies["declared"]
    assert (recorded["recording_position"], recorded["recording_watermark"]) == ("3", "3")
    assert recorded["declaration"] == {"status": "DECLARED", "complete_through": LATER}
    (item,) = recorded["items"]
    assert item["issuance_id"] == ISSUANCE_ID and item["recording_sequence"] == "2"
    assert (item["issuance_kind"], item["actionable"]) == ("MODELED", False)
    assert [i["issuance_id"] for i in declared["items"]] == [ISSUANCE_ID]
    detail = bodies["detail"]
    assert detail["issuance"]["generation_key"] == GENERATION_KEY
    assert detail["levels"]["entry_zone"] == {"low": "252.25", "high": "253.5"}
    assert (detail["levels"]["stop"], detail["levels"]["target"]) == ("249", "262.5")
    assert detail["versions"]["listing_eligibility_version"] == "synthetic-ei7g-eligibility/1"
    assert detail["versions"]["evaluator_version"] == "northstar.equity-recommendation-evaluator/2"
    assert detail["lifecycle"]["state"] == "ACTIVE" and detail["lifecycle"]["position"] == "2"
    research = bodies["research"]
    assert research["strategy"] == STRATEGY and research["trading_date"] == DAY
    assert [e["role"] for e in research["timeline"]["entries"]] == [
        "NO_SIGNAL", "CANDIDATE", "REPEAT_QUALIFYING",
    ]  # fmt: skip
    assert research["issuance"]["issuance_id"] == ISSUANCE_ID


def test_sj11_reading_through_e1_changes_no_byte(built: dict[str, Any], tmp_path: Path) -> None:
    database = isolated_copy(built["database"], tmp_path / "sealed")
    before = file_state(database)
    e1_bodies(database, ISSUANCE_ID)
    e1_bodies(database, ISSUANCE_ID)
    assert file_state(database) == before
    assert siblings(database.parent) == [database.name]


def test_sj12_a_second_build_records_nothing_new(built: dict[str, Any]) -> None:
    second = built["second"]
    assert second.code == 0 and second.err == ""
    assert second.outcomes() == REPEATS
    assert "result: ALREADY_BUILT (no stage recorded anything new)" in second.out
    assert built["after_second"] == built["after_first"]  # every row of every table, unchanged
    assert {k: v for k, v in second.facts().items() if k not in _RUN_FACTS} == {
        k: v for k, v in built["first"].facts().items() if k not in _RUN_FACTS
    }


_RUN_FACTS = {
    "appended", "idempotent_retries", "new_snapshots", "already_stored", "appended_events",
    "modeled_issuance", "current_complete_through",
}  # fmt: skip


@pytest.mark.parametrize("completed", range(1, 9), ids=lambda k: f"after-stage-{k}")
def test_sj13_a_build_continues_an_interrupted_one_to_the_same_rows(
    built: dict[str, Any], tmp_path: Path, completed: int, no_network: None
) -> None:
    database = tmp_path / "interrupted.sqlite3"
    journey = SyntheticJourney(database)
    journey.confirm_session()
    stages = (
        journey.ingest, journey.issue_snapshots, journey.advance_research,
        journey.publish_references, journey.declare_boundary, journey.generate_and_record,
        journey.issue, journey.declare_later,
    )  # fmt: skip
    for stage in stages[:completed]:
        stage()
    resumed = build(database)
    assert resumed.code == 0, resumed.err
    assert logical_state(database) == built["after_first"]
    assert build(database).outcomes() == REPEATS


def test_sj14_identities_are_stable_and_exact(built: dict[str, Any]) -> None:
    facts = built["first"].facts()
    assert facts["issuance_id"] == ISSUANCE_ID
    assert facts["generation_key"] == GENERATION_KEY
    assert facts["policy_set_fingerprint"] == (
        "eirs1-sha256:a514c5c01af0e59f980945331c4f2cfa29330d091824c298cbea9e47fff5c9f8"
    )
    assert facts["candidate_entry_fingerprint"] == (
        "eirt1-sha256:a54b7906a1f3f0b176626762f458c72e0dd5613cde0ffe63fae2cf3df097e6a2"
    )
    assert facts["complete_through"] in {B, LATER} and facts["issued_at"] == T


def test_sj15_every_stored_fact_is_synthetic_and_names_the_journey(built: dict[str, Any]) -> None:
    state = logical_state(built["database"])
    text = json.dumps(state, default=str)
    # The only production authority cited is the reviewed NSE venue-day calendar; the
    # evidence, applicability, references and eligibility are all SYNTHETIC.
    assert (
        text.count("ACCEPTED_PRODUCTION")
        == text.count('\\"venue_provenance\\":\\"ACCEPTED_PRODUCTION\\"')
        > 0
    )
    assert '\\"applicability_provenance\\":\\"ACCEPTED_PRODUCTION\\"' not in text
    assert {row[11] for row in state["equity_candle_evidence_snapshots"]} == {"SYNTHETIC"}
    assert "synthetic-ei4e" not in text and "ei4e-acceptance" not in text  # no test fixture
    journal = state["equity_candle_journal"]
    assert {row[4] for row in journal} == {W.SOURCE_ID}  # source_id
    assert {row[8] for row in journal} == {1}  # is_synthetic
    assert [row[3] for row in journal] == [  # journaled_at: fixed per record, never the clock
        W.journaled_at(i).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(14)
    ]


def test_sj16_a_state_the_journey_did_not_write_is_refused_and_left_unchanged(
    tmp_path: Path, no_network: None
) -> None:
    """Declared through B and then 09:44 IST with no issuance: T can never be issued now."""
    database = tmp_path / "skipped.sqlite3"
    journey = SyntheticJourney(database)
    journey.confirm_session()
    journey.ingest(), journey.issue_snapshots(), journey.advance_research()
    journey.publish_references(), journey.declare_boundary()
    journey.declare_later()  # through the accepted declarer, out of the journey's order
    before = logical_state(database)
    run = build(database)
    assert run.code == 5 and run.out == ""
    assert "incompatible recorded state; nothing was changed: stage 6" in run.err
    assert "an issuance at T can no longer be made" in run.err
    assert logical_state(database) == before


@pytest.mark.parametrize(
    ("raised", "code", "shown"),
    [
        (RuntimeError("boom at C:/private/path"), 1, "internal failure (RuntimeError): see the"),
        (type("EquityThingUnavailableError", (RuntimeError,), {})("busy"), 4, "busy"),
        (type("InvalidStoredEquityThingError", (RuntimeError,), {})("bad"), 5, "bad"),
        (JourneyStageError(7, "refused"), 4, "journey stopped: stage 7: refused"),
    ],
    ids=["internal", "unavailable", "stored-invalid", "stage"],
)
def test_sj17_failures_are_classified_on_stderr_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raised: Exception, code: int, shown: str
) -> None:
    def fail(self: SyntheticJourney, before_each_stage: Any = None) -> Any:
        raise raised

    monkeypatch.setattr(SyntheticJourney, "build", fail)
    run = build(tmp_path / "failing.sqlite3")
    assert (run.code, run.out) == (code, "")
    assert shown in run.err and "Traceback" not in run.err
    assert len(run.err.strip().splitlines()) == 1
    assert "C:/private/path" not in run.err  # an internal failure's text is not echoed
