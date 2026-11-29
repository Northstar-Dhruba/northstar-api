"""Protected selection of the operator's one SQLite file (EI7-CF7-2; design section 27.4).

The operator writes only an explicit, absolute, isolated development file.
Before any writer is composed, ``resolve_target`` and ``inspect_target``
establish, without writing anything:

1. the path is explicit text and absolute; nothing comes from a default or an
   environment fallback;
2. its parent exists and is a directory, and the target is not a directory,
   a symbolic link or another non-regular file;
3. the canonical path (every alias, junction and parent link resolved, and
   case-folded where the platform folds case) is not a configured operational
   database: neither the Futures database ``NORTHSTAR_DATABASE`` nor the
   database a configured Equity read process serves,
   ``NORTHSTAR_EQUITY_SQLITE_PATH`` -- also through a hard link or another
   spelling of the same file;
4. an existing file is either empty or a SQLite database that is wholly the
   journey's own: every schema object is exactly one the accepted Equity
   initializers create, the journal mode is the rollback journal E1 serves,
   ``quick_check`` passes, no rollback journal, WAL or shared-memory sidecar
   is present, and every stored row carries the journey's listing, date,
   strategy, source, policy labels and SYNTHETIC evidence class.

Anything else is refused, with nothing opened for writing. A ``.sqlite3``
name or a readable SQLite header proves nothing on its own.

``establish_target`` then runs under the operator lock: it inspects again,
creates a missing file exclusively (``O_EXCL``, so a file another process
created meanwhile is refused, not adopted) and returns the file's identity.
``OperatorTarget.confirm`` re-checks that identity between stages, so a file
replaced after validation stops the journey. Between two checks the adapters
open the file by path, so this is detection, not prevention; on Windows the
held guard handle also prevents the file from being renamed or deleted while
the journey runs.

The schema the inspection accepts is computed from the accepted initializers
on an in-memory database; no schema is invented here, and the inspection
reads the file through a ``mode=ro`` connection with ``query_only`` on.
"""

from __future__ import annotations

import errno
import os
import sqlite3
import stat
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from northstar_infrastructure.persistence import (
    initialize_equity_candle_evidence_schema,
    initialize_equity_intraday_research_timeline_schema,
    initialize_equity_recommendation_generation_schema,
    initialize_equity_recommendation_issuance_schema,
    initialize_equity_recommendation_lifecycle_schema,
    initialize_equity_synthetic_policy_catalog_schema,
)

from northstar_api.equity_operator.world import WORLD

_DENIED = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})  # writes refused by the system
FUTURES_DATABASE_VARIABLE = "NORTHSTAR_DATABASE"
EQUITY_READ_DATABASE_VARIABLE = "NORTHSTAR_EQUITY_SQLITE_PATH"
_SQLITE_HEADER = b"SQLite format 3\x00"
_SIDECARS = ("-journal", "-wal", "-shm")


class TargetRefusal(StrEnum):
    """Why a target was refused. Nothing was written for any of them."""

    NOT_ABSOLUTE = "NOT_ABSOLUTE"
    PARENT_MISSING = "PARENT_MISSING"
    NOT_A_REGULAR_FILE = "NOT_A_REGULAR_FILE"
    SYMBOLIC_LINK = "SYMBOLIC_LINK"
    OPERATIONAL_DATABASE = "OPERATIONAL_DATABASE"
    NOT_SQLITE = "NOT_SQLITE"
    SIDECAR_PRESENT = "SIDECAR_PRESENT"
    UNREADABLE = "UNREADABLE"
    INCOMPATIBLE_SCHEMA = "INCOMPATIBLE_SCHEMA"
    FOREIGN_CONTENT = "FOREIGN_CONTENT"
    NOT_WRITABLE = "NOT_WRITABLE"
    CREATED_ELSEWHERE = "CREATED_ELSEWHERE"
    REPLACED = "REPLACED"


class TargetRefusedError(RuntimeError):
    """The target cannot be established as the operator's own development file."""

    def __init__(self, refusal: TargetRefusal, message: str) -> None:
        super().__init__(message)
        self.refusal = refusal


def _refuse(refusal: TargetRefusal, message: str) -> TargetRefusedError:
    return TargetRefusedError(refusal, message)


def _canonical(path: Path) -> Path:
    return Path(os.path.normcase(os.path.realpath(path)))


def _same_file(first: Path, second: Path) -> bool:
    if _canonical(first) == _canonical(second):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def resolve_target(text: object, environ: Mapping[str, str]) -> Path:
    """Return the canonical target path, or refuse; reads metadata only, writes nothing."""
    if not isinstance(text, str) or not text or text != text.strip():
        raise _refuse(TargetRefusal.NOT_ABSOLUTE, "--database must be an explicit absolute path.")
    given = Path(text)
    if not given.is_absolute():
        raise _refuse(TargetRefusal.NOT_ABSOLUTE, "--database must be an absolute path.")
    if given.is_symlink():
        raise _refuse(
            TargetRefusal.SYMBOLIC_LINK,
            "--database names a symbolic link; name the database file itself.",
        )
    canonical = Path(os.path.realpath(given))
    if not canonical.parent.is_dir():
        raise _refuse(TargetRefusal.PARENT_MISSING, "the database's directory does not exist.")
    if canonical.exists() and not stat.S_ISREG(canonical.stat().st_mode):
        raise _refuse(TargetRefusal.NOT_A_REGULAR_FILE, "--database is not a regular file.")
    for variable in (FUTURES_DATABASE_VARIABLE, EQUITY_READ_DATABASE_VARIABLE):
        configured = environ.get(variable, "").strip()
        if configured and _same_file(canonical, Path(configured)):
            raise _refuse(
                TargetRefusal.OPERATIONAL_DATABASE,
                f"--database is the database named by {variable}; the operator never writes "
                "a configured operational database.",
            )
    return canonical


# ---------------------------------------------------------------------------
# Content inspection (read-only)
# ---------------------------------------------------------------------------


def accepted_schema() -> dict[str, tuple[str, str | None]]:
    """Every schema object the accepted Equity initializers create: name -> (type, sql)."""
    with closing(sqlite3.connect(":memory:")) as connection:
        for initialize in (
            initialize_equity_candle_evidence_schema,
            initialize_equity_intraday_research_timeline_schema,
            initialize_equity_synthetic_policy_catalog_schema,
            initialize_equity_recommendation_generation_schema,
            initialize_equity_recommendation_issuance_schema,
            initialize_equity_recommendation_lifecycle_schema,
        ):
            initialize(connection)
        rows = connection.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    return {name: (kind, sql) for kind, name, sql in rows}


_W = WORLD
_JOURNEY_LISTING = (_W.symbol, _W.exchange_code, _W.trading_date)
# Rows that do not belong to the journey, per table: (condition, parameters).
_FOREIGN_ROWS: dict[str, tuple[str, tuple[object, ...]]] = {
    "equity_candle_journal": (
        "source_id != ? OR is_synthetic != 1 OR symbol != ? OR exchange_code != ?",
        (_W.source_id, _W.symbol, _W.exchange_code),
    ),
    "equity_candle_evidence_snapshots": (
        "evidence_class != ? OR symbol != ? OR exchange_code != ? OR trading_date != ? "
        "OR finality_policy_version != ?",
        (_W.evidence_class, *_JOURNEY_LISTING, _W.finality_policy_version),
    ),
    "equity_candle_evidence_snapshot_entries": (
        "snapshot_id NOT IN (SELECT snapshot_id FROM equity_candle_evidence_snapshots)",
        (),
    ),
    "equity_intraday_research_timelines": (
        "strategy != ? OR symbol != ? OR exchange_code != ? OR trading_date != ? "
        "OR configuration_version != ?",
        (_W.strategy, *_JOURNEY_LISTING, _W.configuration_version),
    ),
    "equity_intraday_research_timeline_entries": (
        "timeline_id NOT IN (SELECT timeline_id FROM equity_intraday_research_timelines)",
        (),
    ),
    "equity_synthetic_policy_definitions": (
        "substr(version_label, 1, ?) != ?",
        (len(_W.policy_version_prefix), _W.policy_version_prefix),
    ),
    "equity_synthetic_policy_sets": ("set_version_label != ?", (_W.policy_set_version,)),
    "equity_synthetic_policy_publications": ("set_version_label != ?", (_W.policy_set_version,)),
    "equity_recommendation_generation_dispositions": (
        "strategy != ? OR symbol != ? OR exchange_code != ? OR trading_date != ? "
        "OR policy_set_version != ?",
        (_W.strategy, *_JOURNEY_LISTING, _W.policy_set_version),
    ),
    "equity_recommendation_generation_attempts": (
        "strategy != ? OR symbol != ? OR exchange_code != ? OR trading_date != ? "
        "OR policy_set_version != ?",
        (_W.strategy, *_JOURNEY_LISTING, _W.policy_set_version),
    ),
    "equity_recommendation_issuances": (
        "strategy != ? OR symbol != ? OR exchange_code != ? OR trading_date != ? "
        "OR issuance_kind != ?",
        (_W.strategy, *_JOURNEY_LISTING, _W.issuance_kind),
    ),
    "equity_recommendation_issuance_declarations": (
        "exchange_code != ? OR trading_date != ? OR complete_through NOT IN (?, ?)",
        (_W.exchange_code, _W.trading_date, *_W.declarations),
    ),
    "equity_recommendation_issuance_ledger": (
        "recording_sequence NOT IN (SELECT recording_sequence FROM "
        "equity_recommendation_issuances UNION SELECT recording_sequence FROM "
        "equity_recommendation_issuance_declarations)",
        (),
    ),
    "equity_recommendation_lifecycle_events": (
        "issuance_id NOT IN (SELECT issuance_id FROM equity_recommendation_issuances)",
        (),
    ),
}
_SQLITE_INTERNAL = {"sqlite_sequence"}


def _read_header(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(100)
    except OSError as exc:
        raise _refuse(TargetRefusal.UNREADABLE, f"the database cannot be read: {exc}") from exc


def inspect_target(path: Path) -> bool:
    """Refuse unless ``path`` is absent, empty or wholly the journey's; return whether it exists."""
    for suffix in _SIDECARS:
        if Path(f"{path}{suffix}").exists():
            raise _refuse(
                TargetRefusal.SIDECAR_PRESENT,
                f"a SQLite {suffix.lstrip('-')} file is present beside the database (an "
                "interrupted or foreign write); the operator never recovers or repairs it.",
            )
    if not path.exists():
        return False
    if path.stat().st_size == 0:
        return True
    header = _read_header(path)
    if header[: len(_SQLITE_HEADER)] != _SQLITE_HEADER or len(header) < 100:
        raise _refuse(TargetRefusal.NOT_SQLITE, "--database is not a SQLite database.")
    if header[18] != 1 or header[19] != 1:
        # Read from the header, never by opening: a read-only connection to a WAL
        # database would itself create -wal and -shm files beside it.
        raise _refuse(
            TargetRefusal.INCOMPATIBLE_SCHEMA,
            "the database is not in rollback-journal (delete) mode, the mode E1 serves.",
        )
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            _inspect_schema(connection)
            _inspect_rows(connection)
    except sqlite3.DatabaseError as exc:
        raise _refuse(
            TargetRefusal.UNREADABLE, f"the database cannot be read safely: {exc}"
        ) from exc
    return True


def _inspect_schema(connection: sqlite3.Connection) -> None:
    (mode,) = connection.execute("PRAGMA journal_mode").fetchone()
    if str(mode).lower() != "delete":
        raise _refuse(
            TargetRefusal.INCOMPATIBLE_SCHEMA, f"the database uses journal mode {mode}, not delete."
        )
    (check,) = connection.execute("PRAGMA quick_check").fetchone()
    if check != "ok":
        raise _refuse(TargetRefusal.INCOMPATIBLE_SCHEMA, "the database fails quick_check.")
    accepted = accepted_schema()
    for kind, name, sql in connection.execute("SELECT type, name, sql FROM sqlite_master"):
        if name in _SQLITE_INTERNAL:
            continue
        if accepted.get(name) != (kind, sql):
            raise _refuse(
                TargetRefusal.INCOMPATIBLE_SCHEMA,
                "the database holds a schema object the accepted Equity initializers do not "
                f"create: {kind} {name}.",
            )


def _inspect_rows(connection: sqlite3.Connection) -> None:
    present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    for table, (condition, parameters) in _FOREIGN_ROWS.items():
        if table not in present:
            continue
        (foreign,) = connection.execute(
            f"SELECT count(*) FROM {table} WHERE {condition}",  # noqa: S608 -- fixed text
            parameters,
        ).fetchone()
        if foreign:
            raise _refuse(
                TargetRefusal.FOREIGN_CONTENT,
                f"the database holds {foreign} row(s) in {table} that the journey did not "
                "write; it is not the operator's own development file.",
            )


# ---------------------------------------------------------------------------
# Establishment under the lock
# ---------------------------------------------------------------------------


@dataclass
class OperatorTarget:
    """The established file: its canonical path, identity and (while held) a guard handle."""

    path: Path
    created: bool
    identity: tuple[int, int]
    guard: BinaryIO | None

    def confirm(self) -> None:
        """Refuse if the file at ``path`` is no longer the one established."""
        try:
            current = _identity(self.path)
        except OSError as exc:
            raise _refuse(
                TargetRefusal.REPLACED, "the database disappeared during the run."
            ) from exc
        if current != self.identity:
            raise _refuse(TargetRefusal.REPLACED, "the database was replaced during the run.")

    def close(self) -> None:
        guard, self.guard = self.guard, None
        if guard is not None:
            guard.close()


def _identity(path: Path) -> tuple[int, int]:
    status = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(status.st_mode):
        raise _refuse(TargetRefusal.NOT_A_REGULAR_FILE, "--database is not a regular file.")
    return status.st_dev, status.st_ino


def establish_target(path: Path, environ: Mapping[str, str]) -> OperatorTarget:
    """Inspect again under the lock, create a missing file exclusively, and pin its identity."""
    if resolve_target(str(path), environ) != path:
        raise _refuse(TargetRefusal.REPLACED, "the database path resolves differently now.")
    existed = inspect_target(path)
    created = False
    if not existed:
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise _refuse(
                TargetRefusal.CREATED_ELSEWHERE,
                "another process created the database after it was checked; nothing was written.",
            ) from exc
        except OSError as exc:  # the actual operation decides, not os.access alone
            if exc.errno not in _DENIED:
                raise
            raise _refuse(
                TargetRefusal.NOT_WRITABLE, "the database's directory is not writable."
            ) from exc
        os.close(descriptor)
        created = True
    elif not os.access(path, os.R_OK | os.W_OK):
        raise _refuse(TargetRefusal.NOT_WRITABLE, "the database is not readable and writable.")
    try:
        guard = path.open("rb")
    except OSError as exc:
        if exc.errno not in _DENIED:
            raise
        raise _refuse(TargetRefusal.UNREADABLE, "the database cannot be opened.") from exc
    try:
        identity = _identity(path)
        held = os.fstat(guard.fileno())
        if (held.st_dev, held.st_ino) != identity:
            raise _refuse(TargetRefusal.REPLACED, "the database changed while it was opened.")
    except BaseException:
        guard.close()
        raise
    return OperatorTarget(path, created, identity, guard)
