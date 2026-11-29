"""The one fixed synthetic world the EI-7G operator builds (EI7-CF7-4).

Every value here is SYNTHETIC: invented for the journey and approved for
nothing. No price, volume, calibration, latency, cutoff, capital, cost rate,
increment or eligibility answer is an exchange fact, a broker tariff or an
approved trading parameter (EI4-D4, EI4-D7).

The calibration is the one the accepted EI-4E acceptance established on the
same session: the opening range of bars 1 to 4 (high 252, low 249), the first
qualifying close above it at bar 5 (253.5, decided at the 09:41 snapshot), a
modeled issuance 150 seconds later at ``T`` = 09:43:30 IST and a PROPOSED
synthetic recommendation (entry zone 252.25 to 253.5, stop 249, target
262.5). Only the labels differ: every identity names ``ei7g``, so the
operator's world is never mistaken for a test fixture's.

The session is NSE, 2026-08-19. The reviewed production venue-day reference
states it as a NORMAL_SESSION (it is on or before the accepted coverage
horizon, 2026-10-19, but that alone proves nothing); the operator confirms
it at every build, before anything is written.

Instants
--------
- research snapshots at 09:36, 09:41 and 09:46 IST: NO_SIGNAL, the first
  CANDIDATE, REPEAT_QUALIFYING;
- ``T`` = 09:43:30 IST, the modeled issuance the timing policy defines from
  the 09:41 decision; ``B`` = ``T`` - 1 microsecond, the only history
  boundary version-2 generation accepts (N10);
- ``LATER_DECLARATION`` = 09:44 IST, covering the issuance;
- lifecycle evidence: bar 7 (09:45 to 09:50 IST) touches the entry zone only;
  snapshots at 09:46:30 (bar 7 not ended) and 09:51 (bar 7 final);
- ``MONITORING_INSTANT`` = 09:52 IST. What the monitor records is decided by
  Core over that evidence; nothing here states a lifecycle outcome.

Each journal append is stamped with a fixed synthetic instant derived from the
record's position (``journaled_at``), never with the wall clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal

from northstar_application.application_services import (
    NSE_EQUITY_INTRADAY_V1_RESEARCH_WINDOW,
    EquityCandleFinalityPolicy,
    EquityOpeningRangeBreakoutConfiguration,
    EquityResolvedSyntheticPolicySet,
    EquitySyntheticPolicyBundle,
    EquitySyntheticPolicySetReference,
    EquityTradeRecommendationRequest,
)
from northstar_application.ports import (
    EquityListingApplicabilityClassification,
    EquitySyntheticEligibilityCriterion,
    EquitySyntheticEligibilityFinding,
    EquitySyntheticEligibilityVerdict,
    EquitySyntheticEntryTimingPolicy,
    EquitySyntheticListingEligibility,
)
from northstar_core.domain.value_objects import ListingReference
from northstar_core.foundation.value_objects import (
    Currency,
    ExchangeCode,
    Money,
    PointInTime,
    Symbol,
)
from northstar_core.recommendations.equity import (
    EquityCostSide,
    EquityPriceIncrement,
    EquitySyntheticCostComponent,
    EquitySyntheticCostSchedule,
    EquitySyntheticGenerationPolicy,
    EquitySyntheticRiskPolicy,
    EquitySyntheticVersion,
)
from northstar_core.strategy import StrategyIdentity

_IST = timezone(timedelta(hours=5, minutes=30))

NSE = ExchangeCode("NSE")
INR = Currency("INR")
LISTING = ListingReference(Symbol("TCS"), NSE)
TRADING_DATE = date(2026, 8, 19)
LABEL = "ei7g"

SOURCE_ID = "synthetic-ei7g-journey-source"
EVENTS_VERSION = "ei7g-journey/1"
FINALITY = EquityCandleFinalityPolicy("synthetic-ei7g-finality/1", frozenset({SOURCE_ID}), True)
APPLICABILITY_VERSION = "synthetic-ei7g-applicability/1"
APPLICABILITY_CLASSIFICATION = (
    EquityListingApplicabilityClassification.ELIGIBLE_FOR_NORMAL_RESEARCH_WINDOW
)
APPLICABILITY_REASON = "synthetic EI-7G journey listing applicability"

CONFIGURATION = EquityOpeningRangeBreakoutConfiguration(
    strategy=StrategyIdentity("ei7g-synthetic-journey-orb-vwap-volume"),
    version="synthetic-ei7g-research/1",
    opening_range_bars=4,
    volume_multiplier=Decimal("1"),
    minimum_baseline_bars=3,
)
EVALUATOR_VERSION = "northstar.equity-recommendation-evaluator/2"


def ist(hour: int, minute: int, second: int = 0, microsecond: int = 0) -> PointInTime:
    """The canonical UTC PointInTime of an IST wall-clock instant on the trading date."""
    moment = datetime(
        TRADING_DATE.year, TRADING_DATE.month, TRADING_DATE.day,
        hour, minute, second, microsecond, tzinfo=_IST,
    )  # fmt: skip
    return PointInTime(moment.astimezone(UTC).isoformat().replace("+00:00", "Z"))


def bar_end(index: int) -> PointInTime:
    """The end of five-minute bar ``index``; bar 1 ends 09:20 IST."""
    opens = datetime(TRADING_DATE.year, TRADING_DATE.month, TRADING_DATE.day, 9, 15, tzinfo=_IST)
    end = opens + timedelta(minutes=5 * index)
    return PointInTime(end.astimezone(UTC).isoformat().replace("+00:00", "Z"))


# Bars 1-4 form the opening range (high 252, low 249); bar 5 closes above it
# (the first qualifying decision, at 09:41); bar 6 qualifies again; bar 7
# touches the entry zone only. The source's volume rises every bar.
BARS: tuple[tuple[int, tuple[str, str, str, str]], ...] = (
    (1, ("250", "251", "249", "250.5")),
    (2, ("250.5", "252", "250", "251.5")),
    (3, ("251.5", "252", "250.5", "251")),
    (4, ("251", "251.8", "250.2", "251.2")),
    (5, ("251.2", "254", "251", "253.5")),
    (6, ("253.5", "255", "253", "254.5")),
    (7, ("253.8", "254.2", "253", "253.4")),
)
JOURNALED_FROM = datetime(2026, 8, 19, 10, 30, tzinfo=UTC)  # after the 15:30 IST close


def journaled_at(position: int) -> datetime:
    """The fixed synthetic journal instant of the record at ``position`` (0-based)."""
    return JOURNALED_FROM + timedelta(seconds=position + 1)


RESEARCH_SNAPSHOTS = (ist(9, 36), ist(9, 41), ist(9, 46))
LIFECYCLE_SNAPSHOTS = (ist(9, 46, 30), ist(9, 51))
SNAPSHOTS = RESEARCH_SNAPSHOTS + LIFECYCLE_SNAPSHOTS

MODELED_ISSUANCE = ist(9, 43, 30)  # T: the 09:41 decision + 150 s (timing policy)
HISTORY_BOUNDARY = ist(9, 43, 29, 999999)  # B = T - 1 us (N10)
LATER_DECLARATION = ist(9, 44)
MONITORING_INSTANT = ist(9, 52)


def version(name: str) -> EquitySyntheticVersion:
    return EquitySyntheticVersion(f"synthetic-{LABEL}-{name}")


TIMING_POLICY = EquitySyntheticEntryTimingPolicy(
    version=version("timing/1"),
    exchange_code=NSE,
    research_window_policy_version=NSE_EQUITY_INTRADAY_V1_RESEARCH_WINDOW.version,
    latest_signal_bar_end=time(10, 30),
    latest_entry_bar_opening=time(10, 45),
    modeled_exit_boundary=time(14, 0),
    minimum_remaining_session=timedelta(minutes=60),
    modeled_issuance_latency=timedelta(seconds=150),
)
GENERATION_POLICY = EquitySyntheticGenerationPolicy(
    version("generation/1"), Decimal("0.005"), Decimal("0"), Decimal("2"), Decimal("1.5")
)
RISK_POLICY = EquitySyntheticRiskPolicy(
    version("risk/1"), Money(Decimal("500000"), INR), Decimal("0.005"), Decimal("0.25")
)
COST_SCHEDULE = EquitySyntheticCostSchedule(
    version("costs/1"),
    INR,
    (
        EquitySyntheticCostComponent(
            "synthetic-ei7g-entry", EquityCostSide.ENTRY, Decimal("0.0004"), Decimal(0),
            Decimal(20),
        ),
        EquitySyntheticCostComponent(
            "synthetic-ei7g-exit", EquityCostSide.EXIT, Decimal("0.0006"), Decimal(0),
            Decimal(20),
        ),
    ),
    Decimal("0.0003"),
    Decimal("0.01"),
)  # fmt: skip
PRICE_INCREMENT = EquityPriceIncrement(Decimal("0.05"), version("increment/1"))

POLICY_SET = EquitySyntheticPolicySetReference(
    version("set/1"),
    generation_policy_version=GENERATION_POLICY.version,
    risk_policy_version=RISK_POLICY.version,
    cost_schedule_version=COST_SCHEDULE.version,
    price_increment_version=PRICE_INCREMENT.version,
    timing_policy_version=TIMING_POLICY.version,
)
RESOLVED_POLICY_SET = EquityResolvedSyntheticPolicySet(
    reference=POLICY_SET,
    generation_policy=GENERATION_POLICY,
    risk_policy=RISK_POLICY,
    cost_schedule=COST_SCHEDULE,
    price_increment=PRICE_INCREMENT,
    timing_policy=TIMING_POLICY,
)
POLICY_BUNDLE = EquitySyntheticPolicyBundle.of(RESOLVED_POLICY_SET)

ELIGIBILITY_VERSION = version("eligibility/1")
ELIGIBILITY = EquitySyntheticListingEligibility(
    version=ELIGIBILITY_VERSION,
    universe_version=version("universe/1"),
    listing=LISTING,
    trading_date=TRADING_DATE,
    findings=tuple(
        EquitySyntheticEligibilityFinding(
            criterion,
            EquitySyntheticEligibilityVerdict.ELIGIBLE,
            "synthetic EI-7G journey reference; not production authority",
        )
        for criterion in EquitySyntheticEligibilityCriterion
    ),
    provenance="synthetic-ei7g-journey-eligibility",
)

REQUEST = EquityTradeRecommendationRequest(
    configuration=CONFIGURATION,
    listing=LISTING,
    trading_date=TRADING_DATE,
    policy_set=POLICY_SET,
    listing_eligibility_version=ELIGIBILITY_VERSION,
)


@dataclass(frozen=True, slots=True)
class WorldIdentity:
    """The plain identities that every row of an operator-built database must carry."""

    symbol: str = LISTING.symbol.value
    exchange_code: str = NSE.value
    trading_date: str = TRADING_DATE.isoformat()
    strategy: str = CONFIGURATION.strategy.identity
    source_id: str = SOURCE_ID
    finality_policy_version: str = FINALITY.version
    configuration_version: str = CONFIGURATION.version
    policy_set_version: str = POLICY_SET.version.value
    policy_version_prefix: str = f"synthetic-{LABEL}-"
    issuance_kind: str = "MODELED"
    evidence_class: str = "SYNTHETIC"
    declarations: tuple[str, ...] = (HISTORY_BOUNDARY.value, LATER_DECLARATION.value)


WORLD = WorldIdentity()
