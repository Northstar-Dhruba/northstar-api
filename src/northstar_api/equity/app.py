"""The dedicated private, read-only Equity HTTP application (EI-7E E1; EI7E-D01).

A FastAPI application of its own, run in its own process by
``northstar-equity-api``. It is never registered on, mounted into or imported
by the existing Futures application (``northstar_api.app``), so the CME stack,
which serves that application, cannot reach an Equity route (EI7E-D01).

Exactly five GET route families (EI-7 Decision Register, sections 13.3 and
14.2; EI7-CF3-D):

    GET /equity/health
    GET /equity/sessions/{exchange}/{date}/recommendations          ?watermark
    GET /equity/sessions/{exchange}/{date}/recorded-issuances       ?watermark
    GET /equity/recommendations/{issuance_id}
    GET /equity/research/{strategy}/{exchange}/{symbol}/{date}

Application boundary (section 25.1 of the design):

- no ``/docs``, ``/redoc``, ``/openapi.json`` or OAuth redirect route; the
  OpenAPI document is still generated in-process for tests;
- no trailing-slash redirect, no CORS middleware, ``debug`` off;
- GET only: FastAPI answers HEAD, OPTIONS and every other method with 405;
  an unknown path is the framework's 404;
- handlers take raw path segments and read the query themselves, so the
  order is fixed (route and method, then ``EQUITY_NOT_CONFIGURED``, then
  request validation, then the read), and no framework validation can echo
  input or answer before the runtime is checked;
- handlers are synchronous: FastAPI runs them in its thread pool, so a read
  waiting on a SQLite lock never blocks the event loop.

Errors: every Application refusal maps to the approved envelope by its
reason; the health probe's typed outcomes map to DEPENDENCY_UNAVAILABLE or
PERSISTED_AUTHORITY_INVALID; any other exception is the non-contract
fallback, HTTP 500 with a fixed line (EI7E-D07B). Nothing writes, initializes,
recovers, monitors or reads a clock.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from northstar_application.application_services import EquityReadQueryRefusedError
from northstar_application.ports import (
    EquityReadDependencyUnavailableError,
    EquityReadStorageIntegrityError,
)
from northstar_core.domain.value_objects import ListingReference

from northstar_api.equity import codec, wire
from northstar_api.equity.errors import (
    EquityNotConfiguredError,
    EquityRequestRejectedError,
    error_response,
    unexpected_failure_response,
)
from northstar_api.equity.runtime import EquityRuntime, build_equity_runtime
from northstar_api.equity.settings import load_equity_database_path

EQUITY_ROUTES = (
    "/equity/health",
    "/equity/sessions/{exchange}/{date}/recommendations",
    "/equity/sessions/{exchange}/{date}/recorded-issuances",
    "/equity/recommendations/{issuance_id}",
    "/equity/research/{strategy}/{exchange}/{symbol}/{date}",
)
_SESSION_QUERY = frozenset({codec.WATERMARK_PARAMETER})
_NO_QUERY: frozenset[str] = frozenset()


def _runtime(request: Request) -> EquityRuntime:
    runtime = request.app.state.equity
    if runtime is None:
        raise EquityNotConfiguredError()
    return runtime


def _ok(body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(status_code=200, content=body)


def _session(request: Request, exchange: str, date: str) -> tuple[Any, Any, int | None]:
    query = codec.require_query(request.query_params, _SESSION_QUERY)
    watermark_text = query.get(codec.WATERMARK_PARAMETER)
    return (
        codec.decode_exchange(exchange),
        codec.decode_trading_date(date),
        None if watermark_text is None else codec.decode_watermark(watermark_text),
    )


def _register_routes(app: FastAPI) -> None:
    @app.get(EQUITY_ROUTES[0])
    def equity_health(request: Request) -> Response:
        runtime = _runtime(request)
        codec.require_query(request.query_params, _NO_QUERY)
        runtime.probe.probe()  # READABLE, or a typed outcome mapped below
        return _ok(dict(wire.READABLE_BODY))

    @app.get(EQUITY_ROUTES[1])
    def declared_session(request: Request, exchange: str, date: str) -> Response:
        runtime = _runtime(request)
        exchange_code, trading_date, watermark = _session(request, exchange, date)
        view = runtime.declared_sessions.execute(exchange_code, trading_date, watermark)
        return _ok(wire.declared_session_body(view))

    @app.get(EQUITY_ROUTES[2])
    def recorded_session(request: Request, exchange: str, date: str) -> Response:
        runtime = _runtime(request)
        exchange_code, trading_date, watermark = _session(request, exchange, date)
        view = runtime.recorded_sessions.execute(exchange_code, trading_date, watermark)
        return _ok(wire.recorded_session_body(view))

    @app.get(EQUITY_ROUTES[3])
    def recommendation_detail(request: Request, issuance_id: str) -> Response:
        runtime = _runtime(request)
        codec.require_query(request.query_params, _NO_QUERY)
        return _ok(wire.detail_body(runtime.detail.execute(issuance_id)))

    @app.get(EQUITY_ROUTES[4])
    def research(
        request: Request, strategy: str, exchange: str, symbol: str, date: str
    ) -> Response:
        runtime = _runtime(request)
        codec.require_query(request.query_params, _NO_QUERY)
        identity = codec.decode_strategy(strategy)
        listing = ListingReference(codec.decode_symbol(symbol), codec.decode_exchange(exchange))
        trading_date = codec.decode_trading_date(date)
        return _ok(wire.research_body(runtime.research.execute(identity, listing, trading_date)))


def _register_errors(app: FastAPI) -> None:
    def refused(_request: Request, exc: Exception) -> Response:
        assert isinstance(exc, EquityReadQueryRefusedError)
        return error_response(exc.reason.value)

    def fixed(code: str) -> Callable[[Request, Exception], Response]:
        def handle(_request: Request, _exc: Exception) -> Response:
            return error_response(code)

        return handle

    def unexpected(_request: Request, _exc: Exception) -> Response:
        return unexpected_failure_response()

    app.add_exception_handler(EquityReadQueryRefusedError, refused)
    app.add_exception_handler(EquityNotConfiguredError, fixed("EQUITY_NOT_CONFIGURED"))
    app.add_exception_handler(EquityRequestRejectedError, fixed("UNSUPPORTED_SCOPE"))
    app.add_exception_handler(RequestValidationError, fixed("UNSUPPORTED_SCOPE"))  # never echoes
    app.add_exception_handler(EquityReadDependencyUnavailableError, fixed("DEPENDENCY_UNAVAILABLE"))
    app.add_exception_handler(EquityReadStorageIntegrityError, fixed("PERSISTED_AUTHORITY_INVALID"))
    app.add_exception_handler(Exception, unexpected)


def create_equity_app(runtime: EquityRuntime | None) -> FastAPI:
    """Create the dedicated Equity application; ``None`` answers EQUITY_NOT_CONFIGURED.

    Construction reads nothing: the runtime's adapters open their file only
    when a request calls them.
    """
    if runtime is not None and not isinstance(runtime, EquityRuntime):
        raise TypeError("runtime must be an EquityRuntime or None.")
    app = FastAPI(
        title="Northstar Equity private read API",
        version="1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        swagger_ui_oauth2_redirect_url=None,
        redirect_slashes=False,
        debug=False,
    )
    app.state.equity = runtime
    _register_routes(app)
    _register_errors(app)
    return app


def create_equity_app_from_environment(env: Mapping[str, str] | None = None) -> FastAPI:
    """Create the application from ``NORTHSTAR_EQUITY_SQLITE_PATH`` alone (the uvicorn factory).

    Unset or blank: not configured. A relative, unresolvable or Futures-aliased
    path refuses to start (``EquityConfigurationError``).
    """
    path = load_equity_database_path(os.environ if env is None else env)
    return create_equity_app(None if path is None else build_equity_runtime(path))
