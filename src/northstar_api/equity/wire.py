"""Explicit wire serializers of the EI-7C read views (EI-7E E1; EI7-CF2, EI7E-D06).

Each function maps one immutable Application view to the approved JSON
contract ``northstar.equity-private-read/1`` field by field; nothing is
serialized generically, so no internal field can leak. Wire rules (EI-7
Decision Register, section 13.3, item 4):

- ``contract_id`` at the top level of every success body;
- every integer is a canonical base-10 string, every decimal its exact
  canonical text: the contract has **no JSON numbers** (``_integer``,
  ``_decimal``); booleans stay JSON booleans;
- instants are canonical UTC ``PointInTime`` text, dates ISO ``YYYY-MM-DD``;
- identities and enumeration names are verbatim strings;
- ``null`` only for "not applicable" (an open lifecycle has no outcome class,
  an unavailable panel no snapshot, an undeclared session no
  ``complete_through``);
- fixed labels: ``evidence_class: "SYNTHETIC"`` on every body, and
  ``issuance_kind`` (MODELED, as stored) with ``actionable: false`` wherever an
  issuance appears.

Never present: a recording or monitoring time, a fill, an execution price, a
realized result, an explanation prose, a raw journal record or a database
detail. V1 session lists carry no per-item lifecycle summary (EI7E-D06): the
lifecycle belongs to the verified detail.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from northstar_application.application_services import (
    EQUITY_RECOMMENDATION_ISSUANCE_AUTHORITY_REFERENCE,
    EquityCandleEvidenceSnapshot,
    EquityDeclaredSessionRecommendationsView,
    EquityEvidencePanel,
    EquityIntradayResearchTimelineEntry,
    EquityOpeningRangeBreakoutConfiguration,
    EquityRecommendationDetailView,
    EquityRecordedIssuance,
    EquityRecordedSessionIssuancesView,
    EquityResearchTimelineView,
)
from northstar_core.domain.value_objects import ListingReference
from northstar_core.foundation.value_objects import PointInTime
from northstar_core.recommendations.equity.lifecycle import EquityLifecycleEvent

from northstar_api.equity.errors import CONTRACT_ID

EVIDENCE_CLASS = "SYNTHETIC"
READABLE_BODY = {"contract_id": CONTRACT_ID, "status": "READABLE"}


# ---------------------------------------------------------------------------
# Scalars
# ---------------------------------------------------------------------------


def _integer(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError("A wire integer is a non-negative int.")
    return str(value)


def _decimal(value: Decimal) -> str:
    """Exact canonical decimal text: plain notation, no trailing fractional zeros, no -0."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise TypeError("A wire decimal is a finite Decimal.")
    sign, digits, exponent = value.as_tuple()
    coefficient = list(digits)
    while isinstance(exponent, int) and exponent < 0 and coefficient and coefficient[-1] == 0:
        coefficient.pop()
        exponent += 1
    if not any(coefficient):
        return "0"
    return format(Decimal((sign, tuple(coefficient), exponent)), "f")


def _instant(value: PointInTime) -> str:
    if not isinstance(value, PointInTime):
        raise TypeError("A wire instant is a PointInTime.")
    return value.value


def _optional_instant(value: PointInTime | None) -> str | None:
    return None if value is None else _instant(value)


def _date(value: date) -> str:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError("A wire date is a plain date.")
    return value.isoformat()


def _name(value: Enum) -> str:
    if not isinstance(value, Enum) or not isinstance(value.value, str):
        raise TypeError("A wire name is a text enumeration member.")
    return value.value


def _optional_name(value: Enum | None) -> str | None:
    return None if value is None else _name(value)


def _listing(listing: ListingReference) -> dict[str, str]:
    return {"symbol": listing.symbol.value, "exchange_code": listing.exchange_code.value}


# ---------------------------------------------------------------------------
# Session discovery (declared and recorded views)
# ---------------------------------------------------------------------------


def _session_item(recorded: EquityRecordedIssuance) -> dict[str, Any]:
    issued = recorded.recommendation
    return {
        "issuance_id": issued.issuance_id,
        "recording_sequence": _integer(recorded.recording_sequence),
        "strategy": issued.strategy.identity,
        "listing": _listing(issued.listing),
        "trading_date": _date(issued.trading_date),
        "issued_at": _instant(issued.issued_at),
        "issuance_kind": _name(issued.issuance_kind),
        "actionable": issued.is_actionable,
    }


def _session(
    view: EquityRecordedSessionIssuancesView | EquityDeclaredSessionRecommendationsView,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "contract_id": CONTRACT_ID,
        "evidence_class": EVIDENCE_CLASS,
        "exchange_code": view.exchange_code.value,
        "trading_date": _date(view.trading_date),
        "recording_position": _integer(view.recording_position),
        "recording_watermark": _integer(view.recording_watermark),
        "declaration": {
            "status": _name(view.declaration),
            "complete_through": _optional_instant(view.complete_through),
        },
        "authority_reference": view.reference,
        "items": items,
    }


def declared_session_body(view: EquityDeclaredSessionRecommendationsView) -> dict[str, Any]:
    """The declared view: the EI-6A rule's items at W, in its (issued_at, issuance_id) order."""
    return _session(view, [_session_item(item) for item in view.items])


def recorded_session_body(view: EquityRecordedSessionIssuancesView) -> dict[str, Any]:
    """The recorded view: every recorded issuance at W, by recording sequence, with coverage."""
    items = []
    for item in view.items:
        body = _session_item(item.issuance)
        body["covered_by_declaration"] = item.covered_by_declaration
        items.append(body)
    return _session(view, items)


# ---------------------------------------------------------------------------
# Verified recommendation detail
# ---------------------------------------------------------------------------


def _evidence_interval(evidence: Any) -> dict[str, str]:
    return {
        "snapshot_id": evidence.reference,
        "opens_at": _instant(evidence.opens_at),
        "closes_at": _instant(evidence.closes_at),
    }


def _event(event: EquityLifecycleEvent) -> dict[str, Any]:
    superseded = event.superseded_evidence
    return {
        "sequence": _integer(event.sequence),
        "kind": _name(event.kind),
        "from_state": _name(event.from_state),
        "to_state": _name(event.to_state),
        "evaluated_at": _instant(event.evaluated_at),
        "evidence": _evidence_interval(event.evidence),
        "touched": [_name(level) for level in event.touched],
        "ordering": _name(event.ordering),
        "reason": _optional_name(event.reason),
        "deficiencies": [
            {
                "opens_at": _instant(d.opens_at),
                "closes_at": _instant(d.closes_at),
                "kind": _name(d.kind),
            }
            for d in event.deficiencies
        ],
        "cited_sequence": None if event.cited_sequence is None else _integer(event.cited_sequence),
        "superseded_evidence": None if superseded is None else _evidence_interval(superseded),
        "materiality": _optional_name(event.materiality),
    }


def _snapshot(snapshot: EquityCandleEvidenceSnapshot) -> dict[str, Any]:
    """The evidence summary of a verified SYNTHETIC snapshot; no raw journal record."""
    return {
        "snapshot_id": snapshot.snapshot_id,
        "manifest_fingerprint": snapshot.manifest_fingerprint,
        "evidence_class": _name(snapshot.evidence_class),
        "listing": _listing(snapshot.listing),
        "trading_date": _date(snapshot.trading_date),
        "timeframe": snapshot.timeframe.value,
        "currency": snapshot.currency.value,
        "window_policy_version": snapshot.window_policy_version,
        "window_opens_at": _instant(snapshot.window_opens_at),
        "window_closes_at": _instant(snapshot.window_closes_at),
        "as_of": _instant(snapshot.as_of),
        "caller_declared_issued_at": _instant(snapshot.issued_at),
        "watermark": _integer(snapshot.watermark),
        "coverage": _name(snapshot.coverage),
        "finality_policy_version": snapshot.finality_policy.version,
        "venue_reference": snapshot.venue_reference,
        "venue_provenance": _name(snapshot.venue_provenance),
        "applicability_reference": snapshot.applicability_reference,
        "applicability_provenance": _name(snapshot.applicability_provenance),
        "intervals": [
            {
                "opens_at": _instant(interval.opens_at),
                "closes_at": _instant(interval.closes_at),
                "outcome": _name(interval.outcome),
            }
            for interval in snapshot.intervals
        ],
    }


def _panel(panel: EquityEvidencePanel) -> dict[str, Any]:
    return {
        "snapshot_id": panel.snapshot_id,
        "roles": [_name(role) for role in panel.roles],
        "status": _name(panel.status),
        "reason": _optional_name(panel.reason),
        "snapshot": None if panel.snapshot is None else _snapshot(panel.snapshot),
    }


def detail_body(view: EquityRecommendationDetailView) -> dict[str, Any]:
    """The verified detail: identity, subject, timing, levels, sizing, versions, lifecycle."""
    issued = view.issuance.recommendation
    lineage = view.lineage
    levels = issued.levels
    sizing = lineage.sizing
    increment = lineage.definition.price_increment
    policy = lineage.policy_set
    research = lineage.research_reference
    return {
        "contract_id": CONTRACT_ID,
        "evidence_class": EVIDENCE_CLASS,
        "issuance": {
            "issuance_id": issued.issuance_id,
            "generation_key": issued.generation_key,
            "proposal_fingerprint": issued.proposal_fingerprint,
            "assessment_fingerprint": issued.assessment_fingerprint,
            "issuance_kind": _name(issued.issuance_kind),
            "actionable": issued.is_actionable,
            "recording_sequence": _integer(view.issuance.recording_sequence),
            "authority_reference": EQUITY_RECOMMENDATION_ISSUANCE_AUTHORITY_REFERENCE,
        },
        "subject": {
            "strategy": issued.strategy.identity,
            "listing": _listing(issued.listing),
            "trading_date": _date(issued.trading_date),
            "direction": _name(issued.direction),
        },
        "timing": {
            "decision_as_of": _instant(issued.decision_as_of),
            "issued_at": _instant(issued.issued_at),
            "eligible_from": _instant(issued.eligible_from),
            "latest_entry_bar_opens_at": _instant(issued.latest_entry_bar_opens_at),
            "modeled_exit_at": _instant(issued.modeled_exit_at),
            "timing_policy_version": issued.timing_policy_version.value,
        },
        "levels": {
            "currency": levels.currency.value,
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
            "currency": sizing.currency.value,
            "quantity": _integer(sizing.quantity),
            "entry_notional": _decimal(sizing.entry_notional),
            "entry_cost": _decimal(sizing.entry_cost),
            "stop_exit_cost": _decimal(sizing.stop_exit_cost),
            "target_exit_cost": _decimal(sizing.target_exit_cost),
            "gross_risk": _decimal(sizing.gross_risk),
            "net_risk": _decimal(sizing.net_risk),
            "gross_reward": _decimal(sizing.gross_reward),
            "net_reward": _decimal(sizing.net_reward),
            "risk_budget": _decimal(sizing.risk_budget),
            "exposure_budget": _decimal(sizing.exposure_budget),
            "price_increment": _decimal(increment.amount),
        },
        "versions": {
            "policy_set_version": policy.version.value,
            "policy_set_fingerprint": lineage.policy_set_fingerprint,
            "generation_policy_version": policy.generation_policy_version.value,
            "risk_policy_version": policy.risk_policy_version.value,
            "cost_schedule_version": policy.cost_schedule_version.value,
            "price_increment_version": policy.price_increment_version.value,
            "timing_policy_version": policy.timing_policy_version.value,
            "listing_eligibility_version": lineage.listing_eligibility_version.value,
            "universe_version": lineage.universe_version.value,
            "research_configuration_version": research.research_configuration_version.value,
            "evaluator_version": lineage.evaluator_version,
        },
        "research_reference": {
            "decision_as_of": _instant(research.decision_as_of),
            "research_decision_fingerprint": research.research_decision_fingerprint,
            "candidate_entry_fingerprint": research.candidate_entry_fingerprint,
            "evidence_snapshot_id": research.evidence_snapshot_id,
        },
        "not_assessed": [_name(check) for check in issued.not_assessed],
        "provenance_limits": {
            "policy_publication_established": lineage.policy_publication_established,
            "research_candidate_rehydrated": lineage.research_candidate_rehydrated,
        },
        "lifecycle": {
            "state": _name(view.state),
            "is_terminal": view.is_terminal,
            "outcome_class": _optional_name(view.outcome_class),
            "position": _integer(view.position),
            "events": [_event(event) for event in view.events],
        },
        "evidence": [_panel(panel) for panel in view.evidence],
    }


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


def _configuration(configuration: EquityOpeningRangeBreakoutConfiguration) -> dict[str, str]:
    return {
        "strategy": configuration.strategy.identity,
        "version": configuration.version,
        "opening_range_bars": _integer(configuration.opening_range_bars),
        "volume_multiplier": _decimal(configuration.volume_multiplier),
        "minimum_baseline_bars": _integer(configuration.minimum_baseline_bars),
        "timeframe": configuration.timeframe.value,
        "window_policy_version": configuration.window_policy_version,
    }


def _entry(entry: EquityIntradayResearchTimelineEntry) -> dict[str, Any]:
    return {
        "sequence": _integer(entry.sequence),
        "role": _name(entry.role),
        "outcome": _name(entry.decision.outcome),
        "reasons": [_name(reason) for reason in entry.decision.reasons],
        "decision_instant": _instant(entry.decision_instant),
        "snapshot_id": entry.snapshot_id,
        "manifest_fingerprint": entry.manifest_fingerprint,
        "watermark": _integer(entry.watermark),
        "research_window_closes_at": _instant(entry.research_window_closes_at),
        "decision_fingerprint": entry.decision.fingerprint,
        "entry_fingerprint": entry.fingerprint,
    }


def research_body(view: EquityResearchTimelineView) -> dict[str, Any]:
    """Persisted research and its issuance-linked generation, as far as stored facts go."""
    issuance = view.issuance
    return {
        "contract_id": CONTRACT_ID,
        "evidence_class": EVIDENCE_CLASS,
        "strategy": view.strategy.identity,
        "listing": _listing(view.listing),
        "trading_date": _date(view.trading_date),
        "timeline": {
            "status": _name(view.timeline_status),
            "configuration": (
                None if view.configuration is None else _configuration(view.configuration)
            ),
            "entries": [_entry(entry) for entry in view.entries],
        },
        "generation": {
            "status": _name(view.generation_status),
            "not_queryable_reason": _optional_name(view.not_queryable_reason),
            "generation_key": None if view.lineage is None else view.lineage.generation_key,
        },
        "issuance": {
            "status": _name(view.issuance_status),
            "issuance_id": None if issuance is None else issuance.recommendation.issuance_id,
            "recording_sequence": (
                None if issuance is None else _integer(issuance.recording_sequence)
            ),
            "issuance_kind": (
                None if issuance is None else _name(issuance.recommendation.issuance_kind)
            ),
            "actionable": None if issuance is None else issuance.recommendation.is_actionable,
        },
    }
