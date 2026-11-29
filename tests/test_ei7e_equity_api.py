"""EI-7E E1: the dedicated Equity application at its boundary, with injected fakes.

The application boundary of the EI-7 Decision Register, sections 13.3, 14.2
and 15 (EI7E-D01 to EI7E-D07B), and design section 25: exactly five GET
families; EQUITY_NOT_CONFIGURED before request validation; the approved error
envelope for every recognized failure with fixed messages; the non-contract
fallback for anything else; no documentation route, redirect, CORS or debug
output; the existing Futures application untouched; settings path safety; and
the dedicated entry point. Readers here are TEST-ONLY fakes; real SQLite is
exercised in test_ei7e_equity_sqlite_integration.py.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import API_ROOT, assert_contract_body, assert_error, call
from northstar_application.application_services import (
    EquityReadQueryRefusal,
    EquityReadQueryRefusedError,
)
from northstar_application.ports import (
    EquityReadDependencyProbeOutcome,
    EquityReadDependencyProbeResult,
    EquityReadDependencyUnavailableError,
    EquityReadStorageIntegrityCondition,
    EquityReadStorageIntegrityError,
)

import northstar_api
from northstar_api.equity import cli, errors
from northstar_api.equity.app import EQUITY_ROUTES, create_equity_app
from northstar_api.equity.runtime import EquityRuntime, build_equity_runtime
from northstar_api.equity.settings import (
    EquityConfigurationError,
    load_equity_database_path,
)

_R = EquityReadQueryRefusal
_SRC = API_ROOT / "src" / "northstar_api"
_EQUITY = _SRC / "equity"
_SECRET = "C:/secret/northstar-equity.sqlite3"
_SENSITIVE = (_SECRET, "SELECT issuance_id FROM equity_recommendation_issuances", "unable to open")
_ID = "eiris1-sha256:" + "a" * 64
_STRATEGY = "ZWk0ZS1hY2NlcHRhbmNlLW9yYi12d2FwLXZvbHVtZQ"  # ei4e-acceptance-orb-vwap-volume
_PATHS = {
    "health": "/equity/health",
    "declared": "/equity/sessions/NSE/2026-08-19/recommendations",
    "recorded": "/equity/sessions/NSE/2026-08-19/recorded-issuances",
    "detail": f"/equity/recommendations/{_ID}",
    "research": f"/equity/research/{_STRATEGY}/NSE/TCS/2026-08-19",
}
_STATUS = {
    "ISSUANCE_NOT_FOUND": (404, False),
    "WATERMARK_AHEAD": (409, False),
    "DISCOVERY_LIMIT_EXCEEDED": (409, False),
    "EVIDENCE_CLASS_UNSUPPORTED": (409, False),
    "UNSUPPORTED_SCOPE": (422, False),
    "PERSISTED_AUTHORITY_INVALID": (500, False),
    "LIFECYCLE_HISTORY_INVALID": (500, False),
    "DEPENDENCY_UNAVAILABLE": (503, True),
    "EQUITY_NOT_CONFIGURED": (503, False),
}


class _Fake:
    """TEST-ONLY: a use case or probe that records calls and raises what it is given."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error, self.calls = error, []

    def execute(self, *args: Any) -> Any:
        self.calls.append(args)
        if self.error is not None:
            raise self.error
        raise AssertionError("success bodies are exercised over real SQLite")

    def probe(self) -> EquityReadDependencyProbeResult:
        self.calls.append(())
        if self.error is not None:
            raise self.error
        return EquityReadDependencyProbeResult(EquityReadDependencyProbeOutcome.READABLE)


def _runtime(error: BaseException | None = None) -> tuple[EquityRuntime, dict[str, _Fake]]:
    fakes = {name: _Fake(error) for name in ("probe", "declared", "recorded", "detail", "research")}
    runtime = EquityRuntime(
        probe=fakes["probe"],  # type: ignore[arg-type]
        declared_sessions=fakes["declared"],  # type: ignore[arg-type]
        recorded_sessions=fakes["recorded"],  # type: ignore[arg-type]
        detail=fakes["detail"],  # type: ignore[arg-type]
        research=fakes["research"],  # type: ignore[arg-type]
    )
    return runtime, fakes


def _chained(error: BaseException) -> BaseException:
    try:
        raise RuntimeError(" | ".join(_SENSITIVE))
    except RuntimeError as cause:
        error.__cause__ = cause
    return error


def _no_leak(response: Any) -> None:
    for fragment in _SENSITIVE:
        assert fragment not in response.text, fragment
    for marker in ("Traceback", "sqlite3", "northstar_", 'File "', "Error:"):
        assert marker not in response.text, marker


# ======================================================================
# Not configured, and the fixed order of checks
# ======================================================================


@pytest.mark.parametrize("route", sorted(_PATHS))
def test_u01_every_route_answers_not_configured_without_a_runtime(route: str) -> None:
    response = call(create_equity_app(None), _PATHS[route])
    assert_error(response, "EQUITY_NOT_CONFIGURED", 503, False)


@pytest.mark.parametrize(
    ("path", "query"),
    [
        ("/equity/health", "bogus=1"),
        ("/equity/sessions/nse/2026-02-30/recommendations", "watermark=-1"),
        ("/equity/sessions/NSE/2026-08-19/recorded-issuances", "watermark=1&watermark=2"),
        ("/equity/recommendations/not-an-identity", ""),
        ("/equity/research/not=canonical/NSE/tcs/19-08-2026", ""),
    ],
)
def test_u02_not_configured_precedes_request_validation(path: str, query: str) -> None:
    assert_error(call(create_equity_app(None), path, query), "EQUITY_NOT_CONFIGURED", 503, False)


@pytest.mark.parametrize(
    ("route", "path", "query"),
    [
        ("probe", "/equity/health", "watermark=1"),
        ("declared", "/equity/sessions/nse/2026-08-19/recommendations", ""),
        ("declared", "/equity/sessions/NSE/2026-02-30/recommendations", ""),
        ("declared", "/equity/sessions/NSE/2026-08-19/recommendations", "watermark=01"),
        ("recorded", "/equity/sessions/NSE/2026-08-19/recorded-issuances", "bogus=1"),
        (
            "recorded",
            "/equity/sessions/NSE/2026-08-19/recorded-issuances",
            "watermark=1&watermark=1",
        ),
        ("detail", f"/equity/recommendations/{_ID}", "watermark=1"),
        ("research", "/equity/research/YQ==/NSE/TCS/2026-08-19", ""),
        ("research", f"/equity/research/{_STRATEGY}/NSE/tcs/2026-08-19", ""),
        ("research", f"/equity/research/{_STRATEGY}/NSE/TCS/2026-08-19", "watermark=1"),
    ],
)
def test_u03_configured_requests_are_validated_before_any_read(
    route: str, path: str, query: str
) -> None:
    runtime, fakes = _runtime()
    assert_error(call(create_equity_app(runtime), path, query), "UNSUPPORTED_SCOPE", 422, False)
    assert fakes[route].calls == []


def test_u04_a_valid_session_request_reaches_the_use_case_with_decoded_values() -> None:
    runtime, fakes = _runtime(EquityReadQueryRefusedError(_R.WATERMARK_AHEAD, "beyond"))
    app = create_equity_app(runtime)
    call(app, _PATHS["declared"], "watermark=7")
    call(app, _PATHS["recorded"])
    (declared,) = fakes["declared"].calls
    (recorded,) = fakes["recorded"].calls
    assert [str(declared[0]), declared[1].isoformat(), declared[2]] == ["NSE", "2026-08-19", 7]
    assert recorded[2] is None


# ======================================================================
# Error mapping: the approved vocabulary, fixed messages, no leak
# ======================================================================


@pytest.mark.parametrize("reason", list(_R))
def test_e01_every_application_refusal_maps_to_its_approved_status(
    reason: EquityReadQueryRefusal,
) -> None:
    refusal = _chained(EquityReadQueryRefusedError(reason, f"internal detail {_SECRET}"))
    runtime, _ = _runtime(refusal)
    response = call(create_equity_app(runtime), _PATHS["detail"])
    status, retryable = _STATUS[reason.value]
    error = assert_error(response, reason.value, status, retryable)
    assert error["message"] == errors._ERRORS[reason.value].message  # noqa: SLF001
    _no_leak(response)


def test_e02_the_health_probe_outcomes_map_to_unavailable_and_permanent() -> None:
    runtime, _ = _runtime(_chained(EquityReadDependencyUnavailableError()))
    response = call(create_equity_app(runtime), _PATHS["health"])
    assert_error(response, "DEPENDENCY_UNAVAILABLE", 503, True)
    _no_leak(response)
    for condition in EquityReadStorageIntegrityCondition:
        runtime, _ = _runtime(_chained(EquityReadStorageIntegrityError(condition)))
        response = call(create_equity_app(runtime), _PATHS["health"])
        assert_error(response, "PERSISTED_AUTHORITY_INVALID", 500, False)
        _no_leak(response)


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError(_SECRET),
        ValueError(" | ".join(_SENSITIVE)),
        KeyError("internal"),
        ZeroDivisionError(),
    ],
)
@pytest.mark.parametrize("route", ["detail", "research", "declared", "recorded", "health"])
def test_e03_an_unclassified_failure_is_the_fixed_non_contract_fallback(
    error: BaseException, route: str
) -> None:
    runtime, _ = _runtime(error)
    response = call(create_equity_app(runtime), _PATHS[route])
    assert response.status == 500
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Internal Server Error" == errors.UNEXPECTED_FAILURE_TEXT
    assert "contract_id" not in response.text and "PERSISTED_AUTHORITY_INVALID" not in response.text
    assert response.raised is error  # re-raised to the server for its own log only
    _no_leak(response)


def test_e04_the_public_vocabulary_is_exactly_the_approved_nine_codes() -> None:
    assert errors.error_codes() == frozenset(_STATUS)
    for code, (status, retryable) in _STATUS.items():
        entry = errors._ERRORS[code]  # noqa: SLF001
        assert (entry.status, entry.retryable) == (status, retryable)
        assert entry.message and not any(f in entry.message for f in _SENSITIVE)
    assert {r.value for r in _R} <= errors.error_codes()
    retryable = {code for code, (_, again) in _STATUS.items() if again}
    assert retryable == {r.value for r in _R if EquityReadQueryRefusedError(r, "x").retryable}


# ======================================================================
# Security boundary of the application
# ======================================================================


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "TRACE"])
@pytest.mark.parametrize("route", sorted(_PATHS))
def test_r01_only_get_is_served(method: str, route: str) -> None:
    runtime, fakes = _runtime()
    response = call(create_equity_app(runtime), _PATHS[route], method=method)
    assert response.status == 405 and response.headers["allow"] == "GET"
    assert all(f.calls == [] for f in fakes.values())
    assert call(create_equity_app(None), _PATHS[route], method=method).status == 405


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/equity",
        "/equity/",
        "/equity/health/",
        "/EQUITY/health",
        "/equity//health",
        "/equity/Health",
        "/equity/sessions/NSE/2026-08-19/recommendations/",
        "/equity/sessions/NSE/2026-08-19",
        "/equity/sessions/NSE/2026-08-19/recorded-issuances/extra",
        f"/equity/recommendations/{_ID}/lifecycle",
        "/equity/snapshots/ecs1-sha256:abc",
        "/equity/research/a%2Fb/NSE/TCS/2026-08-19",
        "/equity/research/a/b/NSE/TCS/2026-08-19",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
        "/equity/docs",
        "/equity/openapi.json",
        "/api/equity/health",
        "/health",
        "/futures/dashboard",
        "/analyze",
    ],
)
def test_r02_every_other_path_is_the_framework_404_with_no_redirect(path: str) -> None:
    runtime, fakes = _runtime()
    response = call(create_equity_app(runtime), path)
    assert response.status == 404 and "location" not in response.headers
    assert response.json == {"detail": "Not Found"}
    assert all(f.calls == [] for f in fakes.values())


@pytest.mark.parametrize(
    "path",
    [
        "/equity/research/%252F/NSE/TCS/2026-08-19",  # double encoding stays one segment
        "/equity/research/%2E%2E/NSE/TCS/2026-08-19",  # an encoded dot segment
        "/equity/sessions/../2026-08-19/recommendations",
        "/equity/sessions/NSE/../recommendations",
        "/equity/sessions/NSE/%2e%2e/recorded-issuances",
    ],
)
def test_r03_encoded_and_dot_segments_never_reach_another_handler(path: str) -> None:
    runtime, fakes = _runtime()
    response = call(create_equity_app(runtime), path)
    assert_error(response, "UNSUPPORTED_SCOPE", 422, False)
    assert all(f.calls == [] for f in fakes.values())


def test_r04_rejected_input_is_never_echoed() -> None:
    runtime, _ = _runtime()
    app = create_equity_app(runtime)
    for path, query in [
        (_PATHS["declared"], "watermark=C:/secret/northstar-equity.sqlite3"),
        (_PATHS["declared"], "C:/secret/northstar-equity.sqlite3=1"),
        ("/equity/sessions/C:%5Csecret/2026-08-19/recommendations", ""),
        (f"/equity/research/{_STRATEGY}/NSE/C:secret/2026-08-19", ""),
    ]:
        response = call(app, path, query)
        assert response.status == 422 and "secret" not in response.text


def test_r05_the_application_boundary_has_no_docs_redirects_cors_or_debug() -> None:
    app = create_equity_app(None)
    assert (app.docs_url, app.redoc_url, app.openapi_url) == (None, None, None)
    assert app.swagger_ui_oauth2_redirect_url is None and app.debug is False
    assert app.router.redirect_slashes is False
    assert app.user_middleware == []
    response = call(app, "/equity/health", method="OPTIONS")
    assert not any(h.startswith("access-control-") for h in response.headers)


def test_r06_exactly_five_get_templates_exist() -> None:
    app = create_equity_app(None)
    served = {(r.path, frozenset(r.methods)) for r in app.routes}  # type: ignore[attr-defined]
    assert served == {(path, frozenset({"GET"})) for path in EQUITY_ROUTES}
    assert len(EQUITY_ROUTES) == 5
    assert set(app.openapi()["paths"]) == set(EQUITY_ROUTES)
    assert all(set(operations) == {"get"} for operations in app.openapi()["paths"].values())


# ======================================================================
# Futures and CME isolation (EI7E-D01)
# ======================================================================


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    found |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    return found


def test_i01_no_existing_module_imports_the_equity_package() -> None:
    for path in sorted(_SRC.rglob("*.py")):
        if _EQUITY in path.parents:
            continue
        # The E1 package exactly: ``northstar_api.equity_operator`` (EI-7G G2) is a separate
        # package, and it too must never import E1 (test_ei7g_operator_architecture, ar03).
        imported = _imports(path)
        assert not [
            m
            for m in imported
            if m == "northstar_api.equity" or m.startswith("northstar_api.equity.")
        ], path


def test_i02_the_shared_application_serves_exactly_its_existing_routes() -> None:
    from northstar_api.app import create_app

    paths = set(create_app().openapi()["paths"])
    assert paths == {
        "/analyze",
        "/watchlist/refresh",
        "/health",
        "/futures/dashboard",
        "/futures/analysis",
    }
    assert not [p for p in paths if "equity" in p]


def test_i03_the_equity_package_never_reaches_the_futures_composition() -> None:
    forbidden = (
        "northstar_api.app",
        "northstar_api.routers",
        "northstar_api.runtime",
        "northstar_api.settings",
        "northstar_api.cli",
        "northstar_api.operations",
    )
    for path in sorted(_EQUITY.glob("*.py")):
        imported = _imports(path)
        assert not [m for m in imported if m.startswith(forbidden)], path
        assert "sqlite3" not in imported, path
        infrastructure = [m for m in imported if m.startswith("northstar_infrastructure")]
        if path.name == "runtime.py":
            assert infrastructure == ["northstar_infrastructure.persistence"]
        else:
            assert infrastructure == [], path


def test_i04_the_composition_constructs_only_read_only_adapters() -> None:
    tree = ast.parse((_EQUITY / "runtime.py").read_text(encoding="utf-8"))
    names = {
        a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module == "northstar_infrastructure.persistence"
        for a in n.names
    }
    assert names and all(name.startswith("SQLiteReadOnly") for name in names)
    for path in sorted(_EQUITY.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        used = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        used |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for name in used:
            assert not name.startswith("initialize_"), (path, name)
            assert not name.endswith(("Store", "Authority", "Writer", "Recorder")), (path, name)
            for word in ("Monitor", "Generate", "Issue", "Declare", "Publish", "Record"):
                assert not name.startswith(word), (path, name)


def test_i05_no_sql_is_written_in_the_equity_package() -> None:
    for path in sorted(_EQUITY.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                head = node.value.lstrip().upper()
                assert not head.startswith(("SELECT ", "PRAGMA ", "INSERT ", "BEGIN")), path


_ISOLATED_IMPORT = """
import json, sys
from northstar_api.equity.app import create_equity_app_from_environment
create_equity_app_from_environment({"NORTHSTAR_EQUITY_SQLITE_PATH": sys.argv[1]})
create_equity_app_from_environment({})
print(json.dumps(sorted(m for m in sys.modules if m.startswith("northstar_api"))))
"""


def test_i06_building_the_equity_app_imports_no_futures_module_and_opens_nothing(
    tmp_path: Path,
) -> None:
    target = tmp_path / "absent" / "equity.sqlite3"
    completed = subprocess.run(  # the test's own interpreter, running fixed code only
        [sys.executable, "-c", _ISOLATED_IMPORT, str(target)],
        cwd=API_ROOT,
        env={k: v for k, v in os.environ.items() if not k.startswith("NORTHSTAR_")},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    loaded = set(json.loads(completed.stdout))
    assert loaded <= {
        "northstar_api",
        "northstar_api.equity",
        "northstar_api.equity.app",
        "northstar_api.equity.cli",
        "northstar_api.equity.codec",
        "northstar_api.equity.errors",
        "northstar_api.equity.runtime",
        "northstar_api.equity.settings",
        "northstar_api.equity.wire",
    }, loaded
    assert list(tmp_path.iterdir()) == []  # no file, no directory


# ======================================================================
# Settings: one setting, path safety, no Futures fallback (EI7E-D04)
# ======================================================================

_VAR = "NORTHSTAR_EQUITY_SQLITE_PATH"


@pytest.mark.parametrize("value", [None, "", "   ", "\t\n"])
def test_g01_unset_or_blank_is_not_configured(value: str | None) -> None:
    env = {} if value is None else {_VAR: value}
    assert load_equity_database_path(env) is None


def test_g02_the_futures_database_is_never_a_fallback(tmp_path: Path) -> None:
    futures = tmp_path / "futures.sqlite3"
    assert load_equity_database_path({"NORTHSTAR_DATABASE": str(futures)}) is None


@pytest.mark.parametrize("value", ["equity.sqlite3", "./data/equity.sqlite3", "..\\equity.sqlite3"])
def test_g03_a_relative_path_is_refused_without_naming_it(value: str) -> None:
    with pytest.raises(EquityConfigurationError) as raised:
        load_equity_database_path({_VAR: value})
    assert value not in str(raised.value) and _VAR in str(raised.value)


def test_g04_an_absolute_missing_path_is_configured_and_nothing_is_created(tmp_path: Path) -> None:
    target = tmp_path / "absent" / "equity.sqlite3"
    assert load_equity_database_path({_VAR: f"  {target}  "}) == target
    build_equity_runtime(target)
    assert list(tmp_path.iterdir()) == []


def test_g05_an_unresolvable_path_is_refused(tmp_path: Path) -> None:
    with pytest.raises(EquityConfigurationError) as raised:
        load_equity_database_path({_VAR: str(tmp_path / "bad\x00name.sqlite3")})
    assert "bad" not in str(raised.value)


def test_g06_the_futures_file_under_any_spelling_is_refused(tmp_path: Path) -> None:
    futures = tmp_path / "data" / "northstar.sqlite3"
    futures.parent.mkdir()
    futures.write_bytes(b"")
    spellings = [str(futures), str(tmp_path / "data" / "." / "northstar.sqlite3"),
                 str(tmp_path / "data" / ".." / "data" / "northstar.sqlite3")]  # fmt: skip
    for spelling in spellings:
        with pytest.raises(EquityConfigurationError) as raised:
            load_equity_database_path({_VAR: spelling, "NORTHSTAR_DATABASE": str(futures)})
        assert str(tmp_path) not in str(raised.value)
    link = tmp_path / "linked.sqlite3"
    try:
        os.link(futures, link)
    except OSError:
        pytest.skip("hard links are not supported on this filesystem")
    with pytest.raises(EquityConfigurationError):
        load_equity_database_path({_VAR: str(link), "NORTHSTAR_DATABASE": str(futures)})


def test_g07_a_distinct_futures_file_is_allowed_and_never_required(tmp_path: Path) -> None:
    equity = tmp_path / "equity.sqlite3"
    env = {_VAR: str(equity), "NORTHSTAR_DATABASE": "/data/northstar.sqlite3"}
    assert load_equity_database_path(env) == equity
    assert load_equity_database_path({_VAR: str(equity)}) == equity


# ======================================================================
# The dedicated entry point
# ======================================================================


def test_c01_the_listener_defaults_to_loopback_on_its_own_port() -> None:
    options = cli.parse_arguments([])
    assert (options.host, options.port) == ("127.0.0.1", 8001)
    options = cli.parse_arguments(["--host", "0.0.0.0", "--port", "9100"])
    assert (options.host, options.port) == ("0.0.0.0", 9100)  # explicit only


def test_c02_main_serves_only_the_equity_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    cli.main([])
    assert calls == [
        (
            ("northstar_api.equity.app:create_equity_app_from_environment",),
            {"factory": True, "host": "127.0.0.1", "port": 8001, "reload": False},
        )
    ]


def test_c03_the_existing_entry_point_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    northstar_api.main()
    assert calls == [
        (("northstar_api.app:app",), {"host": "0.0.0.0", "port": 8000, "reload": False})
    ]


def test_c04_the_console_scripts_resolve_to_the_two_separate_applications() -> None:
    scripts = {e.name: e.value for e in importlib.metadata.entry_points(group="console_scripts")}
    assert scripts["northstar-equity-api"] == "northstar_api.equity:main"
    assert scripts["northstar-api"] == "northstar_api:main"


def test_c05_the_factory_builds_the_equity_app_from_the_setting_alone(tmp_path: Path) -> None:
    from northstar_api.equity.app import create_equity_app_from_environment

    app = create_equity_app_from_environment({_VAR: str(tmp_path / "equity.sqlite3")})
    assert isinstance(app.state.equity, EquityRuntime)
    assert create_equity_app_from_environment({}).state.equity is None
    with pytest.raises(EquityConfigurationError):
        create_equity_app_from_environment({_VAR: "relative.sqlite3"})
    assert list(tmp_path.iterdir()) == []


def test_c06_success_bodies_are_built_only_from_the_readable_constant() -> None:
    runtime, fakes = _runtime()
    response = call(create_equity_app(runtime), _PATHS["health"])
    assert response.status == 200
    assert assert_contract_body(response) == {
        "contract_id": "northstar.equity-private-read/1",
        "status": "READABLE",
    }
    assert fakes["probe"].calls == [()]
