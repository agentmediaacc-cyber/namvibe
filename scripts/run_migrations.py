"""Explicit, operator-run PostgreSQL migration runner for NamVibe."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import signal
import time
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "sql" / "migrations"
MIGRATION_LOCK_KEY = 782341906
TRANSITION_MARKER = "20260922_runtime_ddl_transition.sql"
RECONCILIATION_STATE_TABLE = "namvibe_reconciliation_state"
RECONCILIATION_MARKER = "__namvibe_preledger_reconciled__"
RECONCILIATION_CHECKPOINT = "20260923_add_reel_moderation_workflow.sql"
LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


def migration_files(directory=MIGRATIONS_DIR):
    return tuple(sorted(directory.glob("*.sql")))


def migration_checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_migration_set(paths):
    paths = tuple(paths)
    names = tuple(path.name for path in paths)
    if len(names) != len(set(names)):
        raise RuntimeError("duplicate migration filenames")
    if names != tuple(sorted(names)):
        raise RuntimeError("migration files are not in deterministic order")
    if any(not re.fullmatch(r"\d{8}[A-Za-z0-9_-]*\.sql", name) for name in names):
        raise RuntimeError("invalid migration filename")
    return {path.name: migration_checksum(path) for path in paths}


def read_migration_ledger(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations')")
        if cur.fetchone()[0] is None:
            return {}
        cur.execute("SELECT version, checksum FROM schema_migrations")
        return dict(cur.fetchall())


def read_reconciliation_state(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (f"public.{RECONCILIATION_STATE_TABLE}",))
        relation = cur.fetchone()
        if not relation or relation[0] is None:
            return None
        cur.execute(
            "SELECT mode, checkpoint, baseline_fingerprint, final_fingerprint, "
            "repository_checksums, marker_checksum FROM namvibe_reconciliation_state "
            "WHERE singleton = TRUE"
        )
        return cur.fetchone()


def validate_reconciled_state(conn, state, checksums):
    mode, checkpoint, baseline, final, stored_checksums, marker_checksum = state
    if mode != "preledger_reconciled" or checkpoint != RECONCILIATION_CHECKPOINT:
        raise RuntimeError("invalid reconciled pre-ledger state")
    if checkpoint not in checksums:
        raise RuntimeError("reconciliation checkpoint is missing from repository")
    for version, checksum in dict(stored_checksums).items():
        if checksums.get(version) != checksum:
            raise RuntimeError("repository checksum changed after reconciliation: " + version)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT checksum FROM schema_migrations WHERE version=%s",
            (RECONCILIATION_MARKER,),
        )
        marker = cur.fetchone()
    if marker is None or marker[0] != marker_checksum:
        raise RuntimeError("reconciliation marker is missing or inconsistent")
    # Import only the metadata verifier; this module performs no application startup.
    try:
        from scripts.reconcile_preledger import schema_fingerprint, validate_shape
    except ModuleNotFoundError:
        from reconcile_preledger import schema_fingerprint, validate_shape
    validate_shape(conn, allow_reconciled_objects=True)
    if schema_fingerprint(conn) != final:
        raise RuntimeError("reconciled baseline fingerprint no longer matches")


def validate_application_migration_state(conn, paths=None):
    """Validate the migration state required by the running application.

    A reconciled database intentionally has no individual ledger rows for the
    pre-checkpoint history.  In that mode the reconciliation contract proves
    the historical schema, while every migration after the checkpoint must
    still be present with its exact repository checksum.  An ordinary ledger
    must contain every repository migration with matching checksums.
    """
    paths = tuple(paths or migration_files())
    checksums = validate_migration_set(paths)
    names = tuple(path.name for path in paths)
    ledger = read_migration_ledger(conn)
    state = read_reconciliation_state(conn)
    if state is None:
        validate_ledger(ledger, checksums)
        missing = [name for name in names if ledger.get(name) != checksums[name]]
        if missing:
            raise RuntimeError("required migration is missing or mismatched: " + ", ".join(missing))
        return {"mode": "explicit", "required": names}

    validate_reconciled_state(conn, state, checksums)
    checkpoint = state[1]
    checkpoint_position = names.index(checkpoint)
    required = names[checkpoint_position + 1:]
    missing = [name for name in required if ledger.get(name) != checksums[name]]
    if missing:
        raise RuntimeError("required post-reconciliation migration is missing or mismatched: " + ", ".join(missing))
    return {"mode": "preledger_reconciled", "checkpoint": checkpoint, "required": required}


def _expected_database_name(database_url=None):
    """Return only the expected database name; never log the connection URL."""
    configured = os.getenv("NAMVIBE_EXPECTED_DATABASE")
    if configured:
        return configured.strip()
    parsed = urlparse(database_url or os.getenv("DATABASE_URL", ""))
    return (parsed.path or "").lstrip("/") or None


def _set_validation_timeouts(conn, timeout_ms=5000):
    """Bound validation work to this transaction without changing DB settings."""
    conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{timeout_ms}ms",))
    conn.execute("SELECT set_config('lock_timeout', %s, true)", (f"{timeout_ms}ms",))


def _validate_runtime_reconciled_state(state, ledger, checksums):
    """Validate reconciliation metadata without recomputing the schema shape."""
    if state is None:
        return None
    mode, checkpoint, _baseline, _final, stored_checksums, marker_checksum = state
    if mode != "preledger_reconciled" or checkpoint != RECONCILIATION_CHECKPOINT:
        raise RuntimeError("invalid reconciled pre-ledger state")
    if checkpoint not in checksums:
        raise RuntimeError("reconciliation checkpoint is missing from repository")
    for version, checksum in dict(stored_checksums).items():
        if checksums.get(version) != checksum:
            raise RuntimeError("repository checksum changed after reconciliation: " + version)
    if ledger.get(RECONCILIATION_MARKER) != marker_checksum:
        raise RuntimeError("reconciliation marker is missing or inconsistent")
    return checkpoint


def validate_runtime_migration_state(conn, paths=None, database_url=None):
    """Perform the bounded per-worker migration-state check.

    This intentionally validates only database identity, the migration ledger,
    reconciliation metadata, and repository checksums.  Full schema shape and
    fingerprint validation belong to deployment preflight.
    """
    paths = tuple(paths or migration_files())
    checksums = validate_migration_set(paths)
    _set_validation_timeouts(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        database_name = cur.fetchone()[0]
    expected = _expected_database_name(database_url)
    if expected and database_name != expected:
        raise RuntimeError("unexpected database identity")
    ledger = read_migration_ledger(conn)
    state = read_reconciliation_state(conn)
    checkpoint = _validate_runtime_reconciled_state(state, ledger, checksums)
    if state is None:
        validate_ledger(ledger, checksums)
        missing = [name for name in checksums if ledger.get(name) != checksums[name]]
        if missing:
            raise RuntimeError("required migration is missing or mismatched: " + ", ".join(missing))
        return {"mode": "explicit", "database": database_name, "required": tuple(checksums)}
    names = tuple(checksums)
    required = names[names.index(checkpoint) + 1:]
    post_ledger = {name: checksum for name, checksum in ledger.items() if name != RECONCILIATION_MARKER}
    validate_ledger(post_ledger, checksums)
    missing = [name for name in required if ledger.get(name) != checksums[name]]
    if missing:
        raise RuntimeError("required post-reconciliation migration is missing or mismatched: " + ", ".join(missing))
    return {"mode": "preledger_reconciled", "database": database_name, "checkpoint": checkpoint, "required": required}


def validate_release_schema_state(conn, paths=None, database_url=None):
    """Run the complete deployment-only migration and schema validation."""
    _set_validation_timeouts(conn, timeout_ms=15000)
    runtime = validate_runtime_migration_state(conn, paths=paths, database_url=database_url)
    deep = validate_application_migration_state(conn, paths=paths)
    verify_schema(conn)
    return {**runtime, "deep": deep, "schema": "verified"}


def reject_unknown_preledger(conn):
    """Never treat an untracked canonical database as a fresh installation."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations')")
        row = cur.fetchone()
        ledger_exists = bool(row and row[0] is not None)
        cur.execute("SELECT to_regclass('public.namvibe_reconciliation_state')")
        row = cur.fetchone()
        reconciliation_exists = bool(row and row[0] is not None)
        cur.execute("SELECT to_regclass('public.reels')")
        row = cur.fetchone()
        reels_exists = bool(row and row[0] is not None)
    if not ledger_exists and not reconciliation_exists and reels_exists and not _legacy_reels_shape(conn):
        raise RuntimeError(
            "canonical pre-ledger database is unrecognized; run the explicit reconciliation workflow"
        )


def validate_ledger(ledger, checksums):
    unknown = sorted(set(ledger) - set(checksums))
    if unknown:
        raise RuntimeError("ledger contains missing migration files: " + ", ".join(unknown))
    mismatches = sorted(
        version for version, checksum in ledger.items()
        if checksums[version] != checksum
    )
    if mismatches:
        raise RuntimeError("Migration checksum mismatch: " + ", ".join(mismatches))
    ordered = tuple(checksums)
    applied_positions = [ordered.index(version) for version in ledger]
    if TRANSITION_MARKER in ledger:
        marker_position = ordered.index(TRANSITION_MARKER)
        if any(position < marker_position and ordered[position] not in ledger for position in range(marker_position)):
            raise RuntimeError("transition marker recorded before earlier migrations")


def _test_interrupt(point):
    if os.getenv("NAMVIBE_TEST_MODE") == "1" and os.getenv("NAMVIBE_TEST_INTERRUPT_AT") == point:
        os.kill(os.getpid(), signal.SIGTERM)


def acquire_migration_lock(conn):
    """Poll instead of blocking pg_advisory_lock during concurrent DDL."""
    while True:
        result = conn.execute("SELECT pg_try_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
        if not hasattr(result, "fetchone"):
            return
        if result.fetchone()[0]:
            return
        time.sleep(0.05)


# This is deliberately limited to objects required by the runtime transition:
# the former request-time DDL, public discovery/feed, messaging, and live
# cleanup. Base schemas remain operator-managed prerequisites.
REQUIRED_COLUMNS = {
    "users": {
        "id": "integer", "username": "text", "email": "text",
        "password_hash": "text", "is_online": "boolean",
        "last_active": "timestamp with time zone", "created_at": "timestamp with time zone",
        "account_status": "text",
    },
    "matches": {"user_id_1": "integer", "user_id_2": "integer"},
    "messages": {
        "id": "integer", "sender_id": "integer", "match_id": "integer",
        "conversation_id": "uuid", "recipient_id": "integer",
        "message_type": "text", "client_request_id": "text",
    },
    "conversations": {"id": "uuid", "user_id_1": "integer", "user_id_2": "integer"},
    "message_reactions": {"message_id": "integer", "user_id": "integer"},
    "message_typing_state": {"conversation_id": "uuid", "user_id": "integer"},
    "message_drafts": {"conversation_id": "uuid", "user_id": "integer"},
    "message_read_receipts": {"message_id": "integer", "user_id": "integer"},
    "conversation_participants": {"conversation_id": "uuid", "user_id": "integer"},
    "support_requests": {"user_id": "integer", "reference": "text"},
    "posts": {
        "id": "integer", "user_id": "integer", "visibility": "text",
        "moderation_status": "text", "deleted_at": "timestamp with time zone",
    },
    "post_media": {"post_id": "integer", "media_type": "text", "storage_path": "text"},
    "live_streams": {
        "id": "integer", "user_id": "integer", "room_name": "text",
        "status": "text", "is_live": "boolean", "started_at": "timestamp with time zone",
    },
    "live_participants": {"stream_id": "bigint", "user_id": "integer", "status": "text"},
    "spotlight_profiles": {"user_id": "integer", "is_active": "boolean"},
    "homepage_sections": {"slug": "text", "is_active": "boolean"},
}

REQUIRED_INDEXES = {
    "idx_matches_pair_unique", "idx_conversations_pair_unique",
    "idx_messages_sender_request_unique", "idx_support_requests_open",
    "idx_support_requests_user", "idx_posts_created_at", "idx_pm_post_id",
    "idx_live_streams_status_created", "idx_spotlight_active_lookup",
}

REQUIRED_CONSTRAINTS = {
    "users_pkey", "users_username_key", "users_email_key",
    "matches_pkey", "messages_pkey", "conversations_pkey",
    "posts_pkey", "live_streams_pkey", "live_participants_pkey",
}


def verify_schema(conn):
    """Raise before the transition marker if the runtime contract is incomplete."""
    table_names = tuple(REQUIRED_COLUMNS)
    table_placeholders = ", ".join(["%s"] * len(table_names))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name IN (" + table_placeholders + ")",
            table_names,
        )
        found_tables = {row[0] for row in cur.fetchall()}
        missing_tables = sorted(set(table_names) - found_tables)
        if missing_tables:
            raise RuntimeError("runtime schema missing tables: " + ", ".join(missing_tables))

        column_rows = []
        for table_name, columns in REQUIRED_COLUMNS.items():
            placeholders = ", ".join(["(%s, %s)"] * len(columns))
            values = tuple(value for column in columns for value in (table_name, column))
            cur.execute(
                "SELECT c.table_name, c.column_name, c.data_type "
                "FROM information_schema.columns c "
                "JOIN (VALUES " + placeholders + ") AS required(table_name, column_name) "
                "ON required.table_name = c.table_name AND required.column_name = c.column_name "
                "WHERE c.table_schema = 'public'",
                values,
            )
            column_rows.extend(cur.fetchall())
        actual_columns = {(row[0], row[1]): row[2] for row in column_rows}
        missing_columns = []
        wrong_types = []
        for table_name, columns in REQUIRED_COLUMNS.items():
            for column_name, expected_type in columns.items():
                actual_type = actual_columns.get((table_name, column_name))
                if actual_type is None:
                    missing_columns.append(f"{table_name}.{column_name}")
                elif actual_type != expected_type:
                    wrong_types.append(f"{table_name}.{column_name} ({actual_type}, expected {expected_type})")
        if missing_columns or wrong_types:
            details = missing_columns + wrong_types
            raise RuntimeError("runtime schema columns invalid: " + ", ".join(details))

        index_placeholders = ", ".join(["%s"] * len(REQUIRED_INDEXES))
        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
            "AND indexname IN (" + index_placeholders + ")",
            tuple(sorted(REQUIRED_INDEXES)),
        )
        found_indexes = {row[0] for row in cur.fetchall()}
        missing_indexes = sorted(REQUIRED_INDEXES - found_indexes)
        if missing_indexes:
            raise RuntimeError("runtime schema missing indexes: " + ", ".join(missing_indexes))

        constraint_placeholders = ", ".join(["%s"] * len(REQUIRED_CONSTRAINTS))
        cur.execute(
            "SELECT conname FROM pg_constraint WHERE connamespace = 'public'::regnamespace "
            "AND conname IN (" + constraint_placeholders + ")",
            tuple(sorted(REQUIRED_CONSTRAINTS)),
        )
        found_constraints = {row[0] for row in cur.fetchall()}
        missing_constraints = sorted(REQUIRED_CONSTRAINTS - found_constraints)
        if missing_constraints:
            raise RuntimeError("runtime schema missing constraints: " + ", ".join(missing_constraints))


def migration_requires_autocommit(sql):
    upper_sql = sql.upper()
    return any(
        token in upper_sql
        for token in (
            "CREATE INDEX CONCURRENTLY",
            "DROP INDEX CONCURRENTLY",
            "REINDEX CONCURRENTLY",
            "VACUUM",
            "CREATE DATABASE",
        )
    )


def split_sql_statements(sql):
    """Split simple migration statements without breaking quoted SQL blocks."""
    statements = []
    start = 0
    index = 0
    state = "normal"
    dollar_tag = None
    while index < len(sql):
        character = sql[index]
        next_character = sql[index + 1] if index + 1 < len(sql) else ""
        if state == "normal":
            if character == "'":
                state = "single"
            elif character == '"':
                state = "double"
            elif character == "-" and next_character == "-":
                state = "line_comment"
                index += 1
            elif character == "/" and next_character == "*":
                state = "block_comment"
                index += 1
            elif character == "$":
                end = sql.find("$", index + 1)
                if end != -1 and all(char.isalnum() or char == "_" for char in sql[index + 1:end]):
                    dollar_tag = sql[index:end + 1]
                    state = "dollar"
                    index = end
            elif character == ";":
                statement = sql[start:index].strip()
                if statement:
                    statements.append(statement)
                start = index + 1
        elif state == "single":
            if character == "'":
                if next_character == "'":
                    index += 1
                else:
                    state = "normal"
        elif state == "double":
            if character == '"':
                if next_character == '"':
                    index += 1
                else:
                    state = "normal"
        elif state == "line_comment":
            if character in "\r\n":
                state = "normal"
        elif state == "block_comment":
            if character == "*" and next_character == "/":
                state = "normal"
                index += 1
        elif state == "dollar" and sql.startswith(dollar_tag, index):
            index += len(dollar_tag) - 1
            state = "normal"
            dollar_tag = None
        index += 1
    statement = sql[start:].strip()
    if statement:
        statements.append(statement)
    return tuple(statements)


def _legacy_reels_shape(conn):
    """Return true only for the repository's legacy homepage reels table."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*) FILTER (WHERE column_name = 'caption_html'),
                   COUNT(*) FILTER (WHERE column_name = 'user_name'),
                   COUNT(*) FILTER (WHERE column_name = 'video_url')
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'reels'
            """
        )
        caption_html, user_name, video_url = cur.fetchone()
    return caption_html == 0 and user_name == 1 and video_url == 1


def preserve_legacy_reels_before_canonical_migration(conn):
    """Archive and move legacy reels without changing historical checksums.

    The historical reels migrations remain byte-for-byte unchanged.  A legacy
    table is renamed only after the Phase 3M archive has verified every row;
    the canonical migration can then create its empty `reels` table normally.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.legacy_reels_source')")
        legacy_source_exists = cur.fetchone()[0] is not None
        cur.execute("SELECT to_regclass('public.reels')")
        reels_exists = cur.fetchone()[0] is not None

    if legacy_source_exists:
        if reels_exists:
            raise RuntimeError("both legacy reels source and canonical reels exist")
        _verify_legacy_archive(conn, "legacy_reels_source")
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_get_serial_sequence('public.legacy_reels_source', 'id')"
                )
                sequence_name = cur.fetchone()[0]
                cur.execute("SELECT to_regclass('public.legacy_reels_id_seq')")
                target_exists = cur.fetchone()[0] is not None
                if sequence_name and not target_exists:
                    cur.execute(
                        sql.SQL("ALTER SEQUENCE {} RENAME TO legacy_reels_id_seq").format(
                            sql.Identifier(sequence_name.split(".")[-1])
                        )
                    )
        return True

    if not _legacy_reels_shape(conn):
        return False
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.legacy_reels_id_seq')")
        if cur.fetchone()[0] is not None:
            raise RuntimeError("legacy reels sequence target already exists")

    try:
        from scripts.reels_preservation import archive_legacy_reels
    except ModuleNotFoundError:
        from reels_preservation import archive_legacy_reels

    archived = archive_legacy_reels(conn)
    _test_interrupt("after_archive")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM reels")
            source_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM legacy_reels_archive")
            archive_count = cur.fetchone()[0]
            if source_count != archive_count or source_count != len(archived):
                raise RuntimeError("legacy reels archive verification failed")
            cur.execute("SELECT pg_get_serial_sequence('public.reels', 'id')")
            sequence_name = cur.fetchone()[0]
            cur.execute("SELECT to_regclass('public.legacy_reels_id_seq')")
            if sequence_name and cur.fetchone()[0] is not None:
                raise RuntimeError("legacy reels sequence target already exists")
            cur.execute("ALTER TABLE public.reels RENAME TO legacy_reels_source")
            if sequence_name:
                cur.execute(
                    sql.SQL("ALTER SEQUENCE {} RENAME TO legacy_reels_id_seq").format(
                        sql.Identifier(sequence_name.split(".")[-1])
                    )
                )
    _test_interrupt("after_rename")
    return True


def _verify_legacy_archive(conn, source_table):
    """Verify every preserved source row before allowing migration to continue."""
    try:
        from scripts.reels_preservation import LEGACY_COLUMNS, _checksum
    except ModuleNotFoundError:
        from reels_preservation import LEGACY_COLUMNS, _checksum

    columns = ", ".join(LEGACY_COLUMNS)
    with conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT {} FROM {} ORDER BY id").format(
            sql.SQL(columns), sql.Identifier(source_table)))
        source_rows = cur.fetchall()
        cur.execute(
            "SELECT legacy_reel_id, source_checksum FROM legacy_reels_archive "
            "ORDER BY legacy_reel_id"
        )
        archive_rows = cur.fetchall()
    if len(source_rows) != len(archive_rows):
        raise RuntimeError("legacy archive/source row count mismatch during recovery")
    for source_row, archive_row in zip(source_rows, archive_rows):
        if source_row[0] != archive_row[0] or _checksum(dict(zip(LEGACY_COLUMNS, source_row))) != archive_row[1]:
            raise RuntimeError("legacy archive/source checksum mismatch during recovery")


def apply_migrations(conn, paths=None):
    paths = tuple(paths or migration_files())
    checksums = validate_migration_set(paths)
    reconciliation_state = read_reconciliation_state(conn)
    if reconciliation_state is not None:
        validate_reconciled_state(conn, reconciliation_state, checksums)
        return apply_reconciled_migrations(conn, paths, checksums, reconciliation_state)
    reject_unknown_preledger(conn)
    initial_ledger = read_migration_ledger(conn)
    validate_ledger(initial_ledger, checksums)
    with conn.cursor() as cur:
        acquire_migration_lock(conn)
        try:
            locked_ledger = read_migration_ledger(conn)
            if locked_ledger != initial_ledger:
                raise RuntimeError("migration ledger changed while waiting for advisory lock")
            validate_ledger(locked_ledger, checksums)
            cur.execute(LEDGER_SQL)
            if any(path.name == "20260801_add_reels_system.sql" for path in paths):
                cur.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = %s",
                    ("20260801_add_reels_system.sql",),
                )
                reels_migration_applied = cur.fetchone() is not None
                if reels_migration_applied and _legacy_reels_shape(conn):
                    raise RuntimeError(
                        "legacy reels shape remains after canonical migration was recorded"
                    )
                if not reels_migration_applied:
                    preserve_legacy_reels_before_canonical_migration(conn)
            for path in paths:
                version = path.name
                checksum = checksums[version]
                cur.execute(
                    "SELECT checksum FROM schema_migrations WHERE version = %s",
                    (version,),
                )
                row = cur.fetchone()
                if row:
                    if row[0] != checksum:
                        raise RuntimeError(f"Migration checksum mismatch: {version}")
                    continue
                sql = path.read_text()
                if version == TRANSITION_MARKER:
                    verify_schema(conn)
                if migration_requires_autocommit(sql):
                    # PostgreSQL forbids these statements inside a transaction.
                    # The migration files are required to be idempotent; the
                    # ledger is written only after the complete file succeeds.
                    for statement in split_sql_statements(sql):
                        conn.execute(statement)
                    with conn.transaction():
                        conn.execute(
                            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                            (version, checksum),
                        )
                else:
                    with conn.transaction():
                        conn.execute(sql)
                        conn.execute(
                            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                            (version, checksum),
                        )
            verify_schema(conn)
            cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        except Exception:
            try:
                cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
            except Exception:
                pass
            raise


def apply_reconciled_migrations(conn, paths, checksums, state):
    """Apply only migrations after the explicit pre-ledger checkpoint."""
    checkpoint = state[1]
    names = tuple(path.name for path in paths)
    if checkpoint not in names:
        raise RuntimeError("reconciliation checkpoint is absent from migration set")
    checkpoint_position = names.index(checkpoint)
    initial_ledger = read_migration_ledger(conn)
    unexpected = set(initial_ledger) - {RECONCILIATION_MARKER}
    if unexpected:
        validate_ledger(
            {version: checksum for version, checksum in initial_ledger.items() if version != RECONCILIATION_MARKER},
            checksums,
        )
    with conn.cursor() as cur:
        acquire_migration_lock(conn)
        try:
            current_state = read_reconciliation_state(conn)
            if current_state != state:
                raise RuntimeError("reconciliation state changed while waiting for advisory lock")
            validate_reconciled_state(conn, current_state, checksums)
            current_ledger = read_migration_ledger(conn)
            post_checkpoint = {
                version: checksum
                for version, checksum in current_ledger.items()
                if version != RECONCILIATION_MARKER
            }
            if any(names.index(version) <= checkpoint_position for version in post_checkpoint if version in names):
                raise RuntimeError("reconciled ledger contains a historical migration before checkpoint")
            validate_ledger(post_checkpoint, checksums)
            for path in paths[checkpoint_position + 1:]:
                version = path.name
                checksum = checksums[version]
                row = read_migration_ledger(conn).get(version)
                if row:
                    if row != checksum:
                        raise RuntimeError(f"Migration checksum mismatch: {version}")
                    continue
                migration_sql = path.read_text()
                if migration_requires_autocommit(migration_sql):
                    for statement in split_sql_statements(migration_sql):
                        conn.execute(statement)
                    with conn.transaction():
                        conn.execute(
                            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                            (version, checksum),
                        )
                else:
                    with conn.transaction():
                        conn.execute(migration_sql)
                        conn.execute(
                            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                            (version, checksum),
                        )
            verify_schema(conn)
            cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        except Exception:
            try:
                cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
            except Exception:
                pass
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply pending migrations")
    parser.add_argument("--dry-run", action="store_true", help="list migration files only")
    parser.add_argument("--validate", action="store_true", help="run read-only deep release/schema validation")
    parser.add_argument("--database-url-env", default="DATABASE_URL")
    args = parser.parse_args(argv)
    paths = migration_files()
    if sum(bool(value) for value in (args.dry_run, args.apply, args.validate)) > 1:
        parser.error("--dry-run, --validate, and --apply are mutually exclusive")
    if args.dry_run:
        for path in paths:
            print(path.name)
        return 0
    if args.validate:
        database_url = os.environ.get(args.database_url_env)
        if not database_url:
            raise RuntimeError(f"Missing database environment variable: {args.database_url_env}")
        with psycopg.connect(database_url, connect_timeout=10) as conn:
            conn.execute("SET statement_timeout = '15000ms'")
            conn.execute("SET lock_timeout = '5000ms'")
            result = validate_release_schema_state(conn, paths=paths, database_url=database_url)
        print("deep release/schema validation: PASS")
        print("database:", result["database"])
        print("migration mode:", result["mode"])
        return 0
    if not args.apply:
        parser.error("choose --dry-run, --validate, or explicit --apply")
    database_url = os.environ.get(args.database_url_env)
    if not database_url:
        raise RuntimeError(f"Missing database environment variable: {args.database_url_env}")
    with psycopg.connect(database_url) as conn:
        conn.autocommit = True
        apply_migrations(conn, paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
