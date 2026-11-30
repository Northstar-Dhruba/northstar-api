"""Domain-evidence verification through the accepted EI-7 read use cases (EI7E-D05D).

The verifier composes the same Application query use cases over the same
strictly read-only EI-7D SQLite readers that the dedicated E1 application
serves. It does so here, not by importing E1 (EI7E-D01 keeps E1's package
private), and it adds no domain rule of its own:

- the recorded and declared session views at the latest position and at every
  historical watermark W from 0 to N (EI-6A whole-ledger verification on each
  read; N and W kept distinct);
- the verified recommendation detail (lineage comparisons 1 to 10 and the
  lifecycle replay of EI7-CF4);
- the persisted research timeline and its issuance-linked generation status.

A refusal by any use case fails verification. The facts read are compared with
the fixed expected profile (``profile.py``), never with values the database
supplies about itself. Facts the accepted evidence does not fix are returned
separately as *observed*: an approved manifest pins them, this module does not.
Every reader opens its own ``mode=ro`` connection with ``query_only`` confirmed;
nothing here writes, initializes or repairs anything.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from northstar_application.application_services import (
    EquityReadQueryRefusal,
    EquityReadQueryRefusedError,
    GetEquityRecommendationDetailUseCase,
    GetEquityResearchTimelineUseCase,
    ListEquityDeclaredSessionRecommendationsUseCase,
    ListEquityRecordedSessionIssuancesUseCase,
)
from northstar_infrastructure.persistence import (
    SQLiteReadOnlyEquityCandleEvidenceSnapshotReader,
    SQLiteReadOnlyEquityIntradayResearchTimelineReader,
    SQLiteReadOnlyEquityRecommendationGenerationReader,
    SQLiteReadOnlyEquityRecommendationIssuanceReader,
    SQLiteReadOnlyEquityRecommendationLifecycleReader,
)

from northstar_api.equity_db_verify import profile
from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import refuse

_AVAILABLE = "AVAILABLE"


def _name(value: Enum | None) -> str | None:
    return None if value is None else str(value.value)


def _decimal(value: Decimal) -> str:
    """Canonical decimal text: plain notation, no trailing fractional zeros (the E1 form)."""
    sign, digits, exponent = value.as_tuple()
    coefficient = list(digits)
    while isinstance(exponent, int) and exponent < 0 and coefficient and coefficient[-1] == 0:
        coefficient.pop()
        exponent += 1
    if not any(coefficient):
        return "0"
    return format(Decimal((sign, tuple(coefficient), exponent)), "f")


def _listing(listing: Any) -> dict[str, str]:
    return {"symbol": listing.symbol.value, "exchange_code": listing.exchange_code.value}


def _refused(exc: EquityReadQueryRefusedError) -> Exception:
    reason = getattr(exc, "reason", None)
    if reason is EquityReadQueryRefusal.DEPENDENCY_UNAVAILABLE:
        return refuse(O.DATABASE_UNAVAILABLE, "a required read-only reader was unavailable.")
    label = reason.value if isinstance(reason, EquityReadQueryRefusal) else "UNCLASSIFIED"
    return refuse(O.DOMAIN_EVIDENCE_INVALID, f"the stored authority was refused ({label}).")


class _Reads:
    """The EI-7C read use cases over the EI-7D read-only readers of one file."""

    def __init__(self, database: Path) -> None:
        issuances = SQLiteReadOnlyEquityRecommendationIssuanceReader(database)
        lifecycles = SQLiteReadOnlyEquityRecommendationLifecycleReader(database)
        generations = SQLiteReadOnlyEquityRecommendationGenerationReader(database)
        timelines = SQLiteReadOnlyEquityIntradayResearchTimelineReader(database)
        snapshots = SQLiteReadOnlyEquityCandleEvidenceSnapshotReader(database)
        self.recorded = ListEquityRecordedSessionIssuancesUseCase(issuances)
        self.declared = ListEquityDeclaredSessionRecommendationsUseCase(issuances)
        self.detail = GetEquityRecommendationDetailUseCase(lifecycles, generations, snapshots)
        self.research = GetEquityResearchTimelineUseCase(
            timelines, snapshots, issuances, generations
        )


def _watermark_facts(recorded: Any, declared: Any, watermark: int) -> dict[str, Any]:
    for view in (recorded, declared):
        if view.recording_watermark != watermark:
            raise refuse(
                O.DOMAIN_EVIDENCE_INVALID,
                f"the view requested at watermark {watermark} answered another watermark.",
            )
    if (recorded.recording_position, _name(recorded.declaration)) != (
        declared.recording_position,
        _name(declared.declaration),
    ):
        raise refuse(
            O.DOMAIN_EVIDENCE_INVALID,
            f"the recorded and declared views disagree at watermark {watermark}.",
        )
    return {
        "recording_position": str(recorded.recording_position),
        "declaration": _name(recorded.declaration),
        "complete_through": (
            None if recorded.complete_through is None else recorded.complete_through.value
        ),
        "recorded": [
            [
                item.issuance.recommendation.issuance_id,
                str(item.issuance.recording_sequence),
                item.covered_by_declaration,
            ]
            for item in recorded.items
        ],
        "declared": [item.recommendation.issuance_id for item in declared.items],
    }


def _detail_facts(view: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    issued = view.issuance.recommendation
    lineage = view.lineage
    levels = issued.levels
    research = lineage.research_reference
    checked = {
        "issuance": {
            "issuance_id": issued.issuance_id,
            "generation_key": issued.generation_key,
            "recording_sequence": str(view.issuance.recording_sequence),
            "issuance_kind": _name(issued.issuance_kind),
            "actionable": issued.is_actionable,
            "strategy": issued.strategy.identity,
            "listing": _listing(issued.listing),
            "trading_date": issued.trading_date.isoformat(),
            "issued_at": issued.issued_at.value,
            "direction": _name(issued.direction),
        },
        "timing": {
            "decision_as_of": issued.decision_as_of.value,
            "issued_at": issued.issued_at.value,
            "eligible_from": issued.eligible_from.value,
            "latest_entry_bar_opens_at": issued.latest_entry_bar_opens_at.value,
            "modeled_exit_at": issued.modeled_exit_at.value,
            "timing_policy_version": issued.timing_policy_version.value,
        },
        "levels": {
            "entry_zone": {
                "low": _decimal(levels.entry_zone.low.amount),
                "high": _decimal(levels.entry_zone.high.amount),
            },
            "stop": _decimal(levels.stop.amount),
            "target": _decimal(levels.target.amount),
            "worst_entry": _decimal(levels.worst_entry.amount),
            "risk_per_share": _decimal(levels.risk_per_share),
            "reward_per_share": _decimal(levels.reward_per_share),
        },
        "sizing": {
            "quantity": str(lineage.sizing.quantity),
            "risk_budget": _decimal(lineage.sizing.risk_budget),
        },
        "versions": {
            "policy_set_fingerprint": lineage.policy_set_fingerprint,
            "listing_eligibility_version": lineage.listing_eligibility_version.value,
            "evaluator_version": lineage.evaluator_version,
        },
        "research_reference": {
            "candidate_entry_fingerprint": research.candidate_entry_fingerprint,
        },
        "lifecycle": {
            "state": _name(view.state),
            "is_terminal": view.is_terminal,
            "position": str(view.position),
            "events": [[_name(e.kind), e.evaluated_at.value] for e in view.events],
        },
        "evidence_panels_available": bool(view.evidence)
        and all(_name(panel.status) == _AVAILABLE for panel in view.evidence),
    }
    observed = {
        "proposal_fingerprint": issued.proposal_fingerprint,
        "assessment_fingerprint": issued.assessment_fingerprint,
        "research_reference": {
            "decision_as_of": research.decision_as_of.value,
            "research_decision_fingerprint": research.research_decision_fingerprint,
            "evidence_snapshot_id": research.evidence_snapshot_id,
        },
        "lifecycle": {
            "outcome_class": _name(view.outcome_class),
            "events": [
                [
                    str(e.sequence),
                    _name(e.from_state),
                    _name(e.to_state),
                    e.evidence.reference,
                ]
                for e in view.events
            ],
        },
        "evidence_panel_snapshots": sorted(panel.snapshot_id for panel in view.evidence),
    }
    return checked, observed


def _research_facts(view: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    entries = list(view.entries)
    checked = {
        "strategy": view.strategy.identity,
        "listing": _listing(view.listing),
        "trading_date": view.trading_date.isoformat(),
        "entries": [[_name(e.role), _name(e.decision.outcome)] for e in entries],
        "no_signal_reasons": [
            _name(reason)
            for e in entries
            if _name(e.role) == "NO_SIGNAL"
            for reason in e.decision.reasons
        ],
        "generation_status": _name(view.generation_status),
        "generation_key": None if view.lineage is None else view.lineage.generation_key,
        "issuance_id": None if view.issuance is None else view.issuance.recommendation.issuance_id,
    }
    observed = {
        "timeline_status": _name(view.timeline_status),
        "issuance_status": _name(view.issuance_status),
        "entries": [
            [
                str(e.sequence),
                e.decision_instant.value,
                e.snapshot_id,
                str(e.watermark),
                e.decision.fingerprint,
                e.fingerprint,
            ]
            for e in entries
        ],
    }
    return checked, observed


def read_domain_facts(database: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(checked, observed)`` facts of the journey, or refuse; reads only."""
    reads = _Reads(database)
    exchange, day = profile.exchange_code(), profile.trading_date()
    try:
        latest = reads.recorded.execute(exchange, day, None)
        position = latest.recording_position
        if position != profile.RECORDING_POSITION:
            raise refuse(
                O.DOMAIN_EVIDENCE_INVALID,
                "the recording position differs from the sealed journey profile.",
            )
        watermarks = {
            str(w): _watermark_facts(
                reads.recorded.execute(exchange, day, w),
                reads.declared.execute(exchange, day, w),
                w,
            )
            for w in range(position + 1)
        }
        if len(latest.items) != 1:
            raise refuse(
                O.DOMAIN_EVIDENCE_INVALID, "the session does not hold exactly one issuance."
            )
        issuance_id = latest.items[0].issuance.recommendation.issuance_id
        detail_checked, detail_observed = _detail_facts(reads.detail.execute(issuance_id))
        research_checked, research_observed = _research_facts(
            reads.research.execute(profile.strategy(), profile.listing(), day)
        )
    except EquityReadQueryRefusedError as exc:
        raise _refused(exc) from exc
    checked = {
        "session": {"exchange_code": exchange.value, "trading_date": day.isoformat()},
        "recording_position": str(position),
        "watermarks": watermarks,
        **detail_checked,
        "research": research_checked,
    }
    observed = {**detail_observed, "research": research_observed}
    return checked, observed


def require_profile(checked: dict[str, Any]) -> None:
    """Refuse unless ``checked`` equals the fixed expected profile exactly."""
    expected = profile.expected_checked_facts()
    if checked == expected:
        return
    differing = sorted(
        k for k in expected.keys() | checked.keys() if expected.get(k) != checked.get(k)
    )
    raise refuse(
        O.DOMAIN_EVIDENCE_INVALID,
        "the stored evidence differs from the sealed journey profile in: "
        + ", ".join(differing)
        + ".",
    )
