# NamVibe Engineering Instructions

## Product

- Product: NamVibe
- Domain: namvibe.com
- Repository path: `/Users/admin/Desktop/DatingApp`
- Branch: `main`
- Framework: Flask
- Database: Neon PostgreSQL
- Authentication and storage: Supabase
- Runtime: Gunicorn
- Current profile media commit: `a91b31d`

## Current verified commits

- `a91b31d` — Phase 8: Secure Supabase media management
- `b04103d` — Phase 5–7: Complete profile system and 12-step onboarding
- `7d49a1e` — Owner, visitor and guest profile modes
- `e88c8c3` — Complete profile routes and services
- `2d11acf` — Production profile schema

## Working principles

Act autonomously as a hands-on senior software engineer.

For every feature:

1. Inspect the existing implementation first.
2. Preserve working functionality.
3. Implement the complete backend and frontend flow.
4. Use real configured services and database records.
5. Do not create fake users, fake activity, fake media or fake analytics.
6. Do not hardcode runtime member content.
7. Use meaningful empty states.
8. Apply database migrations safely and idempotently.
9. Restart Gunicorn after runtime changes.
10. Run automated and browser verification.
11. Inspect failures and continue fixing until healthy.
12. Commit only after tests pass.

Do not repeatedly ask the user to run ordinary commands or confirm routine engineering decisions.

## Secret handling

Never print, expose, commit or hardcode:

- `.env`
- `DATABASE_URL`
- Supabase service-role key
- Private API keys
- Session tokens
- Signed private-media URLs
- User verification documents

The Supabase service-role key is server-only.

Browser JavaScript may use only the configured Supabase anon/public key and only with restrictive Row Level Security and storage policies.

Before completing any feature, search generated HTML, JavaScript bundles, API output and logs for accidental secret exposure.

## Current profile system

The profile system includes:

- Owner profile
- Signed-in visitor profile
- Guest profile
- 12-step onboarding
- Full profile editing
- Privacy service
- Compatibility service
- AI service foundation
- 31–33 profile sections
- Supabase profile media management
- Albums
- Public and private media
- Profile and cover media
- Voice and video introductions
- Gallery media
- Media ordering
- Media deletion
- Media visibility
- Primary-media selection

## Phase 8 media rules

Media files must use server-generated paths:

- `profiles/<user_id>/avatar/`
- `profiles/<user_id>/cover/`
- `profiles/<user_id>/photos/`
- `profiles/<user_id>/videos/`
- `profiles/<user_id>/voice/`
- `profiles/<user_id>/stories/`
- `profiles/<user_id>/reels/`

Never trust a storage path supplied by the browser.

Every media action must enforce:

- Authentication
- CSRF where applicable
- Ownership
- MIME validation
- Extension validation
- File-size limits
- Privacy
- Moderation state
- Block relationships
- Database/storage consistency
- Audit logging

Private media must use short-lived signed URLs following server-side authorization.

## Immediate security audit

Before starting Phase 11, verify:

1. `SUPABASE_SERVICE_ROLE_KEY` never reaches browser code.
2. Page source contains no service-role key.
3. JavaScript responses contain no service-role key.
4. Upload configuration endpoints expose no privileged credential.
5. Client uploads use the anon key or server-issued scoped signed-upload capability.
6. Supabase Storage Row Level Security prevents cross-user writes.
7. Users cannot choose another member's storage path.
8. Upload confirmation verifies the object exists and belongs to the authenticated user.
9. A user cannot confirm another user's uploaded object.
10. Private bucket objects cannot be fetched using permanent public URLs.
11. Failed database confirmation removes orphaned test objects.
12. Deleted media is removed from both storage and PostgreSQL.

If any check fails, repair it before continuing.

## Next implementation sequence

### Phase 11 — Profile QR sharing

Build real QR sharing for canonical URLs:

`https://namvibe.com/profile/@<username>`

Requirements:

- No secrets or session data in QR codes
- Owner download and native sharing
- Public URL only
- Private and suspended profiles protected
- Username-change regeneration
- Accessible text alternative
- Server-side validation
- Mobile and desktop browser tests

### Phase 14 — Profile visual polish

After QR sharing:

- Sticky profile section navigation
- Premium responsive header
- Mobile action bar
- Media lightbox
- Voice player
- Video player
- Gallery pagination
- Compatibility visualizations
- Trust indicators
- Owner management panel
- Dark and light themes
- Reduced-motion support
- Accessible keyboard navigation
- Minimum 44-pixel touch targets
- No horizontal overflow

### Profile performance audit

After visual polish:

- Indexed username lookup
- Fast missing-profile response
- No N+1 queries
- Bounded initial queries
- Paginated galleries and activity
- Viewer-aware privacy-safe caching
- No authenticated data in shared caches
- Thumbnail and lazy-loading verification
- HTML-size measurement
- Browser request and transfer-size profiling

### Final profile release verification

Run:

- Python compilation
- Profile contract tests
- Profile mode tests
- Media tests
- Privacy tests
- Security tests
- Compatibility tests
- QR tests
- Browser tests on desktop, tablet and mobile
- Horizontal-overflow checks
- Console error scan
- Failed-network scan
- Static scan
- Secret scan
- `git diff --check`
- Gunicorn restart
- `/healthz` verification
- Public profile verification
- Owner profile verification
- Unknown profile verification
- Blocked-profile verification

## Git rules

Before every commit:

- Inspect `git status --short`
- Preserve unrelated changes
- Do not commit `.env`
- Do not commit uploaded media
- Do not commit screenshots
- Do not commit browser traces
- Do not commit logs
- Do not commit PID files
- Run `git diff --check`
- Run secret scans

Use focused commit messages.

## Definition of complete

A feature is not complete merely because its files exist.

It is complete only when:

- Database changes are applied
- Backend behavior works
- Frontend behavior works
- Security is enforced server-side
- Privacy is enforced server-side
- Desktop and mobile behavior is verified
- Tests pass
- Gunicorn is restarted
- Runtime health is verified
- No secrets are exposed
- Changes are committed
