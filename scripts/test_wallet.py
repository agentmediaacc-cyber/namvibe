"""
NamVibe Wallet & Monetization Tests
Tests ledger integrity, balance correctness, rollback, concurrent transfers,
gift sending, subscription activation, and refunds.
"""
import os, sys, pytest, uuid

_RUN = uuid.uuid4().hex[:8]
from conftest import _ensure_test_user

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5001")


class TestWalletService:
    """Tests the wallet service functions directly via app context."""

    def _get_user(self, username="wallettest"):
        uid = None
        from app import app
        with app.app_context():
            uid = _ensure_test_user(username + _RUN)
        if not uid:
            pytest.skip(f"Could not resolve user {username}")
        return uid

    def _get_pair(self):
        from app import app
        with app.app_context():
            a = _ensure_test_user("wallettest_a" + _RUN)
            b = _ensure_test_user("wallettest_b" + _RUN)
        if not a or not b:
            pytest.skip("Could not resolve test users")
        return a, b

    def test_get_balance_creates_wallet(self):
        """get_balance should auto-create a wallet row."""
        from app import app, _db
        from services.wallet_service import get_balance
        uid = self._get_user("wbal1")
        with _db() as conn:
            bal = get_balance(conn, uid)
        assert bal["coins"] == 0
        assert bal["diamonds"] == 0
        assert bal["version"] >= 1

    def test_credit_wallet(self):
        """Crediting a wallet increases balance."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet
        uid = self._get_user("wbal2")
        with _db() as conn:
            before = get_balance(conn, uid)["coins"]
            credit_wallet(conn, uid, 500, "Test credit")
            bal = get_balance(conn, uid)
        assert bal["coins"] == before + 500

    def test_debit_wallet(self):
        """Debiting a wallet decreases balance."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, debit_wallet
        uid = self._get_user("wbal3")
        with _db() as conn:
            credit_wallet(conn, uid, 1000, "Initial")
            before = get_balance(conn, uid)["coins"]
            debit_wallet(conn, uid, 300, "Test debit")
            bal = get_balance(conn, uid)
        assert bal["coins"] == before - 300

    def test_insufficient_balance(self):
        """Debiting more than balance raises ValueError."""
        from app import app, _db
        from services.wallet_service import debit_wallet
        uid = self._get_user("wbal4")
        with _db() as conn:
            with pytest.raises(ValueError, match="Insufficient balance"):
                debit_wallet(conn, uid, 999999, "Overdraft")

    def test_negative_amount_raises(self):
        """Credit/debit with negative/zero amount raises ValueError."""
        from app import app, _db
        from services.wallet_service import credit_wallet, debit_wallet
        uid = self._get_user("wbal5")
        with _db() as conn:
            with pytest.raises(ValueError):
                credit_wallet(conn, uid, 0, "Zero")
            with pytest.raises(ValueError):
                credit_wallet(conn, uid, -1, "Negative")
            with pytest.raises(ValueError):
                debit_wallet(conn, uid, 0, "Zero")
            with pytest.raises(ValueError):
                debit_wallet(conn, uid, -1, "Negative")

    def test_transfer_between_users(self):
        """Transfer moves coins from sender to receiver."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, transfer_between_users
        a, b = self._get_pair()
        with _db() as conn:
            before_a = get_balance(conn, a)["coins"]
            before_b = get_balance(conn, b)["coins"]
            credit_wallet(conn, a, 1000, "Fund A")
            credit_wallet(conn, b, 500, "Fund B")
            after_fund_a = get_balance(conn, a)["coins"]
            after_fund_b = get_balance(conn, b)["coins"]
            transfer_between_users(conn, a, b, 400, "Test transfer")
            bal_a = get_balance(conn, a)
            bal_b = get_balance(conn, b)
        assert bal_a["coins"] == after_fund_a - 400
        assert bal_b["coins"] == after_fund_b + 400

    def test_self_transfer_raises(self):
        """Transfer to self raises ValueError."""
        from app import app, _db
        from services.wallet_service import transfer_between_users
        uid = self._get_user("wbal6")
        with _db() as conn:
            with pytest.raises(ValueError, match="Cannot transfer to yourself"):
                transfer_between_users(conn, uid, uid, 100)

    def test_transaction_history(self):
        """Transaction history returns all wallet transactions."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, debit_wallet, get_transaction_history
        uid = self._get_user("wbal7")
        with _db() as conn:
            before = len(get_transaction_history(conn, uid, limit=100))
            credit_wallet(conn, uid, 200, "Credit 1")
            credit_wallet(conn, uid, 300, "Credit 2")
            debit_wallet(conn, uid, 100, "Debit 1")
            history = get_transaction_history(conn, uid, limit=10)
        assert len(history) >= before + 3
        types = [h["type"] for h in history[:before + 3]]
        assert "debit" in types

    def test_ledger_integrity(self):
        """Balance must equal sum of all ledger entries."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, debit_wallet
        from services.wallet_service import get_transaction_history
        uid = self._get_user("wbal8_fresh")
        with _db() as conn:
            credit_wallet(conn, uid, 1000, "Ledger test")
            debit_wallet(conn, uid, 200, "Ledger debit")
            credit_wallet(conn, uid, 500, "Ledger credit 2")
            bal = get_balance(conn, uid)
            history = get_transaction_history(conn, uid, limit=50)
        net = 0
        for txn in history:
            if txn["type"] == "credit":
                net += txn["amount"]
            elif txn["type"] == "debit":
                net -= txn["amount"]
            elif txn["type"] == "refund":
                # refund of a debit adds, refund of a credit subtracts
                if txn.get("description") and "debit" in txn["description"]:
                    net += txn["amount"]
                elif txn.get("description") and "credit" in txn["description"]:
                    net -= txn["amount"]
        assert bal["coins"] == net, f"Balance {bal['coins']} != ledger net {net}"

    def test_rollback_on_error(self):
        """If an operation fails mid-transaction, state should be unchanged."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet
        uid = self._get_user("wbal9")
        with _db() as conn:
            credit_wallet(conn, uid, 500, "Before rollback test")
            bal_before = get_balance(conn, uid)["coins"]
            try:
                with conn.transaction():
                    credit_wallet(conn, uid, 200, "Mid-txn credit")
                    raise RuntimeError("Simulated failure")
            except RuntimeError:
                pass
            bal_after = get_balance(conn, uid)["coins"]
        assert bal_after == bal_before, f"Balance changed from {bal_before} to {bal_after} after rollback"

    def test_gift_catalog(self):
        """Gift catalog returns all 8 gifts."""
        from services.wallet_service import get_gift_catalog, get_gift_by_id
        catalog = get_gift_catalog()
        assert len(catalog) == 8
        rose = get_gift_by_id("rose")
        assert rose is not None
        assert rose["price"] == 100
        assert get_gift_by_id("nonexistent") is None

    def test_purchase_gift(self):
        """Sending a gift transfers coins and creates records."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, purchase_gift, get_gift_transactions
        a = self._get_user("w_gift_a")
        b = self._get_user("w_gift_b")
        with _db() as conn:
            credit_wallet(conn, a, 2000, "Fund for gift")
            before_a = get_balance(conn, a)["coins"]
            before_b = get_balance(conn, b)["coins"]
            result = purchase_gift(conn, a, b, "rose", message="Be mine!")
            bal_a = get_balance(conn, a)
            bal_b = get_balance(conn, b)
        assert result["gift"]["name"] == "Rose"
        assert bal_a["coins"] == before_a - 100
        assert bal_b["coins"] == before_b + 100
        assert result["balance_before"] == before_a
        assert result["balance_after"] == before_a - 100

    def test_gift_insufficient_balance(self):
        """Sending a gift without enough coins raises ValueError."""
        from app import app, _db
        from services.wallet_service import purchase_gift
        a = self._get_user("w_gift_c")
        b = self._get_user("w_gift_d")
        with _db() as conn:
            with pytest.raises(ValueError, match="Insufficient balance"):
                purchase_gift(conn, a, b, "crown")

    def test_gift_self_send_raises(self):
        """Sending a gift to yourself raises ValueError."""
        from app import app, _db
        from services.wallet_service import credit_wallet, purchase_gift
        uid = self._get_user("wbal10")
        with _db() as conn:
            credit_wallet(conn, uid, 5000, "Fund")
            with pytest.raises(ValueError, match="Cannot send a gift to yourself"):
                purchase_gift(conn, uid, uid, "heart")

    def test_create_subscription(self):
        """Creating a subscription sets premium=True."""
        from app import app, _db
        from services.wallet_service import create_subscription, get_active_subscription
        uid = self._get_user("wsub1")
        with _db() as conn:
            sub = create_subscription(conn, uid, "monthly")
            active = get_active_subscription(conn, uid)
        assert sub["plan"] == "Premium Monthly"
        assert active is not None
        assert active["plan_type"] == "monthly"
        assert active["status"] == "active"

    def test_cancel_subscription(self):
        """Cancelling a subscription sets premium=False."""
        from app import app, _db
        from services.wallet_service import create_subscription, cancel_subscription, get_active_subscription
        uid = self._get_user("wsub2")
        with _db() as conn:
            create_subscription(conn, uid, "annual")
            cancel_subscription(conn, uid)
            active = get_active_subscription(conn, uid)
        assert active is None, "Should have no active subscription after cancel"

    def test_expire_subscriptions(self):
        """Expired subscriptions should be detected and cleared."""
        from app import app, _db
        from services.wallet_service import create_subscription, expire_subscriptions, get_active_subscription, get_subscription_history
        from datetime import datetime, timezone, timedelta
        uid = self._get_user("wsub3")
        with _db() as conn:
            create_subscription(conn, uid, "monthly")
            with conn.cursor() as cur:
                past = datetime.now(timezone.utc) - timedelta(days=31)
                cur.execute(
                    "UPDATE subscriptions SET end_date = %s WHERE user_id = %s AND status = 'active'",
                    (past, uid)
                )
            expired = expire_subscriptions(conn)
            assert expired >= 1, f"Expected >=1 expired, got {expired}"
            active = get_active_subscription(conn, uid)
            assert active is None

    def test_refund_debit(self):
        """Refunding a debit restores the debited amount."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, debit_wallet, refund_transaction
        uid = self._get_user("wref1_fresh")
        with _db() as conn:
            credit_wallet(conn, uid, 1000, "Fund")
            before_debit = get_balance(conn, uid)["coins"]
            txn_id = debit_wallet(conn, uid, 300, "To be refunded")
            after_debit = get_balance(conn, uid)["coins"]
            refund_transaction(conn, txn_id)
            after_refund = get_balance(conn, uid)["coins"]
        assert after_debit == before_debit - 300
        assert after_refund == before_debit

    def test_refund_credit(self):
        """Refunding a credit reverses the credit."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, refund_transaction
        uid = self._get_user("wref2_fresh")
        with _db() as conn:
            before = get_balance(conn, uid)["coins"]
            txn_id = credit_wallet(conn, uid, 500, "To be refunded")
            after_credit = get_balance(conn, uid)["coins"]
            refund_transaction(conn, txn_id)
            after_refund = get_balance(conn, uid)["coins"]
        assert after_credit == before + 500
        assert after_refund == before

    def test_refund_already_refunded_raises(self):
        """Refunding an already refunded transaction raises ValueError."""
        from app import app, _db
        from services.wallet_service import credit_wallet, refund_transaction
        uid = self._get_user("wref3_fresh")
        with _db() as conn:
            txn_id = credit_wallet(conn, uid, 100, "Double refund test")
            refund_transaction(conn, txn_id)
            with pytest.raises(ValueError, match="already refunded"):
                refund_transaction(conn, txn_id)

    def test_concurrent_transfers(self):
        """Simulate sequential transfers with correct final balance."""
        from app import app, _db
        from services.wallet_service import get_balance, credit_wallet, transfer_between_users
        a = self._get_user("wcon_a")
        b = self._get_user("wcon_b")
        uid_c = self._get_user("wcon_c")
        with _db() as conn:
            credit_wallet(conn, a, 2000, "Seed A")
            credit_wallet(conn, b, 1000, "Seed B")
            credit_wallet(conn, uid_c, 500, "Seed C")
            transfer_between_users(conn, a, b, 500, "A->B")
            transfer_between_users(conn, b, uid_c, 300, "B->C")
            transfer_between_users(conn, uid_c, a, 100, "C->A")
            bal_a = get_balance(conn, a)
            bal_b = get_balance(conn, b)
            bal_c = get_balance(conn, uid_c)
        # seed amounts: A=2000, B=1000, C=500
        # A: 2000 -500 +100 = 1600
        # B: 1000 +500 -300 = 1200
        # C: 500 +300 -100 = 700
        assert bal_a["coins"] == 1600, f"A: {bal_a['coins']}"
        assert bal_b["coins"] == 1200, f"B: {bal_b['coins']}"
        assert bal_c["coins"] == 700, f"C: {bal_c['coins']}"

    def test_subscription_plans_api(self):
        """Subscription plans dict has correct plans."""
        from services.wallet_service import get_plans, get_plan
        plans = get_plans()
        assert "monthly" in plans
        assert "annual" in plans
        assert "creator_pro" in plans
        assert plans["monthly"]["price"] == 999
        assert plans["annual"]["price"] == 6999
        assert plans["creator_pro"]["duration_days"] == 30
        assert get_plan("invalid") is None


pytestmark = pytest.mark.usefixtures("wallet_test_credits")
