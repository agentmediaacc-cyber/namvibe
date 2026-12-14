-- Phase 16B: durable staff roles, capabilities, and append-only admin audit.
-- Additive only. Applied by the explicit migration runner; never at request time.

CREATE TABLE IF NOT EXISTS staff_roles (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    is_system   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS staff_capabilities (
    code        TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS staff_role_capabilities (
    role_code       TEXT NOT NULL REFERENCES staff_roles(code) ON DELETE CASCADE,
    capability_code TEXT NOT NULL REFERENCES staff_capabilities(code) ON DELETE CASCADE,
    PRIMARY KEY (role_code, capability_code)
);

CREATE TABLE IF NOT EXISTS staff_accounts (
    id          BIGSERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE RESTRICT,
    role_code   TEXT NOT NULL REFERENCES staff_roles(code) ON DELETE RESTRICT,
    status      TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'disabled')),
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_staff_accounts_status_role
    ON staff_accounts (status, role_code);

CREATE TABLE IF NOT EXISTS admin_audit_log (
    id              BIGSERIAL PRIMARY KEY,
    actor_staff_id  BIGINT REFERENCES staff_accounts(id) ON DELETE SET NULL,
    actor_user_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action          TEXT NOT NULL,
    target_type     TEXT NOT NULL,
    target_id       TEXT,
    previous_state  JSONB,
    new_state       JSONB,
    reason          TEXT,
    request_ip      INET,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_admin_audit_created
    ON admin_audit_log (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_admin_audit_actor
    ON admin_audit_log (actor_staff_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_admin_audit_target
    ON admin_audit_log (target_type, target_id, created_at DESC);

INSERT INTO staff_roles (code, name, description) VALUES
    ('super_admin', 'Super Admin', 'Full platform administration and staff security.'),
    ('admin', 'Admin', 'Broad operational administration without staff or finance control.'),
    ('moderator', 'Moderator', 'Reports, profile media, Reel, and content moderation.'),
    ('support', 'Support', 'Support queue and limited account-support context.'),
    ('content_manager', 'Content Manager', 'Advertising and Engagement content operations.'),
    ('finance', 'Finance', 'Reserved finance capability holder; finance operations are disabled in Phase 16B.')
ON CONFLICT (code) DO NOTHING;

INSERT INTO staff_capabilities (code, description) VALUES
    ('admin.access', 'Access the staff-aware administration area.'),
    ('staff.manage', 'Assign, change, disable, and reactivate staff accounts.'),
    ('users.view', 'View bounded administrative user context.'),
    ('users.moderate', 'Perform future account moderation actions.'),
    ('registrations.review', 'Review and decide registration approvals.'),
    ('reports.review', 'Review and resolve moderation reports.'),
    ('media.moderate', 'Review and moderate profile media.'),
    ('reels.moderate', 'Review and moderate Reels.'),
    ('support.manage', 'Review and update support requests.'),
    ('ads.manage', 'Manage advertising campaigns.'),
    ('engagement.manage', 'Manage Engagement/Games content.'),
    ('audit.view', 'View sanitized administrator audit history.'),
    ('finance.view', 'Reserved finance read access; not exposed in Phase 16B.'),
    ('finance.request', 'Reserved finance request access; not exposed in Phase 16B.'),
    ('finance.approve', 'Reserved finance approval access; not exposed in Phase 16B.')
ON CONFLICT (code) DO NOTHING;

INSERT INTO staff_role_capabilities (role_code, capability_code)
SELECT 'super_admin', code FROM staff_capabilities
ON CONFLICT DO NOTHING;

INSERT INTO staff_role_capabilities (role_code, capability_code) VALUES
    ('admin', 'admin.access'),
    ('moderator', 'admin.access'),
    ('support', 'admin.access'),
    ('content_manager', 'admin.access'),
    ('finance', 'admin.access'),
    ('admin', 'users.view'),
    ('admin', 'users.moderate'),
    ('admin', 'registrations.review'),
    ('admin', 'reports.review'),
    ('admin', 'media.moderate'),
    ('admin', 'reels.moderate'),
    ('admin', 'support.manage'),
    ('admin', 'ads.manage'),
    ('admin', 'engagement.manage'),
    ('admin', 'audit.view'),
    ('moderator', 'reports.review'),
    ('moderator', 'media.moderate'),
    ('moderator', 'reels.moderate'),
    ('support', 'users.view'),
    ('support', 'support.manage'),
    ('content_manager', 'ads.manage'),
    ('content_manager', 'engagement.manage'),
    ('finance', 'finance.view'),
    ('finance', 'finance.request'),
    ('finance', 'finance.approve')
ON CONFLICT DO NOTHING;
