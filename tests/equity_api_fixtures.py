"""TEST-ONLY helpers of the EI-7E E1 Equity API tests: a raw ASGI client and disposable worlds.

Every database here is a disposable file under a pytest temporary directory.
The synthetic worlds are built by the accepted Infrastructure fixture chain
(northstar-infrastructure ``tests/equity_read_only_fixtures.py`` and the EI-7D
integration helpers), run in a separate interpreter whose working directory
is the sibling ``northstar-infrastructure`` checkout -- the same layout CI
checks out. Those builders use the accepted write-capable adapters in test
setup only; no module of ``northstar_api.equity`` imports or constructs a
writer. Nothing here opens a network connection, reads a clock or touches an
operational database.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from northstar_infrastructure.persistence import (
    initialize_equity_candle_evidence_schema,
    initialize_equity_intraday_research_timeline_schema,
    initialize_equity_recommendation_generation_schema,
    initialize_equity_recommendation_issuance_schema,
    initialize_equity_recommendation_lifecycle_schema,
)

API_ROOT = Path(__file__).resolve().parents[1]
INFRA_ROOT = API_ROOT.parent / "northstar-infrastructure"
CONTRACT_ID = "northstar.equity-private-read/1"


# ---------------------------------------------------------------------------
# Raw ASGI client (as uvicorn delivers a request: ``path`` percent-decoded)
# ---------------------------------------------------------------------------


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes, raised: Any) -> None:
        self.status, self.headers, self.body, self.raised = status, headers, body, raised

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


async def _request(app: Any, method: str, raw_path: str, query: str) -> Response:
    status, headers, body = 0, {}, bytearray()
    sent = False
    raised = None

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            headers.update({k.decode().lower(): v.decode() for k, v in message["headers"]})
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": unquote(raw_path),  # uvicorn decodes the path before routing
        "raw_path": raw_path.encode("ascii"),
        "root_path": "",
        "query_string": query.encode("ascii"),
        "headers": [(b"host", b"127.0.0.1:8001")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8001),
    }
    try:
        await app(scope, receive, send)
    except Exception as exc:  # noqa: BLE001 -- Starlette re-raises after the 500 is sent
        raised = exc
    return Response(status, headers, bytes(body), raised)


def call(app: Any, path: str, query: str = "", method: str = "GET") -> Response:
    """Send one request; ``path`` is the raw (percent-encoded) request path."""
    return asyncio.run(_request(app, method, path, query))


# ---------------------------------------------------------------------------
# Wire-tree checks
# ---------------------------------------------------------------------------


def numbers_in(tree: Any) -> list[Any]:
    """Every JSON number in a decoded body (booleans are not numbers)."""
    if isinstance(tree, bool) or tree is None or isinstance(tree, str):
        return []
    if isinstance(tree, int | float):
        return [tree]
    if isinstance(tree, list):
        return [n for item in tree for n in numbers_in(item)]
    if isinstance(tree, dict):
        return [n for value in tree.values() for n in numbers_in(value)]
    raise TypeError(type(tree))


def assert_contract_body(response: Response) -> Any:
    """A contracted JSON body: top-level contract_id, no JSON number, no NaN/Infinity."""
    assert response.headers["content-type"].startswith("application/json")
    text = response.text
    for token in ("NaN", "Infinity"):
        assert token not in text, token
    body = response.json
    assert body["contract_id"] == CONTRACT_ID
    assert numbers_in(body) == [], numbers_in(body)
    return body


def assert_error(response: Response, code: str, status: int, retryable: bool) -> dict[str, Any]:
    assert response.status == status, (response.status, response.body)
    body = assert_contract_body(response)
    assert set(body) == {"contract_id", "error"}
    error = body["error"]
    assert set(error) == {"code", "message", "retryable", "scope"}
    assert (error["code"], error["retryable"], error["scope"]) == (code, retryable, "response")
    return error


# ---------------------------------------------------------------------------
# Disposable databases
# ---------------------------------------------------------------------------


def file_state(database: Path) -> tuple[str, dict[str, str]]:
    """The database's SHA-256 and every sibling file's SHA-256, by name."""
    siblings = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(database.parent.iterdir())
        if p.is_file() and p.name != database.name
    }
    data = database.read_bytes() if database.exists() else b""
    return hashlib.sha256(data).hexdigest(), siblings


def zero_row_schema(database: Path) -> Path:
    """A zero-row Equity file built by the accepted schema initializers (setup only)."""
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        for initialize in (
            initialize_equity_candle_evidence_schema,
            initialize_equity_intraday_research_timeline_schema,
            initialize_equity_recommendation_generation_schema,
            initialize_equity_recommendation_issuance_schema,
            initialize_equity_recommendation_lifecycle_schema,
        ):
            initialize(connection)
        connection.commit()
    return database


def isolated_copy(source: Path, directory: Path) -> Path:
    """A disposable copy alone in its own directory, so every sibling file is observed."""
    directory.mkdir(parents=True, exist_ok=False)
    target = directory / source.name
    shutil.copyfile(source, target)
    return target


_BUILDER = r"""
import json, shutil, sys
from pathlib import Path

from tests.equity_lifecycle_monitoring_fixtures import copy_world
from tests.equity_read_only_fixtures import (
    base_world, copy_session, corrupt, crash_image, issue_all, plant_production_snapshot,
    propose_strategies, research_snapshot_ids, session_world,
)
from tests.equity_recommendation_acceptance_fixtures import CONFIG, DAY, INFY, TCS
from tests.test_equity_read_only_application_integration import (
    _cited, _corrupt_snapshot, _delete_snapshot, _plant_production_research,
)
from northstar_infrastructure.persistence.sqlite_equity_recommendation_lifecycle_schema import (
    LIFECYCLE_EVENTS,
)

out = Path(sys.argv[1])
info = {"day": DAY.isoformat(), "strategy": CONFIG.strategy.identity,
        "tcs": TCS.symbol.value, "infy": INFY.symbol.value}


def place(name):
    directory = out / name
    directory.mkdir()
    return directory / (name + ".sqlite3")


session = session_world(place("session"))
info["session"] = {
    "path": str(session.database),
    "issuances": [[r.recommendation.issuance_id, r.recording_sequence,
                   r.recommendation.strategy.identity] for r in session.issuances],
    "cited_terminal": _cited(session.database, session.terminal.recommendation.issuance_id),
    "research_snapshots": research_snapshot_ids(session.database),
}

missing = copy_session(session, place("panel_missing"))
_delete_snapshot(missing.database, info["session"]["cited_terminal"][0])
info["panel_missing"] = str(missing.database)

invalid = copy_session(session, place("panel_invalid"))
_corrupt_snapshot(invalid.database, info["session"]["cited_terminal"][1])
info["panel_invalid"] = str(invalid.database)

base = base_world(place("base"))
info["base"] = {"path": str(base.database), "issuance_id": base.issuance_id}

crowded = copy_world(base, place("crowded"))
recorded = issue_all(crowded, propose_strategies(crowded, range(1, 51)))
assert [r.recording_sequence for r in recorded] == list(range(3, 53))
info["crowded"] = str(crowded.database)

incomplete = copy_world(base, place("incomplete"))
assert incomplete.record(incomplete.snapshot(10, 51)).state.value == "INCOMPLETE_EVIDENCE"
info["incomplete"] = str(incomplete.database)

research = copy_world(base, place("production_research"))
_plant_production_research(research)
info["production_research"] = str(research.database)

detail = copy_world(base, place("production_detail"))
opened = detail.opened()
assert detail.record(opened).outcome.value == "APPENDED"
production = plant_production_snapshot(detail)
corrupt(
    detail.database,
    f"UPDATE {LIFECYCLE_EVENTS} SET evidence_reference = ?, "
    "event_document = replace(event_document, ?, ?) WHERE issuance_id = ?",
    (production.snapshot_id, opened, production.snapshot_id, detail.issuance_id),
    drop=(f"{LIFECYCLE_EVENTS}_no_update",),
)
info["production_detail"] = str(detail.database)

crash_directory = out / "crash"
crash_directory.mkdir()
crash = crash_directory / "crash.sqlite3"
crash_image(base.database, crash)
info["crash"] = str(crash)

print(json.dumps(info))
"""


def build_worlds(out: Path) -> dict[str, Any]:
    """Build every synthetic world through the accepted Infrastructure chain, in a subprocess."""
    assert (INFRA_ROOT / "tests" / "equity_read_only_fixtures.py").is_file(), (
        "the northstar-infrastructure checkout must sit beside northstar-api"
    )
    completed = subprocess.run(  # the test's own interpreter, running fixed code only
        [sys.executable, "-c", _BUILDER, str(out)],
        cwd=INFRA_ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])
