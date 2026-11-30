"""EI-7G G2 AR: the operator's architecture -- static source checks and runtime facts.

The operator is a separately governed writer (EI7-CF7-1): its own package
outside ``northstar_api.equity``, never imported by E1 or the Futures
application, reached by no HTTP route, composing only accepted Application
use cases over accepted Infrastructure adapters (EI4-D11), with no clock,
scheduler, network, broker, test or Futures dependency.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import subprocess
import sys
from pathlib import Path

from equity_operator_fixtures import operator_environment

import northstar_api

_PACKAGE = Path(northstar_api.__file__).resolve().parent
_OPERATOR = _PACKAGE / "equity_operator"
_EQUITY = _PACKAGE / "equity"
_MODULES = sorted(_OPERATOR.glob("*.py"))


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


def _imported_names(path: Path) -> set[str]:
    return {a.name for n in ast.walk(_tree(path)) if isinstance(n, ast.ImportFrom) for a in n.names}


def _names(path: Path) -> set[str]:
    tree = _tree(path)
    return {n.attr if isinstance(n, ast.Attribute) else n.id for n in ast.walk(tree)
            if isinstance(n, ast.Attribute | ast.Name)}  # fmt: skip


def _strings(path: Path) -> list[str]:
    return [n.value for n in ast.walk(_tree(path))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]  # fmt: skip


def test_ar01_the_operator_is_its_own_package_outside_the_e1_read_package() -> None:
    assert [p.name for p in _MODULES] == [
        "__init__.py", "cli.py", "journey.py", "lock.py", "target.py", "world.py",
    ]  # fmt: skip
    assert not _OPERATOR.is_relative_to(_EQUITY)


def test_ar02_nothing_outside_the_operator_imports_it() -> None:
    for path in sorted(_PACKAGE.rglob("*.py")):
        if path.is_relative_to(_OPERATOR):
            continue
        assert not [m for m in _imports(path) if "equity_operator" in m], path
        assert "equity_operator" not in path.read_text(encoding="utf-8"), path


def test_ar03_the_operator_never_loads_futures_e1_http_or_test_code() -> None:
    forbidden = (
        "northstar_api.app", "northstar_api.routers", "northstar_api.runtime",
        "northstar_api.settings", "northstar_api.cli", "northstar_api.operations",
        "northstar_api.equity.", "northstar_api.futures", "northstar_api.schemas",
        "fastapi", "starlette", "uvicorn", "httpx", "requests", "urllib", "http", "socket",
        "tests", "pytest", "unittest", "databento", "upstox",
    )  # fmt: skip
    for path in _MODULES:
        imported = _imports(path)
        bad = [m for m in imported if m == "northstar_api.equity" or m.startswith(forbidden)]
        assert not bad, (path.name, bad)
        operator_local = [m for m in imported if m.startswith("northstar_api")]
        assert all(m.startswith("northstar_api.equity_operator") for m in operator_local), path


def test_ar04_no_clock_scheduler_randomness_or_background_work() -> None:
    forbidden_modules = {"time", "random", "uuid", "secrets", "threading", "sched", "asyncio",
                         "multiprocessing", "concurrent", "subprocess", "signal"}  # fmt: skip
    forbidden_names = {"now", "today", "utcnow", "time_ns", "perf_counter", "monotonic",
                       "sleep", "uuid4", "randint", "Thread", "Timer"}  # fmt: skip
    for path in _MODULES:
        assert not {m.split(".")[0] for m in _imports(path)} & forbidden_modules, path
        assert not _names(path) & forbidden_names, (path.name, _names(path) & forbidden_names)


def test_ar05_no_sql_writes_and_sqlite_only_for_the_read_only_target_inspection() -> None:
    writes = tuple(f"{word} " for word in (
        "INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "ATTACH", "DETACH",
        "VACUUM", "REINDEX", "BEGIN", "COMMIT", "SAVEPOINT", "PRAGMA journal_mode =",
    ))  # fmt: skip
    for path in _MODULES:
        for text in _strings(path):
            assert not text.lstrip().upper().startswith(writes), (path.name, text[:40])
        if path.name != "target.py":
            assert "sqlite3" not in _imports(path), path.name
            assert not [t for t in _strings(path) if t.lstrip().upper().startswith("SELECT")]
    target = (_OPERATOR / "target.py").read_text(encoding="utf-8")
    assert target.count("sqlite3.connect(") == 2
    assert 'sqlite3.connect(":memory:")' in target  # the accepted initializers, compared only
    assert '?mode=ro", uri=True)' in target and "PRAGMA query_only = ON" in target


def test_ar06_writes_are_composed_only_from_accepted_use_cases_and_adapters() -> None:
    journey = _OPERATOR / "journey.py"
    names = _imported_names(journey)
    persistence = {
        a.name for n in ast.walk(_tree(journey))
        if isinstance(n, ast.ImportFrom) and n.module == "northstar_infrastructure.persistence"
        for a in n.names
    }  # fmt: skip
    assert persistence and all(name.startswith("SQLiteEquity") for name in persistence)
    assert not [n for n in names if n.startswith("initialize_")]  # stores establish their own
    assert not [n for n in names if n.startswith("_")]  # no private seam of any layer
    assert not [n for n in _names(journey) if "Authorization" in n or n.startswith("Verified")]
    for path in _MODULES:  # no store, authority or record is constructed outside journey.py
        if path.name in {"journey.py", "target.py"}:
            continue
        assert not [m for m in _imports(path) if m.startswith("northstar_infrastructure")], path
    target_names = _imported_names(_OPERATOR / "target.py")
    assert all(n.startswith("initialize_equity_") for n in target_names
               if n.startswith("initialize"))  # fmt: skip
    for use_case in (
        "IngestSyntheticEquityCandleEventsUseCase", "IssueEquityResearchEvidenceUseCase",
        "AdvanceEquityIntradayResearchTimelineUseCase", "PublishEquitySyntheticPoliciesUseCase",
        "DeclareEquitySessionIssuanceCompletenessUseCase",
        "GenerateEquityTradeRecommendationUseCase", "RecordEquityRecommendationGenerationUseCase",
        "IssueEquityTradeRecommendationUseCase", "RecordEquityRecommendationLifecycleUseCase",
        "MonitorEquityRecommendationLifecyclesUseCase",
        "AuthoritativeEquitySessionRecommendationHistorySource",
        "CatalogEquitySyntheticRecommendationReferences",
    ):  # fmt: skip
        assert use_case in names, use_case
    assert "SyntheticListingEligibilitySource" in names  # EI-7G G1, never a test double


def test_ar07_the_world_is_synthetic_and_names_no_test_fixture() -> None:
    from northstar_api.equity_operator import world as W

    assert W.EVALUATOR_VERSION == "northstar.equity-recommendation-evaluator/2"
    versions = [W.ELIGIBILITY_VERSION, W.ELIGIBILITY.universe_version, W.POLICY_SET.version,
                *[getattr(W.POLICY_SET, f) for f in (
                    "generation_policy_version", "risk_policy_version", "cost_schedule_version",
                    "price_increment_version", "timing_policy_version")]]  # fmt: skip
    assert all(v.value.startswith("synthetic-ei7g-") for v in versions)
    assert W.FINALITY.permits_synthetic and W.FINALITY.version.startswith("synthetic-ei7g-")
    assert W.ELIGIBILITY.provenance.startswith("synthetic-")
    assert W.TRADING_DATE.isoformat() <= "2026-10-19"
    text = (_OPERATOR / "world.py").read_text(encoding="utf-8")
    assert "ei4e" not in text.replace("EI-4E", "")


def test_ar08_no_http_route_reaches_a_writer() -> None:
    from northstar_api.equity.app import create_equity_app_from_environment

    app = create_equity_app_from_environment({})
    methods = {m for route in app.routes for m in (getattr(route, "methods", None) or ())}
    assert methods <= {"GET", "HEAD"}
    for path in sorted(_PACKAGE.rglob("*.py")):
        if path.is_relative_to(_OPERATOR):
            continue
        assert "SyntheticJourney" not in path.read_text(encoding="utf-8"), path


def test_ar09_only_the_approved_console_script_is_added() -> None:
    distribution = importlib.metadata.distribution("northstar-api")
    scripts = {e.name: e.value for e in distribution.entry_points if e.group == "console_scripts"}
    assert scripts == {
        "northstar-api": "northstar_api:main",
        "northstar": "northstar_api.cli:main",
        "northstar-equity-api": "northstar_api.equity:main",
        "northstar-equity-operator": "northstar_api.equity_operator:main",
        # EI7E-D05 D05-T1 (owner decision Z1): the read-only verifier, not an operator command.
        "northstar-equity-db-verify": "northstar_api.equity_db_verify:main",
    }


_IMPORT_ONLY = """
import json, sys
import northstar_api.equity_operator as operator
print(json.dumps(sorted(m for m in sys.modules if m.startswith(("northstar_api",
    "northstar_infrastructure", "fastapi")))))
"""


def test_ar10_importing_the_operator_package_builds_opens_and_loads_nothing(
    tmp_path: Path,
) -> None:
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _IMPORT_ONLY],
        cwd=tmp_path,
        env=operator_environment(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == ["northstar_api", "northstar_api.equity_operator"]
    assert list(tmp_path.iterdir()) == []


def test_ar11_the_cli_offers_only_journey_build_with_no_force_or_status() -> None:
    from northstar_api.equity_operator.cli import _parser

    parser = _parser()
    groups = [a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction"]
    (group,) = groups
    assert list(group.choices) == ["journey"]
    journey = group.choices["journey"]
    (actions,) = [a for a in journey._actions if a.__class__.__name__ == "_SubParsersAction"]
    assert list(actions.choices) == ["build"]
    build = actions.choices["build"]
    options = {o for a in build._actions for o in a.option_strings}
    assert options == {"-h", "--help", "--database"}
    text = " ".join(_strings(_OPERATOR / "cli.py"))
    assert "--force" not in options and "status" not in [*group.choices, *actions.choices]
    assert "environ.get" not in (_OPERATOR / "cli.py").read_text(encoding="utf-8")
    assert "NORTHSTAR" not in text  # the target never comes from an environment fallback


def test_ar12_the_futures_lock_and_runtime_are_untouched_and_unimported() -> None:
    lock = (_OPERATOR / "lock.py").read_text(encoding="utf-8")
    assert "northstar_api.runtime" not in _imports(_OPERATOR / "lock.py")
    assert "northstar_api.operations_lock" not in "".join(m for p in _MODULES for m in _imports(p))
    assert "flock" in lock and "msvcrt" in lock and "LK_NBLCK" in lock
