-- Phase 17: additive Owner operations tables. No production data is assigned here.
CREATE TABLE IF NOT EXISTS owner_work_orders (
    id BIGSERIAL PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 160),
    description TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
    category TEXT NOT NULL DEFAULT 'other' CHECK (category IN ('moderation','support','finance','advertising','content','verification','technical','other')),
    assigned_staff_id BIGINT REFERENCES staff_accounts(id) ON DELETE SET NULL,
    due_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','assigned','in_progress','waiting','completed','cancelled')),
    created_by_staff_id BIGINT NOT NULL REFERENCES staff_accounts(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_owner_work_orders_assigned_status ON owner_work_orders (assigned_staff_id, status, due_at);
CREATE INDEX IF NOT EXISTS idx_owner_work_orders_status_updated ON owner_work_orders (status, updated_at DESC);

CREATE TABLE IF NOT EXISTS owner_system_settings (
    setting_key TEXT PRIMARY KEY CHECK (length(btrim(setting_key)) BETWEEN 1 AND 120),
    value_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_public BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by_staff_id BIGINT REFERENCES staff_accounts(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
