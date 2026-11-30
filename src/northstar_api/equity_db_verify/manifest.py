"""The versioned sealed-database manifest and its canonical encoding (EI7E-D05D, D05E).

A manifest states, deterministically, what a verified database is: its file
name, size and SHA-256, its SQLite header identity, the accepted schema it
holds, the storage checks it passed, and its domain evidence -- the facts fixed
by the profile (``checked``) and the facts the profile does not fix
(``observed``).

It carries no path, no timestamp, no host or user name and no claim of
approval. A candidate manifest is only what this verifier observed; whether a
manifest is the approved one is decided and protected outside the verifier,
by the sealing record (EI7E-D05D; D05-R). The manifest has no hash of itself:
a sealing record hashes its exact bytes.

Canonical encoding: UTF-8 JSON with sorted keys, no insignificant whitespace,
ASCII escapes, then one newline. An approved manifest must be byte-identical to
the canonical encoding of its own content.
"""

from __future__ import annotations

import json
import re
from typing import Any

from northstar_api.equity_db_verify import profile
from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import refuse

MANIFEST_FORMAT = "northstar.equity-sealed-database-manifest/1"
MAX_MANIFEST_BYTES = 1 << 20
STORAGE_CHECKS = {
    "journal_mode": "delete",
    "sidecars": "none",
    "integrity_check": "ok",
    "foreign_key_check": "ok",
}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_KEYS = {
    "manifest_format", "verification_profile", "source_identity", "database", "schema",
    "storage_checks", "domain",
}  # fmt: skip
_HEADER_KEYS = {
    "page_size", "write_version", "read_version", "schema_format", "text_encoding",
    "user_version", "application_id", "sqlite_version_number",
}  # fmt: skip


def build_manifest(
    *,
    file_name: str,
    size: int,
    sha256: str,
    header: dict[str, int],
    schema_sha256: str,
    schema_objects: int,
    checked: dict[str, Any],
    observed: dict[str, Any],
) -> dict[str, Any]:
    return {
        "manifest_format": MANIFEST_FORMAT,
        "verification_profile": profile.PROFILE_ID,
        "source_identity": profile.SOURCE_IDENTITY,
        "database": {
            "file_name": file_name,
            "size_bytes": size,
            "sha256": sha256,
            "sqlite_header": dict(header),
        },
        "schema": {"sha256": schema_sha256, "objects": schema_objects},
        "storage_checks": dict(STORAGE_CHECKS),
        "domain": {"checked": checked, "observed": observed},
    }


def encode(manifest: dict[str, Any]) -> bytes:
    text = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return text.encode("ascii") + b"\n"


def _invalid(detail: str) -> Exception:
    return refuse(O.MANIFEST_INVALID, detail)


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def decode(raw: bytes) -> dict[str, Any]:
    """Return a supported, canonically encoded, well-formed manifest, or refuse."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _invalid("the manifest is larger than any supported manifest.")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _invalid("the manifest is not valid UTF-8 JSON.") from None
    if not isinstance(manifest, dict):
        raise _invalid("the manifest is not a JSON object.")
    if manifest.get("manifest_format") != MANIFEST_FORMAT:
        raise _invalid("the manifest format or version is not supported.")
    if manifest.get("verification_profile") != profile.PROFILE_ID:
        raise _invalid("the manifest's verification profile is not supported.")
    if set(manifest) != _KEYS or manifest.get("source_identity") != profile.SOURCE_IDENTITY:
        raise _invalid("the manifest does not have the supported structure.")
    database, schema, domain = manifest["database"], manifest["schema"], manifest["domain"]
    well_formed = (
        isinstance(database, dict)
        and set(database) == {"file_name", "size_bytes", "sha256", "sqlite_header"}
        and isinstance(database["file_name"], str)
        and database["file_name"] not in ("", ".", "..")
        and "/" not in database["file_name"]
        and "\\" not in database["file_name"]
        and _int(database["size_bytes"])
        and isinstance(database["sha256"], str)
        and _HEX64.fullmatch(database["sha256"]) is not None
        and isinstance(database["sqlite_header"], dict)
        and set(database["sqlite_header"]) == _HEADER_KEYS
        and all(_int(v) for v in database["sqlite_header"].values())
        and isinstance(schema, dict)
        and set(schema) == {"sha256", "objects"}
        and isinstance(schema["sha256"], str)
        and _HEX64.fullmatch(schema["sha256"]) is not None
        and _int(schema["objects"])
        and manifest["storage_checks"] == STORAGE_CHECKS
        and isinstance(domain, dict)
        and set(domain) == {"checked", "observed"}
        and isinstance(domain["checked"], dict)
        and isinstance(domain["observed"], dict)
    )
    if not well_formed:
        raise _invalid("the manifest does not have the supported structure.")
    if encode(manifest) != raw:
        raise _invalid("the manifest is not in its canonical encoding.")
    return manifest
