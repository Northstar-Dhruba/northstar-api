"""The operator's single-writer lock, scoped to one canonical database (design section 27.3).

The same principles as ``northstar_api.operations_lock``, isolated from it
because that module imports the Futures runtime (design section 27.2), which
the Equity operator must never load:

- the lock is keyed to the canonical database path, so every alias of one
  file shares one lock and two files never block each other:
  ``<canonical database path>.equity-operator.lock``;
- ownership is an OS lock, not a file: Linux and other POSIX systems use
  ``flock`` on the open file description, Windows a one-byte
  ``msvcrt.locking`` region. Both are released when the handle closes or the
  process exits or dies, so a file left behind by a crash means nothing;
- the lock file is a rendezvous point only. It holds no content -- no process
  id, no credential -- and is never deleted, because deleting it while
  another process waits on it would let two writers hold "the" lock. It is
  the only sidecar the operator creates;
- acquisition never waits and is not re-entrant: a held lock raises
  OperatorLockHeldError and nothing is changed. There is no fallback to an
  unlocked run;
- a lock file that cannot be created or opened because the directory or the
  file denies it (EACCES, EPERM, EROFS) raises OperatorLockFileDeniedError:
  the lock is the operator's first write beside the database, so this is the
  target's directory refusing writes, and nothing was created. Any other
  operating-system error propagates unchanged.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path
from types import TracebackType
from typing import Any

LOCK_SUFFIX = ".equity-operator.lock"


_DENIED = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


class OperatorLockHeldError(RuntimeError):
    """Another operator run holds this database's lock; nothing was changed."""


class OperatorLockFileDeniedError(RuntimeError):
    """The lock file beside the database cannot be created or opened: writes are denied there."""


def _open_lock_file(path: Path) -> int:
    """Open (creating if absent) the lock rendezvous file; a denied write is a refusal."""
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        if exc.errno in _DENIED:
            raise OperatorLockFileDeniedError(
                "the operator lock cannot be created or opened beside the database: the "
                "directory or the lock file denies writes; nothing was changed."
            ) from exc
        raise


def operator_lock_path(database: Path) -> Path:
    """Return the lock file of ``database``: its canonical path plus the lock suffix."""
    canonical = Path(os.path.realpath(database))
    return canonical.with_name(canonical.name + LOCK_SUFFIX)


class _PosixBackend:
    def __init__(self, fcntl_module: Any) -> None:
        self._fcntl = fcntl_module

    def try_lock(self, descriptor: int) -> bool:
        try:
            self._fcntl.flock(descriptor, self._fcntl.LOCK_EX | self._fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def unlock(self, descriptor: int) -> None:
        self._fcntl.flock(descriptor, self._fcntl.LOCK_UN)


class _WindowsBackend:
    _HELD = {errno.EACCES, errno.EDEADLK}

    def __init__(self, msvcrt_module: Any) -> None:
        self._msvcrt = msvcrt_module

    def try_lock(self, descriptor: int) -> bool:
        os.lseek(descriptor, 0, os.SEEK_SET)
        try:
            self._msvcrt.locking(descriptor, self._msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in self._HELD:
                return False
            raise
        return True

    def unlock(self, descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)
        self._msvcrt.locking(descriptor, self._msvcrt.LK_UNLCK, 1)


def _platform_backend() -> _PosixBackend | _WindowsBackend:
    if os.name == "nt":
        import msvcrt

        return _WindowsBackend(msvcrt)
    import fcntl

    return _PosixBackend(fcntl)


class OperatorDatabaseLock:
    """Hold one database's operator lock for a ``with`` block; never waits, never re-enters."""

    def __init__(self, database: Path, *, backend: Any = None) -> None:
        self._path = operator_lock_path(Path(database))
        self._backend = backend if backend is not None else _platform_backend()
        self._descriptor: int | None = None

    @property
    def path(self) -> Path:
        return self._path

    def __enter__(self) -> OperatorDatabaseLock:
        if self._descriptor is not None:
            raise RuntimeError("OperatorDatabaseLock is not re-entrant; it is already held.")
        descriptor = _open_lock_file(self._path)
        try:
            acquired = self._backend.try_lock(descriptor)
        except BaseException:
            os.close(descriptor)
            raise
        if not acquired:
            os.close(descriptor)
            raise OperatorLockHeldError(
                "another northstar-equity-operator run holds this database's lock; nothing was "
                "changed."
            )
        self._descriptor = descriptor
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is None:
            return
        try:
            self._backend.unlock(descriptor)
        finally:
            os.close(descriptor)
