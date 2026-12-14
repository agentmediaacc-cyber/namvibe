"""Policy-independent preservation helpers for legacy reels.

This module archives the legacy homepage shape without converting it into the
canonical reels model. It intentionally never deletes or updates source reels.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
import hashlib
import json
from typing import Any


LEGACY_COLUMNS = (
    "id",
    "user_id",
    "user_name",
    "user_handle",
    "caption",
    "category",
    "likes",
    "comments",
    "shares",
    "video_url",
    "user_avatar",
    "created_at",
)

UNMAPPED_FIELDS = (
    "visibility",
    "moderation_status",
    "video_url_semantics",
    "individual_engagement_rows",
    "canonical_profile_metadata",
)

MEDIA_STATUSES = (
    "CANONICAL_VERIFIED",
    "LEGACY_ONLY",
    "MISSING",
    "INVALID",
    "REQUIRES_REVIEW",
)


ARCHIVE_DDL = """
CREATE TABLE IF NOT EXISTS legacy_reels_archive (
    legacy_reel_id INTEGER PRIMARY KEY,
    user_id INTEGER,
    user_name TEXT NOT NULL,
    user_handle TEXT NOT NULL,
    caption TEXT NOT NULL,
    category TEXT,
    likes INTEGER,
    comments INTEGER,
    shares INTEGER,
    video_url TEXT,
    user_avatar TEXT,
    created_at TIMESTAMPTZ,
    source_checksum TEXT NOT NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""

AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS legacy_reels_archive_audit (
    legacy_reel_id INTEGER PRIMARY KEY
        REFERENCES legacy_reels_archive(legacy_reel_id) ON DELETE CASCADE,
    owner_state TEXT NOT NULL
        CHECK (owner_state IN ('valid', 'missing', 'orphaned')),
    conversion_eligible BOOLEAN NOT NULL DEFAULT FALSE,
    conversion_status TEXT NOT NULL
        CHECK (conversion_status IN ('requires_review', 'blocked_owner', 'failed')),
    unmapped_fields TEXT[] NOT NULL,
    source_checksum TEXT NOT NULL,
    failure_reason TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""

CONVERSION_AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS legacy_reels_conversion_audit (
    legacy_reel_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('converted', 'review_required', 'blocked', 'conflict')),
    reason TEXT,
    canonical_reel_id INTEGER,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


class PreservationConflictError(RuntimeError):
    """Raised when an archive ID already contains different source data."""


def classify_legacy_media(reference: str | None, verified_asset: dict[str, Any] | None = None) -> str:
    """Classify a legacy reference without treating its spelling as proof.

    ``verified_asset`` must be an independently produced, test- or operator-
    verified record.  In particular, a URL-shaped string is never sufficient
    to make a legacy reference canonical.  This function does not fetch,
    copy, or delete storage objects.
    """
    if reference is None or not str(reference).strip():
        return "MISSING"
    if verified_asset is None:
        return "LEGACY_ONLY"
    if not verified_asset.get("exists"):
        return "INVALID"
    if verified_asset.get("reference") != reference:
        return "REQUIRES_REVIEW"
    if not verified_asset.get("storage_path"):
        return "REQUIRES_REVIEW"
    if verified_asset.get("provider") not in {"test", "supabase"}:
        return "REQUIRES_REVIEW"
    if verified_asset.get("owner_id") is None:
        return "REQUIRES_REVIEW"
    if verified_asset.get("media_type") not in {"video", "image", "gif"}:
        return "INVALID"
    return "CANONICAL_VERIFIED"


@dataclass(frozen=True)
class LegacyReel:
    id: int
    user_id: int | None
    user_name: str
    user_handle: str
    caption: str
    category: str | None
    likes: int | None
    comments: int | None
    shares: int | None
    video_url: str | None
    user_avatar: str | None
    created_at: Any
    owner_state: str

    def source_values(self) -> dict[str, Any]:
        return {column: getattr(self, column) for column in LEGACY_COLUMNS}

    def checksum(self) -> str:
        return _checksum(self.source_values())


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _checksum(values: dict[str, Any]) -> str:
    payload = json.dumps(
        {key: _json_value(value) for key, value in values.items()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _owner_state(user_id: int | None, owner_exists: bool) -> str:
    if user_id is None:
        return "missing"
    return "valid" if owner_exists else "orphaned"


def inventory_legacy_reels(conn) -> list[LegacyReel]:
    """Read and classify legacy reels without changing the database."""
    columns = ", ".join(f"r.{column}" for column in LEGACY_COLUMNS)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT {columns}, (u.id IS NOT NULL) AS owner_exists
            FROM reels r
            LEFT JOIN users u ON u.id = r.user_id
            ORDER BY r.id
            """
        )
        rows = cur.fetchall()
    result = []
    for row in rows:
        values = dict(zip(LEGACY_COLUMNS, row[:-1]))
        result.append(
            LegacyReel(
                **values,
                owner_state=_owner_state(values["user_id"], row[-1]),
            )
        )
    return result


def ensure_archive_tables(conn) -> None:
    """Create only support tables; never alter the source reels table."""
    with conn.transaction():
        conn.execute(ARCHIVE_DDL)
        conn.execute(AUDIT_DDL)


def ensure_conversion_audit_table(conn) -> None:
    with conn.transaction():
        conn.execute(CONVERSION_AUDIT_DDL)


def _record_conversion_audit(conn, legacy_reel_id, status, reason=None, canonical_reel_id=None):
    conn.execute(
        """
        INSERT INTO legacy_reels_conversion_audit
            (legacy_reel_id, status, reason, canonical_reel_id)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (legacy_reel_id) DO UPDATE SET
            status = EXCLUDED.status,
            reason = EXCLUDED.reason,
            canonical_reel_id = EXCLUDED.canonical_reel_id,
            reviewed_at = NOW()
        """,
        (legacy_reel_id, status, reason, canonical_reel_id),
    )


def _legacy_source_table(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.legacy_reels_source')")
        if cur.fetchone()[0] is not None:
            return "legacy_reels_source"
        cur.execute("SELECT to_regclass('public.reels')")
        if cur.fetchone()[0] is not None:
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'reels' "
                "AND column_name = 'user_name'"
            )
            if cur.fetchone():
                return "reels"
    return None


def convert_eligible_legacy_reel(conn, legacy_reel_id: int, verified_asset: dict[str, Any]) -> dict[str, Any]:
    """Convert one explicitly verified row into the private review state.

    This creates no engagement, profile metadata, or storage object.  The
    caller supplies independent evidence for an already-existing canonical
    asset; unknown legacy URLs never become ``storage_path`` values.
    """
    ensure_archive_tables(conn)
    ensure_conversion_audit_table(conn)
    source_table = _legacy_source_table(conn)
    if not source_table:
        raise RuntimeError("legacy reels source is unavailable")

    with conn.transaction():
        row = conn.execute(
            "SELECT " + ", ".join(("legacy_reel_id",) + LEGACY_COLUMNS[1:]) +
            " FROM legacy_reels_archive WHERE legacy_reel_id = %s",
            (legacy_reel_id,),
        ).fetchone()
        if not row:
            raise RuntimeError(f"legacy reel {legacy_reel_id} is not archived")
        archived_values = dict(zip(("id",) + LEGACY_COLUMNS[1:], row))
        current = conn.execute(
            "SELECT " + ", ".join(LEGACY_COLUMNS) +
            f" FROM {source_table} WHERE id = %s",
            (legacy_reel_id,),
        ).fetchone()
        if not current:
            _record_conversion_audit(conn, legacy_reel_id, "conflict", "source row missing")
            return {"status": "conflict", "reason": "source row missing"}
        if _checksum(dict(zip(LEGACY_COLUMNS, current))) != _checksum(archived_values):
            _record_conversion_audit(conn, legacy_reel_id, "conflict", "source checksum changed")
            return {"status": "conflict", "reason": "source checksum changed"}

        values = dict(zip(LEGACY_COLUMNS, current))
        owner_id = values["user_id"]
        owner_exists = bool(conn.execute("SELECT 1 FROM users WHERE id = %s", (owner_id,)).fetchone()) if owner_id is not None else False
        media_status = classify_legacy_media(values["video_url"], verified_asset)
        if owner_id is None or not owner_exists:
            reason = "owner is missing or orphaned"
            _record_conversion_audit(conn, legacy_reel_id, "blocked", reason)
            return {"status": "blocked", "reason": reason}
        if media_status != "CANONICAL_VERIFIED" or verified_asset.get("owner_id") != owner_id:
            reason = f"media status: {media_status}"
            _record_conversion_audit(conn, legacy_reel_id, "review_required", reason)
            return {"status": "review_required", "reason": reason}
        existing = conn.execute(
            "SELECT user_id, visibility, moderation_status, is_draft, is_archived, deleted_at "
            "FROM reels WHERE id = %s", (legacy_reel_id,)
        ).fetchone()
        if existing:
            existing_media = conn.execute(
                "SELECT user_id, media_type, storage_path FROM reel_media "
                "WHERE reel_id = %s ORDER BY id LIMIT 1", (legacy_reel_id,)
            ).fetchone()
            if (existing[0] == owner_id and existing[1:] == ("private", "pending", True, False, None)
                    and existing_media and existing_media[0] == owner_id
                    and existing_media[2] == verified_asset["storage_path"]):
                _record_conversion_audit(conn, legacy_reel_id, "converted", None, legacy_reel_id)
                return {"status": "converted", "canonical_reel_id": legacy_reel_id,
                        "already_converted": True}
            _record_conversion_audit(conn, legacy_reel_id, "conflict", "canonical reel ID already exists")
            return {"status": "conflict", "reason": "canonical reel ID already exists"}

        conn.execute(
            """
            INSERT INTO reels (
                id, user_id, caption, visibility, moderation_status,
                is_draft, is_archived, deleted_at, created_at, updated_at
            ) VALUES (%s, %s, %s, 'private', 'pending', TRUE, FALSE, NULL, %s, NOW())
            """,
            (legacy_reel_id, owner_id, values["caption"], values["created_at"]),
        )
        conn.execute(
            """
            INSERT INTO reel_media (
                reel_id, user_id, media_type, storage_path, thumbnail_path,
                width, height, file_size, mime_type, duration_ms, sort_order
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)
            """,
            (
                legacy_reel_id, owner_id, verified_asset["media_type"],
                verified_asset["storage_path"], verified_asset.get("thumbnail_path"),
                verified_asset.get("width"), verified_asset.get("height"),
                verified_asset.get("file_size"), verified_asset.get("mime_type"),
                verified_asset.get("duration_ms", 0),
            ),
        )
        _record_conversion_audit(conn, legacy_reel_id, "converted", None, legacy_reel_id)
        conn.execute("SELECT setval(pg_get_serial_sequence('reels', 'id'), GREATEST((SELECT MAX(id) FROM reels), 1), TRUE)")
    return {"status": "converted", "canonical_reel_id": legacy_reel_id}


def _archive_row(conn, reel: LegacyReel) -> None:
    values = reel.source_values()
    checksum = reel.checksum()
    columns = ", ".join(("legacy_reel_id",) + LEGACY_COLUMNS[1:] + ("source_checksum",))
    placeholders = ", ".join(["%s"] * len(("legacy_reel_id",) + LEGACY_COLUMNS[1:] + ("source_checksum",)))
    params = [values[column] for column in LEGACY_COLUMNS]
    params[0] = reel.id
    params.append(checksum)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO legacy_reels_archive ({columns})
            VALUES ({placeholders})
            ON CONFLICT (legacy_reel_id) DO NOTHING
            """,
            params,
        )
        cur.execute(
            """
            SELECT source_checksum FROM legacy_reels_archive
            WHERE legacy_reel_id = %s
            """,
            (reel.id,),
        )
        archived_checksum = cur.fetchone()[0]
        if archived_checksum != checksum:
            raise PreservationConflictError(
                f"archive conflict for legacy reel {reel.id}"
            )

        status = "requires_review" if reel.owner_state == "valid" else "blocked_owner"
        cur.execute(
            """
            INSERT INTO legacy_reels_archive_audit (
                legacy_reel_id, owner_state, conversion_eligible,
                conversion_status, unmapped_fields, source_checksum,
                failure_reason
            ) VALUES (%s, %s, FALSE, %s, %s, %s, %s)
            ON CONFLICT (legacy_reel_id) DO UPDATE SET
                owner_state = EXCLUDED.owner_state,
                conversion_eligible = FALSE,
                conversion_status = EXCLUDED.conversion_status,
                unmapped_fields = EXCLUDED.unmapped_fields,
                source_checksum = EXCLUDED.source_checksum,
                failure_reason = EXCLUDED.failure_reason,
                updated_at = NOW()
            """,
            (
                reel.id,
                reel.owner_state,
                status,
                list(UNMAPPED_FIELDS),
                checksum,
                "owner is missing or orphaned" if reel.owner_state != "valid" else None,
            ),
        )


def archive_legacy_reels(conn) -> list[LegacyReel]:
    """Archive every source row atomically and return its classifications."""
    ensure_archive_tables(conn)
    reels = inventory_legacy_reels(conn)
    with conn.transaction():
        for reel in reels:
            _archive_row(conn, reel)

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM reels")
            source_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM legacy_reels_archive")
            archive_count = cur.fetchone()[0]
            if source_count != archive_count:
                raise RuntimeError(
                    f"archive count mismatch: source={source_count} archive={archive_count}"
                )
    return reels


def archive_snapshot(conn) -> list[dict[str, Any]]:
    """Return the archive/audit state for operator verification."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.legacy_reel_id, a.owner_state, a.conversion_eligible,
                   a.conversion_status, a.unmapped_fields, a.source_checksum
            FROM legacy_reels_archive_audit a
            ORDER BY a.legacy_reel_id
            """
        )
        columns = [description.name for description in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def archive_rows(conn) -> list[dict[str, Any]]:
    """Return archived source values for recovery verification."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT "
            + ", ".join(("legacy_reel_id",) + LEGACY_COLUMNS[1:])
            + " FROM legacy_reels_archive ORDER BY legacy_reel_id"
        )
        columns = [description.name for description in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def as_dict(reel: LegacyReel) -> dict[str, Any]:
    return asdict(reel)
