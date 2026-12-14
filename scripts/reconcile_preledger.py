"""Explicit reconciliation for the approved pre-ledger production baseline.

This is deliberately separate from historical migrations.  It refuses legacy
reels, normal migration ledgers, unknown schema shapes, and invalid messaging
relationships before any DDL is issued.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "sql" / "migrations"
LOCK_KEY = 782341906
CHECKPOINT = "20260923_add_reel_moderation_workflow.sql"
MARKER = "__namvibe_preledger_reconciled__"
STATE_TABLE = "namvibe_reconciliation_state"

INDEXES = {
    "idx_conversations_last": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_conversations_last ON conversations (last_message_at DESC)",
    "idx_conversations_user1": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_conversations_user1 ON conversations (user_id_1, updated_at DESC)",
    "idx_conversations_user2": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_conversations_user2 ON conversations (user_id_2, updated_at DESC)",
    "idx_messages_conversation_created": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_conversation_created ON messages (conversation_id, created_at DESC)",
    "idx_messages_recipient_unread": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_recipient_unread ON messages (recipient_id, read_at, deleted_for_everyone_at, deleted_at)",
    "idx_messages_sender_created": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_sender_created ON messages (sender_id, created_at DESC)",
    "idx_messages_type": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_type ON messages (message_type)",
    "idx_msg_drafts_user": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_drafts_user ON message_drafts (user_id, updated_at DESC)",
    "idx_msg_participant_user": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_participant_user ON conversation_participants (user_id, updated_at DESC)",
    "idx_msg_react_message": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_react_message ON message_reactions (message_id)",
    "idx_msg_react_user": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_react_user ON message_reactions (user_id)",
    "idx_msg_reads_user": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_reads_user ON message_read_receipts (user_id, read_at DESC)",
    "idx_msg_typing_conversation": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_msg_typing_conversation ON message_typing_state (conversation_id, updated_at DESC)",
    "idx_reels_created_at": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_created_at ON reels (created_at DESC)",
    "idx_reels_is_archived": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_is_archived ON reels (is_archived)",
    "idx_reels_is_draft": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_is_draft ON reels (is_draft)",
    "idx_reels_moderation_status": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_moderation_status ON reels (moderation_status)",
    "idx_reels_music_id": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_music_id ON reels (music_id)",
    "idx_reels_trending_score": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_trending_score ON reels (trending_score DESC)",
    "idx_reels_user_id": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_user_id ON reels (user_id)",
    "idx_reels_visibility": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_reels_visibility ON reels (visibility)",
}

FK_DEFINITIONS = {
    "fk_messages_conversation": "FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE",
    "fk_messages_reply": "FOREIGN KEY (reply_to_id) REFERENCES messages(id) ON DELETE SET NULL",
}

REQUIRED_COLUMNS = {
    "users": {"id": "integer"},
    "conversations": {"id": "uuid", "user_id_1": "integer", "user_id_2": "integer"},
    "messages": {
        "id": "integer", "sender_id": "integer", "match_id": "integer",
        "conversation_id": "uuid", "recipient_id": "integer", "reply_to_id": "integer",
        "message_type": "text", "client_request_id": "text", "created_at": "timestamp with time zone",
    },
    "message_reactions": {"message_id": "integer", "user_id": "integer"},
    "message_typing_state": {"conversation_id": "uuid", "user_id": "integer"},
    "message_drafts": {"conversation_id": "uuid", "user_id": "integer"},
    "message_read_receipts": {"message_id": "integer", "user_id": "integer"},
    "conversation_participants": {"conversation_id": "uuid", "user_id": "integer"},
    "reels": {
        "id": "integer", "user_id": "integer", "caption": "text", "caption_html": "text",
        "visibility": "text", "moderation_status": "text", "is_draft": "boolean",
        "is_archived": "boolean", "music_id": "integer", "trending_score": "double precision",
        "created_at": "timestamp with time zone", "deleted_at": "timestamp with time zone",
    },
    "reel_media": {"id": "integer", "reel_id": "integer", "user_id": "integer", "storage_path": "text"},
    "reel_likes": {"reel_id": "integer", "user_id": "integer"},
    "reel_comments": {"reel_id": "integer", "user_id": "integer"},
    "saved_reels": {"reel_id": "integer", "user_id": "integer"},
    "reel_views": {"reel_id": "integer", "viewer_id": "integer"},
    "reel_watch_history": {"reel_id": "integer", "user_id": "integer"},
}

REQUIRED_TABLES = tuple(REQUIRED_COLUMNS)
REQUIRED_PRESENT_INDEXES = {
    "idx_conversations_pair_unique", "idx_messages_sender_request_unique",
    "reels_pkey", "idx_rm_reel_id", "idx_rm_user_id", "idx_rl_reel_id", "idx_rl_user_id",
    "idx_rc_reel_id", "idx_rc_user_id", "idx_rc_parent_id", "idx_rcl_comment_id", "idx_rcl_user_id",
    "idx_rr_reel_id", "idx_rr_user_id", "idx_svr_user_id", "idx_svr_reel_id", "idx_shr_reel_id",
    "idx_shr_user_id", "idx_rv_reel_id", "idx_rv_viewer_id", "idx_rrep_reel_id", "idx_rrep_reporter_id",
    "idx_rrep_status", "idx_rh_reel_id", "idx_rh_hashtag_id", "idx_rment_reel_id", "idx_rment_user_id",
    "idx_rmus_usage", "idx_rwh_user_id", "idx_rwh_reel_id", "idx_rt_score", "idx_rt_featured",
}

MODERATION_DDL = """
CREATE TABLE IF NOT EXISTS reel_moderation_audit (
    id BIGSERIAL PRIMARY KEY,
    reel_id INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
    reviewer_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK (action IN ('approve', 'reject')),
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_reel_moderation_audit_reel
    ON reel_moderation_audit (reel_id, created_at DESC);
CREATE TABLE IF NOT EXISTS legacy_reels_conversion_audit (
    legacy_reel_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('converted', 'review_required', 'blocked', 'conflict')),
    reason TEXT,
    canonical_reel_id INTEGER,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

MODERATION_CONSTRAINTS = {
    "reel_moderation_audit_pkey",
    "reel_moderation_audit_reel_id_fkey",
    "reel_moderation_audit_reviewer_id_fkey",
    "reel_moderation_audit_action_check",
    "legacy_reels_conversion_audit_pkey",
    "legacy_reels_conversion_audit_status_check",
}


def _norm(value):
    return " ".join(
        value.lower().replace("public.", "").replace(" using btree ", " ").split()
    )


def _table_exists(conn, table):
    return conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0] is not None


def _columns(conn, table):
    return {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s", (table,)
        ).fetchall()
    }


def _index_definition(conn, name):
    return conn.execute(
        "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class c ON c.oid=i.indexrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='public' AND c.relname=%s", (name,)
    ).fetchone()


def _expected_index_definition(name):
    statement = INDEXES.get(name)
    if statement:
        return statement.replace("CREATE INDEX CONCURRENTLY IF NOT EXISTS ", "CREATE INDEX ")
    return None


def _constraint_definition(conn, name):
    return conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE connamespace='public'::regnamespace AND conname=%s", (name,)
    ).fetchone()


def _constraint_is_validated(conn, name):
    row = conn.execute(
        "SELECT convalidated FROM pg_constraint "
        "WHERE connamespace='public'::regnamespace AND conname=%s", (name,)
    ).fetchone()
    return row is not None and row[0]


def validate_shape(conn, allow_reconciled_objects=False):
    if _table_exists(conn, "schema_migrations") and not allow_reconciled_objects:
        raise RuntimeError("schema_migrations exists; this is not an approved pre-ledger baseline")
    if _table_exists(conn, "legacy_reels_source") or _table_exists(conn, "legacy_reels_archive"):
        raise RuntimeError("legacy reels state requires the legacy-upgrade path")
    if not _table_exists(conn, "reels"):
        raise RuntimeError("canonical reels table is missing")
    reels_columns = _columns(conn, "reels")
    if "user_name" in reels_columns or "video_url" in reels_columns:
        raise RuntimeError("legacy-shaped reels table is not accepted")
    for table, expected in REQUIRED_COLUMNS.items():
        if not _table_exists(conn, table):
            raise RuntimeError(f"required table missing: {table}")
        actual = _columns(conn, table)
        for column, data_type in expected.items():
            if actual.get(column) != data_type:
                raise RuntimeError(f"schema fingerprint mismatch: {table}.{column}")
    for name in REQUIRED_PRESENT_INDEXES:
        if _index_definition(conn, name) is None:
            raise RuntimeError(f"required existing index missing: {name}")
    for name, expected in INDEXES.items():
        actual = _index_definition(conn, name)
        if actual is not None and _norm(actual[0]) != _norm(_expected_index_definition(name)):
            raise RuntimeError(f"existing target index has incompatible definition: {name}")
    for name, expected in FK_DEFINITIONS.items():
        actual = _constraint_definition(conn, name)
        if actual is not None and _norm(actual[0]) != _norm(expected):
            raise RuntimeError(f"existing target constraint is incompatible: {name}")
    if _table_exists(conn, "reel_moderation_audit"):
        required = {"id", "reel_id", "reviewer_id", "action", "reason", "created_at"}
        if not required.issubset(_columns(conn, "reel_moderation_audit")):
            raise RuntimeError("existing moderation audit table is incompatible")
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid='public.reel_moderation_audit'::regclass"
            ).fetchall()
        }
        if not MODERATION_CONSTRAINTS.intersection(existing) >= {
            "reel_moderation_audit_pkey", "reel_moderation_audit_reel_id_fkey",
            "reel_moderation_audit_reviewer_id_fkey", "reel_moderation_audit_action_check",
        }:
            raise RuntimeError("existing moderation audit constraints are incomplete")
    if _table_exists(conn, "legacy_reels_conversion_audit"):
        required = {"legacy_reel_id", "status", "reason", "canonical_reel_id", "reviewed_at"}
        if not required.issubset(_columns(conn, "legacy_reels_conversion_audit")):
            raise RuntimeError("existing conversion audit table is incompatible")
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid='public.legacy_reels_conversion_audit'::regclass"
            ).fetchall()
        }
        if not MODERATION_CONSTRAINTS.intersection(existing) >= {
            "legacy_reels_conversion_audit_pkey", "legacy_reels_conversion_audit_status_check",
        }:
            raise RuntimeError("existing conversion audit constraints are incomplete")
    moderation_index = _index_definition(conn, "idx_reel_moderation_audit_reel")
    expected_moderation_index = "CREATE INDEX idx_reel_moderation_audit_reel ON reel_moderation_audit (reel_id, created_at DESC)"
    if moderation_index and _norm(moderation_index[0]) != _norm(expected_moderation_index):
        raise RuntimeError("existing moderation audit index is incompatible")


def validate_fk_data(conn):
    checks = {
        "orphan conversation references": "SELECT COUNT(*) FROM messages m LEFT JOIN conversations c ON c.id=m.conversation_id WHERE m.conversation_id IS NOT NULL AND c.id IS NULL",
        "invalid reply references": "SELECT COUNT(*) FROM messages m LEFT JOIN messages parent ON parent.id=m.reply_to_id WHERE m.reply_to_id IS NOT NULL AND parent.id IS NULL",
    }
    failures = {label: conn.execute(query).fetchone()[0] for label, query in checks.items()}
    if any(failures.values()):
        raise RuntimeError("foreign-key data validation failed: " + json.dumps(failures, sort_keys=True))
    return failures


def schema_fingerprint(conn):
    payload = {"tables": {}, "indexes": {}, "constraints": {}, "moderation": {}}
    for table in REQUIRED_TABLES:
        payload["tables"][table] = sorted(_columns(conn, table).items()) if _table_exists(conn, table) else None
    for name in sorted(set(REQUIRED_PRESENT_INDEXES) | set(INDEXES)):
        row = _index_definition(conn, name)
        payload["indexes"][name] = _norm(row[0]) if row else None
    for name in sorted(FK_DEFINITIONS):
        row = _constraint_definition(conn, name)
        payload["constraints"][name] = _norm(row[0]) if row else None
    for table in ("reel_moderation_audit", "legacy_reels_conversion_audit"):
        payload["moderation"][table] = (
            sorted(_columns(conn, table).items()) if _table_exists(conn, table) else None
        )
    moderation_index = _index_definition(conn, "idx_reel_moderation_audit_reel")
    payload["moderation"]["idx_reel_moderation_audit_reel"] = (
        _norm(moderation_index[0]) if moderation_index else None
    )
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def repository_checksums():
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
    }


def _write_checkpoint(conn, baseline_fingerprint, final_fingerprint):
    checksums = repository_checksums()
    marker_checksum = hashlib.sha256(
        json.dumps({"checkpoint": CHECKPOINT, "checksums": checksums, "final": final_fingerprint}, sort_keys=True).encode()
    ).hexdigest()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS namvibe_reconciliation_state (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            mode TEXT NOT NULL CHECK (mode = 'preledger_reconciled'),
            checkpoint TEXT NOT NULL,
            baseline_fingerprint TEXT NOT NULL,
            final_fingerprint TEXT NOT NULL,
            repository_checksums JSONB NOT NULL,
            marker_checksum TEXT NOT NULL,
            reconciled_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
    )
    conn.execute(
        "INSERT INTO namvibe_reconciliation_state "
        "(singleton, mode, checkpoint, baseline_fingerprint, final_fingerprint, repository_checksums, marker_checksum) "
        "VALUES (TRUE, 'preledger_reconciled', %s, %s, %s, %s, %s)",
        (CHECKPOINT, baseline_fingerprint, final_fingerprint, json.dumps(checksums), marker_checksum),
    )
    conn.execute(
        "INSERT INTO schema_migrations(version, checksum) VALUES (%s, %s)",
        (MARKER, marker_checksum),
    )


def _reconciliation_state(conn):
    if not _table_exists(conn, STATE_TABLE):
        return None
    row = conn.execute(
        "SELECT mode, checkpoint, baseline_fingerprint, final_fingerprint, "
        "repository_checksums, marker_checksum FROM namvibe_reconciliation_state "
        "WHERE singleton = TRUE"
    ).fetchone()
    return row


def validate_reconciled_state(conn, checksums):
    state = _reconciliation_state(conn)
    if state is None:
        return None
    mode, checkpoint, baseline, final, stored_checksums, marker_checksum = state
    if mode != "preledger_reconciled" or checkpoint != CHECKPOINT:
        raise RuntimeError("invalid reconciliation state")
    if checkpoint not in checksums:
        raise RuntimeError("reconciliation checkpoint is missing from repository")
    stored_checksums = dict(stored_checksums)
    for version, checksum in stored_checksums.items():
        if checksums.get(version) != checksum:
            raise RuntimeError("repository checksum changed after reconciliation: " + version)
    marker = conn.execute(
        "SELECT checksum FROM schema_migrations WHERE version=%s", (MARKER,)
    ).fetchone()
    if marker is None or marker[0] != marker_checksum:
        raise RuntimeError("reconciliation marker is missing or inconsistent")
    validate_shape(conn, allow_reconciled_objects=True)
    if schema_fingerprint(conn) != final:
        raise RuntimeError("reconciled baseline fingerprint no longer matches")
    return state


def _test_interrupt(point):
    if os.getenv("NAMVIBE_RECONCILE_TEST_INTERRUPT_AT") == point:
        os.kill(os.getpid(), 15)


def _acquire_lock(conn):
    while not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        time.sleep(0.05)


def reconcile(conn):
    _acquire_lock(conn)
    try:
        existing = _reconciliation_state(conn)
        if existing is not None:
            validate_reconciled_state(conn, repository_checksums())
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            return {"status": "already_reconciled", "final_fingerprint": existing[3]}
        validate_shape(conn)
        baseline_fingerprint = schema_fingerprint(conn)
        validate_fk_data(conn)
        for name, statement in INDEXES.items():
            conn.execute(statement)
        _test_interrupt("after_indexes")
        for name, definition in FK_DEFINITIONS.items():
            if _constraint_definition(conn, name) is None:
                conn.execute(sql.SQL("ALTER TABLE messages ADD CONSTRAINT {} {} NOT VALID").format(sql.Identifier(name), sql.SQL(definition)))
                conn.execute(sql.SQL("ALTER TABLE messages VALIDATE CONSTRAINT {}").format(sql.Identifier(name)))
            elif not _constraint_is_validated(conn, name):
                conn.execute(sql.SQL("ALTER TABLE messages VALIDATE CONSTRAINT {}").format(sql.Identifier(name)))
        _test_interrupt("after_foreign_keys")
        conn.execute(MODERATION_DDL)
        _test_interrupt("after_moderation")
        final_fingerprint = schema_fingerprint(conn)
        with conn.transaction():
            _test_interrupt("before_checkpoint")
            _write_checkpoint(conn, baseline_fingerprint, final_fingerprint)
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        return {"baseline_fingerprint": baseline_fingerprint, "final_fingerprint": final_fingerprint}
    except Exception:
        try:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        except Exception:
            pass
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reconcile-preledger", action="store_true", required=True)
    parser.add_argument("--database-url-env", default="DATABASE_URL")
    args = parser.parse_args(argv)
    database_url = os.environ.get(args.database_url_env)
    if not database_url:
        raise RuntimeError(f"Missing database environment variable: {args.database_url_env}")
    with psycopg.connect(database_url, autocommit=True) as conn:
        print(json.dumps(reconcile(conn), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
