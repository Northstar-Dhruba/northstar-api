"""EI-7G G2 XP: the operator across independent operating-system processes.

Every operator run here is a separate interpreter started with ``-I`` (no
current directory, no ``PYTHONPATH``), so nothing is shared with the test
process but the database file. Windows runs the ``msvcrt`` lock backend; the
same tests run on Linux in CI with the ``flock`` backend.
"""

from __future__ import annotations

import importlib.metadata
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import file_state
from equity_operator_fixtures import (
    REPEATS,
    ROW_COUNTS,
    build,
    e1_bodies,
    e1_in_another_process,
    e1_paths,
    logical_state,
    operator_environment,
    row_counts,
    run_operator,
    siblings,
)

from northstar_api.equity_operator.lock import (
    LOCK_SUFFIX,
    OperatorDatabaseLock,
    OperatorLockHeldError,
    operator_lock_path,
)

ISSUANCE_ID = "eiris1-sha256:450d39807bbc6075f5bf9803c97c9e9524aa5fd6946b33d1b571b7e208cdb2b7"
_RUN_FACTS = {
    "appended", "idempotent_retries", "new_snapshots", "already_stored", "appended_events",
    "modeled_issuance", "current_complete_through",
}  # fmt: skip


def _stable(facts: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in facts.items() if k not in _RUN_FACTS}


@pytest.fixture(scope="module")
def processes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Process A builds; independent process B rebuilds the same file."""
    directory = tmp_path_factory.mktemp("ei7g-xp")
    database = directory / "journey.sqlite3"
    first = run_operator("journey", "build", "--database", str(database), cwd=directory)
    after_first = logical_state(database)
    second = run_operator("journey", "build", "--database", str(database), cwd=directory)
    return {
        "database": database,
        "first": first,
        "second": second,
        "after_first": after_first,
        "after_second": logical_state(database),
    }


def test_xp01_process_a_builds_and_independent_process_b_records_nothing_new(
    processes: dict[str, Any],
) -> None:
    first, second = processes["first"], processes["second"]
    assert (first.code, first.err) == (0, ""), first.err
    assert "result: BUILT (stages recording new facts: 1,2,3,4,5,6,7,8,9)" in first.out
    assert (second.code, second.err) == (0, ""), second.err
    assert second.outcomes() == REPEATS
    assert "result: ALREADY_BUILT" in second.out
    assert processes["after_second"] == processes["after_first"]
    assert row_counts(processes["database"]) == ROW_COUNTS


def test_xp02_identities_and_fingerprints_are_stable_across_processes_and_runs(
    processes: dict[str, Any], tmp_path: Path
) -> None:
    in_process = build(tmp_path / "here.sqlite3")
    assert _stable(processes["first"].facts()) == _stable(processes["second"].facts())
    assert _stable(in_process.facts()) == _stable(processes["first"].facts())
    assert logical_state(tmp_path / "here.sqlite3") == processes["after_first"]  # every row


def test_xp03_a_fresh_e1_runtime_in_another_process_reads_the_result(
    processes: dict[str, Any],
) -> None:
    database = processes["database"]
    paths = list(e1_paths(ISSUANCE_ID).values())
    before = file_state(database)
    elsewhere = e1_in_another_process(database, *paths)
    here = e1_bodies(database, ISSUANCE_ID)
    for name, path in e1_paths(ISSUANCE_ID).items():
        status, text = elsewhere[path]
        assert status == 200, (name, text)
        import json

        assert json.loads(text) == here[name], name
    assert file_state(database) == before  # reads change nothing


_HOLD = (
    "import sys\nfrom pathlib import Path\n"
    "from northstar_api.equity_operator.lock import OperatorDatabaseLock\n"
    "with OperatorDatabaseLock(Path(sys.argv[1])):\n"
    "    print('held', flush=True)\n"
    "    sys.stdin.readline()\n"
)


def test_xp04_a_lock_held_by_another_process_refuses_every_spelling_and_changes_nothing(
    processes: dict[str, Any], tmp_path: Path
) -> None:
    database = processes["database"]
    # The database's bytes and its directory listing: while the lock is held on Windows the
    # locked byte of the lock file is unreadable to every other handle, by design.
    before = (database.read_bytes(), siblings(database.parent))
    holder = subprocess.Popen(  # noqa: S603 -- the test's own interpreter, fixed code
        [sys.executable, "-I", "-c", _HOLD, str(database)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=operator_environment(),
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        alias = database.parent / ".." / database.parent.name / database.name
        for spelling in (database, alias):
            blocked = run_operator("journey", "build", "--database", str(spelling), cwd=tmp_path)
            assert blocked.code == 5, blocked.err
            assert blocked.out == "" and "holds this database's lock" in blocked.err
        with pytest.raises(OperatorLockHeldError):
            with OperatorDatabaseLock(database):
                pass  # pragma: no cover
        assert (database.read_bytes(), siblings(database.parent)) == before
    finally:
        assert holder.stdin is not None
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(60)
    released = run_operator("journey", "build", "--database", str(database), cwd=tmp_path)
    assert released.code == 0 and "ALREADY_BUILT" in released.out
    assert database.read_bytes() == before[0]


def test_xp05_the_lock_is_scoped_to_one_canonical_database_and_never_reenters(
    tmp_path: Path,
) -> None:
    first, second = tmp_path / "a.sqlite3", tmp_path / "b.sqlite3"
    alias = tmp_path / "x" / ".." / "a.sqlite3"
    (tmp_path / "x").mkdir()
    assert operator_lock_path(alias) == operator_lock_path(first)
    assert operator_lock_path(first).name == "a.sqlite3" + LOCK_SUFFIX
    lock = OperatorDatabaseLock(first)
    with lock:
        with pytest.raises(OperatorLockHeldError):
            with OperatorDatabaseLock(alias):
                pass  # pragma: no cover
        with OperatorDatabaseLock(second):  # another database is never blocked
            pass
        with pytest.raises(RuntimeError, match="re-entrant"):
            lock.__enter__()
    with pytest.raises(ValueError):
        with OperatorDatabaseLock(first):
            raise ValueError("released on failure")
    with OperatorDatabaseLock(first):  # released after the failure
        pass
    assert operator_lock_path(first).exists()  # the rendezvous file is never deleted
    assert operator_lock_path(first).read_bytes() == b""  # and holds no content


_INTERRUPTED = (
    "import os, sys\nfrom pathlib import Path\n"
    "from northstar_api.equity_operator.journey import SyntheticJourney\n"
    "journey = SyntheticJourney(Path(sys.argv[1]))\njourney.confirm_session()\n"
    "stages = (journey.ingest, journey.issue_snapshots, journey.advance_research,\n"
    "    journey.publish_references, journey.declare_boundary, journey.generate_and_record,\n"
    "    journey.issue)\n"
    "for stage in stages[: int(sys.argv[2])]:\n    stage()\n"
    "os._exit(9)\n"
)


@pytest.mark.parametrize("completed", [3, 6, 7])
def test_xp06_a_process_ended_between_stages_is_continued_by_another(
    processes: dict[str, Any], tmp_path: Path, completed: int
) -> None:
    database = tmp_path / "interrupted.sqlite3"
    ended = subprocess.run(  # noqa: S603 -- the test's own interpreter, fixed code
        [sys.executable, "-I", "-c", _INTERRUPTED, str(database), str(completed)],
        env=operator_environment(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert ended.returncode == 9, ended.stderr
    resumed = run_operator("journey", "build", "--database", str(database), cwd=tmp_path)
    assert resumed.code == 0, resumed.err
    assert logical_state(database) == processes["after_first"]


_DIES_IN_COMMIT = (
    "import os, sys\nfrom pathlib import Path\n"
    "from northstar_infrastructure.persistence import sqlite_equity_recommendation_lifecycle as m\n"
    "from northstar_api.equity_operator.journey import SyntheticJourney\n"
    "def die(connection):\n    os._exit(17)\n"
    "m._commit = die  # this process only: it ends where the lifecycle COMMIT would run\n"
    "SyntheticJourney(Path(sys.argv[1])).build()\n"
)


def test_xp07_a_process_that_died_inside_a_commit_is_refused_not_repaired(tmp_path: Path) -> None:
    database = tmp_path / "torn.sqlite3"
    died = subprocess.run(  # noqa: S603 -- the test's own interpreter, fixed code
        [sys.executable, "-I", "-c", _DIES_IN_COMMIT, str(database)],
        env=operator_environment(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert died.returncode == 17, died.stderr
    journal = Path(f"{database}-journal")
    assert journal.exists()  # the uncommitted lifecycle write's rollback journal
    before = (file_state(database), journal.read_bytes())
    refused = run_operator("journey", "build", "--database", str(database), cwd=tmp_path)
    assert refused.code == 3 and "SIDECAR_PRESENT" in refused.err
    assert (file_state(database), journal.read_bytes()) == before
    assert siblings(tmp_path) == ["torn.sqlite3", "torn.sqlite3-journal"]


def test_xp08_refusals_and_failures_use_stderr_and_the_documented_exit_codes(
    tmp_path: Path,
) -> None:
    (tmp_path / "notes.sqlite3").write_text("not a database", encoding="utf-8")
    refused = run_operator(
        "journey", "build", "--database", str(tmp_path / "notes.sqlite3"), cwd=tmp_path
    )
    assert (refused.code, refused.out) == (3, "")
    assert refused.err.startswith("northstar-equity-operator: database refused (NOT_SQLITE)")
    usage = run_operator("journey", "build", cwd=tmp_path)
    assert usage.code == 2 and usage.out == "" and "--database" in usage.err
    assert run_operator("--help", cwd=tmp_path).code == 0
    assert siblings(tmp_path) == ["notes.sqlite3"]


def test_xp09_the_installed_console_script_runs_the_operator(tmp_path: Path) -> None:
    (entry,) = [
        e
        for e in importlib.metadata.entry_points(group="console_scripts")
        if e.name == "northstar-equity-operator"
    ]
    assert entry.value == "northstar_api.equity_operator:main"
    scripts = Path(sysconfig.get_path("scripts"))
    executable = next((p for p in scripts.iterdir() if p.stem == "northstar-equity-operator"), None)
    assert executable is not None, f"the console script is not installed in {scripts}"
    completed = subprocess.run(  # noqa: S603 -- the installed console script
        [str(executable), "journey", "build", "--help"],
        cwd=tmp_path,
        env=operator_environment(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0 and "--database PATH" in completed.stdout
    assert list(tmp_path.iterdir()) == []
