# Phase 16B3R RBAC rebase matrix

Base: live production commit `0ffe78bfdd75a3c840fa024d47e9ebfc03dc9bff`.
The local object database no longer contains historical objects
`a1568e7b4e7079a6ac63cd3222b075416302cae2` or
`396c16cdad12e3b178f3769c4cb5bd9894b00439`, so native ancestry/diff commands
against those SHAs are unavailable. The deployed release directories were
reviewed as source artifacts; no historical commit was cherry-picked.

| Area | Live 0ffe78b | RBAC artifact | Rebase decision |
| --- | --- | --- | --- |
| `services/staff_authz_service.py` | absent | candidate | Ported and manually hardened with Owner capability override. |
| `services/admin_audit_service.py` | absent | candidate | Ported; safe field-limited append helper retained. |
| `api_routes/staff_admin_routes.py` | absent | candidate | Ported; Owner targets, self-promotion, escalation, and audit denials added. |
| `api_routes/admin_review_routes.py` | live Phase 11B routes | candidate authz variant | Kept live routes; replaced legacy session-role checks with capability checks. |
| `api_routes/advertising_routes.py` | live current routes | candidate authz variant | Kept live routes; changed only admin guard to `ads.manage`. |
| `api_routes/engagement_routes.py` | live current routes | candidate authz variant | Kept live routes; changed only admin guard to `engagement.manage`. |
| `app.py` | live registration/refund behavior | candidate registration | Added staff/ads/engagement blueprint registration; closed refund endpoint remains `403`. |
| `templates/admin/*` | no staff-control UI | candidate | Ported control center, staff page, and audit viewer; Owner badge/protection UI added. |
| `static/css/admin.css` | absent | candidate | Ported for the new admin UI. |
| `20260929_add_staff_rbac.sql` | retained/applied | same checksum | Unmodified; checksum remains `f93d9c...24a4e4`. |
| `scripts/bootstrap_staff.py` | absent | Super Admin bootstrap | Replaced with explicit TKchain-only Platform Owner bootstrap path. |
| `20260930_add_platform_owner.sql` | absent | new | Additive Owner marker, one-active-Owner index, append-only audit trigger. |
| candidate tests | absent in live | candidate | New transactional isolated Owner/RBAC suite added. |

No live homepage, registration, profile, messaging, Live, Reels, advertising,
engagement, safety, help, media, or privacy implementation was overwritten.
