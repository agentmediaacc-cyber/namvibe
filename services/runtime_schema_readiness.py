"""Fail-closed runtime schema readiness checks.

The application may start after either the ordinary global transition
migration or the explicitly approved pre-ledger reconciliation.  Neither
path is allowed to bypass verification of the complete current runtime
schema.
"""

from __future__ import annotations

from scripts.reconcile_preledger import (
    CHECKPOINT,
    FK_DEFINITIONS,
    INDEXES as RECONCILIATION_INDEXES,
    MARKER,
    REQUIRED_COLUMNS as RECONCILIATION_COLUMNS,
    REQUIRED_PRESENT_INDEXES,
    STATE_TABLE,
    _constraint_definition,
    _expected_index_definition,
    _index_definition,
    _norm,
    schema_fingerprint,
)
from scripts.run_migrations import (
    MIGRATIONS_DIR,
    TRANSITION_MARKER,
)


APPROVED_MARKER = MARKER
APPROVED_CHECKPOINT = CHECKPOINT


def _relation_exists(conn, name):
    return conn.execute("SELECT to_regclass(%s)", (f"public.{name}",)).fetchone()[0] is not None


def _columns(conn, table):
    return {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
    }


def _verify_current_schema(conn):
    """Verify the complete post-reconciliation runtime contract."""
    from scripts.run_migrations import verify_schema

    verify_schema(conn)

    table_names = tuple(RECONCILIATION_COLUMNS) + (
        "reel_moderation_audit", "legacy_reels_conversion_audit"
    )
    column_rows = conn.execute(
        "SELECT table_name, column_name, data_type "
        "FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name = ANY(%s)",
        (list(table_names),),
    ).fetchall()
    columns_by_table = {}
    for table, column, data_type in column_rows:
        columns_by_table.setdefault(table, {})[column] = data_type
    for table, required_columns in RECONCILIATION_COLUMNS.items():
        actual_columns = columns_by_table.get(table)
        if actual_columns is None:
            raise RuntimeError(f"runtime schema missing table: {table}")
        for column, expected_type in required_columns.items():
            if actual_columns.get(column) != expected_type:
                raise RuntimeError(f"runtime schema column invalid: {table}.{column}")

    required_indexes = set(RECONCILIATION_INDEXES) | set(REQUIRED_PRESENT_INDEXES) | {
        "idx_reel_moderation_audit_reel",
    }
    index_rows = conn.execute(
        "SELECT c.relname, pg_get_indexdef(i.indexrelid) "
        "FROM pg_index i "
        "JOIN pg_class c ON c.oid=i.indexrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='public' AND c.relname = ANY(%s)",
        (list(sorted(required_indexes)),),
    ).fetchall()
    indexes_by_name = {name: definition for name, definition in index_rows}
    found_indexes = set(indexes_by_name)
    missing_indexes = required_indexes - found_indexes
    if missing_indexes:
        raise RuntimeError("runtime schema missing indexes: " + ", ".join(sorted(missing_indexes)))
    for name in RECONCILIATION_INDEXES:
        actual = indexes_by_name.get(name)
        expected = _expected_index_definition(name)
        if actual is None or expected is None or _norm(actual) != _norm(expected):
            raise RuntimeError(f"runtime schema index is incompatible: {name}")

    required_moderation_constraints = {
        "reel_moderation_audit": {
            "reel_moderation_audit_pkey",
            "reel_moderation_audit_reel_id_fkey",
            "reel_moderation_audit_reviewer_id_fkey",
            "reel_moderation_audit_action_check",
        },
        "legacy_reels_conversion_audit": {
            "legacy_reels_conversion_audit_pkey",
            "legacy_reels_conversion_audit_status_check",
        },
    }
    constraint_rows = conn.execute(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), convalidated "
        "FROM pg_constraint WHERE connamespace='public'::regnamespace"
    ).fetchall()
    constraints_by_table = {}
    constraints_by_name = {}
    for table, name, definition, validated in constraint_rows:
        constraints_by_table.setdefault(table.split('.')[-1], {})[name] = (definition, validated)
        constraints_by_name[name] = (definition, validated)
    for table, required_constraints in required_moderation_constraints.items():
        if table not in columns_by_table:
            raise RuntimeError(f"runtime schema missing moderation table: {table}")
        found_constraints = set(constraints_by_table.get(table, {}))
        missing_constraints = required_constraints - found_constraints
        if missing_constraints:
            raise RuntimeError(
                "runtime schema missing moderation constraints: "
                + ", ".join(sorted(missing_constraints))
            )

    for name, expected in FK_DEFINITIONS.items():
        actual = constraints_by_name.get(name)
        if actual is None or not actual[1] or _norm(actual[0]) != _norm(expected):
            raise RuntimeError(f"runtime schema foreign key is not validated: {name}")


def _repository_checksums():
    import hashlib

    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
    }


def _ledger(conn):
    if not _relation_exists(conn, "schema_migrations"):
        return None
    return dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())


def _reconciliation_state(conn):
    if not _relation_exists(conn, STATE_TABLE):
        return None
    return conn.execute(
        "SELECT mode, checkpoint, baseline_fingerprint, final_fingerprint, "
        "repository_checksums, marker_checksum "
        "FROM namvibe_reconciliation_state WHERE singleton=TRUE"
    ).fetchone()


def _known_ledger_checksums_match(ledger, checksums):
    """Validate only migrations this application release can identify.

    A newer additive migration may be recorded after this release was built.
    Its contents are not approved by this code; it is simply outside this
    release's checksum vocabulary.  Every known entry remains strict.
    """
    return all(
        version not in checksums or checksums[version] == checksum
        for version, checksum in ledger.items()
    )


def _known_required_migrations_present(ledger, checksums, after=None):
    """Require every known migration in the applicable history segment."""
    versions = tuple(sorted(checksums))
    if after is not None:
        versions = versions[versions.index(after) + 1:]
    return all(ledger.get(version) == checksums[version] for version in versions)


def runtime_schema_transition_is_satisfied(conn):
    """Return true only for a recognized history plus a complete schema."""
    ledger = _ledger(conn)
    if ledger is None:
        return False

    special_versions = {version for version in ledger if version.startswith("__namvibe_")}
    if special_versions - {APPROVED_MARKER}:
        return False

    state = _reconciliation_state(conn)
    state_table_exists = _relation_exists(conn, STATE_TABLE)
    if state_table_exists and state is None:
        return False

    checksums = _repository_checksums()
    if not _known_ledger_checksums_match(ledger, checksums):
        return False
    transition_checksum = checksums.get(TRANSITION_MARKER)
    normal_transition = ledger.get(TRANSITION_MARKER) == transition_checksum

    reconciled = False
    if state is not None:
        mode, checkpoint, _baseline, final_fingerprint, stored_checksums, marker_checksum = state
        if mode != "preledger_reconciled" or checkpoint != APPROVED_CHECKPOINT:
            return False
        if checkpoint not in checksums:
            return False
        if not _known_required_migrations_present(ledger, checksums, checkpoint):
            return False
        if any(checksums.get(version) != checksum for version, checksum in dict(stored_checksums).items()):
            return False
        if ledger.get(APPROVED_MARKER) != marker_checksum:
            return False
        checkpoint_position = tuple(sorted(checksums)).index(checkpoint)
        for version, checksum in ledger.items():
            if version == APPROVED_MARKER:
                continue
            if version not in checksums:
                continue
            if tuple(sorted(checksums)).index(version) <= checkpoint_position:
                return False
        if schema_fingerprint(conn) != final_fingerprint:
            return False
        reconciled = True
    elif APPROVED_MARKER in ledger:
        return False

    if state is None and not _known_required_migrations_present(ledger, checksums):
        return False

    if not (normal_transition or reconciled):
        return False

    try:
        _verify_current_schema(conn)
    except Exception:
        return False
    return True
