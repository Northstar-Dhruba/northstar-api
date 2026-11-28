"""EI-7E D1-A: the staged, inactive India private Equity gateway, checked offline.

Static checks of deploy/india/compose.equity.staged.yaml,
deploy/india/Caddyfile.equity.staged and EQUITY-GATEWAY-ACTIVATION.md against
the EI-7 Decision Register, section 15 (EI7E-D01, D03, D04, D05) and the design,
section 25. They read text only: no Docker, Compose, Caddy, network or database
is used, and none of them proves runtime behaviour. Caddy's own matching,
path normalization, header removal, namespace reachability and mount
enforcement stay deployment verification (V1).

The central invariant: the default deployment -- ./compose.yaml with the active
./Caddyfile -- defines no Equity service and no Equity route, and nothing in
this repository selects the overlay.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from equity_api_fixtures import call

from northstar_api.equity import cli
from northstar_api.equity.app import EQUITY_ROUTES, create_equity_app

_API = Path(__file__).resolve().parents[1]
_DEPLOY = _API / "deploy"
_INDIA = _DEPLOY / "india"
_OVERLAY = _INDIA / "compose.equity.staged.yaml"
_STAGED_CADDY = _INDIA / "Caddyfile.equity.staged"
_ACTIVATION = _INDIA / "EQUITY-GATEWAY-ACTIVATION.md"
_MARKER_OPEN = "# >>> EI-7E D1-A STAGED EQUITY GATEWAY"
_MARKER_CLOSE = "# <<< EI-7E D1-A STAGED EQUITY GATEWAY"
_PORT = "8001"
_FUTURES_PATHS = {"/health", "/futures/dashboard", "/futures/analysis"}
_ISSUANCE = "eiris1-sha256:" + "0123456789abcdef" * 4
_STRATEGY = "ZWk0ZS1hY2NlcHRhbmNlLW9yYi12d2FwLXZvbHVtZQ"  # canonical base64url


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _code(text: str) -> str:
    """The text without comment lines."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _services(compose: str) -> dict[str, str]:
    """The text block of each top-level service, by two-space indentation."""
    body = compose.split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    blocks: dict[str, str] = {}
    name = None
    for line in body.splitlines():
        header = re.fullmatch(r"  ([a-z-]+):", line)
        if header:
            name = header.group(1)
            blocks[name] = ""
        elif name is not None:
            blocks[name] += line + "\n"
    return blocks


def _overlay() -> dict[str, str]:
    return _services(_code(_read(_OVERLAY)))


def _equity_service() -> str:
    return _overlay()["india-equity-api"]


def _unmarked(staged: str) -> str:
    """The staged Caddyfile with every marked D1-A region removed."""
    kept, inside = [], False
    for line in staged.splitlines(keepends=True):
        if line.rstrip("\n") == _MARKER_OPEN:
            inside = True
        elif line.rstrip("\n") == _MARKER_CLOSE:
            inside = False
        elif not inside:
            kept.append(line)
    assert not inside, "an unterminated D1-A region"
    return "".join(kept)


def _equity_pattern() -> str:
    patterns = re.findall(r"^\s*path_regexp (\S+)$", _read(_STAGED_CADDY), re.MULTILINE)
    assert len(patterns) == 1
    return patterns[0]


def _staged_decision(method: str, path: str) -> str:
    """Mirror the staged Caddyfile: ``/api`` stripped; Futures exact paths; the Equity pattern.

    Regex-level evidence only: how the deployed Caddy normalizes the path is V1.
    """
    if not path.startswith("/api/"):
        return "static"
    inner = path.removeprefix("/api")
    if method in {"GET", "HEAD"} and inner in _FUTURES_PATHS:
        return "futures"
    pattern = _equity_pattern()
    if method == "GET" and re.fullmatch(pattern[1:-1], inner):
        return "equity"
    return "404"


# ======================================================================
# 13.1 Activation safety: the default deployment holds no Equity
# ======================================================================


def test_a01_the_default_compose_defines_no_equity_service_or_setting() -> None:
    compose = _read(_INDIA / "compose.yaml")
    assert set(_services(compose)) == {"india-api", "india-operations", "india-web"}
    for word in ("equity", "EQUITY", _PORT, "network_mode", "Caddyfile.equity"):
        assert word not in _code(compose), word
    assert "- ./Caddyfile:/etc/caddy/Caddyfile:ro" in _services(compose)["india-web"]


def test_a02_the_active_caddyfile_routes_no_equity_and_imports_nothing() -> None:
    caddy = _code(_read(_INDIA / "Caddyfile"))
    for word in ("equity", "path_regexp", "import", "127.0.0.1", _PORT, "header_up"):
        assert word not in caddy, word
    assert caddy.count("reverse_proxy") == 1 and "reverse_proxy india-api:8000" in caddy


def test_a03_no_file_compose_loads_on_its_own_exists() -> None:
    automatic = {
        "compose.override.yaml",
        "compose.override.yml",
        "docker-compose.override.yaml",
        "docker-compose.override.yml",
        "docker-compose.yaml",
        "docker-compose.yml",
    }
    for directory in (_INDIA, _DEPLOY):
        assert not automatic & {p.name for p in directory.iterdir()}, directory
    assert _OVERLAY.name not in automatic


def test_a04_nothing_in_the_repository_selects_the_overlay_or_the_staged_caddyfile() -> None:
    staged = {_OVERLAY, _STAGED_CADDY, _ACTIVATION}
    candidates = [
        p
        for p in (
            *_DEPLOY.rglob("*"),
            *(_API / ".github").rglob("*"),
            _API / "README.md",
            _API / "DEVELOPMENT.md",
        )  # fmt: skip
        if p.is_file() and p not in staged
    ]
    assert candidates
    for path in candidates:
        text = _read(path)
        for word in ("compose.equity.staged", "Caddyfile.equity.staged", "COMPOSE_FILE"):
            assert word not in text, (path, word)
    configuration = (_OVERLAY, _STAGED_CADDY)  # the notes only describe; they configure nothing
    references = [p for p in configuration if "Caddyfile.equity.staged" in _code(_read(p))]
    assert references == [_OVERLAY]  # the overlay alone installs the staged routes


def test_a05_the_default_deployment_needs_no_new_setting_or_secret() -> None:
    for example in (_INDIA / ".env.example", _DEPLOY / ".env.example"):
        assert "EQUITY" not in _read(example), example
    wrapper = _read(_INDIA / "windows" / "Invoke-NorthstarIndiaOperations.ps1")
    assert "$composeFile = Join-Path $deployment 'compose.yaml'" in wrapper
    unit = _read(_INDIA / "systemd" / "northstar-india-daily.service")
    assert "--file" not in unit and "equity" not in unit


def test_a06_no_existing_service_depends_on_the_equity_service() -> None:
    for name, block in _services(_read(_INDIA / "compose.yaml")).items():
        assert "india-equity-api" not in block, name


def test_a07_the_overlay_is_the_single_switch_for_service_and_routes() -> None:
    overlay = _overlay()
    assert set(overlay) == {"india-equity-api", "india-web"}
    web = overlay["india-web"]
    assert [line.strip() for line in web.splitlines() if line.strip()] == [
        "volumes:",
        "- ./Caddyfile.equity.staged:/etc/caddy/Caddyfile:ro",
    ]  # nothing else of india-web changes: no port, environment or network


# ======================================================================
# 13.2 The staged service (EI7E-D03, EI7E-D04)
# ======================================================================


def test_b01_the_service_shares_the_india_web_namespace_and_publishes_nothing() -> None:
    service = _equity_service()
    assert 'network_mode: "service:india-web"' in service
    for key in ("ports:", "expose:", "networks:", "extra_hosts:", "network_mode: host",
                "privileged", "pid:", "ipc:"):  # fmt: skip
        assert key not in service, key


def test_b02_the_listener_is_explicit_loopback_on_one_consistent_port() -> None:
    service = _equity_service()
    assert 'command: ["northstar-equity-api", "--host", "127.0.0.1", "--port", "8001"]' in service
    assert "0.0.0.0" not in _read(_OVERLAY) and "0.0.0.0" not in _read(_STAGED_CADDY)
    assert f"http://127.0.0.1:{_PORT}/equity/health" in service  # the healthcheck
    assert re.findall(r"reverse_proxy (\S+)", _code(_read(_STAGED_CADDY))) == [
        "india-api:8000",
        f"127.0.0.1:{_PORT}",
    ]
    assert str(cli.DEFAULT_PORT) == _PORT and cli.DEFAULT_HOST == "127.0.0.1"
    assert _PORT not in {"8000", "8080", "8081"}  # Futures API, Caddy, host publication


def test_b03_the_only_setting_is_the_dedicated_equity_path() -> None:
    service = _equity_service()
    environment = service.split("    environment:\n", 1)[1].split("\n    volumes:", 1)[0]
    assert environment.strip() == "NORTHSTAR_EQUITY_SQLITE_PATH: /equity/equity.sqlite3"
    for word in ("NORTHSTAR_DATABASE", "NORTHSTAR_FUTURES", "futures-settings", "env_file",
                 "UPSTOX", "DATABENTO", "BASIC_AUTH", "NORTHSTAR_WEB_ORIGIN", "<<:"):  # fmt: skip
        assert word not in service, word


def test_b04_the_equity_directory_is_a_required_read_only_bind_never_created() -> None:
    service = _equity_service()
    volumes = service.split("    volumes:\n", 1)[1].split("\n    read_only: true", 1)[0]
    lines = [line.strip() for line in volumes.splitlines() if line.strip()]
    assert lines[0] == "- type: bind"
    assert re.fullmatch(
        r"source: \$\{NORTHSTAR_EQUITY_SQLITE_HOST_DIR:\?[^}]+\}", lines[1]
    )  # required, no default
    assert lines[2:] == ["target: /equity", "read_only: true", "bind:", "create_host_path: false"]
    assert ":-" not in service  # no fallback anywhere
    for volume in ("northstar-india-data", "/data", "caddy"):
        assert volume not in service, volume


def test_b05_the_container_runs_with_least_privilege() -> None:
    service = _equity_service()
    assert "\n    read_only: true\n" in service
    assert "cap_drop:\n      - ALL" in service
    assert "security_opt:\n      - no-new-privileges:true" in service
    assert "user:" not in service  # the image's unprivileged northstar user


def test_b06_the_image_is_the_api_build_under_its_own_tag() -> None:
    service = _equity_service()
    assert "image: northstar-api:india-equity" in service
    assert "dockerfile: northstar-api/deploy/Dockerfile.api" in service
    dockerfile = _read(_DEPLOY / "Dockerfile.api")
    assert "RUN uv sync --frozen --no-dev --no-editable" in dockerfile  # installs every script
    assert 'CMD ["northstar-api"]' in dockerfile  # the Futures default is unchanged
    assert 'northstar-equity-api = "northstar_api.equity:main"' in _read(_API / "pyproject.toml")
    assert "northstar-api:india\n" in _read(_INDIA / "compose.yaml")  # Futures tag untouched


def test_b07_no_writer_initializer_or_recovery_is_configured() -> None:
    text = _code(_read(_OVERLAY)).lower()
    for word in ("operations", "initialize", "migrate", "recover", "journal_mode", "wal",
                 "immutable", "vacuum", "integrity_check", "sqlite3 "):  # fmt: skip
        assert word not in text, word


# ======================================================================
# 13.3-13.5 The staged gateway
# ======================================================================


def test_c01_the_staged_caddyfile_is_the_active_one_plus_marked_regions_only() -> None:
    staged = _read(_STAGED_CADDY)
    assert _unmarked(staged) == _read(_INDIA / "Caddyfile")
    assert staged.count(_MARKER_OPEN) == staged.count(_MARKER_CLOSE) == 2


def test_c02_one_anchored_get_only_pattern_without_wildcards() -> None:
    staged = _code(_read(_STAGED_CADDY))
    block = re.search(r"@equity_read \{(.*?)\n\t\t\}", staged, re.DOTALL).group(1)
    assert [line.strip() for line in block.strip().splitlines()][0] == "method GET"
    pattern = _equity_pattern()
    assert pattern.startswith("^/equity/(?:") and pattern.endswith(")$")
    for unsafe in ("(?=", "(?!", "(?<", "\\1", ".*", ".+", "\\S", "\\w"):
        assert unsafe not in pattern, unsafe  # RE2 syntax only; no open-ended class
    assert "/equity/*" not in staged and "path /equity" not in staged


def test_c03_the_equity_handle_proxies_to_loopback_and_strips_the_credential() -> None:
    staged = _code(_read(_STAGED_CADDY))
    assert re.search(
        r"handle @equity_read \{\s*reverse_proxy 127\.0\.0\.1:8001 \{\s*"
        r"header_up -Authorization\s*\}\s*\}",
        staged,
    )
    assert staged.index("handle @equity_read") < staged.index("handle {\n\t\t\trespond 404")
    assert re.search(
        r"handle @read \{\s*reverse_proxy india-api:8000\s*\}", staged
    )  # the Futures proxy keeps forwarding exactly as before


def test_c04_authentication_comes_first_and_holds_no_value() -> None:
    staged = _code(_read(_STAGED_CADDY))
    assert staged.count("basic_auth") == 1
    assert staged.index("basic_auth") < staged.index("handle_path /api/*")
    assert "{$NORTHSTAR_BASIC_AUTH_USER} {$NORTHSTAR_BASIC_AUTH_HASH}" in staged
    for path in (_OVERLAY, _STAGED_CADDY, _ACTIVATION):
        text = _read(path)
        assert not re.search(r"\$2[aby]\$\d\d\$", text), path  # no bcrypt hash
        assert "password" not in text.lower().replace("hash-password", ""), path
    assert "log" not in re.findall(r"^\s*(\w+)", staged, re.MULTILINE)  # no access log added


_APPROVED = [
    "/api/equity/health",
    "/api/equity/sessions/NSE/2026-08-19/recommendations",
    "/api/equity/sessions/NSE/2026-08-19/recorded-issuances",
    f"/api/equity/recommendations/{_ISSUANCE}",
    f"/api/equity/research/{_STRATEGY}/NSE/TCS/2026-08-19",
    f"/api/equity/research/{_STRATEGY}/NSE/M&M/2026-08-19",
    f"/api/equity/research/{_STRATEGY}/NSE/BAJAJ-AUTO/2026-08-19",
    "/api/equity/research/YQ/NSE/A.B/2026-08-19",
]


@pytest.mark.parametrize("path", _APPROVED)
def test_c05_each_approved_family_is_proxied_to_equity_for_get_only(path: str) -> None:
    assert _staged_decision("GET", path) == "equity"
    for method in ("HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        assert _staged_decision(method, path) == "404", method


@pytest.mark.parametrize(
    "path",
    [
        "/api/equity",
        "/api/equity/",
        "/api/equity/health/",
        "/api/EQUITY/health",
        "/api/equity/Health",
        "/api/equity//health",
        "/api/equity/health/extra",
        "/api/equity/sessions/nse/2026-08-19/recommendations",
        "/api/equity/sessions/BSE/2026-08-19/recommendations",
        "/api/equity/sessions/NSE/2026-8-19/recommendations",
        "/api/equity/sessions/NSE/2026-08-19/recommendations/",
        "/api/equity/sessions/NSE/2026-08-19",
        "/api/equity/recommendations/eiris1-sha256:" + "A" * 64,
        "/api/equity/recommendations/lookup",
        f"/api/equity/recommendations/{_ISSUANCE}/lifecycle",
        "/api/equity/snapshots/ecs1-sha256:abc",
        f"/api/equity/research/{_STRATEGY}=/NSE/TCS/2026-08-19",
        "/api/equity/research/a%2Fb/NSE/TCS/2026-08-19",
        "/api/equity/research/%252F/NSE/TCS/2026-08-19",
        "/api/equity/research/a/b/NSE/TCS/2026-08-19",
        f"/api/equity/research/{_STRATEGY}/NSE/../2026-08-19",
        f"/api/equity/research/{_STRATEGY}/NSE/./2026-08-19",
        f"/api/equity/research/{_STRATEGY}/NSE/tcs/2026-08-19",
        "/api/equity/../health",
        "/api/docs",
        "/api/openapi.json",
        "/api/redoc",
        "/api/analyze",
        "/api/watchlist/refresh",
        "/api/futures/run",
        "/api/anything",
    ],
)
def test_c06_every_other_api_path_is_refused_at_the_gateway(path: str) -> None:
    assert _staged_decision("GET", path) == "404"


def test_c07_paths_outside_api_never_reach_an_upstream() -> None:
    for path in ("/equity/health", "/equity/recommendations/" + _ISSUANCE, "/docs"):
        assert _staged_decision("GET", path) == "static"


def test_c08_the_futures_surface_is_decided_exactly_as_before() -> None:
    for path in _FUTURES_PATHS:
        for method in ("GET", "HEAD"):
            assert _staged_decision(method, "/api" + path) == "futures"
        assert _staged_decision("POST", "/api" + path) == "404"


def test_c09_the_pattern_covers_exactly_the_five_e1_templates() -> None:
    samples = {
        "{exchange}": "NSE",
        "{date}": "2026-08-19",
        "{issuance_id}": _ISSUANCE,
        "{strategy}": _STRATEGY,
        "{symbol}": "TCS",
    }
    assert len(EQUITY_ROUTES) == 5
    for template in EQUITY_ROUTES:
        concrete = template
        for placeholder, value in samples.items():
            concrete = concrete.replace(placeholder, value)
        assert _staged_decision("GET", "/api" + concrete) == "equity", template
    alternatives = _equity_pattern().count("|")
    assert alternatives == 4  # health | sessions | recommendations | research, one inner pair


@pytest.mark.parametrize("path", _APPROVED)
def test_c10_every_path_the_gateway_admits_is_an_equity_route_of_e1(path: str) -> None:
    response = call(create_equity_app(None), path.removeprefix("/api"))
    assert response.status == 503  # recognized by E1: answered, never a 404


def test_c11_the_dot_only_symbol_limitation_is_explicit() -> None:
    """Core accepts ``..`` as a Symbol, but it is a path dot segment; the gateway refuses it."""
    for symbol in (".", "..", "..."):
        path = f"/api/equity/research/{_STRATEGY}/NSE/{symbol}/2026-08-19"
        assert _staged_decision("GET", path) == "404"
    assert "symbol made only of dots" in _read(_ACTIVATION)


# ======================================================================
# CME, documentation and the D-05 gate
# ======================================================================


def test_d01_the_cme_deployment_gains_no_equity_route_or_service() -> None:
    cme_caddy = _code(_read(_DEPLOY / "Caddyfile"))
    cme_compose = _read(_DEPLOY / "compose.yaml")
    for word in ("/equity/", "8001", "equity-api", "path_regexp", "127.0.0.1:8001"):
        assert word not in cme_caddy and word not in cme_compose, word
    assert set(_services(cme_compose)) == {"api", "operations", "web"}
    assert "reverse_proxy api:8000" in cme_caddy


def test_d02_the_activation_notes_are_not_an_authorization() -> None:
    notes = _read(_ACTIVATION)
    assert "Activation is NOT AUTHORIZED" in notes
    assert notes.count("NOT AUTHORIZED, do not run") == 2
    assert "EI7E-D05" in notes and "hot-journal recovery ownership" in notes
    for staged in (_OVERLAY, _STAGED_CADDY):
        assert "NOT AUTHORIZED" in _read(staged), staged
    assert "/srv/" not in notes and "/opt/northstar-india/data" not in notes  # no host path


def test_d03_every_compose_command_in_the_notes_names_both_files_or_the_base_only() -> None:
    notes = _read(_ACTIVATION)
    commands = [line for line in notes.splitlines() if line.startswith("docker compose")]
    assert commands
    for command in commands:
        assert command.startswith("docker compose --file compose.yaml"), command
        assert (
            " up " not in command
            or "compose.equity.staged.yaml" in command
            or (command.endswith("up -d india-web"))
        ), command
