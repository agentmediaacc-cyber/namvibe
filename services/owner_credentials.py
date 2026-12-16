"""Credential changes for an existing owner. Never create or promote staff here."""
import hmac
import re
from services.admin_audit_service import write_event
from services.password_service import hash_password


def credential_tag(secret, password_hash):
    return hmac.digest(secret.encode(), ("owner-session:" + password_hash).encode(), "sha256").hex()


def check_password(value, repeat):
    if len(value.strip()) < 12 or len(value.encode()) > 72:
        raise ValueError("Choose at least 12 characters with a maximum of 72 UTF-8 bytes.")
    if value != repeat:
        raise ValueError("The new passwords do not match.")


def update_owner(conn, uid, expected, address, password, repeat):
    address = address.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}@namvibe\.com", address):
        raise ValueError("Enter your @namvibe.com staff address.")
    check_password(password, repeat)
    encoded = hash_password(password)
    with conn.transaction():
        row = conn.execute("""SELECT s.id,u.email,u.password_hash FROM users u
            JOIN staff_accounts s ON s.user_id=u.id
            WHERE u.id=%s AND s.status='active' AND s.is_platform_owner
            FOR UPDATE OF u,s""", (uid,)).fetchone()
        if not row or not hmac.compare_digest(row[2], expected):
            raise ValueError("Owner credentials changed. Start again.")
        if conn.execute("SELECT 1 FROM users WHERE lower(trim(email))=%s AND id<>%s",
                        (address, uid)).fetchone():
            raise ValueError("This address is already assigned. No changes saved.")
        conn.execute("UPDATE users SET email=%s,password_hash=%s WHERE id=%s", (address, encoded, uid))
        if row[1] != address:
            conn.execute("""UPDATE registration_account SET email_verified=false,
                email_verified_at=NULL,email_verification_state='deferred' WHERE user_id=%s""", (uid,))
        conn.execute("""UPDATE verification_attempt SET status='expired'
            WHERE user_id=%s AND channel='email' AND status='pending'""", (uid,))
        conn.execute("UPDATE profile_sessions SET is_active=false WHERE user_id=%s", (uid,))
        conn.execute("UPDATE wallet_vault SET token_hash=NULL WHERE user_id=%s", (uid,))
        write_event(conn, actor_user_id=uid, actor_staff_id=row[0],
                    action="owner.credentials_updated", target_type="user", target_id=uid,
                    new_state={"email_changed": row[1] != address})
