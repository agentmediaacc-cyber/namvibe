"""Tests for the posts system."""
import pytest

from conftest import _ensure_test_user


class TestPosts:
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
                cur.execute("DELETE FROM post_views WHERE viewer_id = %s", (uid,))
                cur.execute("DELETE FROM poll_votes WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM shared_posts WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM saved_posts WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM post_reports WHERE reporter_id = %s", (uid,))
                cur.execute(
                    "DELETE FROM post_reactions WHERE user_id = %s", (uid,))
                cur.execute(
                    "DELETE FROM post_likes WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM post_media WHERE user_id = %s", (uid,))
                cur.execute(
                    "DELETE FROM post_mentions WHERE mentioned_by = %s OR user_id = %s", (uid, uid))
                cur.execute(
                    "DELETE FROM post_comments WHERE user_id = %s", (uid,))
                cur.execute(
                    "DELETE FROM posts WHERE user_id = %s", (uid,))
                cur.execute(
                    "DELETE FROM draft_posts WHERE user_id = %s", (uid,))

    def test_create_post_basic(self):
        from app import app, _db
        from services.post_service import create_post, get_post
        a = self._u("p_basic")
        with _db() as conn:
            self._clean(conn, a)
            result = create_post(conn, a, "Hello world!")
            assert result["ok"]
            assert "post_id" in result
            post = get_post(conn, result["post_id"], a)
            assert post is not None
            assert post["content"] == "Hello world!"

    def test_empty_post_fails(self):
        from app import app, _db
        from services.post_service import create_post
        a = self._u("p_empty")
        with _db() as conn:
            self._clean(conn, a)
            result = create_post(conn, a, "")
            assert not result["ok"]
            assert result["error"] == "empty_post"

    def test_edit_post(self):
        from app import app, _db
        from services.post_service import create_post, edit_post, get_post
        a = self._u("p_edit")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Original")
            pid = r["post_id"]
            er = edit_post(conn, a, pid, content="Updated")
            assert er["ok"]
            post = get_post(conn, pid, a)
            assert post["content"] == "Updated"

    def test_edit_not_owner_fails(self):
        from app import app, _db
        from services.post_service import create_post, edit_post
        a = self._u("p_eo_a")
        b = self._u("p_eo_b")
        with _db() as conn:
            self._clean(conn, a, b)
            r = create_post(conn, a, "Test")
            er = edit_post(conn, b, r["post_id"], content="Hacked")
            assert not er["ok"]
            assert er["error"] == "not_owner"

    def test_delete_post_soft(self):
        from app import app, _db
        from services.post_service import create_post, delete_post, get_post
        a = self._u("p_del_s")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "To delete")
            pid = r["post_id"]
            dr = delete_post(conn, a, pid)
            assert dr["ok"]
            post = get_post(conn, pid, a)
            assert post is None

    def test_delete_post_hard(self):
        from app import app, _db
        from services.post_service import create_post, delete_post
        a = self._u("p_del_h")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Hard delete")
            pid = r["post_id"]
            dr = delete_post(conn, a, pid, hard=True)
            assert dr["ok"]

    def test_archive_restore(self):
        from app import app, _db
        from services.post_service import create_post, archive_post, restore_post, get_post
        a = self._u("p_arch")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Archivable")
            pid = r["post_id"]
            ar = archive_post(conn, a, pid)
            assert ar["ok"]
            rr = restore_post(conn, a, pid)
            assert rr["ok"]
            post = get_post(conn, pid, a)
            assert post is not None

    def test_like_unlike(self):
        from app import app, _db
        from services.post_service import create_post, like_post, unlike_post
        a = self._u("p_like")
        b = self._u("p_like_b")
        with _db() as conn:
            self._clean(conn, a, b)
            r = create_post(conn, a, "Likeable")
            pid = r["post_id"]
            lr = like_post(conn, b, pid)
            assert lr["ok"]
            ur = unlike_post(conn, b, pid)
            assert ur["ok"]

    def test_comment_add_delete(self):
        from app import app, _db
        from services.post_service import create_post, add_comment, delete_comment, get_comments
        a = self._u("p_cmt")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Commentable")
            pid = r["post_id"]
            cr = add_comment(conn, a, pid, "Nice!")
            assert cr["ok"]
            assert "comment_id" in cr
            comments = get_comments(conn, pid, a)
            assert len(comments) == 1
            dr = delete_comment(conn, a, cr["comment_id"])
            assert dr["ok"]
            assert len(get_comments(conn, pid, a)) == 0

    def test_hashtag_extraction(self):
        from app import app, _db
        from services.post_service import create_post, search_hashtag
        a = self._u("p_hash")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Hello #namvibe #test")
            assert r["ok"]
            posts = search_hashtag(conn, a, "namvibe")
            assert len(posts) >= 1

    def test_mention_extraction(self):
        from app import app, _db
        from services.post_service import create_post, extract_mentions
        a = self._u("p_men_a")
        mentions = extract_mentions("Hello @testuser how are you")
        assert "testuser" in mentions

    def test_save_unsave(self):
        from app import app, _db
        from services.post_service import create_post, save_post, unsave_post
        a = self._u("p_sav")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Saveable")
            pid = r["post_id"]
            sr = save_post(conn, a, pid)
            assert sr["ok"]
            ur = unsave_post(conn, a, pid)
            assert ur["ok"]

    def test_share_post(self):
        from app import app, _db
        from services.post_service import create_post, share_post
        a = self._u("p_shr")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Shareable")
            pid = r["post_id"]
            sr = share_post(conn, a, pid)
            assert sr["ok"]

    def test_report_post(self):
        from app import app, _db
        from services.post_service import create_post, report_post
        a = self._u("p_rpt")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Reportable content")
            pid = r["post_id"]
            rr = report_post(conn, a, pid, "spam", "This is spam")
            assert rr["ok"]

    def test_poll_create_vote(self):
        from app import app, _db
        from services.post_service import create_poll, vote_poll
        from services.post_service import get_post
        a = self._u("p_poll")
        with _db() as conn:
            self._clean(conn, a)
            r = create_poll(conn, a, "Best color?", ["Red", "Blue", "Green"])
            assert r["ok"]
            pid = r["post_id"]
            post = get_post(conn, pid, a)
            assert post is not None
            assert post.get("poll_options")
            opt_id = post["poll_options"][0]["id"]
            vr = vote_poll(conn, a, pid, opt_id)
            assert vr["ok"]

    def test_reactions(self):
        from app import app, _db
        from services.post_service import create_post, react_post, remove_reaction
        a = self._u("p_rx")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Reactable")
            pid = r["post_id"]
            rr = react_post(conn, a, pid, "love")
            assert rr["ok"]
            ur = remove_reaction(conn, a, pid)
            assert ur["ok"]

    def test_draft_publish(self):
        from app import app, _db
        from services.post_service import draft_post, publish_draft
        a = self._u("p_dft")
        with _db() as conn:
            self._clean(conn, a)
            dr = draft_post(conn, a, "Draft content")
            assert dr["ok"]
            assert "draft_id" in dr
            pr = publish_draft(conn, a, dr["draft_id"])
            assert pr["ok"]
            assert "post_id" in pr

    def test_visibility_enforcement(self):
        from app import app, _db
        from services.post_service import create_post, get_post
        a = self._u("p_vis_a")
        b = self._u("p_vis_b")
        with _db() as conn:
            self._clean(conn, a, b)
            r = create_post(conn, a, "Private post", visibility="private")
            pid = r["post_id"]
            post_by_b = get_post(conn, pid, b)
            assert post_by_b is None
            post_by_a = get_post(conn, pid, a)
            assert post_by_a is not None

    def test_link_preview(self):
        from services.post_service import generate_link_preview
        preview = generate_link_preview("https://example.com")
        assert preview is not None
        assert "example.com" in preview["domain"]

    def test_extract_functions(self):
        from services.post_service import extract_hashtags, extract_mentions
        tags = extract_hashtags("#hello #world #hello")
        assert len(tags) == 2
        assert "hello" in tags
        assert "world" in tags
        mentions = extract_mentions("@user1 @user2")
        assert "user1" in mentions
        assert "user2" in mentions

    def test_reply_comment(self):
        from app import app, _db
        from services.post_service import create_post, add_comment, get_comments, reply_comment
        a = self._u("p_rep")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Reply test")
            pid = r["post_id"]
            cr = add_comment(conn, a, pid, "Original comment")
            assert cr["ok"]
            rp = reply_comment(conn, a, cr["comment_id"], "This is a reply")
            assert rp["ok"]
            comments = get_comments(conn, pid, a)
            assert len(comments) == 1
            assert len(comments[0].get("replies", [])) == 1

    def test_pin_comment(self):
        from app import app, _db
        from services.post_service import create_post, add_comment, pin_comment, get_comments
        a = self._u("p_pin")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Pin test")
            pid = r["post_id"]
            c1 = add_comment(conn, a, pid, "First")
            c2 = add_comment(conn, a, pid, "Second")
            assert pin_comment(conn, a, pid, c2["comment_id"])["ok"]
            comments = get_comments(conn, pid, a)
            assert len(comments) == 2
            assert comments[0]["is_pinned"] is True

    def test_like_comment(self):
        from app import app, _db
        from services.post_service import create_post, add_comment, like_comment, unlike_comment
        a = self._u("p_lc")
        b = self._u("p_lc_b")
        with _db() as conn:
            self._clean(conn, a, b)
            r = create_post(conn, a, "Comment like test")
            pid = r["post_id"]
            cr = add_comment(conn, a, pid, "Nice comment")
            lr = like_comment(conn, b, cr["comment_id"])
            assert lr["ok"]
            ur = unlike_comment(conn, b, cr["comment_id"])
            assert ur["ok"]

    def test_schedule_post(self):
        from app import app, _db
        from services.post_service import schedule_post, publish_scheduled_posts
        a = self._u("p_sch")
        with _db() as conn:
            self._clean(conn, a)
            from datetime import datetime, timezone, timedelta
            future = datetime.now(timezone.utc) + timedelta(hours=1)
            r = schedule_post(conn, a, "Scheduled content", future)
            assert r["ok"]
            assert "post_id" in r
            publish_scheduled_posts(conn)
            from services.post_service import get_post
            post = get_post(conn, r["post_id"], a)
            assert post is not None

    def test_comment_edit(self):
        from app import app, _db
        from services.post_service import create_post, add_comment, edit_comment
        a = self._u("p_ce")
        with _db() as conn:
            self._clean(conn, a)
            r = create_post(conn, a, "Edit comment test")
            pid = r["post_id"]
            cr = add_comment(conn, a, pid, "Original")
            er = edit_comment(conn, a, cr["comment_id"], "Edited")
            assert er["ok"]
