"""Vault sessions, encrypted payment details and gift-only redemption."""
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app, session

from api_routes.identity_routes import identity_status
from services.authz_service import resolve_user_state
from services.password_service import hash_password, verify_password
from services.profile_service import is_account_active


def verified(db, uid):
    return (resolve_user_state(db, uid)["allowed"] and is_account_active(db, uid)
            and identity_status(db, uid) == "approved")


def derive(label):
    key = current_app.config.get("WALLET_MASTER_KEY") or os.environ.get("NAMVIBE_WALLET_MASTER_KEY")
    if not key and current_app.testing:
        key = current_app.secret_key
    if not key:
        key = (Path.home()/".namvibe"/"wallet.key").read_text().strip()
    if not key or len(key) < 32:
        raise RuntimeError("Missing wallet key")
    return hmac.digest(key.encode(), label.encode(), "sha256")


def seal(ref, data):
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(derive("details")).encrypt(nonce, json.dumps(data).encode(), ref.encode())


def unseal(ref, blob):
    return json.loads(AESGCM(derive("details")).decrypt(blob[:12], blob[12:], ref.encode()))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def unlocked(db, uid):
    token = session.get("vault")
    return bool(token and db.execute("""SELECT 1 FROM wallet_vault WHERE user_id=%s
        AND token_hash=%s AND unlocked_until>now() AND (locked_until IS NULL OR locked_until<=now())""",
        (uid, digest(token))).fetchone())


def authenticate(db, uid, form, *, unlock=False):
    db.execute("INSERT INTO wallet_vault(user_id) VALUES(%s) ON CONFLICT DO NOTHING", (uid,))
    stored, blocked = db.execute("""SELECT pin_hash,locked_until>now() FROM wallet_vault
        WHERE user_id=%s FOR UPDATE""", (uid,)).fetchone()
    if blocked:
        return "Too many attempts. Wait 15 minutes before trying again."
    pin = form.get("pin", "")
    if not isinstance(pin, str) or not re.fullmatch("[0-9]{5}", pin):
        return "Enter your five-digit wallet PIN."
    candidate = derive(f"pin:{uid}:{pin}").hex()
    if not stored:
        if not unlock or pin != form.get("repeat") or len(set(pin)) == 1 or pin in ("12345", "54321"):
            return "Choose a less predictable PIN and enter it twice."
        pw = db.execute("SELECT password_hash FROM users WHERE id=%s", (uid,)).fetchone()[0]
        supplied = form.get("password", "")
        ok = bool(supplied and len(supplied.encode()) <= 72 and verify_password(supplied, pw))
        if ok:
            db.execute("UPDATE wallet_vault SET pin_hash=%s WHERE user_id=%s", (hash_password(candidate), uid))
    else:
        ok = verify_password(candidate, stored)
    if not ok:
        db.execute("""UPDATE wallet_vault SET failures=(failures+1)%%5,
            locked_until=CASE WHEN failures>=4 THEN now()+interval '15 minutes' END,
            token_hash=CASE WHEN failures<4 THEN token_hash END WHERE user_id=%s""", (uid,))
        return "Incorrect PIN or account password. Five failures lock the vault for 15 minutes."
    db.execute("UPDATE wallet_vault SET failures=0,locked_until=NULL WHERE user_id=%s", (uid,))
    if unlock:
        session["vault"] = secrets.token_urlsafe(32)
        db.execute("""UPDATE wallet_vault SET token_hash=%s,unlocked_until=now()+interval '10 minutes'
                      WHERE user_id=%s""", (digest(session["vault"]), uid))


def available(db, uid):
    # Spend non-gift coins first. Each historical balance caps remaining earnings,
    # so a later deposit cannot restore gifts already spent or held.
    row = db.execute("""WITH changes AS (
      SELECT id,balance_after,CASE
        WHEN type='credit' AND reference_type IN ('gift_received','live_gift','withdraw_release') THEN amount
        WHEN type='debit' AND reference_type='withdraw_hold' THEN -amount ELSE 0 END AS delta
      FROM wallet_transactions WHERE user_id=%s AND status='completed' AND currency='coins'
    ), running AS (
      SELECT *, sum(delta) OVER (ORDER BY id) AS earned FROM changes
    ) SELECT coalesce(sum(delta),0)+least(0,min(balance_after-earned)) FROM running""", (uid,)).fetchone()
    return max(0, int(row[0]))
