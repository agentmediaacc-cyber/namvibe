"""Server-only serial ranges. All mutations run under wallet locks in the caller's transaction."""
import hmac
import json
import secrets
import uuid

from psycopg.types.json import Jsonb
from services.wallet_vault import derive


class InvalidCoins(Exception):
    def __init__(self, uid, reason):
        self.uid, self.reason = uid, reason
        super().__init__("Wallet paused for finance review.")


def sign(values):
    return hmac.digest(derive("coin-ownership-v1"), json.dumps(values, separators=(",",":")).encode(), "sha256").hex()


def put(db, issue, code, origin, quantity, first, last, uid, earned, reserved):
    sig = sign([issue, code, origin, quantity, first, last, uid, earned, reserved])
    db.execute("""INSERT INTO wallet_serials(issue,first_no,last_no,holder,earned,reserved,signature)
                  VALUES(%s,%s,%s,%s,%s,%s,%s)""", (issue, first, last, uid, earned, reserved, sig))


def inventory(db, uid, coins, *, frozen=True):
    if frozen and db.execute("SELECT 1 FROM wallet_incidents WHERE holder=%s AND cleared_at IS NULL", (uid,)).fetchone():
        raise InvalidCoins(uid, "Existing finance hold")
    rows = db.execute("""SELECT s.id,i.id,i.code,i.origin,i.quantity,s.first_no,s.last_no,
                          s.holder,s.earned,s.reserved,s.signature
                          FROM wallet_serials s JOIN wallet_issues i ON i.id=s.issue
                          WHERE s.holder=%s AND s.reserved NOT LIKE 'spent:%%'
                          ORDER BY s.earned,s.issue,s.first_no""", (uid,)).fetchall()
    total = 0
    for row in rows:
        if not hmac.compare_digest(sign(row[1:-1]), row[-1]) or row[6] > row[4]:
            raise InvalidCoins(uid, "Invalid serial signature")
        if not row[9]:
            total += row[6]-row[5]+1
    if total != coins:
        raise InvalidCoins(uid, "Balance does not match signed coins")
    return rows


def checked(db, uid, *, frozen=True):
    row = db.execute("SELECT coins FROM wallet WHERE user_id=%s FOR UPDATE", (uid,)).fetchone()
    return inventory(db, uid, row[0] if row else 0, frozen=frozen)


def earnings(db, uid):
    return sum(r[6]-r[5]+1 for r in checked(db,uid) if r[8] and not r[9])


def issue_credit(db, uid, amount, txn, kind, ref):
    if kind == "live_reward":
        claim = db.execute("""UPDATE live_host_conversions SET wallet_tx=%s
            WHERE id=%s AND host_id=%s AND wallet_tx IS NULL AND points=%s
            RETURNING id""",(txn,ref,uid,amount*4)).fetchone()
        if not claim or amount != 40:
            raise InvalidCoins(uid, "Unrecognized reward conversion")
        return mint(db, uid, amount, txn, earned=True)
    if kind != "wallet_topup" or not db.execute("""SELECT 1 FROM wallet_topups
        WHERE id=%s AND user_id=%s AND coins=%s AND status='pending' FOR UPDATE""",
        (ref,uid,amount)).fetchone():
        raise InvalidCoins(uid, "Unrecognized issuance source")
    mint(db, uid, amount, txn)


def mint(db, uid, amount, txn, earned=False):
    code = secrets.token_hex(16).upper()
    issue = db.execute("""INSERT INTO wallet_issues(code,origin,quantity) VALUES(%s,%s,%s) RETURNING id""",
                       (code,txn,amount)).fetchone()[0]
    put(db, issue, code, txn, amount, 1, amount, uid, earned, "")


def take(db, rows, uid, amount, *, recipient=None, gift=False, hold="", only_gifts=False):
    parts = []
    # Keep coins that return to the original depositor spendable but never cashable.
    own = set()
    if gift and recipient:
        own = {r[0] for r in db.execute("SELECT id FROM wallet_transactions WHERE user_id=%s AND id=ANY(%s)",
                                      (recipient,[r[3] for r in rows])).fetchall()}
        rows = sorted(rows, key=lambda row: (row[8],row[3] in own))
    for serial, issue, code, origin, qty, first, last, holder, earned, reserved, sig in rows:
        if reserved or (only_gifts and not earned):
            continue
        end = min(first+amount-1,last)
        db.execute("DELETE FROM wallet_serials WHERE id=%s", (serial,))
        if end < last:
            put(db,issue,code,origin,qty,end+1,last,uid,earned,"")
        put(db,issue,code,origin,qty,first,end,recipient or uid,(gift and origin not in own) if recipient else earned,hold)
        parts.append(f"{code}/{first}-{end}")
        amount -= end-first+1
        if not amount:
            return parts
    raise InvalidCoins(uid, "Missing eligible serials")


def check_hold(rows, uid, ref, amount):
    held = [r for r in rows if r[9] == ref and r[8]]
    if sum(r[6]-r[5]+1 for r in held) != amount:
        raise InvalidCoins(uid, "Invalid withdrawal reservation")
    return held


def release(db, rows, uid, ref, amount, *, spent=False):
    for serial, issue, code, origin, qty, first, last, holder, earned, reserved, sig in check_hold(rows,uid,ref,amount):
        db.execute("DELETE FROM wallet_serials WHERE id=%s", (serial,))
        put(db,issue,code,origin,qty,first,last,uid,True,"spent:"+ref if spent else "")


def move(db, locked, sender, receiver, amount, category, request_id, ref):
    rows = inventory(db, sender, locked[sender][0])
    inventory(db, receiver, locked[receiver][0])
    if amount > locked[sender][0]:
        raise ValueError("Insufficient balance")
    parts = take(db,rows,sender,amount,recipient=receiver,gift=category!="transfer")
    db.execute("""INSERT INTO wallet_movements(ref,sender,recipient,quantity,category,request_id,codes)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""", (ref,sender,receiver,amount,category,request_id or uuid.uuid4(),Jsonb(parts)))
