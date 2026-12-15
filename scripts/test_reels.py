"""Tests for the reels system."""
import pytest

from conftest import _ensure_test_user


def _media_items():
    return [{
        "media_type": "video",
        "storage_path": "/media/test_reel.mp4",
        "mime_type": "video/mp4",
        "file_size": 1000,
        "width": 1080,
        "height": 1920,
        "duration_ms": 5000,
    }]


class TestReels:
    def _u(self, name):
        from app import app
        with app.app_context():
            uid = _ensure_test_user(name)
            if not uid:
                pytest.skip(f"Could not create user {name}")
            return uid

    def _clean(self, conn, *user_ids):
        with conn.cursor() as cur:
            for uid in user_ids:
                cur.execute("DELETE FROM reel_views WHERE viewer_id = %s", (uid,))
                cur.execute("DELETE FROM reel_watch_history WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM shared_reels WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM saved_reels WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_reports WHERE reporter_id = %s", (uid,))
                cur.execute("DELETE FROM reel_reactions WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_likes WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_comment_likes WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_mentions WHERE mentioned_by = %s OR user_id = %s", (uid, uid))
                cur.execute("DELETE FROM reel_comments WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_media WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM reel_hashtags WHERE reel_id IN (SELECT id FROM reels WHERE user_id = %s)", (uid,))
                cur.execute("DELETE FROM reels WHERE user_id = %s", (uid,))

    def _make(self, conn, user_id, caption="Test reel", visibility="public", **kw):
        from services.reel_service import create_reel
        result = create_reel(conn, user_id, caption=caption,
                             visibility=visibility,
                             media_items=_media_items(), **kw)
        assert result["ok"], result
        return result["reel_id"]

    def test_create_reel_basic(self):
        from app import app, _db
        from services.reel_service import create_reel, get_reel
        a = self._u("r_basic")
        with _db() as conn:
            self._clean(conn, a)
            result = create_reel(conn, a, caption="Hello reels!", media_items=_media_items())
            assert result["ok"]
            reel = get_reel(conn, result["reel_id"], a)
            assert reel is not None
            assert reel["caption"] == "Hello reels!"
            assert reel["media"] and reel["media"][0]["media_type"] == "video"

    def test_empty_reel_fails(self):
        from app import app, _db
        from services.reel_service import create_reel
        a = self._u("r_empty")
        with _db() as conn:
            self._clean(conn, a)
            result = create_reel(conn, a, caption="")
            assert not result["ok"]
            assert result["error"] == "empty_reel"

    def test_edit_reel(self):
        from app import app, _db
        from services.reel_service import edit_reel, get_reel
        a = self._u("r_edit")
        with _db() as conn:
            self._clean(conn, a)
            rid = self._make(conn, a, "Original")
            er = edit_reel(conn, a, rid, caption="Updated", visibility="friends")
            assert er["ok"]
            reel = get_reel(conn, rid, a)
            assert reel["caption"] == "Updated"
            assert reel["visibility"] == "friends"

    def test_edit_not_owner_fails(self):
        from app import app, _db
        from services.reel_service import edit_reel
        a = self._u("r_eo_a")
        b = self._u("r_eo_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            er = edit_reel(conn, b, rid, caption="Hacked")
            assert not er["ok"]
            # The management gate conceals inaccessible reels from non-owners.
            assert er["error"] == "not_found"
            assert conn.execute("SELECT caption FROM reels WHERE id=%s", (rid,)).fetchone()[0] == "Test reel"

    def test_delete_restore_archive(self):
        from app import app, _db
        from services.reel_service import delete_reel, restore_reel, get_reel, archive_reel, unarchive_reel
        a = self._u("r_del")
        with _db() as conn:
            self._clean(conn, a)
            rid = self._make(conn, a)
            assert delete_reel(conn, a, rid)["ok"]
            assert get_reel(conn, rid, a) is None
            assert restore_reel(conn, a, rid)["ok"]
            assert get_reel(conn, rid, a) is not None
            assert archive_reel(conn, a, rid)["ok"]
            assert unarchive_reel(conn, a, rid)["ok"]

    def test_like_unlike(self):
        from app import app, _db
        from services.reel_service import like_reel, unlike_reel, get_reel
        a = self._u("r_like_a")
        b = self._u("r_like_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            assert like_reel(conn, b, rid)["ok"]
            reel = get_reel(conn, rid, b)
            assert reel["viewer_liked"] is True
            assert reel["like_count"] == 1
            assert unlike_reel(conn, b, rid)["ok"]
            reel = get_reel(conn, rid, b)
            assert reel["viewer_liked"] is False
            assert reel["like_count"] == 0

    def test_react(self):
        from app import app, _db
        from services.reel_service import react_reel, remove_reaction, get_reel
        a = self._u("r_react_a")
        b = self._u("r_react_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            assert react_reel(conn, b, rid, "love")["ok"]
            reel = get_reel(conn, rid, b)
            assert reel["viewer_reaction"] == "love"
            assert react_reel(conn, b, rid, "invalid")["error"] == "invalid_reaction"
            assert remove_reaction(conn, b, rid)["ok"]

    def test_save_unsave_share(self):
        from app import app, _db
        from services.reel_service import save_reel, unsave_reel, share_reel, get_reel
        a = self._u("r_save_a")
        b = self._u("r_save_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            assert save_reel(conn, b, rid)["ok"]
            reel = get_reel(conn, rid, b)
            assert reel["viewer_saved"] is True
            assert unsave_reel(conn, b, rid)["ok"]
            assert share_reel(conn, b, rid, "feed")["ok"]
            reel = get_reel(conn, rid, a)
            assert reel["share_count"] == 1

    def test_report(self):
        from app import app, _db
        from services.reel_service import report_reel
        a = self._u("r_report_a")
        b = self._u("r_report_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            result = report_reel(conn, b, rid, "spam", "This is spam")
            assert result["ok"]
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM reel_reports WHERE reel_id = %s AND reporter_id = %s", (rid, b))
                assert cur.fetchone() is not None

    def test_comments(self):
        from app import app, _db
        from services.reel_service import add_comment, get_comments, edit_comment, delete_comment, like_comment
        a = self._u("r_comm_a")
        b = self._u("r_comm_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            cr = add_comment(conn, b, rid, "Nice reel!")
            assert cr["ok"]
            cid = cr["comment_id"]
            comments = get_comments(conn, rid, a)
            assert len(comments) == 1
            assert comments[0]["content"] == "Nice reel!"
            assert like_comment(conn, a, cid)["ok"]
            assert edit_comment(conn, b, cid, "Updated comment")["ok"]
            assert delete_comment(conn, b, cid)["ok"]

    def test_comments_disabled(self):
        from app import app, _db
        from services.reel_service import add_comment
        a = self._u("r_cd_a")
        b = self._u("r_cd_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a, allow_comments=False)
            result = add_comment(conn, b, rid, "Hello")
            assert not result["ok"]
            assert result["error"] == "comments_disabled"

    def test_reply_comment(self):
        from app import app, _db
        from services.reel_service import add_comment, get_comments
        a = self._u("r_rep_a")
        b = self._u("r_rep_b")
        c = self._u("r_rep_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            rid = self._make(conn, a)
            top = add_comment(conn, b, rid, "Top comment")
            reply = add_comment(conn, c, rid, "Reply here", parent_id=top["comment_id"])
            assert reply["ok"]
            comments = get_comments(conn, rid, a)
            assert comments[0]["replies"]

    def test_visibility_feed(self):
        from app import app, _db
        from services.reel_service import get_feed, get_reel
        a = self._u("r_vis_a")
        b = self._u("r_vis_b")
        with _db() as conn:
            self._clean(conn, a, b)
            pub = self._make(conn, a, "Public")
            priv = self._make(conn, a, "Private", visibility="private")
            feed = get_feed(conn, b)
            ids = [r["id"] for r in feed]
            assert pub in ids
            assert priv not in ids
            assert get_reel(conn, priv, b) is None

    def test_following_feed(self):
        from app import app, _db
        from services.reel_service import get_following_feed
        a = self._u("r_foll_a")
        b = self._u("r_foll_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO profile_follows (follower_id, following_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (b, a))
            feed = get_following_feed(conn, b)
            assert any(r["id"] == rid for r in feed)

    def test_hashtag_and_search(self):
        from app import app, _db
        from services.reel_service import search_hashtag, search_reels
        a = self._u("r_tag_a")
        with _db() as conn:
            self._clean(conn, a)
            rid = self._make(conn, a, "Check out #dating")
            tagged = search_hashtag(conn, a, "dating")
            assert any(r["id"] == rid for r in tagged)
            found = search_reels(conn, "dating", a)
            assert any(r["id"] == rid for r in found)

    def test_increment_view(self):
        from app import app, _db
        from services.reel_service import increment_view, watch_progress, get_reel
        a = self._u("r_view_a")
        b = self._u("r_view_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            increment_view(conn, rid, b)
            watch_progress(conn, rid, b, 3000, 5000)
            reel = get_reel(conn, rid, a)
            assert reel["view_count"] == 1
            with conn.cursor() as cur:
                cur.execute("SELECT watch_time_ms FROM reel_watch_history WHERE reel_id = %s AND user_id = %s", (rid, b))
                row = cur.fetchone()
                assert row and row[0] == 3000

    def test_saved_reels_feed(self):
        from app import app, _db
        from services.reel_service import save_reel, saved_reels_feed
        a = self._u("r_svd_a")
        b = self._u("r_svd_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            save_reel(conn, b, rid)
            feed = saved_reels_feed(conn, b)
            assert any(r["id"] == rid for r in feed)

    def test_user_reels(self):
        from app import app, _db
        from services.reel_service import user_reels
        a = self._u("r_ur_a")
        b = self._u("r_ur_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            reels = user_reels(conn, a, b)
            assert any(r["id"] == rid for r in reels)

    def test_analytics(self):
        from app import app, _db
        from services.reel_service import get_analytics
        a = self._u("r_an_a")
        with _db() as conn:
            self._clean(conn, a)
            rid = self._make(conn, a)
            analytics = get_analytics(conn, a)
            assert analytics is not None
            assert analytics["reel_count"] >= 1
            one = get_analytics(conn, a, rid)
            assert one is not None

    def test_blocked_viewer(self):
        from app import app, _db
        from services.reel_service import get_reel
        a = self._u("r_blk_a")
        b = self._u("r_blk_b")
        with _db() as conn:
            self._clean(conn, a, b)
            rid = self._make(conn, a)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO profile_blocked (blocker_id, blocked_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (a, b))
            assert get_reel(conn, rid, b) is None
