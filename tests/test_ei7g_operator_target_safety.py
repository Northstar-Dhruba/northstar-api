"""EI-7G G2 target safety: the operator writes only its own explicit development file.

Every refusal is checked to leave the named file byte-identical and to create
nothing beside it (no database, no lock sidecar), and to exit 3 (TARGET) on
stderr. Platform-specific cases (symbolic links, case folding, permissions,
open-file replacement) run where the platform supports them and say why
they are skipped otherwise.
"""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import stat
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import file_state
from equity_operator_fixtures import ROW_COUNTS, build, row_counts, siblings
from equity_t1_fixtures import build_rejected_world

from northstar_api.equity_operator import target as target_module
from northstar_api.equity_operator.lock import LOCK_SUFFIX
from northstar_api.equity_operator.target import (
    TargetRefusal,
    TargetRefusedError,
    establish_target,
    resolve_target,
)
from northstar_api.runtime import initialize_database


@pytest.fixture(scope="module")
def journey(tmp_path_factory: pytest.TempPathFactory) -> Path:
    database = tmp_path_factory.mktemp("ei7g-target") / "journey.sqlite3"
    assert build(database).code == 0
    return database


def _copy(source: Path, directory: Path, name: str = "copy.sqlite3") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    shutil.copyfile(source, target)
    return target


def _refused(database: Path | str, refusal: TargetRefusal, environ: Any = None) -> str:
    path = Path(database) if str(database) else None
    directory = path.parent if path is not None and path.parent.is_dir() else None
    before = file_state(path) if path is not None and path.is_file() else None
    listed = siblings(directory) if directory is not None else None
    run = build(database, environ)
    assert run.code == 3, (run.code, run.out, run.err)
    assert run.out == ""
    assert f"database refused ({refusal.value})" in run.err, run.err
    assert "Traceback" not in run.err
    if before is not None:
        assert file_state(path) == before  # type: ignore[arg-type]
    if listed is not None:
        assert siblings(directory) == listed  # type: ignore[arg-type]
    return run.err


# ---------------------------------------------------------------------------
# The path itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", " ", "journey.sqlite3", "./journey.sqlite3", "..\\j.db"])
def test_ts01_an_empty_or_relative_path_is_refused(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    run = build(text)
    assert run.code == 3 and "NOT_ABSOLUTE" in run.err
    assert list(tmp_path.iterdir()) == []


def test_ts02_surrounding_whitespace_is_refused_not_trimmed(tmp_path: Path) -> None:
    _refused(f" {tmp_path / 'j.sqlite3'}", TargetRefusal.NOT_ABSOLUTE)
    assert list(tmp_path.iterdir()) == []


def test_ts03_a_missing_parent_directory_is_refused(tmp_path: Path) -> None:
    run = build(tmp_path / "absent" / "j.sqlite3")
    assert run.code == 3 and "PARENT_MISSING" in run.err
    assert list(tmp_path.iterdir()) == []


def test_ts04_a_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "dir.sqlite3").mkdir()
    _refused(tmp_path / "dir.sqlite3", TargetRefusal.NOT_A_REGULAR_FILE)


def test_ts05_a_valid_absolute_development_path_is_built(tmp_path: Path) -> None:
    run = build(tmp_path / "fresh.sqlite3")
    assert run.code == 0, run.err
    assert row_counts(tmp_path / "fresh.sqlite3") == ROW_COUNTS
    assert siblings(tmp_path) == ["fresh.sqlite3", "fresh.sqlite3" + LOCK_SUFFIX]


def test_ts06_an_existing_empty_file_is_adopted_as_a_new_database(tmp_path: Path) -> None:
    (tmp_path / "empty.sqlite3").write_bytes(b"")
    assert build(tmp_path / "empty.sqlite3").code == 0
    assert row_counts(tmp_path / "empty.sqlite3") == ROW_COUNTS


# ---------------------------------------------------------------------------
# Foreign, Futures and incompatible content
# ---------------------------------------------------------------------------


def test_ts07_a_file_that_is_not_sqlite_is_refused(tmp_path: Path) -> None:
    (tmp_path / "notes.sqlite3").write_text("not a database", encoding="utf-8")
    _refused(tmp_path / "notes.sqlite3", TargetRefusal.NOT_SQLITE)


def test_ts08_a_foreign_sqlite_database_is_refused(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "foreign.db")) as raw:
        raw.execute("CREATE TABLE notes (body TEXT)")
        raw.execute("INSERT INTO notes VALUES ('mine')")
        raw.commit()
    err = _refused(tmp_path / "foreign.db", TargetRefusal.INCOMPATIBLE_SCHEMA)
    assert "notes" in err


def test_ts09_a_futures_database_is_refused_by_content(tmp_path: Path) -> None:
    futures = tmp_path / "northstar.sqlite3"
    initialize_database(futures)  # the real Futures schema
    _refused(futures, TargetRefusal.INCOMPATIBLE_SCHEMA)


def test_ts10_the_configured_futures_database_is_refused_even_before_it_exists(
    tmp_path: Path,
) -> None:
    futures = tmp_path / "northstar.sqlite3"
    _refused(futures, TargetRefusal.OPERATIONAL_DATABASE, {"NORTHSTAR_DATABASE": str(futures)})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("alias", ["dotdot", "case", "hardlink", "symlink-parent"])
def test_ts11_every_alias_of_the_configured_futures_database_is_refused(
    tmp_path: Path, alias: str
) -> None:
    futures = tmp_path / "data" / "northstar.sqlite3"
    futures.parent.mkdir()
    initialize_database(futures)
    if alias == "dotdot":
        named = tmp_path / "data" / ".." / "data" / "northstar.sqlite3"
    elif alias == "case":
        if os.path.normcase("A") != os.path.normcase("a"):
            pytest.skip("this platform's paths are case-sensitive: no case alias exists")
        named = Path(str(futures).upper())
    elif alias == "hardlink":
        named = tmp_path / "linked.sqlite3"
        try:
            os.link(futures, named)
        except OSError as exc:
            pytest.skip(f"hard links are not permitted here: {exc}")
    else:
        link = tmp_path / "via"
        try:
            link.symlink_to(futures.parent, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symbolic links are not permitted here: {exc}")
        named = link / "northstar.sqlite3"
    before = file_state(futures)
    _refused(named, TargetRefusal.OPERATIONAL_DATABASE, {"NORTHSTAR_DATABASE": str(futures)})
    assert file_state(futures) == before
    assert not Path(f"{futures}{LOCK_SUFFIX}").exists()


def test_ts12_the_database_a_configured_equity_reader_serves_is_refused(tmp_path: Path) -> None:
    served = tmp_path / "equity.sqlite3"
    _refused(
        served, TargetRefusal.OPERATIONAL_DATABASE, {"NORTHSTAR_EQUITY_SQLITE_PATH": str(served)}
    )


def test_ts13_a_symbolic_link_target_is_refused(tmp_path: Path, journey: Path) -> None:
    real = _copy(journey, tmp_path / "real")
    link = tmp_path / "link.sqlite3"
    try:
        link.symlink_to(real)
    except OSError as exc:
        pytest.skip(f"file symbolic links are not permitted here: {exc}")
    _refused(link, TargetRefusal.SYMBOLIC_LINK)


def test_ts14_an_accepted_but_foreign_equity_database_is_refused(tmp_path: Path) -> None:
    world = build_rejected_world(tmp_path / "t1")  # the T1 world: another strategy, M&M
    err = _refused(Path(world["database"]), TargetRefusal.FOREIGN_CONTENT)
    assert "did not write" in err


def test_ts15_one_foreign_row_in_an_operator_database_is_refused(
    tmp_path: Path, journey: Path
) -> None:
    database = _copy(journey, tmp_path / "tampered")
    other = "json_set({0}, '$.strategy', 'another-strategy')"
    with closing(sqlite3.connect(database)) as raw:  # a consistent timeline of another strategy
        raw.execute(
            "INSERT INTO equity_intraday_research_timelines SELECT timeline_id + 100, "
            "'another-strategy', symbol, exchange_code, trading_date, configuration_version, "
            f"{other.format('configuration_document')}, "
            f"json_set({other.format('identity_document')}, '$.configuration', "
            f"json({other.format('configuration_document')})) "
            "FROM equity_intraday_research_timelines"
        )
        raw.commit()
    err = _refused(database, TargetRefusal.FOREIGN_CONTENT)
    assert "equity_intraday_research_timelines" in err


def test_ts16_a_wal_mode_database_is_refused(tmp_path: Path, journey: Path) -> None:
    database = _copy(journey, tmp_path / "wal")
    with closing(sqlite3.connect(database)) as raw:
        assert raw.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    for suffix in ("-wal", "-shm"):
        Path(f"{database}{suffix}").unlink(missing_ok=True)
    _refused(database, TargetRefusal.INCOMPATIBLE_SCHEMA)


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_ts17_an_existing_sqlite_sidecar_is_refused_and_left_alone(
    tmp_path: Path, journey: Path, suffix: str
) -> None:
    database = _copy(journey, tmp_path / "sidecar")
    Path(f"{database}{suffix}").write_bytes(b"left by someone else")
    _refused(database, TargetRefusal.SIDECAR_PRESENT)
    assert Path(f"{database}{suffix}").read_bytes() == b"left by someone else"


def test_ts18_a_read_only_existing_database_is_refused(tmp_path: Path, journey: Path) -> None:
    database = _copy(journey, tmp_path / "readonly")
    os.chmod(database, stat.S_IREAD)
    try:
        if os.access(database, os.W_OK):
            pytest.skip("the file stays writable for this user (for example, root)")
        run = build(database)
        assert run.code == 3 and "NOT_WRITABLE" in run.err
    finally:
        os.chmod(database, stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions only")
def test_ts19_an_unwritable_parent_directory_is_refused(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, stat.S_IREAD | stat.S_IEXEC)
    try:
        if os.access(locked, os.W_OK):
            pytest.skip("the directory stays writable for this user (for example, root)")
        run = build(locked / "j.sqlite3")
        assert run.code == 3 and run.out == ""
        assert "database refused (NOT_WRITABLE)" in run.err, run.err
        assert "internal" not in run.err and "Traceback" not in run.err
        assert list(locked.iterdir()) == []  # no database and no lock file
    finally:
        os.chmod(locked, stat.S_IRWXU)


@pytest.mark.parametrize(
    ("site", "number", "code", "shown"),
    [
        ("lock", errno.EACCES, 3, "database refused (NOT_WRITABLE)"),
        ("lock", errno.EPERM, 3, "database refused (NOT_WRITABLE)"),
        ("lock", errno.EROFS, 3, "database refused (NOT_WRITABLE)"),
        ("create", errno.EACCES, 3, "database refused (NOT_WRITABLE)"),
        ("create", errno.EROFS, 3, "database refused (NOT_WRITABLE)"),
        ("guard", errno.EACCES, 3, "database refused (UNREADABLE)"),
        ("lock", errno.ENOSPC, 1, "internal failure (OSError)"),  # not a denial: unexpected
    ],
)
def test_ts23_a_denied_write_at_each_actual_boundary_is_a_target_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: str, number: int, code: int, shown: str
) -> None:
    """The operating system's own refusal, at the call that meets it (POSIX: TS19 on Linux)."""
    database = tmp_path / "denied.sqlite3"
    real_open, real_path_open = os.open, Path.open

    def denied(path: object) -> OSError:
        return OSError(number, os.strerror(number), str(path))

    def fake_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        name = os.fspath(path)
        if site == "lock" and name.endswith(LOCK_SUFFIX):
            raise denied(path)
        if site == "create" and name == str(database) and flags & os.O_EXCL:
            raise denied(path)
        return real_open(path, flags, *args, **kwargs)

    def fake_path_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if site == "guard" and self == database:
            raise denied(self)
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(Path, "open", fake_path_open)
    run = build(database)
    monkeypatch.undo()
    assert (run.code, run.out) == (code, "")
    assert shown in run.err, run.err
    assert "Traceback" not in run.err and len(run.err.strip().splitlines()) == 1
    assert str(tmp_path) not in run.err  # no path is echoed
    created = {"lock": [], "create": [f"denied.sqlite3{LOCK_SUFFIX}"]}.get(site)
    if created is not None:
        assert siblings(tmp_path) == created  # no database file; the lock only once taken


# ---------------------------------------------------------------------------
# Races between validation, locking and opening
# ---------------------------------------------------------------------------


def test_ts20_a_file_created_by_another_process_after_the_check_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "raced.sqlite3"
    resolved = resolve_target(str(database), {})
    database.write_bytes(b"created by someone else in between")
    monkeypatch.setattr(target_module, "inspect_target", lambda path: False)  # the stale answer
    with pytest.raises(TargetRefusedError) as refused:
        establish_target(resolved, {})
    assert refused.value.refusal is TargetRefusal.CREATED_ELSEWHERE
    assert database.read_bytes() == b"created by someone else in between"


def test_ts21_a_replaced_database_stops_the_journey(tmp_path: Path, journey: Path) -> None:
    database = _copy(journey, tmp_path / "replace")
    other = _copy(journey, tmp_path / "replace", "other.sqlite3")
    established = establish_target(resolve_target(str(database), {}), {})
    try:
        established.confirm()
        if sys.platform == "win32":
            # The held guard handle refuses a rename onto the database while it runs.
            with pytest.raises(PermissionError):
                os.replace(other, database)
        else:
            os.replace(other, database)
            with pytest.raises(TargetRefusedError) as refused:
                established.confirm()
            assert refused.value.refusal is TargetRefusal.REPLACED
    finally:
        established.close()


def test_ts22_help_and_invalid_arguments_create_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from northstar_api.equity_operator.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["--help"]) == 0
    assert main(["journey", "build", "--help"]) == 0
    assert main([]) == 2
    assert main(["journey"]) == 2
    assert main(["journey", "build"]) == 2
    assert main(["journey", "status", "--database", str(tmp_path / "x.sqlite3")]) == 2
    assert main(["journey", "build", "--database", str(tmp_path / "x"), "--force"]) == 2
    assert list(tmp_path.iterdir()) == []
    assert "usage: northstar-equity-operator" in capsys.readouterr().err
