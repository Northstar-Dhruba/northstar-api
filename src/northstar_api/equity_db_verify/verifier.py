"""Candidate and approved-manifest verification of a sealed Equity database (D05-T1).

``verify_candidate`` runs every check of the EI7E-D05D gate that this verifier
can perform and, only if all pass, returns a *candidate* manifest. A candidate
manifest is an observation, not an approval.

``verify_approved`` checks a database against an independently supplied,
previously approved manifest:

- pre-serve (default): file identity, header, journal and sidecars, size and
  SHA-256 against the manifest, and the accepted schema. A matching SHA-256 ties
  the file to the fully verified sealed image the manifest describes;
- ``full=True`` (sealing review, restore): every candidate check again, and the
  recomputed candidate manifest must equal the approved one byte for byte.

Order: path, pinned identity, sidecars, header, hash; then the read-only SQLite
checks; then the domain evidence; then the pinned identity, the hash and the
sidecars again. Any change during the run is ``DATABASE_CHANGED``; a refusal
raised after the hash is re-checked against the pinned identity first, so a
change during the run is never reported as a defect of the image.
``checkpoint`` exists for deterministic tests only (a barrier between phases);
production callers pass nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from northstar_api.equity_db_verify import manifest as M
from northstar_api.equity_db_verify import storage
from northstar_api.equity_db_verify.domain import read_domain_facts, require_profile
from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import VerificationRefusedError, refuse
from northstar_api.equity_db_verify.profile import ROW_COUNTS, expected_checked_facts

Checkpoint = Callable[[str], None] | None


def _pause(checkpoint: Checkpoint, phase: str) -> None:
    if checkpoint is not None:
        checkpoint(phase)


def _confirm_unchanged(pinned: storage.PinnedFile, header: bytes, size: int, sha256: str) -> None:
    storage.require_no_sidecars(pinned.path, O.DATABASE_CHANGED)
    pinned.confirm()
    if pinned.read_header() != header or pinned.size_and_sha256() != (size, sha256):
        raise refuse(O.DATABASE_CHANGED, "the database content changed during verification.")
    pinned.confirm()


@contextmanager
def _change_takes_precedence(
    pinned: storage.PinnedFile, header: bytes, size: int, sha256: str
) -> Iterator[None]:
    """A refusal raised while the file was changing is reported as the change itself.

    A later check (integrity, schema, domain) may trip over a concurrent change
    before the final identity confirmation runs; the refusal would then name a
    defect of the image that is in fact a change during the run. The original
    refusal is chained as the cause.
    """
    try:
        yield
    except VerificationRefusedError as refused:
        if refused.outcome is O.DATABASE_CHANGED:
            raise
        try:
            _confirm_unchanged(pinned, header, size, sha256)
        except VerificationRefusedError as changed:
            raise changed from refused
        except OSError:
            raise refuse(
                O.DATABASE_CHANGED, "the database could not be re-read after a refusal."
            ) from refused
        raise


def verify_candidate(database_text: object, *, checkpoint: Checkpoint = None) -> bytes:
    """Run every candidate check; return the canonical candidate manifest, or refuse."""
    path = storage.require_absolute_file(database_text, "database", O.PATH_REFUSED)
    pinned = storage.PinnedFile(path)
    try:
        storage.require_no_sidecars(path, O.JOURNAL_INVALID)
        header = pinned.read_header()
        header_facts = storage.header_facts(header)
        size, sha256 = pinned.size_and_sha256()
        with _change_takes_precedence(pinned, header, size, sha256):
            _pause(checkpoint, "identity")
            with storage.read_only_database(path) as connection:
                storage.require_rollback_journal(connection)
                storage.require_integrity(connection)
                storage.require_foreign_keys(connection)
                schema_sha256, schema_objects = storage.require_accepted_schema(connection)
                counts = storage.row_counts(connection)
            _pause(checkpoint, "storage")
            if counts != dict(ROW_COUNTS):
                raise refuse(
                    O.DOMAIN_EVIDENCE_INVALID,
                    "the database holds rows other than the sealed journey's (row counts differ).",
                )
            checked, observed = read_domain_facts(path)
            checked["row_counts"] = counts
            require_profile(checked)
            _pause(checkpoint, "domain")
        _confirm_unchanged(pinned, header, size, sha256)
    finally:
        pinned.close()
    return M.encode(
        M.build_manifest(
            file_name=path.name,
            size=size,
            sha256=sha256,
            header=header_facts,
            schema_sha256=schema_sha256,
            schema_objects=schema_objects,
            checked=checked,
            observed=observed,
        )
    )


def _read_manifest(manifest_text: object) -> bytes:
    manifest_path = storage.require_absolute_file(manifest_text, "manifest", O.MANIFEST_INVALID)
    try:
        with manifest_path.open("rb") as handle:
            raw = handle.read(M.MAX_MANIFEST_BYTES + 1)
    except OSError:
        raise refuse(O.MANIFEST_INVALID, "the manifest cannot be read.") from None
    return raw


def verify_approved(
    database_text: object,
    manifest_text: object,
    *,
    full: bool = False,
    checkpoint: Checkpoint = None,
) -> None:
    """Return only if the database matches the approved manifest; otherwise refuse."""
    raw = _read_manifest(manifest_text)
    approved = M.decode(raw)
    if approved["schema"]["sha256"] != storage.schema_sha256(storage.accepted_schema()):
        raise refuse(
            O.MANIFEST_INVALID, "the manifest describes a schema other than the accepted one."
        )
    if approved["domain"]["checked"] != expected_checked_facts():
        raise refuse(
            O.MANIFEST_INVALID, "the manifest describes evidence other than the sealed journey's."
        )
    path = storage.require_absolute_file(database_text, "database", O.PATH_REFUSED)
    if path.name != approved["database"]["file_name"]:
        raise refuse(O.MANIFEST_MISMATCH, "the database file name differs from the manifest.")
    if full:
        if verify_candidate(str(path), checkpoint=checkpoint) != raw:
            raise refuse(
                O.MANIFEST_MISMATCH, "the database does not reproduce the approved manifest."
            )
        return
    pinned = storage.PinnedFile(path)
    try:
        storage.require_no_sidecars(path, O.JOURNAL_INVALID)
        header = pinned.read_header()
        header_facts = storage.header_facts(header)
        size, sha256 = pinned.size_and_sha256()
        if size != approved["database"]["size_bytes"]:
            raise refuse(O.MANIFEST_MISMATCH, "the database size differs from the manifest.")
        if sha256 != approved["database"]["sha256"]:
            raise refuse(O.MANIFEST_MISMATCH, "the database SHA-256 differs from the manifest.")
        if header_facts != approved["database"]["sqlite_header"]:
            raise refuse(O.MANIFEST_MISMATCH, "the SQLite header differs from the manifest.")
        with _change_takes_precedence(pinned, header, size, sha256):
            _pause(checkpoint, "identity")
            with storage.read_only_database(path) as connection:
                storage.require_rollback_journal(connection)
                schema_sha256, _objects = storage.require_accepted_schema(connection)
            if schema_sha256 != approved["schema"]["sha256"]:
                raise refuse(O.MANIFEST_MISMATCH, "the schema differs from the manifest.")
            _pause(checkpoint, "storage")
        _confirm_unchanged(pinned, header, size, sha256)
    finally:
        pinned.close()
