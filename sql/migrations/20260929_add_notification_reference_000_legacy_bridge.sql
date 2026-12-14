-- Bridge legacy notification references before the UUID compatibility fields
-- are applied.  This migration is intentionally before
-- 20260929_add_notification_reference_compatibility.sql in lexical order.
--
-- Legacy deployments used TEXT reference_id values for numeric IDs and route
-- fragments.  Preserve those values exactly while establishing the new
-- UUID/bigint contract for future writes.

ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_id_legacy TEXT;

-- The unchanged compatibility migration indexes reference_type, while the
-- fresh-schema profile-photo migration adds it later in lexical order.
ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_type TEXT;

ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_id_value TEXT;

ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_id_kind VARCHAR(16);

DO $$
DECLARE
    reference_udt TEXT;
BEGIN
    SELECT udt_name
    INTO reference_udt
    FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'notifications'
      AND column_name = 'reference_id';

    IF reference_udt IS NULL THEN
        RAISE EXCEPTION 'notifications.reference_id is missing';
    END IF;

    IF reference_udt NOT IN ('text', 'uuid') THEN
        RAISE EXCEPTION 'unsupported notifications.reference_id type: %', reference_udt;
    END IF;

    -- A UUID-backed schema needs only normalized compatibility values.
    IF reference_udt = 'uuid' THEN
        UPDATE notifications
        SET reference_id_value = reference_id::text,
            reference_id_kind = 'uuid'
        WHERE reference_id IS NOT NULL
          AND reference_id_value IS NULL
          AND reference_id_kind IS NULL;
        RETURN;
    END IF;

    -- Legacy TEXT values are classified without casting arbitrary text to
    -- UUID.  Canonical UUIDs remain eligible for the UUID column; positive
    -- decimal integers become the generic bigint representation; everything
    -- else is preserved byte-for-byte in reference_id_legacy.
    UPDATE notifications
    SET reference_id_value = CASE
            WHEN reference_id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
                THEN reference_id
            WHEN reference_id ~ '^[0-9]+$'
                 AND reference_id::numeric > 0
                 AND reference_id::numeric <= 9223372036854775807
                THEN reference_id
            ELSE NULL
        END,
        reference_id_kind = CASE
            WHEN reference_id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
                THEN 'uuid'
            WHEN reference_id ~ '^[0-9]+$'
                 AND reference_id::numeric > 0
                 AND reference_id::numeric <= 9223372036854775807
                THEN 'bigint'
            ELSE NULL
        END,
        reference_id_legacy = CASE
            WHEN reference_id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
                THEN NULL
            WHEN reference_id ~ '^[0-9]+$'
                 AND reference_id::numeric > 0
                 AND reference_id::numeric <= 9223372036854775807
                THEN NULL
            ELSE reference_id
        END
    WHERE reference_id IS NOT NULL
      AND reference_id_value IS NULL
      AND reference_id_kind IS NULL
      AND reference_id_legacy IS NULL;

    -- Only canonical UUID text is allowed to survive in the UUID column.
    UPDATE notifications
    SET reference_id = NULL
    WHERE reference_id IS NOT NULL
      AND reference_id_kind IS DISTINCT FROM 'uuid';

    ALTER TABLE notifications
        ALTER COLUMN reference_id TYPE UUID
        USING reference_id::uuid;
END $$;
