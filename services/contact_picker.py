from flask import request

from services.authz_service import communication_access as member_access, basic_sql
from services.profile_service import is_account_active


def friend_contacts(conn, user_id):
    """Page through accepted friends available for private communication."""
    page = max(1, request.args.get("contacts_page", 1, type=int))
    if not member_access(conn, user_id)[0] or not is_account_active(conn, user_id):
        return [], page, False
    with conn.cursor() as cur:
        cur.execute(f"""
            SELECT u.id, u.username, u.first_name, u.last_name
              FROM friends f
              JOIN users u ON u.id = CASE WHEN f.user_one = %s THEN f.user_two ELSE f.user_one END
              LEFT JOIN profile_moderation m ON m.user_id = u.id
              LEFT JOIN profile_privacy p ON p.user_id = u.id
             WHERE (f.user_one = %s OR f.user_two = %s) AND u.id <> %s
               AND u.account_status NOT IN ('blocked','suspended','rejected','deactivated','inactive','deleted')
               AND (NOT EXISTS (SELECT FROM registration_account WHERE user_id=u.id)
                    OR {basic_sql('u')} OR (u.account_status='verified' AND (SELECT count(*) FROM registration_consent
                        WHERE user_id=u.id AND policy_key IN ('terms','privacy','safety','verification_disclosure'))>=4))
               AND (m.user_id IS NULL OR m.account_status IN ('active', 'under_review'))
               AND COALESCE(p.allow_messages, 'matches') <> 'nobody'
               AND NOT EXISTS (
                   SELECT 1 FROM profile_blocked b
                    WHERE (b.blocker_id = %s AND b.blocked_id = u.id)
                       OR (b.blocker_id = u.id AND b.blocked_id = %s))
             ORDER BY lower(u.username), u.id LIMIT 21 OFFSET %s
        """, (user_id,) * 6 + ((page - 1) * 20,))
        rows = cur.fetchall()
    return rows[:20], page, len(rows) > 20
