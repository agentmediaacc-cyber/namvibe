"""Cross-checks for externally settled receipts and shared payout destinations."""
import hashlib
import hmac
import re
from services.wallet_vault import derive


def receipt_digest(db, raw):
    if not re.fullmatch(r"[a-zA-Z0-9 ./_-]{4,80}",raw):
        raise ValueError("Enter the transaction ID from the payment provider.")
    value = re.sub("[^A-Z0-9]", "", raw.upper())
    if len(value)<4 or re.fullmatch("[DW][A-F0-9]{16}", value):
        raise ValueError("Use the provider transaction ID. A NamVibe reference cannot confirm payment.")
    digest = hashlib.sha256(value.encode()).hexdigest()
    # Serialize both directions, including concurrent actions from separate owner tabs.
    db.execute("SELECT pg_advisory_xact_lock(%s::bigint)",(int(digest[:15],16),))
    if db.execute("""SELECT 1 FROM wallet_topups WHERE receipt_hash=%s
                     UNION ALL SELECT 1 FROM wallet_requests WHERE payout_hash=%s LIMIT 1""",
                  (digest,digest)).fetchone():
        raise ValueError("That transaction ID is already recorded. Check your provider history before proceeding.")
    return digest


def destination_key(data):
    if "phone" in data:
        identifier = "mobile:"+data["phone"]
    else:
        # Match across spelling variants of a bank name and alternate branch labels.
        identifier = "account:"+data["account"].lstrip("0")
    return hmac.digest(derive("payout-match-v1"),identifier.encode(),"sha256").hex()


def linked(db, uid, key):
    if not key:
        return []
    return [r[0] for r in db.execute("""SELECT ref FROM wallet_requests
        WHERE payout_key=%s AND user_id<>%s AND kind='withdraw' AND state<>'rejected'
        ORDER BY ref""",(key,uid)).fetchall()]


def review_destination(db, uid, key, ref, actor, form):
    if not key:
        raise ValueError("Missing payment destination check. Contact finance before sending funds.")
    db.execute("SELECT pg_advisory_xact_lock(%s::bigint)",(-int(key[:15],16),))
    matches = linked(db,uid,key)
    if not matches:
        return
    if form.get("reviewed_destination")!="yes" or form.getlist("matched_ref")!=matches:
        raise ValueError("This destination matches another member. Reload and verify ownership independently before payout.")
    db.execute("""INSERT INTO wallet_risk_reviews(ref,reviewer,matched_refs) VALUES(%s,%s,%s)
                ON CONFLICT(ref) DO UPDATE SET reviewer=excluded.reviewer,matched_refs=excluded.matched_refs,checked_at=now()""",
               (ref,actor,matches))
