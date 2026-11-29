"""The fixed synthetic modeled-issuance journey, through accepted writers only (EI7-CF7-4).

``SyntheticJourney`` composes the merged Application use cases over the
merged Infrastructure adapters for one explicit SQLite file, in the order
design section 27.5 records:

1. synthetic candle ingestion (EI-2C) into the EI-2B journal;
2. candle evidence snapshots (EI-2B) under EI-1C-3 research-window
   eligibility, every snapshot SYNTHETIC;
3. EI-3C research timeline advancement up to the first CANDIDATE;
4. synthetic policy publication (EI4-D10) before any generation, with the
   catalog-backed reference source and the EI-7G G1 listing-eligibility source;
5. the session declared complete exactly through ``B`` = ``T`` - 1 us;
6. EI-4C version-2 generation against the authoritative history, then EI-4D
   recording and verification (EI4-D11);
7. MODELED issuance (EI-5D) of the recorded generation;
8. a later declaration through 09:44 IST, covering the issuance;
9. EI-6C monitoring of the issuance at the fixed monitoring instant, every
   event decided by Core and appended through the EI-6B recorder.

Nothing here writes SQL, constructs a record, builds an authorization or
reads a clock: every write is the use case's own, through the adapter's
authorized entry. Each stage accepts only the outcomes its use case defines
for a first write or for an equivalent repeat, so a second build appends
nothing.

Repeats and continuation
------------------------
Stages 1 to 4, 8 and 9 are repeated as they are; their use cases answer an
equivalent repeat themselves (IDEMPOTENT_RETRY, the same snapshot,
NOTHING_TO_COMMIT, EQUIVALENT_PUBLISHED, DECLARATION_EQUIVALENT,
NO_NEW_EVENTS). Stages 5 to 7 follow the authority's current state:

- no declaration: declare through ``B``;
- declared exactly through ``B``: the declaration repeats as
  DECLARATION_EQUIVALENT and generation is evaluated again, so recording and
  issuance answer EQUIVALENT;
- declared through 09:44 IST (stage 8 already ran): a completeness
  declaration never decreases, and version-2 generation can never again be
  evaluated for ``T`` (RECOMMENDATION_HISTORY_BOUNDARY_EXCEEDED). Nothing is
  re-declared or regenerated. The first declaration is read back at its
  recording position, the stored generation of the recorded issuance is
  re-verified by the accepted verifier, and issuance repeats as EQUIVALENT.

Any other state -- another declaration, an issuance the journey did not
make, a disposition other than PROPOSED -- is refused as incompatible. A run
interrupted between two use-case calls continues where it stopped; nothing
is ever deleted, repaired or rewritten.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from northstar_application.application_services import (
    NSE_EQUITY_INTRADAY_V1_RESEARCH_WINDOW,
    AdvanceEquityIntradayResearchTimelineUseCase,
    AuthoritativeEquitySessionRecommendationHistorySource,
    CatalogEquitySyntheticRecommendationReferences,
    DeclareEquitySessionIssuanceCompletenessUseCase,
    EquityCandleEvidenceClass,
    EquityLifecycleMonitoringExplicitScope,
    EquityLifecycleMonitoringRequest,
    EquityRecommendationGenerationVerifier,
    EvaluateEquityResearchWindowUseCase,
    GenerateEquityTradeRecommendationUseCase,
    IngestSyntheticEquityCandleEventsUseCase,
    IssueEquityCandleEvidenceSnapshotUseCase,
    IssueEquityResearchEvidenceUseCase,
    IssueEquityTradeRecommendationUseCase,
    MonitorEquityRecommendationLifecyclesUseCase,
    PublishEquitySyntheticPoliciesUseCase,
    RecordEquityRecommendationGenerationUseCase,
    RecordEquityRecommendationLifecycleUseCase,
    VerifyStoredEquityRecommendationGenerationUseCase,
)
from northstar_application.ports import (
    EquityCandleEvidenceSnapshotCatalogScope,
    EquitySessionRecommendationHistory,
    EquitySyntheticEligibilityCriterion,
    EquitySyntheticEligibilityVerdict,
    EquityVenueDayClassification,
)
from northstar_core.foundation.value_objects import PointInTime, Timeframe
from northstar_infrastructure.market_data import (
    NSEEquityResearchReferenceProvenance,
    NSEEquityVenueDayReferenceSource,
    SyntheticEquityCandleEventSource,
    SyntheticListingApplicabilityRecord,
    SyntheticListingApplicabilitySource,
    SyntheticListingEligibilitySource,
)
from northstar_infrastructure.persistence import (
    SQLiteEquityCandleEvidenceJournal,
    SQLiteEquityCandleEvidenceSnapshotCatalog,
    SQLiteEquityCandleEvidenceSnapshotStore,
    SQLiteEquityIntradayResearchTimelineStore,
    SQLiteEquityRecommendationGenerationStore,
    SQLiteEquityRecommendationIssuanceAuthority,
    SQLiteEquityRecommendationLifecycleStore,
    SQLiteEquitySyntheticPolicyCatalogStore,
)

from northstar_api.equity_operator import world as W

_INGESTED = {"APPENDED_OBSERVATION", "APPENDED_FINALITY", "IDEMPOTENT_RETRY"}
_FIRST_WRITES = {"APPENDED", "COMMITTED", "PUBLISHED", "DECLARED", "ISSUED"}
_CATALOG_SCOPE = EquityCandleEvidenceSnapshotCatalogScope(
    W.LISTING,
    W.TRADING_DATE,
    Timeframe("5m"),
    NSE_EQUITY_INTRADAY_V1_RESEARCH_WINDOW.version,
    EquityCandleEvidenceClass.SYNTHETIC,
)
_CATALOG_LIMIT = 300
_UNKNOWN_GENERATION_KEY = "eirk1-sha256:" + "0" * 64  # well-formed; names no generation


class JourneyStageError(RuntimeError):
    """A use case answered an outcome the journey does not accept; later stages did not run."""

    def __init__(self, stage: int, message: str) -> None:
        super().__init__(f"stage {stage}: {message}")
        self.stage = stage


class IncompatibleJourneyStateError(RuntimeError):
    """The file's recorded authority is not a state this journey wrote; nothing was written."""

    def __init__(self, stage: int, message: str) -> None:
        super().__init__(f"stage {stage}: {message}")
        self.stage = stage


@dataclass(frozen=True, slots=True)
class StageResult:
    """One stage's accepted outcome, with the identities it established, as exact text."""

    number: int
    name: str
    outcome: str
    facts: tuple[tuple[str, str], ...] = ()


@dataclass(slots=True)
class JourneyReport:
    """The stages run so far, in order."""

    stages: list[StageResult] = field(default_factory=list)

    @property
    def wrote(self) -> tuple[int, ...]:
        """The stages that recorded something new in this run."""
        return tuple(
            s.number
            for s in self.stages
            if (s.number == 2 and dict(s.facts).get("new_snapshots", "0") != "0")
            or (s.number != 2 and s.outcome in _FIRST_WRITES)
        )

    def fact(self, name: str) -> str:
        for stage in self.stages:
            for key, value in stage.facts:
                if key == name:
                    return value
        raise KeyError(name)


class _JournalClock:
    """Returns the fixed instant set before each single-record ingestion; never the wall clock."""

    def __init__(self) -> None:
        self.instant: datetime | None = None

    def __call__(self) -> datetime:
        if self.instant is None:
            raise RuntimeError("The journey journal clock was read before an instant was set.")
        return self.instant


def _refuse(stage: int, message: str) -> JourneyStageError:
    return JourneyStageError(stage, message)


class SyntheticJourney:
    """The nine stages over one explicit database file; each stage composes fresh adapters."""

    def __init__(self, database: Path) -> None:
        self.database = Path(database)
        self.venue = NSEEquityVenueDayReferenceSource.production()
        self.applicability = SyntheticListingApplicabilitySource(
            W.APPLICABILITY_VERSION,
            (
                SyntheticListingApplicabilityRecord(
                    W.LISTING,
                    W.TRADING_DATE,
                    W.APPLICABILITY_CLASSIFICATION,
                    W.APPLICABILITY_REASON,
                ),
            ),
        )
        self.eligibility = SyntheticListingEligibilitySource((W.ELIGIBILITY,))  # EI-7G G1
        self.report = JourneyReport()
        self._snapshots: dict[str, str] = {}

    # -- adapters (fresh per use; each opens and closes its own connections) --

    def _authority(self) -> SQLiteEquityRecommendationIssuanceAuthority:
        return SQLiteEquityRecommendationIssuanceAuthority(self.database)

    def _verifier(self) -> EquityRecommendationGenerationVerifier:
        return EquityRecommendationGenerationVerifier(
            SQLiteEquityIntradayResearchTimelineStore(self.database),
            SQLiteEquityCandleEvidenceSnapshotStore(self.database),
        )

    def _verify_stored(self) -> VerifyStoredEquityRecommendationGenerationUseCase:
        return VerifyStoredEquityRecommendationGenerationUseCase(
            SQLiteEquityRecommendationGenerationStore(self.database), self._verifier()
        )

    def _declarer(self) -> DeclareEquitySessionIssuanceCompletenessUseCase:
        authority = self._authority()
        return DeclareEquitySessionIssuanceCompletenessUseCase(self.venue, authority, authority)

    def _record(self, result: StageResult) -> StageResult:
        self.report.stages.append(result)
        return result

    # -- preflight -----------------------------------------------------------

    def confirm_session(self) -> None:
        """Confirm the fixed date against the reviewed venue reference before any write."""
        venue = self.venue.venue_day(W.NSE, W.TRADING_DATE)
        if not self.venue.is_production or (
            venue.classification is not EquityVenueDayClassification.NORMAL_SESSION
        ):
            raise _refuse(0, f"{W.TRADING_DATE} is not an accepted NSE normal session.")

    # -- 1. ingestion --------------------------------------------------------

    def ingest(self) -> StageResult:
        clock = _JournalClock()
        journal = SQLiteEquityCandleEvidenceJournal(self.database, clock=clock)
        ingestion = IngestSyntheticEquityCandleEventsUseCase(journal, frozenset({W.SOURCE_ID}))
        source = SyntheticEquityCandleEventSource(W.EVENTS_VERSION, W.SOURCE_ID, W.LISTING)
        records = []
        for index, prices in W.BARS:
            end = W.bar_end(index)
            records += [source.observation(end, prices=prices), source.finality(end)]
        appended = repeated = 0
        for position, record in enumerate(records):
            clock.instant = W.journaled_at(position)
            (result,) = ingestion.execute([record]).results
            outcome = result.outcome.value
            if outcome not in _INGESTED:
                raise _refuse(1, f"ingestion of record {position + 1} answered {outcome}.")
            repeated += outcome == "IDEMPOTENT_RETRY"
            appended += outcome != "IDEMPOTENT_RETRY"
        return self._record(
            StageResult(
                1,
                "synthetic candle ingestion",
                "APPENDED" if appended else "IDEMPOTENT_RETRY",
                (
                    ("journal_records", str(len(records))),
                    ("appended", str(appended)),
                    ("idempotent_retries", str(repeated)),
                    ("journal_watermark", str(journal.watermark())),
                ),
            )
        )

    # -- 2. snapshots ----------------------------------------------------------

    def issue_snapshots(self) -> StageResult:
        journal = SQLiteEquityCandleEvidenceJournal(self.database, clock=_JournalClock())
        store = SQLiteEquityCandleEvidenceSnapshotStore(self.database)
        issuance = IssueEquityResearchEvidenceUseCase(
            EvaluateEquityResearchWindowUseCase(self.venue, self.applicability),
            IssueEquityCandleEvidenceSnapshotUseCase(
                journal,
                store,
                W.INR,
                W.FINALITY,
                reference_provenance=NSEEquityResearchReferenceProvenance(
                    self.venue, self.applicability
                ),
            ),
        )
        catalog = SQLiteEquityCandleEvidenceSnapshotCatalog(self.database)
        held_before = {
            entry.snapshot_id
            for entry in catalog.list_snapshots(_CATALOG_SCOPE, W.SNAPSHOTS[-1], _CATALOG_LIMIT)
        }
        facts: list[tuple[str, str]] = []
        for as_of in W.SNAPSHOTS:
            issued = issuance.execute(W.LISTING, W.TRADING_DATE, as_of, as_of)
            if issued.outcome.value != "ISSUED" or issued.snapshot is None:
                raise _refuse(2, f"the snapshot as of {as_of} answered {issued.outcome.value}.")
            if issued.snapshot.evidence_class.value != W.WORLD.evidence_class:
                raise _refuse(2, f"the snapshot as of {as_of} is not SYNTHETIC.")
            self._snapshots[as_of.value] = issued.snapshot.snapshot_id
            facts.append((f"snapshot {as_of.value}", issued.snapshot.snapshot_id))
        new = [s for s in self._snapshots.values() if s not in held_before]
        facts += [
            ("new_snapshots", str(len(new))),
            ("already_stored", str(len(W.SNAPSHOTS) - len(new))),
        ]
        return self._record(StageResult(2, "candle evidence snapshots", "ISSUED", tuple(facts)))

    def _snapshot_ids(self, instants: tuple[PointInTime, ...]) -> list[str]:
        return [self._snapshots[instant.value] for instant in instants]

    # -- 3. research -----------------------------------------------------------

    def advance_research(self) -> StageResult:
        timelines = SQLiteEquityIntradayResearchTimelineStore(self.database)
        advanced = AdvanceEquityIntradayResearchTimelineUseCase(
            timelines, SQLiteEquityCandleEvidenceSnapshotStore(self.database), W.CONFIGURATION
        ).execute(W.LISTING, W.TRADING_DATE, self._snapshot_ids(W.RESEARCH_SNAPSHOTS))
        status = advanced.status.value
        if status not in {"COMMITTED", "NOTHING_TO_COMMIT"}:
            raise _refuse(3, f"research advancement answered {status}.")
        stored = timelines.load(W.CONFIGURATION.strategy, W.LISTING, W.TRADING_DATE)
        if stored is None:
            raise _refuse(3, "no research timeline is stored after advancement.")
        roles = [entry.role for entry in stored.entries]
        candidates = [e for e in stored.entries if e.role == "CANDIDATE"]
        if len(candidates) != 1:
            raise _refuse(3, f"the stored timeline holds no single CANDIDATE: {roles}.")
        (candidate,) = candidates
        return self._record(
            StageResult(
                3,
                "research timeline",
                status,
                (
                    ("strategy", W.CONFIGURATION.strategy.identity),
                    ("entries", ",".join(roles)),
                    ("candidate_sequence", str(candidate.sequence)),
                    ("candidate_snapshot", candidate.snapshot_id),
                    ("candidate_decision_instant", candidate.decision_instant.value),
                    ("candidate_entry_fingerprint", candidate.entry_fingerprint),
                ),
            )
        )

    # -- 4. publication and references ----------------------------------------

    def publish_references(self) -> StageResult:
        catalog = SQLiteEquitySyntheticPolicyCatalogStore(self.database)
        published = PublishEquitySyntheticPoliciesUseCase(catalog).execute(W.POLICY_BUNDLE)
        outcome = published.outcome.value
        if outcome not in {"PUBLISHED", "EQUIVALENT_PUBLISHED"}:
            raise _refuse(4, f"policy publication answered {outcome}: {published.detail}")
        eligibility = self.eligibility.eligibility(W.ELIGIBILITY_VERSION, W.LISTING, W.TRADING_DATE)
        if eligibility != W.ELIGIBILITY or eligibility.with_verdict(
            EquitySyntheticEligibilityVerdict.ELIGIBLE
        ) != tuple(EquitySyntheticEligibilityCriterion):
            raise _refuse(4, "the synthetic listing-eligibility source does not hold the journey.")
        references = CatalogEquitySyntheticRecommendationReferences(catalog)
        if references.timing_policy(W.TIMING_POLICY.version) != W.TIMING_POLICY:
            raise _refuse(4, "the published timing policy does not resolve from the catalog.")
        return self._record(
            StageResult(
                4,
                "synthetic policy publication and references",
                outcome,
                (
                    ("policy_set", W.POLICY_SET.version.value),
                    ("policy_set_fingerprint", W.RESOLVED_POLICY_SET.fingerprint),
                    ("listing_eligibility", eligibility.version.value),
                    ("universe", eligibility.universe_version.value),
                    ("eligibility_provenance", eligibility.provenance),
                ),
            )
        )

    # -- 5 to 8. declaration, generation, issuance ----------------------------

    def _view(self) -> EquitySessionRecommendationHistory | None:
        return self._authority().session_view(W.NSE, W.TRADING_DATE)

    def declare_boundary(self) -> StageResult:
        # The issuance authority is kept only beside the EI-4D generation tables, which
        # the EI-4D store establishes itself on an ordinary read, exactly as in production.
        store = SQLiteEquityRecommendationGenerationStore(self.database)
        if store.load_disposition(_UNKNOWN_GENERATION_KEY) is not None:
            raise IncompatibleJourneyStateError(5, "a generation is stored under no real key.")
        view = self._view()
        if view is not None and view.complete_through == W.LATER_DECLARATION:
            first = self._authority().session_view_at(W.NSE, W.TRADING_DATE, 1)
            if first is None or first.complete_through != W.HISTORY_BOUNDARY:
                raise IncompatibleJourneyStateError(
                    5, "the session's first declaration is not the journey's boundary B."
                )
            return self._record(
                StageResult(
                    5,
                    "pre-generation declaration",
                    "SUPERSEDED_BY_LATER_DECLARATION",
                    (
                        ("complete_through", W.HISTORY_BOUNDARY.value),
                        ("recording_sequence", "1"),
                        ("current_complete_through", view.complete_through.value),
                    ),
                )
            )
        if view is not None and view.complete_through != W.HISTORY_BOUNDARY:
            raise IncompatibleJourneyStateError(
                5, f"the session is declared through {view.complete_through}, not the journey's."
            )
        declared = self._declarer().execute(W.NSE, W.TRADING_DATE, W.HISTORY_BOUNDARY)
        outcome = declared.outcome.value
        if outcome not in {"DECLARED", "DECLARATION_EQUIVALENT"} or declared.recorded is None:
            raise _refuse(5, f"the declaration through B answered {outcome}.")
        return self._record(
            StageResult(
                5,
                "pre-generation declaration",
                outcome,
                (
                    ("complete_through", declared.recorded.declaration.complete_through.value),
                    ("recording_sequence", str(declared.recorded.recording_sequence)),
                    ("modeled_issuance", W.MODELED_ISSUANCE.value),
                ),
            )
        )

    def generate_and_record(self) -> StageResult:
        view = self._view()
        if view is None:
            raise _refuse(6, "the session has no declaration; generation would refuse.")
        issued = self._authority().load_session_issuance(
            W.CONFIGURATION.strategy, W.LISTING, W.TRADING_DATE
        )
        if issued is not None:
            # Once issued, the session view lists the issuance, so evaluating again would
            # not reproduce the stored assessment: the stored generation is verified instead.
            return self._record(self._verify_recorded_generation())
        if view.complete_through != W.HISTORY_BOUNDARY:
            raise IncompatibleJourneyStateError(
                6,
                f"the session is declared through {view.complete_through} without the "
                "journey's issuance; an issuance at T can no longer be made.",
            )
        catalog = SQLiteEquitySyntheticPolicyCatalogStore(self.database)
        generator = GenerateEquityTradeRecommendationUseCase(
            SQLiteEquityIntradayResearchTimelineStore(self.database),
            SQLiteEquityCandleEvidenceSnapshotStore(self.database),
            self.venue,
            CatalogEquitySyntheticRecommendationReferences(catalog),
            self.eligibility,
            AuthoritativeEquitySessionRecommendationHistorySource(self._authority()),
            catalog,
            evaluator_version=W.EVALUATOR_VERSION,
        )
        audit = generator.execute(W.REQUEST)
        if audit.status.value != "PROPOSED" or audit.generation_key is None:
            reasons = ",".join(reason.value for reason in audit.reasons)
            raise _refuse(6, f"generation answered {audit.status.value} ({reasons}).")
        recorded = RecordEquityRecommendationGenerationUseCase(
            SQLiteEquityRecommendationGenerationStore(self.database),
            self._verifier(),
            SQLiteEquitySyntheticPolicyCatalogStore(self.database),
        ).execute(audit)
        outcome = recorded.outcome.value
        if outcome not in {"COMMITTED", "EQUIVALENT_COMMITTED"} or not recorded.is_stored:
            raise _refuse(6, f"generation recording answered {outcome}: {recorded.detail}")
        verified = self._verify_stored().execute(audit.generation_key)
        if verified is None or not (
            verified.source_integrity_verified and verified.evaluation_reproduced
        ):
            raise _refuse(6, "the stored generation does not verify.")
        assert recorded.authoritative is not None
        return self._record(
            StageResult(
                6,
                "version-2 generation and recording",
                outcome,
                (
                    ("evaluator_version", W.EVALUATOR_VERSION),
                    ("generation_key", audit.generation_key),
                    ("disposition", recorded.authoritative.kind.value),
                    ("proposal_fingerprint", str(recorded.authoritative.proposal_fingerprint)),
                    ("assessment_fingerprint", recorded.authoritative.assessment_fingerprint),
                ),
            )
        )

    def _verify_recorded_generation(self) -> StageResult:
        recorded = self._authority().load_session_issuance(
            W.CONFIGURATION.strategy, W.LISTING, W.TRADING_DATE
        )
        if recorded is None:
            raise IncompatibleJourneyStateError(
                6,
                "the session is declared beyond B but holds no journey issuance; an issuance at "
                "T can no longer be made.",
            )
        key = recorded.recommendation.generation_key
        disposition = SQLiteEquityRecommendationGenerationStore(self.database).load_disposition(key)
        verified = self._verify_stored().execute(key)
        if (
            disposition is None
            or disposition.kind.value != "PROPOSED"
            or verified is None
            or not (verified.source_integrity_verified and verified.evaluation_reproduced)
        ):
            raise IncompatibleJourneyStateError(6, "the recorded generation does not verify.")
        return StageResult(
            6,
            "version-2 generation and recording",
            "VERIFIED_STORED",
            (
                ("evaluator_version", disposition.evaluator_version),
                ("generation_key", key),
                ("disposition", disposition.kind.value),
                ("proposal_fingerprint", str(disposition.proposal_fingerprint)),
                ("assessment_fingerprint", disposition.assessment_fingerprint),
            ),
        )

    def issue(self) -> StageResult:
        key = self.report.fact("generation_key")
        authority = self._authority()
        issued = IssueEquityTradeRecommendationUseCase(
            self._verify_stored(), authority, authority
        ).execute(key)
        outcome = issued.outcome.value
        if outcome not in {"ISSUED", "EQUIVALENT"} or issued.authoritative is None:
            raise _refuse(7, f"MODELED issuance answered {outcome}: {issued.detail}")
        recommendation = issued.authoritative.recommendation
        if recommendation.issuance_kind.value != W.WORLD.issuance_kind or (
            recommendation.issued_at != W.MODELED_ISSUANCE
        ):
            raise IncompatibleJourneyStateError(7, "the recorded issuance is not the journey's.")
        return self._record(
            StageResult(
                7,
                "MODELED issuance",
                outcome,
                (
                    ("issuance_id", recommendation.issuance_id),
                    ("issuance_kind", recommendation.issuance_kind.value),
                    ("issued_at", recommendation.issued_at.value),
                    ("recording_sequence", str(issued.authoritative.recording_sequence)),
                ),
            )
        )

    def declare_later(self) -> StageResult:
        declared = self._declarer().execute(W.NSE, W.TRADING_DATE, W.LATER_DECLARATION)
        outcome = declared.outcome.value
        if outcome not in {"DECLARED", "DECLARATION_EQUIVALENT"} or declared.recorded is None:
            raise _refuse(8, f"the post-issuance declaration answered {outcome}.")
        view = self._view()
        assert view is not None
        return self._record(
            StageResult(
                8,
                "post-issuance declaration",
                outcome,
                (
                    ("complete_through", declared.recorded.declaration.complete_through.value),
                    ("recording_sequence", str(declared.recorded.recording_sequence)),
                    ("recording_position", str(view.recording_watermark)),
                    ("declared_issuances", str(len(view.recommendations))),
                ),
            )
        )

    # -- 9. monitoring ----------------------------------------------------------

    def monitor(self) -> StageResult:
        issuance_id = self.report.fact("issuance_id")
        authority = self._authority()
        snapshots = SQLiteEquityCandleEvidenceSnapshotStore(self.database)
        lifecycles = SQLiteEquityRecommendationLifecycleStore(self.database)
        recorder = RecordEquityRecommendationLifecycleUseCase(
            authority, self._verify_stored(), snapshots, lifecycles
        )
        report = MonitorEquityRecommendationLifecyclesUseCase(
            authority,
            SQLiteEquityRecommendationGenerationStore(self.database),
            snapshots,
            SQLiteEquityCandleEvidenceSnapshotCatalog(self.database),
            lifecycles,
            recorder,
        ).execute(
            EquityLifecycleMonitoringRequest(
                EquityLifecycleMonitoringExplicitScope((issuance_id,)), W.MONITORING_INSTANT
            )
        )
        (result,) = report.results
        outcome = result.outcome.value
        if not result.outcome.is_success:  # the monitor's own successful outcomes, no-ops included
            raise _refuse(9, f"lifecycle monitoring answered {outcome}.")
        stored = lifecycles.load_lifecycle(issuance_id)
        if stored is None or not stored.lifecycle.events:
            raise _refuse(9, f"lifecycle monitoring answered {outcome} and recorded no event.")
        events = stored.lifecycle.events
        return self._record(
            StageResult(
                9,
                "lifecycle monitoring",
                outcome,
                (
                    ("monitoring_instant", W.MONITORING_INSTANT.value),
                    ("appended_events", str(len(result.appended))),
                    ("lifecycle_events", ",".join(e.kind.value for e in events)),
                    ("lifecycle_state", stored.lifecycle.state.value),
                ),
            )
        )

    # -- the whole journey ------------------------------------------------------

    def build(self, before_each_stage: Callable[[], None] | None = None) -> JourneyReport:
        """Run every stage in order; the first refusal stops the journey.

        ``before_each_stage`` runs before every stage and after the last one (the
        operator re-confirms its target's identity there); it raises to stop.
        """
        check = before_each_stage or (lambda: None)
        self.confirm_session()
        for stage in (
            self.ingest,
            self.issue_snapshots,
            self.advance_research,
            self.publish_references,
            self.declare_boundary,
            self.generate_and_record,
            self.issue,
            self.declare_later,
            self.monitor,
        ):
            check()
            stage()
        check()
        return self.report
