"""EI7E-D05 D05-T1: the read-only sealed Equity database verifier.

Every database here is a disposable file in a pytest temporary directory, built
by the accepted G2 operator (in this process, or as the installed console script
in another process) and, for negative cases, damaged by TEST-ONLY raw SQL on a
copy. Nothing here touches an operational database.

Families:
- P: the expected profile against the accepted G2 and H1 evidence;
- A: architecture and read-only construction;
- C: candidate verification and determinism;
- F: path, file and journal refusals;
- S: SQLite integrity, foreign keys and schema identity;
- D: domain evidence;
- M: approved-manifest verification;
- R: file replacement and modification during a run (explicit checkpoints);
- X: the installed console script in separate processes.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from equity_h1_fixtures import clean_environment, console_script, operator_build
from equity_operator_fixtures import (
    DAY,
    LATER,
    ROW_COUNTS,
    STRATEGY,
    B,
    T,
    build,
    logical_state,
    siblings,
)
from test_ei7g_synthetic_journey_operator import GENERATION_KEY, ISSUANCE_ID
from test_ei7h_local_integrated_acceptance import POLICY_SET_FINGERPRINT

from northstar_api.equity_db_verify import manifest as M
from northstar_api.equity_db_verify import profile, storage
from northstar_api.equity_db_verify.cli import run
from northstar_api.equity_db_verify.domain import require_profile
from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import VerificationRefusedError
from northstar_api.equity_db_verify.verifier import verify_approved, verify_candidate
from northstar_api.equity_operator import world as W
from northstar_api.equity_operator.target import accepted_schema as operator_accepted_schema

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "northstar_api" / "equity_db_verify"
_SCRIPT = "northstar-equity-db-verify"
_TIMEOUT = 300


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cli(*arguments: str) -> tuple[int, dict[str, Any], bytes]:
    out, err = io.BytesIO(), io.StringIO()
    code = run(list(arguments), out, err)
    lines = err.getvalue().splitlines()
    result = json.loads(lines[-1]) if lines and lines[-1].startswith("{") else {}
    return code, result, out.getvalue()


def _refusal(outcome: O, *arguments: str) -> dict[str, Any]:
    code, result, out = _cli(*arguments)
    assert (code, result.get("result")) == (outcome.exit_code, outcome.code), result
    assert out == b"", "no manifest is ever written with a refusal"
    for argument in arguments:  # a refusal never echoes a supplied path
        if len(argument) > 3 and (os.sep in argument or "/" in argument):
            assert argument not in result["detail"], result
    # ... nor a stored value: no identity, digest, timestamp or row content (EI7-CF7-6)
    assert not _STORED_VALUE.search(result["detail"]), result
    return result


_STORED_VALUE = re.compile(r"[0-9a-f]{16}|sha256:|\d{4}-\d{2}-\d{2}|TCS|NSE|LONG|eiri|ecs1")


def _copy(source: Path, directory: Path, name: str = "equity.sqlite3") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    shutil.copyfile(source, target)
    return target


def _tamper(
    database: Path,
    statements: Iterable[str],
    *,
    bypass: Iterable[str] = (),
    checks: bool = True,
) -> None:
    """TEST-ONLY: drop the named triggers, run raw SQL, recreate the triggers unchanged."""
    with closing(sqlite3.connect(database, isolation_level=None)) as raw:
        saved = {
            name: raw.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
            ).fetchone()[0]
            for name in bypass
        }
        raw.execute("PRAGMA foreign_keys = OFF")
        if not checks:
            raw.execute("PRAGMA ignore_check_constraints = ON")
        raw.execute("BEGIN")
        for name in saved:
            raw.execute(f'DROP TRIGGER "{name}"')
        for statement in statements:
            raw.execute(statement)
        for sql in saved.values():
            raw.execute(sql)
        raw.execute("COMMIT")
    assert not os.path.exists(f"{database}-journal")


def _state(database: Path) -> tuple[str, int, list[str], dict[str, list[tuple[Any, ...]]]]:
    return (
        _sha256(database),
        database.stat().st_size,
        siblings(database.parent),
        logical_state(database),
    )


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One journey built by the accepted G2 operator, and its candidate manifest."""
    database = tmp_path_factory.mktemp("d05t1-built") / "equity.sqlite3"
    operator = build(database)
    assert operator.code == 0, operator.err
    code, result, manifest = _cli("candidate", "--database", str(database))
    assert code == 0, result
    return {"database": database, "operator": operator, "manifest": manifest}


@pytest.fixture
def database(built: dict[str, Any], tmp_path: Path) -> Path:
    """A private copy of the built journey, safe to damage."""
    return _copy(built["database"], tmp_path / "db")


@pytest.fixture
def approved(built: dict[str, Any], tmp_path: Path) -> Path:
    """The candidate manifest, stored outside the database directory as an approved one."""
    path = tmp_path / "approved" / "equity-manifest.json"
    path.parent.mkdir()
    path.write_bytes(built["manifest"])
    return path


# ---------------------------------------------------------------------------
# P -- the expected profile is the accepted evidence
# ---------------------------------------------------------------------------


def test_p01_the_profile_equals_the_accepted_g2_and_h1_evidence(built: dict[str, Any]) -> None:
    facts = built["operator"].facts()
    assert profile.ISSUANCE_ID == ISSUANCE_ID == facts["issuance_id"]
    assert profile.GENERATION_KEY == GENERATION_KEY == facts["generation_key"]
    assert profile.POLICY_SET_FINGERPRINT == POLICY_SET_FINGERPRINT
    assert profile.POLICY_SET_FINGERPRINT == facts["policy_set_fingerprint"]
    assert profile.CANDIDATE_ENTRY_FINGERPRINT == facts["candidate_entry_fingerprint"]
    assert (profile.HISTORY_BOUNDARY, profile.MODELED_ISSUANCE, profile.LATER_DECLARATION) == (
        B, T, LATER,
    )  # fmt: skip
    assert dict(profile.ROW_COUNTS) == ROW_COUNTS
    assert profile.STRATEGY == STRATEGY == W.CONFIGURATION.strategy.identity
    assert profile.TRADING_DAY == DAY == W.TRADING_DATE.isoformat()
    assert profile.listing() == W.LISTING and profile.exchange_code() == W.NSE


def test_p02_the_accepted_schema_equals_the_g2_target_inspections() -> None:
    operator = {k: v for k, v in operator_accepted_schema().items() if k != "sqlite_sequence"}
    assert storage.accepted_schema() == operator
    assert len(operator) > 50


# ---------------------------------------------------------------------------
# A -- architecture and read-only construction
# ---------------------------------------------------------------------------


def _modules() -> list[Path]:
    return sorted(_PACKAGE.glob("*.py"))


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    found |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    return found


def test_a01_the_verifier_is_its_own_package_separate_from_e1_and_the_operator() -> None:
    assert [p.name for p in _modules()] == [
        "__init__.py", "cli.py", "domain.py", "manifest.py", "outcomes.py", "profile.py",
        "storage.py", "verifier.py",
    ]  # fmt: skip
    forbidden = ("northstar_api.equity.", "northstar_api.app", "northstar_api.runtime",
                 "northstar_api.settings", "northstar_api.futures", "northstar_api.operations",
                 "fastapi", "starlette", "uvicorn", "httpx", "requests", "urllib", "socket",
                 "tests", "pytest", "subprocess", "threading", "asyncio")  # fmt: skip
    for path in _modules():
        imported = _imports(path)
        bad = [m for m in imported if m == "northstar_api.equity" or m.startswith(forbidden)]
        assert not bad, (path.name, bad)
        assert not [m for m in imported if "operator" in m], path.name
        local = [m for m in imported if m.startswith("northstar_api")]
        assert all(m.startswith("northstar_api.equity_db_verify") for m in local), path.name


def test_a02_no_writer_no_write_sql_and_no_file_mutation_in_the_package() -> None:
    write_sql = tuple(f"{word} " for word in (
        "INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "VACUUM", "REINDEX",
        "ATTACH", "DETACH", "ANALYZE", "BEGIN", "COMMIT", "SAVEPOINT", "PRAGMA JOURNAL_MODE =",
    ))  # fmt: skip
    allowed_sql = ("SELECT ", "PRAGMA journal_mode", "PRAGMA integrity_check",
                   "PRAGMA foreign_key_check")  # fmt: skip
    mutating = {"remove", "unlink", "rename", "rmtree", "chmod", "chown", "mkdir", "makedirs",
                "truncate", "ftruncate", "copyfile", "copy2", "move", "write_bytes", "write_text",
                "touch", "fsync", "write"}  # fmt: skip
    filesystem = {"os", "shutil", "Path", "path", "pinned", "handle", "manifest_path"}
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value.lstrip().upper()
                if text.startswith(("SELECT", "PRAGMA")):
                    assert node.value.lstrip().startswith(allowed_sql), (path.name, node.value)
                assert not text.startswith(write_sql), (path.name, node.value)
            if isinstance(node, ast.Attribute) and node.attr not in {"write", "replace"}:
                assert node.attr not in mutating, (path.name, node.attr)
            if isinstance(node, ast.Attribute) and node.attr in {"write", "replace"}:
                owner = node.value.id if isinstance(node.value, ast.Name) else ""
                assert owner not in filesystem, (path.name, owner, node.attr)
                if node.attr == "write":  # only cli.py writes, and only to its two streams
                    assert (path.name, owner) in {("cli.py", "out"), ("cli.py", "err")}, owner
                assert "Store" not in node.attr and "Authority" not in node.attr, path.name
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "connect":
                literal = node.args and isinstance(node.args[0], ast.Constant)
                assert literal and node.args[0].value == ":memory:", path.name
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "open":
                modes = [a.value for a in node.args[1:] if isinstance(a, ast.Constant)]
                assert all(m == "rb" for m in modes), (path.name, modes)


def test_a03_importing_the_package_loads_no_e1_operator_or_writer_and_opens_nothing(
    tmp_path: Path,
) -> None:
    code = (
        "import json, sys\n"
        "import northstar_api.equity_db_verify\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith('northstar_api'))))\n"
    )
    completed = subprocess.run(  # noqa: S603 -- this interpreter, fixed code
        [sys.executable, "-I", "-c", code], cwd=tmp_path, capture_output=True, text=True,
        timeout=_TIMEOUT, check=False,
    )  # fmt: skip
    assert completed.returncode == 0, completed.stderr
    loaded = json.loads(completed.stdout)
    assert all(m.startswith("northstar_api.equity_db_verify") or m == "northstar_api"
               for m in loaded), loaded  # fmt: skip
    assert list(tmp_path.iterdir()) == []


def test_a04_the_outcome_contract_is_stable_and_only_verified_is_zero() -> None:
    assert [(o.code, o.exit_code) for o in O] == [
        ("VERIFIED", 0), ("INTERNAL_ERROR", 1), ("USAGE_ERROR", 2), ("PATH_REFUSED", 3),
        ("DATABASE_UNAVAILABLE", 4), ("NOT_SQLITE_DATABASE", 5), ("JOURNAL_INVALID", 6),
        ("INTEGRITY_INVALID", 7), ("FOREIGN_KEY_INVALID", 8), ("SCHEMA_INVALID", 9),
        ("DOMAIN_EVIDENCE_INVALID", 10), ("MANIFEST_INVALID", 11), ("MANIFEST_MISMATCH", 12),
        ("DATABASE_CHANGED", 13),
    ]  # fmt: skip
    with pytest.raises(ValueError):
        VerificationRefusedError(O.VERIFIED, "never")


def test_a05_help_and_usage_errors_create_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _cli("--help")[0] == 0
    assert _cli()[0] == O.USAGE_ERROR.exit_code
    assert _cli("candidate")[0] == O.USAGE_ERROR.exit_code
    assert _cli("verify", "--database", str(tmp_path / "x"))[0] == O.USAGE_ERROR.exit_code
    assert _cli("repair", "--database", str(tmp_path / "x"))[0] == O.USAGE_ERROR.exit_code
    assert list(tmp_path.iterdir()) == []


def test_a06_the_cli_offers_only_candidate_and_verify_and_no_inspection(
    database: Path,
) -> None:
    """EI7-CF7-6: no SQL, query, row, dump, repair, write or serve surface exists."""
    from northstar_api.equity_db_verify.cli import _parser

    parser = _parser()
    (group,) = [a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction"]
    assert list(group.choices) == ["candidate", "verify"]
    options = {
        name: {o for a in sub._actions for o in a.option_strings}
        for name, sub in group.choices.items()
    }
    assert options == {
        "candidate": {"-h", "--help", "--database"},
        "verify": {"-h", "--help", "--database", "--manifest", "--full"},
    }
    for command in ("sql", "query", "rows", "dump", "inspect", "repair", "status", "serve"):
        _refusal(O.USAGE_ERROR, command, "--database", str(database))
    _refusal(O.USAGE_ERROR, "candidate", "--database", str(database), "--sql", "SELECT 1")


# ---------------------------------------------------------------------------
# C -- candidate verification
# ---------------------------------------------------------------------------


def test_c01_a_g2_built_database_verifies_and_nothing_changes(database: Path) -> None:
    before = _state(database)
    code, result, out = _cli("candidate", "--database", str(database))
    assert (code, result["result"], result["mode"]) == (0, "VERIFIED", "candidate")
    assert "not an approval" in result["detail"]
    manifest = M.decode(out)
    assert manifest["domain"]["checked"] == profile.expected_checked_facts()
    assert manifest["database"]["file_name"] == "equity.sqlite3"
    assert manifest["database"]["sha256"] == _sha256(database)
    assert manifest["database"]["size_bytes"] == database.stat().st_size
    assert manifest["database"]["sqlite_header"]["write_version"] == 1
    assert manifest["storage_checks"] == M.STORAGE_CHECKS
    assert _state(database) == before


def test_c02_the_candidate_manifest_is_deterministic_canonical_and_claims_no_approval(
    built: dict[str, Any], database: Path
) -> None:
    first = _cli("candidate", "--database", str(database))[2]
    second = _cli("candidate", "--database", str(database))[2]
    assert first == second == built["manifest"]
    assert M.encode(json.loads(first)) == first and first.endswith(b"\n")
    text = first.decode("ascii")
    assert str(database.parent) not in text and str(Path.home()) not in text
    for word in ("approved", "approval", "authorized", "sealed_at", "verified_at", "host"):
        assert f'"{word}' not in text.lower()
    observed = json.loads(first)["domain"]["observed"]
    assert observed["proposal_fingerprint"].startswith("eirp1-sha256:")


def test_c03_the_whole_gate_runs_watermarks_zero_to_n(database: Path) -> None:
    checked = json.loads(_cli("candidate", "--database", str(database))[2])["domain"]["checked"]
    assert sorted(checked["watermarks"]) == ["0", "1", "2", "3"]
    assert checked["watermarks"]["2"]["recorded"] == [[ISSUANCE_ID, "2", False]]
    assert checked["watermarks"]["3"]["declared"] == [ISSUANCE_ID]


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(item) for item in value]
    return type(value).__name__


def test_c04_the_observed_section_has_one_fixed_shape_of_identities(built: dict[str, Any]) -> None:
    """EI7-CF7-6: a fixed versioned profile, never an open-ended view of stored rows."""
    observed = json.loads(built["manifest"])["domain"]["observed"]
    event, entry = ["str"] * 4, ["str"] * 6
    assert _shape(observed) == {
        "proposal_fingerprint": "str",
        "assessment_fingerprint": "str",
        "research_reference": {
            "decision_as_of": "str", "research_decision_fingerprint": "str",
            "evidence_snapshot_id": "str",
        },
        "lifecycle": {"outcome_class": "NoneType", "events": [event, event]},
        "evidence_panel_snapshots": ["str", "str", "str"],
        "research": {"timeline_status": "str", "issuance_status": "str",
                     "entries": [entry, entry, entry]},
    }  # fmt: skip
    identity = re.compile(r"(eirp1|eira1|eir1|eirt1|ecs1)-sha256:[0-9a-f]{64}")
    timestamp = re.compile(r"2026-08-19T\d\d:\d\d:\d\dZ")
    words = {"STORED", "ISSUED", "RECORDED", "WAITING_FOR_ENTRY", "ACTIVE"}
    for leaf in _leaves(observed):  # identities, instants, states and small positions only
        assert leaf is None or (
            leaf in words
            or (leaf.isdigit() and len(leaf) <= 2)
            or identity.fullmatch(leaf)
            or timestamp.fullmatch(leaf)
        ), leaf


def _leaves(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in _leaves(item)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in _leaves(item)]
    return [value]


# ---------------------------------------------------------------------------
# F -- paths, files and journal state
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["", " /x.sqlite3", "equity.sqlite3", "./equity.sqlite3", "bad\x00name"]
)
def test_f01_an_empty_relative_padded_or_invalid_path_is_refused(text: str) -> None:
    _refusal(O.PATH_REFUSED, "candidate", "--database", text)


def test_f02_a_missing_file_or_a_directory_is_refused_and_nothing_is_created(
    tmp_path: Path,
) -> None:
    _refusal(O.PATH_REFUSED, "candidate", "--database", str(tmp_path / "absent.sqlite3"))
    _refusal(O.PATH_REFUSED, "candidate", "--database", str(tmp_path / "no" / "x.sqlite3"))
    _refusal(O.PATH_REFUSED, "candidate", "--database", str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_f03_a_symbolic_link_is_refused(database: Path, tmp_path: Path) -> None:
    link = tmp_path / "link.sqlite3"
    try:
        link.symlink_to(database)
    except OSError as exc:
        pytest.skip(f"symbolic links are not permitted here: {exc}")
    _refusal(O.PATH_REFUSED, "candidate", "--database", str(link))


def test_f04_a_non_sqlite_or_empty_file_is_not_a_database(tmp_path: Path) -> None:
    notes = tmp_path / "notes.sqlite3"
    notes.write_text("not a database " * 20, encoding="utf-8")
    _refusal(O.NOT_SQLITE_DATABASE, "candidate", "--database", str(notes))
    empty = tmp_path / "empty.sqlite3"
    empty.write_bytes(b"")
    _refusal(O.NOT_SQLITE_DATABASE, "candidate", "--database", str(empty))
    assert empty.stat().st_size == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions only")
def test_f05_an_unreadable_database_is_unavailable(database: Path) -> None:
    database.chmod(0)
    try:
        if os.access(database, os.R_OK):
            pytest.skip("the file stays readable for this user (for example, root)")
        _refusal(O.DATABASE_UNAVAILABLE, "candidate", "--database", str(database))
    finally:
        database.chmod(0o600)


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_f06_a_sqlite_sidecar_is_refused_and_left_alone(database: Path, suffix: str) -> None:
    sidecar = Path(f"{database}{suffix}")
    sidecar.write_bytes(b"sidecar")
    before = _sha256(database)
    _refusal(O.JOURNAL_INVALID, "candidate", "--database", str(database))
    assert sidecar.read_bytes() == b"sidecar" and _sha256(database) == before


def test_f07_the_operator_lock_file_is_not_a_sidecar(built: dict[str, Any]) -> None:
    lock = Path(f"{built['database']}.equity-operator.lock")
    assert lock.exists()
    assert _cli("candidate", "--database", str(built["database"]))[0] == 0


def test_f08_a_wal_database_is_refused_and_no_wal_or_shm_file_is_created(database: Path) -> None:
    with closing(sqlite3.connect(database)) as raw:
        assert raw.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    listing = siblings(database.parent)
    _refusal(O.JOURNAL_INVALID, "candidate", "--database", str(database))
    assert siblings(database.parent) == listing


@pytest.mark.parametrize(
    ("code", "outcome"),
    [
        (sqlite3.SQLITE_READONLY_ROLLBACK, O.JOURNAL_INVALID),
        (sqlite3.SQLITE_BUSY, O.DATABASE_UNAVAILABLE),
        (sqlite3.SQLITE_LOCKED, O.DATABASE_UNAVAILABLE),
        (sqlite3.SQLITE_CANTOPEN, O.DATABASE_UNAVAILABLE),
        (sqlite3.SQLITE_NOTADB, O.NOT_SQLITE_DATABASE),
        (sqlite3.SQLITE_CORRUPT, O.INTEGRITY_INVALID),
        (None, O.DATABASE_UNAVAILABLE),
    ],
)
def test_f09_sqlite_failures_are_classified_by_result_code(code: int | None, outcome: O) -> None:
    error = sqlite3.OperationalError("message text is never read")
    if code is not None:
        error.sqlite_errorcode = code  # type: ignore[attr-defined]
    refusal = storage.classify_sqlite_failure(error)
    assert refusal.outcome is outcome
    assert "message text" not in refusal.detail


def test_f10_a_locked_database_is_unavailable_and_unchanged(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from northstar_infrastructure.persistence import sqlite_equity_read_only

    monkeypatch.setattr(sqlite_equity_read_only, "READ_ONLY_BUSY_TIMEOUT_SECONDS", 0.05)
    before = _sha256(database)
    with closing(sqlite3.connect(database, isolation_level=None)) as holder:
        holder.execute("BEGIN EXCLUSIVE")
        try:
            _refusal(O.DATABASE_UNAVAILABLE, "candidate", "--database", str(database))
        finally:
            holder.execute("ROLLBACK")
    assert _sha256(database) == before


# ---------------------------------------------------------------------------
# S -- integrity, foreign keys and schema identity
# ---------------------------------------------------------------------------


def test_s01_a_damaged_page_fails_integrity(database: Path) -> None:
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as raw:
        (root,) = raw.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'equity_candle_journal_window'"
        ).fetchone()
        (page_size,) = raw.execute("PRAGMA page_size").fetchone()
    with database.open("r+b") as handle:
        handle.seek((root - 1) * page_size)
        handle.write(b"\xff" * 16)
    _refusal(O.INTEGRITY_INVALID, "candidate", "--database", str(database))


def test_s02_a_foreign_key_violation_is_refused(database: Path) -> None:
    _tamper(
        database,
        ["DELETE FROM equity_candle_journal WHERE sequence = "
         "(SELECT min(sequence) FROM equity_candle_evidence_snapshot_entries)"],
        bypass=["equity_candle_journal_no_delete"],
    )  # fmt: skip
    _refusal(O.FOREIGN_KEY_INVALID, "candidate", "--database", str(database))


def test_s03_an_extra_schema_object_is_refused(database: Path) -> None:
    _tamper(database, ["CREATE INDEX extra_index ON equity_candle_journal(entry_kind)"])
    result = _refusal(O.SCHEMA_INVALID, "candidate", "--database", str(database))
    assert "1 unexpected" in result["detail"]


def test_s04_a_missing_trigger_is_refused(database: Path) -> None:
    _tamper(database, ['DROP TRIGGER "equity_recommendation_lifecycle_events_no_update"'])
    result = _refusal(O.SCHEMA_INVALID, "candidate", "--database", str(database))
    assert "1 missing" in result["detail"]


def test_s05_a_futures_or_foreign_database_is_the_wrong_family(tmp_path: Path) -> None:
    from northstar_api.runtime import initialize_database

    futures = tmp_path / "futures" / "northstar.sqlite3"
    futures.parent.mkdir()
    initialize_database(futures)
    result = _refusal(O.SCHEMA_INVALID, "candidate", "--database", str(futures))
    assert "no accepted Equity schema" in result["detail"]
    foreign = tmp_path / "foreign.sqlite3"
    with closing(sqlite3.connect(foreign)) as raw:
        raw.execute("CREATE TABLE notes (text TEXT)")
        raw.commit()
    _refusal(O.SCHEMA_INVALID, "candidate", "--database", str(foreign))


# ---------------------------------------------------------------------------
# D -- domain evidence
# ---------------------------------------------------------------------------


def test_d01_a_missing_lifecycle_event_changes_the_evidence_rows(database: Path) -> None:
    _tamper(
        database,
        ["DELETE FROM equity_recommendation_lifecycle_events WHERE event_sequence = 2"],
        bypass=["equity_recommendation_lifecycle_events_no_delete"],
    )
    result = _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))
    assert "row counts" in result["detail"]


def test_d02_an_invalid_lifecycle_history_is_refused_by_the_replay(database: Path) -> None:
    _tamper(
        database,
        ["UPDATE equity_recommendation_lifecycle_events SET evaluated_at_us = 1 "
         "WHERE event_sequence = 2"],
        bypass=["equity_recommendation_lifecycle_events_no_update"],
        checks=False,
    )  # fmt: skip
    result = _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))
    assert "LIFECYCLE_HISTORY_INVALID" in result["detail"]


def test_d03_a_changed_issuance_is_refused_as_invalid_authority(database: Path) -> None:
    _tamper(
        database,
        ["UPDATE equity_recommendation_issuances SET issued_at_us = issued_at_us + 1"],
        bypass=["equity_recommendation_issuances_no_update"],
        checks=False,
    )
    result = _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))
    assert "PERSISTED_AUTHORITY_INVALID" in result["detail"]


def test_d04_a_removed_declaration_changes_the_recording_authority(database: Path) -> None:
    _tamper(
        database,
        ["DELETE FROM equity_recommendation_issuance_declarations WHERE recording_sequence = 3",
         "DELETE FROM equity_recommendation_issuance_ledger WHERE recording_sequence = 3"],
        bypass=["equity_recommendation_issuance_declarations_no_delete",
                "equity_recommendation_issuance_ledger_no_delete"],
    )  # fmt: skip
    _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("STRATEGY", "another-synthetic-strategy"),
        ("SYMBOL", "INFY"),
        ("TRADING_DAY", "2026-08-18"),
        ("ISSUANCE_ID", "eiris1-sha256:" + "0" * 64),
        ("GENERATION_KEY", "eirk1-sha256:" + "0" * 64),
        ("CANDIDATE_ENTRY_FINGERPRINT", "eirt1-sha256:" + "0" * 64),
        ("MODELED_ISSUANCE", "2026-08-19T04:13:31Z"),
        ("LATER_DECLARATION", "2026-08-19T04:15:00Z"),
    ],
)
def test_d05_a_database_that_is_not_the_profiles_journey_is_refused(
    database: Path, monkeypatch: pytest.MonkeyPatch, attribute: str, value: str
) -> None:
    """The profile is the authority: a database holding other evidence never verifies."""
    monkeypatch.setattr(profile, attribute, value)
    _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))


@pytest.mark.parametrize(
    ("change", "key"),
    [
        (lambda f: f.update(recording_position="4"), "recording_position"),
        (lambda f: f["watermarks"]["2"].update(recorded=[]), "watermarks"),
        (lambda f: f["watermarks"]["1"].update(declaration="NONE"), "watermarks"),
        (lambda f: f["issuance"].update(issuance_kind="ACTUAL"), "issuance"),
        (lambda f: f["issuance"].update(actionable=True), "issuance"),
        (lambda f: f["lifecycle"].update(state="CLOSED_TARGET"), "lifecycle"),
        (lambda f: f["lifecycle"]["events"].reverse(), "lifecycle"),
        (lambda f: f["research"]["entries"].pop(), "research"),
        (lambda f: f.update(evidence_panels_available=False), "evidence_panels_available"),
    ],
)
def test_d06_any_differing_checked_fact_is_named_and_refused(
    change: Callable[[dict[str, Any]], Any], key: str
) -> None:
    facts = profile.expected_checked_facts()
    require_profile(facts)
    change(facts)
    with pytest.raises(VerificationRefusedError) as raised:
        require_profile(facts)
    assert raised.value.outcome is O.DOMAIN_EVIDENCE_INVALID and key in raised.value.detail


def test_d07_a_missing_issuance_is_refused(database: Path) -> None:
    _tamper(
        database,
        ["DELETE FROM equity_recommendation_lifecycle_events",
         "DELETE FROM equity_recommendation_issuances"],
        bypass=["equity_recommendation_lifecycle_events_no_delete",
                "equity_recommendation_issuances_no_delete"],
    )  # fmt: skip
    _refusal(O.DOMAIN_EVIDENCE_INVALID, "candidate", "--database", str(database))


# ---------------------------------------------------------------------------
# M -- approved-manifest verification
# ---------------------------------------------------------------------------


def _manifest_variant(approved: Path, tmp_path: Path, change: Callable[[dict[str, Any]], Any]):
    content = json.loads(approved.read_bytes())
    change(content)
    path = tmp_path / "variant" / "equity-manifest.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(M.encode(content))
    return path


@pytest.mark.parametrize("full", [False, True])
def test_m01_the_sealed_image_verifies_against_its_approved_manifest_repeatedly(
    database: Path, approved: Path, full: bool
) -> None:
    before = _state(database)
    arguments = ["verify", "--database", str(database), "--manifest", str(approved)]
    for _start in range(3):  # every start verifies again
        code, result, out = _cli(*arguments, *(["--full"] if full else []))
        assert (code, result["result"], out) == (0, "VERIFIED", b""), result
        assert result["mode"] == ("verify-full" if full else "verify")
    assert _state(database) == before


def test_m02_a_missing_unreadable_or_malformed_manifest_is_invalid(
    database: Path, approved: Path, tmp_path: Path
) -> None:
    db = ["verify", "--database", str(database), "--manifest"]
    _refusal(O.MANIFEST_INVALID, *db, str(tmp_path / "absent.json"))
    _refusal(O.MANIFEST_INVALID, *db, "relative.json")
    _refusal(O.MANIFEST_INVALID, *db, str(tmp_path))
    for raw in (b"", b"not json", b"[]", b"\xff\xfe", json.dumps({"a": 1}).encode()):
        bad = tmp_path / "bad.json"
        bad.write_bytes(raw)
        _refusal(O.MANIFEST_INVALID, *db, str(bad))
    pretty = tmp_path / "pretty.json"
    pretty.write_text(json.dumps(json.loads(approved.read_bytes()), indent=2), encoding="utf-8")
    result = _refusal(O.MANIFEST_INVALID, *db, str(pretty))
    assert "canonical" in result["detail"]


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(manifest_format="northstar.equity-sealed-database-manifest/2"),
        lambda m: m.update(verification_profile="northstar.equity-sealed-journey-profile/2"),
        lambda m: m.update(source_identity="REAL/market"),
        lambda m: m.update(extra=True),
        lambda m: m["database"].update(sha256="ABC"),
        lambda m: m["database"].update(file_name="../equity.sqlite3"),
        lambda m: m["storage_checks"].update(integrity_check="skipped"),
        lambda m: m["schema"].update(sha256="0" * 64),
        lambda m: m["domain"]["checked"].update(recording_position="4"),
        lambda m: m["domain"]["checked"]["issuance"].update(issuance_id="x"),
    ],
)
def test_m03_an_unsupported_or_foreign_manifest_is_invalid(
    database: Path, approved: Path, tmp_path: Path, change: Callable[[dict[str, Any]], Any]
) -> None:
    variant = _manifest_variant(approved, tmp_path, change)
    _refusal(O.MANIFEST_INVALID, "verify", "--database", str(database), "--manifest", str(variant))


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m["database"].update(sha256="0" * 64),
        lambda m: m["database"].update(size_bytes=m["database"]["size_bytes"] + 4096),
        lambda m: m["database"]["sqlite_header"].update(user_version=7),
        lambda m: m["database"].update(file_name="other.sqlite3"),
    ],
)
def test_m04_a_database_differing_from_the_manifest_is_a_mismatch(
    database: Path, approved: Path, tmp_path: Path, change: Callable[[dict[str, Any]], Any]
) -> None:
    variant = _manifest_variant(approved, tmp_path, change)
    for full in ([], ["--full"]):
        _refusal(
            O.MANIFEST_MISMATCH,
            "verify", "--database", str(database), "--manifest", str(variant), *full,
        )  # fmt: skip


def test_m05_one_changed_byte_is_a_different_image(database: Path, approved: Path) -> None:
    with database.open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))
    result = _refusal(
        O.MANIFEST_MISMATCH, "verify", "--database", str(database), "--manifest", str(approved)
    )
    assert "SHA-256" in result["detail"]


def test_m06_full_verification_pins_the_observed_facts_too(
    database: Path, approved: Path, tmp_path: Path
) -> None:
    variant = _manifest_variant(
        approved, tmp_path, lambda m: m["domain"]["observed"].update(proposal_fingerprint="x")
    )
    arguments = ["verify", "--database", str(database), "--manifest", str(variant)]
    assert _cli(*arguments)[0] == 0  # pre-serve: the SHA-256 alone ties the image
    _refusal(O.MANIFEST_MISMATCH, *arguments, "--full")


def test_m07_verification_never_approves_or_writes_a_manifest(
    database: Path, tmp_path: Path
) -> None:
    listing = siblings(database.parent)
    _cli("candidate", "--database", str(database))
    assert siblings(database.parent) == listing
    result = _refusal(O.USAGE_ERROR, "verify", "--database", str(database))  # manifest mandatory
    assert result["mode"] == "usage"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["db"]


def test_m08_a_manifest_check_happens_before_the_database_is_opened(
    tmp_path: Path, approved: Path
) -> None:
    _refusal(O.PATH_REFUSED, "verify", "--database", str(tmp_path / "absent.sqlite3"),
             "--manifest", str(approved))  # fmt: skip
    assert not (tmp_path / "absent.sqlite3").exists()


def test_m09_a_logically_identical_rebuild_with_other_bytes_is_not_the_sealed_image(
    built: dict[str, Any], approved: Path, tmp_path: Path
) -> None:
    """D05E: equal logical identities never make other bytes an accepted replacement."""
    rebuilt = tmp_path / "rebuilt" / "equity.sqlite3"
    rebuilt.parent.mkdir()
    with closing(sqlite3.connect(f"{built['database'].as_uri()}?mode=ro", uri=True)) as raw:
        raw.execute("VACUUM INTO ?", (str(rebuilt),))  # TEST-ONLY: same rows, other pages
    assert _sha256(rebuilt) != _sha256(built["database"])
    assert logical_state(rebuilt) == logical_state(built["database"])
    code, result, candidate = _cli("candidate", "--database", str(rebuilt))
    assert code == 0, result  # a valid image of the journey in its own right ...
    assert json.loads(candidate)["domain"]["checked"] == profile.expected_checked_facts()
    assert candidate != approved.read_bytes()  # ... but a new candidate, never auto-approved
    arguments = ["verify", "--database", str(rebuilt), "--manifest", str(approved)]
    for full in ([], ["--full"]):
        _refusal(O.MANIFEST_MISMATCH, *arguments, *full)


# ---------------------------------------------------------------------------
# R -- change during a run (explicit checkpoints, no timing)
# ---------------------------------------------------------------------------


def _flip_last_byte(path: Path) -> None:
    with path.open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))


def _at(phase: str, action: Callable[[], None]) -> Callable[[str], None]:
    def checkpoint(current: str) -> None:
        if current == phase:
            action()

    return checkpoint


@pytest.mark.parametrize("phase", ["identity", "storage", "domain"])
def test_r01_a_database_modified_during_candidate_verification_is_refused(
    database: Path, phase: str
) -> None:
    with pytest.raises(VerificationRefusedError) as raised:
        verify_candidate(str(database), checkpoint=_at(phase, lambda: _flip_last_byte(database)))
    assert raised.value.outcome is O.DATABASE_CHANGED


def test_r02_a_sidecar_appearing_during_verification_is_refused(database: Path) -> None:
    sidecar = Path(f"{database}-journal")
    with pytest.raises(VerificationRefusedError) as raised:
        verify_candidate(str(database), checkpoint=_at("domain", lambda: sidecar.write_bytes(b"")))
    assert raised.value.outcome is O.DATABASE_CHANGED
    assert sidecar.read_bytes() == b""  # left exactly as found


def test_r03_a_database_replaced_during_verification_is_refused_or_prevented(
    database: Path, tmp_path: Path
) -> None:
    other = _copy(database, tmp_path / "other")
    _flip_last_byte(other)
    replaced: list[bool] = []

    def replace() -> None:
        try:
            os.replace(other, database)
            replaced.append(True)
        except PermissionError:  # Windows: the verifier's open handle forbids the rename
            replaced.append(False)

    try:
        verify_candidate(str(database), checkpoint=_at("domain", replace))
        outcome = O.VERIFIED
    except VerificationRefusedError as exc:
        outcome = exc.outcome
    assert replaced, "the checkpoint ran"
    if replaced[0]:  # POSIX: the rename happened, and the verifier detected it
        assert outcome is O.DATABASE_CHANGED
    else:  # prevented: the original file was never replaced and verifies unchanged
        assert outcome is O.VERIFIED and _sha256(database) != _sha256(other)


def test_r04_a_database_modified_during_pre_serve_verification_is_refused(
    database: Path, approved: Path
) -> None:
    with pytest.raises(VerificationRefusedError) as raised:
        verify_approved(
            str(database),
            str(approved),
            checkpoint=_at("storage", lambda: _flip_last_byte(database)),
        )
    assert raised.value.outcome is O.DATABASE_CHANGED


def test_r06_the_path_swapped_to_an_alias_during_verification_is_refused(
    database: Path, tmp_path: Path
) -> None:
    original = _copy(database, tmp_path / "original")
    probe = tmp_path / "probe.sqlite3"
    try:
        probe.symlink_to(original)
    except OSError as exc:
        pytest.skip(f"symbolic links are not permitted here: {exc}")
    probe.unlink()
    swapped: list[bool] = []

    def swap() -> None:
        try:
            os.replace(database, tmp_path / "moved.sqlite3")
        except PermissionError:  # Windows: the verifier's open handle forbids the rename
            swapped.append(False)
            return
        database.symlink_to(original)  # same bytes, reached through an alias
        swapped.append(True)

    try:
        verify_candidate(str(database), checkpoint=_at("domain", swap))
        outcome = O.VERIFIED
    except VerificationRefusedError as exc:
        outcome = exc.outcome
    assert swapped
    assert outcome is (O.DATABASE_CHANGED if swapped[0] else O.VERIFIED)


def test_r05_an_unexpected_internal_failure_fails_closed_without_a_manifest(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_path: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr("northstar_api.equity_db_verify.verifier.read_domain_facts", explode)
    result = _refusal(O.INTERNAL_ERROR, "candidate", "--database", str(database))
    assert result["detail"] == "unexpected failure (RuntimeError)."


# ---------------------------------------------------------------------------
# X -- the installed console script, in separate processes
# ---------------------------------------------------------------------------


def _verifier(*arguments: str, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 -- the installed console script, fixed arguments
        [str(console_script(_SCRIPT)), *arguments],
        cwd=cwd,
        env=clean_environment(),
        capture_output=True,
        timeout=_TIMEOUT,
        check=False,
    )


def _result_line(completed: subprocess.CompletedProcess[bytes]) -> dict[str, Any]:
    return json.loads(completed.stderr.decode("utf-8").strip().splitlines()[-1])


def test_x01_the_installed_script_verifies_a_g2_database_built_in_another_process(
    tmp_path: Path,
) -> None:
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    database = sealed / "equity.sqlite3"
    built = operator_build(database)  # the installed G2 operator, in its own process
    assert built.code == 0 and "stages recording new facts: 1,2,3,4,5,6,7,8,9" in built.out
    before = _state(database)

    candidate = _verifier("candidate", "--database", str(database), cwd=tmp_path)
    assert candidate.returncode == 0, candidate.stderr
    assert _result_line(candidate)["result"] == "VERIFIED"
    manifest = tmp_path / "manifests" / "equity-manifest.json"  # captured outside the database
    manifest.parent.mkdir()
    manifest.write_bytes(candidate.stdout)
    assert M.decode(manifest.read_bytes())["domain"]["checked"] == profile.expected_checked_facts()

    for arguments in (["--full"], [], []):  # sealing review, then two starts
        verified = _verifier("verify", "--database", str(database), "--manifest", str(manifest),
                             *arguments, cwd=tmp_path)  # fmt: skip
        assert (verified.returncode, verified.stdout) == (0, b""), verified.stderr
    assert _state(database) == before
    assert siblings(sealed) == ["equity.sqlite3", "equity.sqlite3.equity-operator.lock"]


def test_x02_the_installed_script_refuses_with_deterministic_codes(
    built: dict[str, Any], tmp_path: Path
) -> None:
    database = _copy(built["database"], tmp_path / "changed")
    _flip_last_byte(database)
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(built["manifest"])
    unsupported = tmp_path / "unsupported.json"
    content = json.loads(built["manifest"])
    content["manifest_format"] = "northstar.equity-sealed-database-manifest/9"
    unsupported.write_bytes(M.encode(content))
    malformed = tmp_path / "malformed.json"
    malformed.write_bytes(b"{")
    cases = [
        (["verify", "--database", str(database), "--manifest", str(manifest)], O.MANIFEST_MISMATCH),
        (["verify", "--database", str(database), "--manifest", str(unsupported)],
         O.MANIFEST_INVALID),
        (["verify", "--database", str(database), "--manifest", str(malformed)], O.MANIFEST_INVALID),
        (["candidate", "--database", "relative.sqlite3"], O.PATH_REFUSED),
        (["candidate"], O.USAGE_ERROR),
    ]  # fmt: skip
    for arguments, outcome in cases:
        for _repeat in range(2):
            completed = _verifier(*arguments, cwd=tmp_path)
            assert completed.returncode == outcome.exit_code, (arguments, completed.stderr)
            assert completed.stdout == b""
            assert b"Traceback" not in completed.stderr
            assert _result_line(completed)["result"] == outcome.code
