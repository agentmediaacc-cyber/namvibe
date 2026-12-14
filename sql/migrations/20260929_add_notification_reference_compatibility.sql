-- Additive compatibility fields for polymorphic notification references.
-- reference_id remains UUID during the compatibility transition.
ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_id_value TEXT;

ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS reference_id_kind VARCHAR(16);

-- Preserve already-recorded UUID references in the generic representation.
UPDATE notifications
SET reference_id_value = reference_id::text,
    reference_id_kind = 'uuid'
WHERE reference_id IS NOT NULL
  AND (reference_id_value IS NULL OR reference_id_kind IS NULL);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'notifications_reference_kind_check'
    ) THEN
        ALTER TABLE notifications
            ADD CONSTRAINT notifications_reference_kind_check
            CHECK (
                reference_id_kind IS NULL
                OR (
                    reference_id_kind = 'uuid'
                    AND reference_id IS NOT NULL
                    AND reference_id_value IS NOT NULL
                )
                OR (
                    reference_id_kind = 'bigint'
                    AND reference_id IS NULL
                    AND reference_id_value IS NOT NULL
                )
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_notifications_reference_value
    ON notifications (reference_type, reference_id_value)
    WHERE reference_id_value IS NOT NULL;
