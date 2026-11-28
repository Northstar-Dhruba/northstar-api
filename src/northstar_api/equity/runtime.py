"""Composition root of the dedicated Equity read application (EI-7E E1; EI7E-D01).

This module, and only this module of the Equity package, chooses concrete
Infrastructure adapters: the EI-7D strictly read-only SQLite readers and the
EI-7E P2 dependency probe, all over one configured Equity file. It composes
them into the EI-7C query use cases. Route modules receive only the
Application-level objects held by ``EquityRuntime`` and import no
Infrastructure type (EI-7 Decision Register, section 13.3, item 2).

Construction opens nothing: every adapter holds only the path until a request
calls it, and then reads through ``mode=ro`` with ``query_only`` confirmed. No
writer, recorder, issuer, monitor, scheduler, schema initializer or Futures
runtime is constructed, imported or reachable from here (EI4-D11; EI7-CF5-C).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from northstar_application.application_services import (
    GetEquityRecommendationDetailUseCase,
    GetEquityResearchTimelineUseCase,
    ListEquityDeclaredSessionRecommendationsUseCase,
    ListEquityRecordedSessionIssuancesUseCase,
)
from northstar_application.ports import EquityReadDependencyProbe
from northstar_infrastructure.persistence import (
    SQLiteReadOnlyEquityCandleEvidenceSnapshotReader,
    SQLiteReadOnlyEquityIntradayResearchTimelineReader,
    SQLiteReadOnlyEquityReadDependencyProbe,
    SQLiteReadOnlyEquityRecommendationGenerationReader,
    SQLiteReadOnlyEquityRecommendationIssuanceReader,
    SQLiteReadOnlyEquityRecommendationLifecycleReader,
)


@dataclass(frozen=True, slots=True)
class EquityRuntime:
    """The Application-level read objects behind the five Equity route families."""

    probe: EquityReadDependencyProbe
    declared_sessions: ListEquityDeclaredSessionRecommendationsUseCase
    recorded_sessions: ListEquityRecordedSessionIssuancesUseCase
    detail: GetEquityRecommendationDetailUseCase
    research: GetEquityResearchTimelineUseCase


def build_equity_runtime(database_path: Path) -> EquityRuntime:
    """Compose the read-only Equity runtime over one file; opens and creates nothing."""
    if not isinstance(database_path, Path):
        raise TypeError("database_path must be a Path.")
    issuances = SQLiteReadOnlyEquityRecommendationIssuanceReader(database_path)
    lifecycles = SQLiteReadOnlyEquityRecommendationLifecycleReader(database_path)
    generations = SQLiteReadOnlyEquityRecommendationGenerationReader(database_path)
    timelines = SQLiteReadOnlyEquityIntradayResearchTimelineReader(database_path)
    snapshots = SQLiteReadOnlyEquityCandleEvidenceSnapshotReader(database_path)
    return EquityRuntime(
        probe=SQLiteReadOnlyEquityReadDependencyProbe(database_path),
        declared_sessions=ListEquityDeclaredSessionRecommendationsUseCase(issuances),
        recorded_sessions=ListEquityRecordedSessionIssuancesUseCase(issuances),
        detail=GetEquityRecommendationDetailUseCase(lifecycles, generations, snapshots),
        research=GetEquityResearchTimelineUseCase(timelines, snapshots, issuances, generations),
    )
