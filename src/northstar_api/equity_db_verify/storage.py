"""Read-only file and SQLite storage checks of a sealed Equity database (EI7E-D05D, D05F).

Nothing here writes. The database is examined through:

- one read-only file descriptor, opened without following a final symbolic link
  where the platform supports it, whose identity (device, inode, size,
  modification time) is pinned before any check and confirmed after them;
- the accepted EI-7D read-only SQLite connection (``connect_read_only``:
  ``mode=ro``, ``query_only`` confirmed, a WAL header refused before SQLite
  opens the file, no creation, no fallback, no recovery);
- ``:memory:`` only, to compute the accepted schema from the accepted
  Infrastructure initializers.

SQLite failures are classified by result code, never by message text, and no
SQLite message, stored row or path is carried into a refusal.

Limitation: pinning and re-hashing detect a replacement or modification that
happens during a run; they cannot prevent one, and they say nothing about a
change made after the run. Post-seal immutability belongs to the deployment's
filesystem and mount boundaries (EI7E-D05C).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from northstar_infrastructure.persistence import (
    initialize_equity_candle_evidence_schema,
    initialize_equity_intraday_research_timeline_schema,
    initialize_equity_recommendation_generation_schema,
    initialize_equity_recommendation_issuance_schema,
    initialize_equity_recommendation_lifecycle_schema,
    initialize_equity_synthetic_policy_catalog_schema,
)
from northstar_infrastructure.persistence.sqlite_equity_read_only import connect_read_only

from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import VerificationRefusedError, refuse

SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")
_MAGIC = b"SQLite format 3\x00"
_HEADER_SIZE = 100
_ROLLBACK_JOURNAL = 1
_CHUNK = 1 << 20
_INTERNAL_OBJECTS = frozenset({"sqlite_sequence"})
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
_ACCEPTED_INITIALIZERS = (
    initialize_equity_candle_evidence_schema,
    initialize_equity_intraday_research_timeline_schema,
    initialize_equity_synthetic_policy_catalog_schema,
    initialize_equity_recommendation_generation_schema,
    initialize_equity_recommendation_issuance_schema,
    initialize_equity_recommendation_lifecycle_schema,
)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def require_absolute_file(text: object, what: str, outcome: O) -> Path:
    """Return ``text`` as an absolute path to an existing regular file, or refuse."""
    if not isinstance(text, str) or not text or text != text.strip():
        raise refuse(outcome, f"the {what} must be given as an explicit absolute path.")
    if "\x00" in text:
        raise refuse(outcome, f"the {what} path is not a valid path.")
    path = Path(text)
    if not path.is_absolute():
        raise refuse(outcome, f"the {what} must be an absolute path.")
    try:
        status = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise refuse(outcome, f"the {what} does not exist.") from None
    except PermissionError:
        unavailable = O.DATABASE_UNAVAILABLE if outcome is O.PATH_REFUSED else outcome
        raise refuse(unavailable, f"the {what} cannot be examined (permission denied).") from None
    except (OSError, ValueError):
        raise refuse(outcome, f"the {what} cannot be examined.") from None
    if stat.S_ISLNK(status.st_mode):
        raise refuse(outcome, f"the {what} is a symbolic link; name the file itself.")
    if not stat.S_ISREG(status.st_mode):
        raise refuse(outcome, f"the {what} is not a regular file.")
    return path


def require_no_sidecars(database: Path, outcome: O) -> None:
    """Refuse if a SQLite rollback-journal, WAL or shared-memory file is beside ``database``."""
    for suffix in SIDECAR_SUFFIXES:
        if os.path.lexists(f"{database}{suffix}"):
            raise refuse(
                outcome,
                f"a SQLite {suffix.lstrip('-')} file is beside the database; it is never "
                "recovered, removed or repaired here.",
            )


# ---------------------------------------------------------------------------
# The pinned file
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FileState:
    device: int
    inode: int
    size: int
    modified_ns: int


def _state(status: os.stat_result) -> FileState:
    return FileState(status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


class PinnedFile:
    """One read-only descriptor of the database, with its identity pinned at open."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self._descriptor = os.open(path, _OPEN_FLAGS)
        except FileNotFoundError:
            raise refuse(O.PATH_REFUSED, "the database does not exist.") from None
        except PermissionError:
            raise refuse(
                O.DATABASE_UNAVAILABLE, "the database cannot be opened for reading."
            ) from None
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise refuse(O.PATH_REFUSED, "the database is a symbolic link.") from None
            raise refuse(O.DATABASE_UNAVAILABLE, "the database cannot be opened.") from None
        try:
            self.state = _state(os.fstat(self._descriptor))
            self.confirm()
        except BaseException:
            os.close(self._descriptor)
            raise

    def confirm(self) -> None:
        """Refuse unless the path still names the pinned, unmodified file."""
        try:
            current = os.lstat(self.path)
        except OSError:
            raise refuse(
                O.DATABASE_CHANGED, "the database disappeared during verification."
            ) from None
        if stat.S_ISLNK(current.st_mode) or not stat.S_ISREG(current.st_mode):
            raise refuse(O.DATABASE_CHANGED, "the database path no longer names a regular file.")
        if (current.st_dev, current.st_ino) != (self.state.device, self.state.inode):
            raise refuse(O.DATABASE_CHANGED, "the database was replaced during verification.")
        if _state(os.fstat(self._descriptor)) != self.state or _state(current) != self.state:
            raise refuse(O.DATABASE_CHANGED, "the database was modified during verification.")

    def read_header(self) -> bytes:
        os.lseek(self._descriptor, 0, os.SEEK_SET)
        header = b""
        while len(header) < _HEADER_SIZE:
            chunk = os.read(self._descriptor, _HEADER_SIZE - len(header))
            if not chunk:
                break
            header += chunk
        return header

    def size_and_sha256(self) -> tuple[int, str]:
        os.lseek(self._descriptor, 0, os.SEEK_SET)
        digest, size = hashlib.sha256(), 0
        while chunk := os.read(self._descriptor, _CHUNK):
            digest.update(chunk)
            size += len(chunk)
        return size, digest.hexdigest()

    def close(self) -> None:
        os.close(self._descriptor)


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------


def header_facts(header: bytes) -> dict[str, int]:
    """Refuse a non-SQLite or non-rollback-journal header; return its identity fields."""
    if len(header) < _HEADER_SIZE or not header.startswith(_MAGIC):
        raise refuse(O.NOT_SQLITE_DATABASE, "the file is not a SQLite database.")
    if (header[18], header[19]) != (_ROLLBACK_JOURNAL, _ROLLBACK_JOURNAL):
        raise refuse(
            O.JOURNAL_INVALID,
            "the database is not in rollback-journal mode (header bytes 18 and 19 are not 1).",
        )
    page_size = int.from_bytes(header[16:18], "big")
    return {
        "page_size": 65536 if page_size == 1 else page_size,
        "write_version": header[18],
        "read_version": header[19],
        "schema_format": int.from_bytes(header[44:48], "big"),
        "text_encoding": int.from_bytes(header[56:60], "big"),
        "user_version": int.from_bytes(header[60:64], "big"),
        "application_id": int.from_bytes(header[68:72], "big"),
        "sqlite_version_number": int.from_bytes(header[96:100], "big"),
    }


# ---------------------------------------------------------------------------
# Read-only SQLite
# ---------------------------------------------------------------------------


def classify_sqlite_failure(exc: sqlite3.Error) -> VerificationRefusedError:
    """Map a SQLite failure to a typed refusal by result code (never by message)."""
    code = getattr(exc, "sqlite_errorcode", None)
    if not isinstance(code, int):
        return refuse(O.DATABASE_UNAVAILABLE, "the database cannot be opened read-only.")
    if code == sqlite3.SQLITE_READONLY_ROLLBACK:
        return refuse(O.JOURNAL_INVALID, "the database has a hot rollback journal.")
    primary = code & 0xFF
    if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return refuse(O.DATABASE_UNAVAILABLE, "the database is busy or locked.")
    if primary == sqlite3.SQLITE_NOTADB:
        return refuse(O.NOT_SQLITE_DATABASE, "the file is not a SQLite database.")
    if primary == sqlite3.SQLITE_CORRUPT:
        return refuse(O.INTEGRITY_INVALID, "SQLite reports the database as corrupt.")
    return refuse(O.DATABASE_UNAVAILABLE, "the database cannot be read.")


@contextmanager
def read_only_database(database: Path) -> Iterator[sqlite3.Connection]:
    """The accepted EI-7D read-only connection; SQLite failures become typed refusals."""
    try:
        connection = connect_read_only(database)
    except sqlite3.Error as exc:
        raise classify_sqlite_failure(exc) from None
    try:
        yield connection
    except sqlite3.Error as exc:
        raise classify_sqlite_failure(exc) from None
    finally:
        connection.close()


def require_rollback_journal(connection: sqlite3.Connection) -> None:
    (mode,) = connection.execute("PRAGMA journal_mode").fetchone()  # a query; changes nothing
    if str(mode).lower() != "delete":
        raise refuse(O.JOURNAL_INVALID, "the database journal mode is not delete.")


def require_integrity(connection: sqlite3.Connection) -> None:
    rows = connection.execute("PRAGMA integrity_check").fetchall()
    if rows != [("ok",)]:
        raise refuse(O.INTEGRITY_INVALID, "SQLite integrity_check reports problems.")


def require_foreign_keys(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA foreign_key_check").fetchmany(1):
        raise refuse(O.FOREIGN_KEY_INVALID, "SQLite foreign_key_check reports violations.")


# ---------------------------------------------------------------------------
# Schema identity
# ---------------------------------------------------------------------------

Schema = dict[str, tuple[str, str | None]]


def accepted_schema() -> Schema:
    """Every schema object the accepted Equity initializers create, computed on ``:memory:``.

    The same six Infrastructure initializers, in the same order, as the G2
    target inspection uses; a test proves the two computations equal.
    """
    with closing(sqlite3.connect(":memory:")) as memory:
        for initialize in _ACCEPTED_INITIALIZERS:
            initialize(memory)
        rows = memory.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    return {name: (kind, sql) for kind, name, sql in rows if name not in _INTERNAL_OBJECTS}


def schema_sha256(schema: Schema) -> str:
    canonical = sorted([name, kind, sql] for name, (kind, sql) in schema.items())
    encoded = json.dumps(canonical, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def require_accepted_schema(connection: sqlite3.Connection) -> tuple[str, int]:
    """Refuse unless the file's schema is exactly the accepted one; return its hash and size."""
    rows = connection.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    actual = {name: (kind, sql) for kind, name, sql in rows if name not in _INTERNAL_OBJECTS}
    accepted = accepted_schema()
    if actual != accepted:
        if not actual.keys() & accepted.keys():
            raise refuse(O.SCHEMA_INVALID, "the database holds no accepted Equity schema object.")
        missing = len(accepted.keys() - actual.keys())
        unexpected = len(actual.keys() - accepted.keys())
        differing = sum(1 for k in actual.keys() & accepted.keys() if actual[k] != accepted[k])
        raise refuse(
            O.SCHEMA_INVALID,
            f"the schema differs from the accepted Equity schema ({missing} missing, "
            f"{unexpected} unexpected, {differing} differing objects).",
        )
    return schema_sha256(accepted), len(accepted)


def row_counts(connection: sqlite3.Connection) -> dict[str, int]:
    """The row count of every accepted table (names from the accepted schema, never input)."""
    counts: dict[str, int] = {}
    for name, (kind, _sql) in sorted(accepted_schema().items()):
        if kind != "table":
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        (count,) = connection.execute(f"SELECT count(*) FROM {quoted}").fetchone()  # noqa: S608
        counts[name] = int(count)
    return counts
