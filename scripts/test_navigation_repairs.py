"""Regression coverage for review decisions and public navigation."""
from unittest.mock import Mock
from flask import Flask
from api_routes import topup_routes
from services import wallet_vault


def test_unreadable_deposit_cannot_be_credited(monkeypatch):
    monkeypatch.setenv("NAMVIBE_WALLET_MASTER_KEY", "a" * 48)
    encrypted = wallet_vault.seal("ref", {"phone": "test"})
    assert topup_routes._payment_details("ref", encrypted) == {"phone": "test"}
    monkeypatch.setenv("NAMVIBE_WALLET_MASTER_KEY", "b" * 48)
    monkeypatch.setattr(wallet_vault, "verified", lambda *_: True)
    db = Mock()
    db.execute.return_value.fetchone.side_effect = [(2, 10, "pending", 100), ("ref", encrypted, "sent")]
    credit = Mock()
    monkeypatch.setattr(topup_routes, "credit_wallet", credit)
    with Flask(__name__).test_request_context("/", method="POST", data={"action": "approve"}):
        assert "No coins credited" in topup_routes.decide(db, {"user_id": 1}, 100)
    credit.assert_not_called()


def test_live_and_reel_entry_points():
    from app import app
    from flask import render_template
    with app.test_request_context("/live"):
        page = render_template("live/browse.html", feeds={})
        assert page.count('href="/live/studio"') == 1
        assert 'href="/live/analytics"' not in page
    with app.test_request_context("/reels/hashtag/dating"):
        page = render_template("reels/feed.html", reels=[], tag="dating", tab="feed")
        assert "#dating" in page and "tab-following" not in page


def test_challenge_result_comes_from_record():
    from app import app
    from flask import render_template
    with app.test_request_context("/admin/review/human/page"):
        evidence = [dict(id=1, status="flagged", challenge_status="expired")]
        page = render_template("admin/human_review.html", evidence=evidence)
        assert "Challenge result: expired" in page and "CENTER ✓" not in page
