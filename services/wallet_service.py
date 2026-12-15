from services import coin_registry as registry
import logging
import uuid
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

GIFT_CATALOG = [
    {"id": "rose",    "name": "Rose",    "price": 100,  "icon": "🌹", "animation": "float", "value": 100},
    {"id": "heart",   "name": "Heart",   "price": 200,  "icon": "❤️", "animation": "pulse", "value": 200},
    {"id": "coffee",  "name": "Coffee",  "price": 300,  "icon": "☕", "animation": "steam", "value": 300},
    {"id": "star",    "name": "Star",    "price": 500,  "icon": "⭐", "animation": "shine", "value": 500},
    {"id": "fire",    "name": "Fire",    "price": 800,  "icon": "🔥", "animation": "burn",  "value": 800},
    {"id": "diamond", "name": "Diamond", "price": 1000, "icon": "💎", "animation": "sparkle", "value": 1000},
    {"id": "trophy",  "name": "Trophy",  "price": 1500, "icon": "🏆", "animation": "rise",  "value": 1500},
    {"id": "crown",   "name": "Crown",   "price": 2500, "icon": "👑", "animation": "glow",  "value": 2500},
]

SUBSCRIPTION_PLANS = {
    "monthly":     {"name": "Premium Monthly",  "price": 999,  "currency": "usd", "duration_days": 30,  "level": "premium"},
    "annual":      {"name": "Premium Annual",   "price": 6999, "currency": "usd", "duration_days": 365, "level": "premium"},
    "creator_pro": {"name": "Creator Pro",      "price": 1999, "currency": "usd", "duration_days": 30,  "level": "creator_pro"},
}


def _ensure_wallet(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO wallet (user_id, coins, diamonds, version) VALUES (%s, 0, 0, 1) "
            "ON CONFLICT (user_id) DO NOTHING",
            (user_id,)
        )


def get_balance(conn, user_id):
    _ensure_wallet(conn, user_id)
    with conn.cursor() as cur:
        cur.execute("SELECT coins, diamonds, version FROM wallet WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            return {"coins": row[0] or 0, "diamonds": row[1] or 0, "version": row[2]}
    return {"coins": 0, "diamonds": 0, "version": 1}


def _update_balance(conn, user_id, delta_coins, description, ref_type=None, ref_id=None):
    _ensure_wallet(conn, user_id)
    with conn.cursor() as cur:
        cur.execute("SELECT coins, version FROM wallet WHERE user_id = %s FOR UPDATE", (user_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("Wallet not found")
        current_coins, version = row
        inventory = registry.inventory(conn,user_id,current_coins)
        new_coins = current_coins + delta_coins
        if new_coins < 0:
            raise ValueError("Insufficient balance")

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_coins, user_id, version)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")

        txn_type = "credit" if delta_coins > 0 else "debit"
        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id""",
            (user_id, txn_type, abs(delta_coins), current_coins, new_coins,
             ref_type, ref_id, description)
        )
        txn_id = cur.fetchone()
        key = txn_id[0]
        if delta_coins < 0:
            hold = ref_id if ref_type == "withdraw_hold" else f"debit:{key}"
            registry.take(conn,inventory,user_id,-delta_coins,hold=hold,only_gifts=ref_type=="withdraw_hold")
        elif ref_type == "withdraw_release":
            registry.release(conn,inventory,user_id,ref_id,delta_coins)
        else:
            registry.issue_credit(conn,user_id,delta_coins,key,ref_type,ref_id)
        return key


def credit_wallet(conn, user_id, amount, description="Credit", ref_type=None, ref_id=None):
    if amount <= 0:
        raise ValueError("Amount must be positive")
    return _update_balance(conn, user_id, amount, description, ref_type, ref_id)


def debit_wallet(conn, user_id, amount, description="Debit", ref_type=None, ref_id=None):
    if amount <= 0:
        raise ValueError("Amount must be positive")
    return _update_balance(conn, user_id, -amount, description, ref_type, ref_id)


def wallet_snapshot(conn, uid):
    """Use a consistent, read-only snapshot so totals match the first activity page."""
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    row = conn.execute("SELECT coins,diamonds,version FROM wallet WHERE user_id=%s",(uid,)).fetchone()
    coins, diamonds, version = row or (0,0,1)
    registry.inventory(conn, uid, coins)
    rows = get_transaction_history(conn,uid,21)
    return dict(balance=dict(coins=coins, diamonds=diamonds, version=version),
                transactions=rows[:20], more=len(rows)>20,
                subscription=get_active_subscription(conn,uid))


def _lock_pair(conn, sender, receiver):
    # The same lock order is used in both directions, including on first use.
    ordered = sorted([sender,receiver])
    for uid in ordered:
        _ensure_wallet(conn,uid)
    rows = conn.execute("""SELECT user_id,coins,version FROM wallet
        WHERE user_id=ANY(%s) ORDER BY user_id FOR UPDATE""",(ordered,)).fetchall()
    return {uid:(coins,version) for uid,coins,version in rows}



def transfer_between_users(conn, sender_id, receiver_id, amount, description="Transfer", *, request_id=None, category="transfer"):
    if sender_id == receiver_id:
        raise ValueError("Cannot transfer to yourself")
    if amount <= 0:
        raise ValueError("Amount must be positive")

    locked = _lock_pair(conn,sender_id,receiver_id)
    s_coins,s_ver = locked[sender_id]
    r_coins,r_ver = locked[receiver_id]
    if request_id:
        existing = conn.execute("""SELECT recipient,quantity,category,ref FROM wallet_movements
            WHERE sender=%s AND request_id=%s""",(sender_id,request_id)).fetchone()
        if existing:
            if existing[:3] != (receiver_id,amount,category):
                raise ValueError("Confirmation already used.")
            return dict(reference=existing[3],replayed=True)
    ref_id_str = str(uuid.uuid4())
    registry.move(conn,locked,sender_id,receiver_id,amount,category,request_id,ref_id_str)
    with conn.cursor() as cur:
        if s_coins < amount:
            raise ValueError("Insufficient balance")

        new_s = s_coins - amount
        new_r = r_coins + amount

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_s, sender_id, s_ver)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_r, receiver_id, r_ver)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")

        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description)
               VALUES (%s, 'debit', %s, %s, %s, 'transfer', %s, %s)
               RETURNING id""",
            (sender_id, amount, s_coins, new_s, ref_id_str, description)
        )
        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description)
               VALUES (%s, 'credit', %s, %s, %s, 'transfer', %s, %s)""",
            (receiver_id, amount, r_coins, new_r, ref_id_str, description)
        )
    return dict(reference=ref_id_str,replayed=False)


def get_gift_catalog():
    return list(GIFT_CATALOG)


def get_gift_by_id(gift_id):
    for g in GIFT_CATALOG:
        if g["id"] == gift_id:
            return dict(g)
    return None


def purchase_gift(conn, sender_id, receiver_id, gift_id, message=None, *, request_id=None):
    gift = get_gift_by_id(gift_id)
    if not gift:
        raise ValueError(f"Unknown gift: {gift_id}")
    if sender_id == receiver_id:
        raise ValueError("Cannot send a gift to yourself")
    price = gift["price"]

    locked = _lock_pair(conn,sender_id,receiver_id)
    s_coins,s_ver = locked[sender_id]
    r_coins,r_ver = locked[receiver_id]
    with conn.cursor() as cur:
        ref_id_str = str(uuid.uuid5(uuid.NAMESPACE_URL,f"namvibe:gift:{sender_id}:{request_id}")) if request_id else str(uuid.uuid4())
        if request_id:
            # Check only after acquiring the sender lock. A retry may follow a lost response.
            cur.execute("""SELECT t.amount,t.balance_before,t.balance_after,r.user_id,t.description
                    FROM wallet_transactions t LEFT JOIN wallet_transactions r
                    ON t.reference_id=r.reference_id AND r.reference_type='gift_received'
                    WHERE t.user_id=%s AND t.reference_id=%s AND t.reference_type='gift_sent'""",
                    (sender_id,ref_id_str))
            prior = cur.fetchone()
            if prior:
                if prior[3]!=receiver_id or prior[0]!=price or prior[4]!=f"Gift: {gift['name']}":
                    raise ValueError("This confirmation has already been used.")
                return dict(gift=gift,balance_before=prior[1],balance_after=prior[2],replayed=True)
        if s_coins < price:
            raise ValueError("Insufficient balance")

        registry.move(conn,locked,sender_id,receiver_id,price,"gift",uuid.UUID(ref_id_str),ref_id_str)
        new_s = s_coins - price
        new_r = r_coins + price

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_s, sender_id, s_ver)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_r, receiver_id, r_ver)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")


        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description)
               VALUES (%s, 'debit', %s, %s, %s, 'gift_sent', %s, %s)
               RETURNING id""",
            (sender_id, price, s_coins, new_s, ref_id_str, f"Gift: {gift['name']}")
        )
        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description)
               VALUES (%s, 'credit', %s, %s, %s, 'gift_received', %s, %s)""",
            (receiver_id, price, r_coins, new_r, ref_id_str, f"Gift: {gift['name']}")
        )

        cur.execute(
            """INSERT INTO gift_transactions
               (sender_id, receiver_id, gift_name, gift_price, message,
                sender_balance_before, sender_balance_after,
                receiver_balance_before, receiver_balance_after)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id""",
            (sender_id, receiver_id, gift["name"], price, message,
             s_coins, new_s, r_coins, new_r)
        )
        gift_txn_id = cur.fetchone()[0]

    try:
        with conn.transaction():
            from services.notification_service import create_notification
            with conn.cursor() as c:
                c.execute("SELECT username FROM users WHERE id = %s", (sender_id,))
                row = c.fetchone()
                uname = row[0] if row else "someone"
                c.execute("SELECT username FROM users WHERE id = %s", (receiver_id,))
                rrow = c.fetchone()
                runame = rrow[0] if rrow else "someone"
            create_notification(conn, receiver_id, "gift_received",
                                f"{uname} sent you {gift['icon']} {gift['name']}!",
                                message=message,
                                actor_id=sender_id,
                                reference_type="gift",
                                reference_id=str(gift_txn_id),
                                reference_kind="bigint",
                                link_url=f"/profile/@{uname}")
            create_notification(conn, sender_id, "gift_sent",
                                f"You sent {gift['icon']} {gift['name']} to {runame}",
                                actor_id=receiver_id,
                                reference_type="gift",
                                reference_id=str(gift_txn_id),
                                reference_kind="bigint",
                                link_url=f"/profile/@{runame}")
    except Exception as e:
        logger.debug("Gift notification failed: %s", e)

    return {"id": gift_txn_id, "gift": gift, "balance_before": s_coins, "balance_after": new_s}


def refund_transaction(conn, transaction_id, admin_user_id=None):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, type, amount, balance_before, balance_after, status, reference_type, reference_id "
            "FROM wallet_transactions WHERE id = %s FOR UPDATE",
            (transaction_id,)
        )
        txn = cur.fetchone()
        if not txn:
            raise ValueError("Transaction not found")
        txn_id, user_id, txn_type, amount, bal_before, bal_after, status, ref_type, ref_id = txn

        if status == "refunded":
            raise ValueError("Transaction already refunded")
        if txn_type == "refund":
            raise ValueError("Cannot refund a refund")
        if txn_type == "adjustment":
            raise ValueError("Cannot refund an adjustment")

        cur.execute("SELECT coins, version FROM wallet WHERE user_id = %s FOR UPDATE", (user_id,))
        w_row = cur.fetchone()
        if not w_row:
            raise ValueError("Wallet not found")
        coins, version = w_row

        if txn_type == "debit":
            delta = amount
        elif txn_type == "credit":
            delta = -amount
        else:
            raise ValueError(f"Unsupported transaction type: {txn_type}")

        if ref_type in ("gift_sent","gift_received","transfer","withdraw_hold","withdraw_release","wallet_topup"):
            raise ValueError("This operation requires reconciliation.")
        owned = registry.inventory(conn,user_id,coins)
        new_coins = coins + delta
        if new_coins < 0:
            raise ValueError("Insufficient balance for refund")

        cur.execute(
            "UPDATE wallet SET coins = %s, version = version + 1 WHERE user_id = %s AND version = %s",
            (new_coins, user_id, version)
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent wallet update detected; retry operation")

        if delta > 0:
            held = [r for r in owned if r[9]==f"debit:{txn_id}"]
            if sum(r[6]-r[5]+1 for r in held)!=delta:
                raise registry.InvalidCoins(user_id,"Missing debit serials")
            for row in held:
                conn.execute("DELETE FROM wallet_serials WHERE id=%s",(row[0],))
                registry.put(conn,*row[1:9],"")
        else:
            registry.take(conn,owned,user_id,-delta,hold=f"spent:{txn_id}")
        description = f"Refund of transaction #{txn_id} ({txn_type} {amount})"
        cur.execute(
            """INSERT INTO wallet_transactions
               (user_id, type, amount, balance_before, balance_after, reference_type, reference_id, description, status)
               VALUES (%s, 'refund', %s, %s, %s, 'refunded_txn', %s, %s, 'completed')
               RETURNING id""",
            (user_id, abs(delta), coins, new_coins, str(txn_id), description)
        )
        refund_txn_id = cur.fetchone()[0]

        cur.execute("UPDATE wallet_transactions SET status = 'refunded' WHERE id = %s", (txn_id,))
        if ref_type == "gift_sent" or ref_type == "gift_received":
            cur.execute(
                "UPDATE gift_transactions SET status = 'refunded' WHERE id = %s",
                (ref_id,)
            )
    return refund_txn_id


def get_transaction_history(conn, user_id, limit=50, offset=0, *, before=None):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT t.id,t.type,t.amount,t.balance_before,t.balance_after,
                      t.reference_type,t.reference_id,t.description,t.status,t.created_at,
                      CASE WHEN t.reference_type IN ('gift_sent','gift_received') THEN (
                        SELECT u.username FROM wallet_transactions peer
                        JOIN users u ON u.id=peer.user_id
                        WHERE peer.reference_id=t.reference_id AND peer.user_id<>t.user_id
                          AND peer.reference_type=CASE WHEN t.reference_type='gift_sent'
                                THEN 'gift_received' ELSE 'gift_sent' END
                        ORDER BY peer.id LIMIT 1) END AS counterpart
               FROM wallet_transactions t
               WHERE t.user_id = %s AND (%s::int IS NULL OR t.id < %s)
               ORDER BY t.id DESC LIMIT %s OFFSET %s""",
            (user_id, before, before, limit, offset)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_gift_transactions(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT gt.*, u.username AS sender_username, u2.username AS receiver_username
               FROM gift_transactions gt
               LEFT JOIN users u ON u.id = gt.sender_id
               LEFT JOIN users u2 ON u2.id = gt.receiver_id
               WHERE gt.sender_id = %s OR gt.receiver_id = %s
               ORDER BY gt.created_at DESC LIMIT %s OFFSET %s""",
            (user_id, user_id, limit, offset)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_plans():
    return {k: dict(v) for k, v in SUBSCRIPTION_PLANS.items()}


def get_plan(plan_type):
    return SUBSCRIPTION_PLANS.get(plan_type)


def create_subscription(conn, user_id, plan_type, provider="manual", provider_subscription_id=None):
    plan = get_plan(plan_type)
    if not plan:
        raise ValueError(f"Unknown plan: {plan_type}")

    if provider in ("stripe", "paypal"):
        if not provider_subscription_id:
            raise ValueError("Provider subscription ID required for external providers")

    now = datetime.now(timezone.utc)
    end_date = now + timedelta(days=plan["duration_days"])

    with conn.cursor() as cur:
        cur.execute(
            """UPDATE subscriptions SET status = 'cancelled', auto_renew = FALSE
               WHERE user_id = %s AND status = 'active'""",
            (user_id,)
        )
        cur.execute(
            """INSERT INTO subscriptions
               (user_id, plan_type, status, start_date, end_date, auto_renew,
                provider, provider_subscription_id, amount, currency)
               VALUES (%s, %s, 'active', %s, %s, %s, %s, %s, %s, %s)
               RETURNING id""",
            (user_id, plan_type, now, end_date, True,
             provider, provider_subscription_id, plan["price"], plan["currency"])
        )
        sub_id = cur.fetchone()[0]
        cur.execute(
            "UPDATE users SET premium = TRUE, membership_level = %s WHERE id = %s",
            (plan["level"], user_id)
        )

    try:
        from services.notification_service import create_notification
        create_notification(conn, user_id, "subscription_activated",
                            f"{plan['name']} subscription activated!",
                            reference_type="subscription",
                            reference_id=str(sub_id),
                            reference_kind="bigint",
                            link_url="/wallet")
    except Exception as e:
        logger.debug("Subscription notification failed: %s", e)

    return {"id": sub_id, "plan": plan["name"], "end_date": end_date.isoformat()}


def cancel_subscription(conn, user_id, *, manual_only=False):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, plan_type, end_date, provider FROM subscriptions "
            "WHERE user_id = %s AND status = 'active' ORDER BY id DESC LIMIT 1 FOR UPDATE",
            (user_id,)
        )
        sub = cur.fetchone()
        if not sub:
            raise ValueError("No active subscription found")

        sub_id, plan_type, end_date, provider = sub
        if manual_only and provider != "manual":
            raise ValueError("Manage this subscription through its original provider.")
        now = datetime.now(timezone.utc)
        cur.execute(
            "UPDATE subscriptions SET status = 'cancelled', cancelled_at = %s, auto_renew = FALSE, updated_at = %s WHERE id = %s",
            (now, now, sub_id)
        )
        cur.execute(
            "UPDATE users SET premium = FALSE, membership_level = 'free' WHERE id = %s",
            (user_id,)
        )
    return {"id": sub_id, "cancelled_at": now.isoformat(), "end_date": end_date.isoformat() if end_date else None}


def expire_subscriptions(conn):
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE subscriptions SET status = 'expired', auto_renew = FALSE, updated_at = %s
               WHERE status = 'active' AND end_date < %s
               RETURNING id, user_id""",
            (now, now)
        )
        expired = cur.fetchall()
        for sub_id, user_id in expired:
            cur.execute(
                "SELECT 1 FROM subscriptions WHERE user_id = %s AND status = 'active' LIMIT 1",
                (user_id,)
            )
            another_active = cur.fetchone()
            if not another_active:
                cur.execute(
                    "UPDATE users SET premium = FALSE, membership_level = 'free' WHERE id = %s",
                    (user_id,)
                )
            try:
                from services.notification_service import create_notification
                create_notification(conn, user_id, "subscription_expired",
                                    "Your subscription has expired. Renew to keep premium features.",
                                    reference_type="subscription",
                                    reference_id=str(sub_id),
                                    reference_kind="bigint",
                                    link_url="/wallet")
            except Exception as e:
                logger.debug("Expiry notification failed: %s", e)
    return len(expired)


def get_active_subscription(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, plan_type, status, start_date, end_date, auto_renew, provider, amount, currency
               FROM subscriptions
               WHERE user_id = %s AND status = 'active' AND (end_date IS NULL OR end_date>NOW())
               ORDER BY id DESC LIMIT 1""",
            (user_id,)
        )
        row = cur.fetchone()
        if row:
            cols = [c[0] for c in cur.description]
            return dict(zip(cols, row))
    return None


def get_subscription_history(conn, user_id, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, plan_type, status, start_date, end_date, cancelled_at, auto_renew, provider, amount, currency
               FROM subscriptions
               WHERE user_id = %s
               ORDER BY created_at DESC LIMIT %s OFFSET %s""",
            (user_id, limit, offset)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]
