"""The fixed expected identity of the sealed synthetic journey (EI7E-D05A, D05D).

A database is never trusted to state its own expected values. The values below
are fixed here, versioned by ``PROFILE_ID``, and each one was established by
accepted EI-7G G2 or EI-7H H1 evidence before this verifier existed:

- northstar-api ``tests/test_ei7g_synthetic_journey_operator.py``,
  ``test_sj14_identities_are_stable_and_exact`` (the issuance identity, the
  generation key, the policy-set and candidate-entry fingerprints, ``T``);
- ``tests/test_ei7h_local_integrated_acceptance.py``,
  ``test_h1_p03_every_get_family_answers_the_journey_exactly`` (the session,
  detail, timing, levels, sizing, versions, lifecycle and research facts),
  ``test_h1_j01_identities_agree_across_endpoints_and_with_the_operator``
  (every evidence panel available) and
  ``test_h1_j02_historical_watermarks_over_the_journey_keep_n_and_w_distinct``
  (the views at every watermark W from 0 to N);
- the G2 fixture row counts of the journey (``ROW_COUNTS``).

``tests/test_ei7e_d05_t1_sealed_db_verifier.py`` checks every value here
against those accepted sources, so this copy cannot drift from them. Facts the
accepted evidence does not fix (for example the proposal and assessment
fingerprints) are not invented here: the manifest records them as observed,
and only an approved manifest pins them.

Nothing here reads a file, a clock or a database.
"""

from __future__ import annotations

from datetime import date
from types import MappingProxyType
from typing import Any

from northstar_core.domain.value_objects import ListingReference
from northstar_core.foundation.value_objects import ExchangeCode, Symbol
from northstar_core.strategy import StrategyIdentity

PROFILE_ID = "northstar.equity-sealed-journey-profile/1"
SOURCE_IDENTITY = "SYNTHETIC/ei7g-synthetic-journey"

EXCHANGE = "NSE"
SYMBOL = "TCS"
TRADING_DAY = "2026-08-19"
STRATEGY = "ei7g-synthetic-journey-orb-vwap-volume"

ISSUANCE_ID = "eiris1-sha256:450d39807bbc6075f5bf9803c97c9e9524aa5fd6946b33d1b571b7e208cdb2b7"
GENERATION_KEY = "eirk1-sha256:13e21b6eaace351e877fd85808bfc6bcfe06906409cd61f691a17bc593ef05e9"
POLICY_SET_FINGERPRINT = (
    "eirs1-sha256:a514c5c01af0e59f980945331c4f2cfa29330d091824c298cbea9e47fff5c9f8"
)
CANDIDATE_ENTRY_FINGERPRINT = (
    "eirt1-sha256:a54b7906a1f3f0b176626762f458c72e0dd5613cde0ffe63fae2cf3df097e6a2"
)

HISTORY_BOUNDARY = "2026-08-19T04:13:29.999999Z"  # B, declared complete before issuance
MODELED_ISSUANCE = "2026-08-19T04:13:30Z"  # T
LATER_DECLARATION = "2026-08-19T04:14:00Z"
RECORDING_POSITION = 3

ROW_COUNTS = MappingProxyType(
    {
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
)


def exchange_code() -> ExchangeCode:
    return ExchangeCode(EXCHANGE)


def trading_date() -> date:
    return date.fromisoformat(TRADING_DAY)


def listing() -> ListingReference:
    return ListingReference(Symbol(SYMBOL), exchange_code())


def strategy() -> StrategyIdentity:
    return StrategyIdentity(STRATEGY)


def _listing_facts() -> dict[str, str]:
    return {"symbol": SYMBOL, "exchange_code": EXCHANGE}


def _watermark(declaration: str, through: str | None, recorded: list[Any], declared: list[str]):
    return {
        "recording_position": str(RECORDING_POSITION),
        "declaration": declaration,
        "complete_through": through,
        "recorded": recorded,
        "declared": declared,
    }


def expected_checked_facts() -> dict[str, Any]:
    """The facts every verified database must hold exactly (a fresh copy each call)."""
    return {
        "session": {"exchange_code": EXCHANGE, "trading_date": TRADING_DAY},
        "recording_position": str(RECORDING_POSITION),
        "watermarks": {
            "0": _watermark("NONE", None, [], []),
            "1": _watermark("DECLARED", HISTORY_BOUNDARY, [], []),
            "2": _watermark("DECLARED", HISTORY_BOUNDARY, [[ISSUANCE_ID, "2", False]], []),
            "3": _watermark(
                "DECLARED", LATER_DECLARATION, [[ISSUANCE_ID, "2", True]], [ISSUANCE_ID]
            ),
        },
        "issuance": {
            "issuance_id": ISSUANCE_ID,
            "generation_key": GENERATION_KEY,
            "recording_sequence": "2",
            "issuance_kind": "MODELED",
            "actionable": False,
            "strategy": STRATEGY,
            "listing": _listing_facts(),
            "trading_date": TRADING_DAY,
            "issued_at": MODELED_ISSUANCE,
            "direction": "LONG",
        },
        "timing": {
            "decision_as_of": "2026-08-19T04:11:00Z",
            "issued_at": MODELED_ISSUANCE,
            "eligible_from": "2026-08-19T04:15:00Z",
            "latest_entry_bar_opens_at": "2026-08-19T05:15:00Z",
            "modeled_exit_at": "2026-08-19T08:30:00Z",
            "timing_policy_version": "synthetic-ei7g-timing/1",
        },
        "levels": {
            "entry_zone": {"low": "252.25", "high": "253.5"},
            "stop": "249",
            "target": "262.5",
            "worst_entry": "253.5",
            "risk_per_share": "4.5",
            "reward_per_share": "9",
        },
        "sizing": {"quantity": "493", "risk_budget": "2500"},
        "versions": {
            "policy_set_fingerprint": POLICY_SET_FINGERPRINT,
            "listing_eligibility_version": "synthetic-ei7g-eligibility/1",
            "evaluator_version": "northstar.equity-recommendation-evaluator/2",
        },
        "research_reference": {"candidate_entry_fingerprint": CANDIDATE_ENTRY_FINGERPRINT},
        "lifecycle": {
            "state": "ACTIVE",
            "is_terminal": False,
            "position": "2",
            "events": [
                ["ENTRY_WINDOW_OPENED", "2026-08-19T04:16:00Z"],
                ["ENTRY_ACTIVATED", "2026-08-19T04:21:00Z"],
            ],
        },
        "evidence_panels_available": True,
        "research": {
            "strategy": STRATEGY,
            "listing": _listing_facts(),
            "trading_date": TRADING_DAY,
            "entries": [
                ["NO_SIGNAL", "NO_SIGNAL"],
                ["CANDIDATE", "LONG_CANDIDATE"],
                ["REPEAT_QUALIFYING", "LONG_CANDIDATE"],
            ],
            "no_signal_reasons": ["NO_POST_OPENING_RANGE_INTERVAL"],
            "generation_status": "PROPOSED",
            "generation_key": GENERATION_KEY,
            "issuance_id": ISSUANCE_ID,
        },
        "row_counts": dict(ROW_COUNTS),
    }
