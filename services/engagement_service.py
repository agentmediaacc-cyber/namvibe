"""Server-authoritative engagement, quiz, challenge and streak services."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo


ENGAGEMENT_TZ = ZoneInfo(os.getenv("APP_TIMEZONE", "Africa/Windhoek"))
SUPPORTED_RULES = {
    "profile_photo_added", "profile_completed", "daily_question_answered",
    "quiz_completed", "first_post_created",
}


def local_today(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ENGAGEMENT_TZ).date()


def record_daily_engagement(conn, user_id, occurred_at=None):
    """Idempotently record one qualifying activity for the user's local day."""
    today = local_today(occurred_at)
    inserted = conn.execute(
        "INSERT INTO engagement_user_streaks "
        "(user_id,current_streak,longest_streak,last_qualified_date) VALUES (%s,1,1,%s) "
        "ON CONFLICT (user_id) DO NOTHING RETURNING user_id", (user_id, today)
    ).fetchone()
    row = conn.execute(
        "SELECT current_streak, longest_streak, last_qualified_date "
        "FROM engagement_user_streaks WHERE user_id=%s FOR UPDATE", (user_id,)
    ).fetchone()
    if inserted:
        return {"current_streak": 1, "longest_streak": 1, "changed": True}
    if not row:
        raise RuntimeError("streak row disappeared during locked qualification")
    current, longest, last_day = row
    if last_day == today:
        return {"current_streak": current, "longest_streak": longest, "changed": False}
    next_current = current + 1 if last_day == today - timedelta(days=1) else 1
    next_longest = max(longest, next_current)
    conn.execute(
        "UPDATE engagement_user_streaks SET current_streak=%s,longest_streak=%s,"
        "last_qualified_date=%s,updated_at=NOW() WHERE user_id=%s",
        (next_current, next_longest, today, user_id),
    )
    return {"current_streak": next_current, "longest_streak": next_longest, "changed": True}


def award_achievement(conn, user_id, code):
    row = conn.execute(
        "INSERT INTO engagement_user_achievements(achievement_id,user_id) "
        "SELECT id,%s FROM engagement_achievements WHERE code=%s AND status='active' "
        "ON CONFLICT DO NOTHING RETURNING achievement_id", (user_id, code)
    ).fetchone()
    return bool(row)


def award_for_activity(conn, user_id, activity, streak=None):
    awarded = []
    if activity in ("daily_question_answered", "quiz_completed"):
        code = "daily_voice" if activity == "daily_question_answered" else "curious_mind"
        if award_achievement(conn, user_id, code):
            awarded.append(code)
    if streak and streak.get("current_streak") >= 1 and award_achievement(conn, user_id, "first_vibe"):
        awarded.append("first_vibe")
    if streak and streak.get("current_streak") >= 7 and award_achievement(conn, user_id, "seven_day_vibe"):
        awarded.append("seven_day_vibe")
    return awarded


def user_has_completed_rule(conn, user_id, rule_type, starts_on, ends_on):
    if rule_type == "profile_photo_added":
        return bool(conn.execute("SELECT 1 FROM profile_media WHERE user_id=%s LIMIT 1", (user_id,)).fetchone())
    if rule_type == "profile_completed":
        row = conn.execute("SELECT bio FROM profile_core WHERE user_id=%s", (user_id,)).fetchone()
        return bool(row and row[0] and str(row[0]).strip())
    if rule_type == "daily_question_answered":
        return bool(conn.execute(
            "SELECT 1 FROM engagement_question_answers a JOIN engagement_questions q ON q.id=a.question_id "
            "WHERE a.user_id=%s AND q.question_date BETWEEN %s AND COALESCE(%s,q.question_date) LIMIT 1",
            (user_id, starts_on, ends_on),
        ).fetchone())
    if rule_type == "quiz_completed":
        return bool(conn.execute(
            "SELECT 1 FROM engagement_quiz_attempts WHERE user_id=%s AND completed_at::date BETWEEN %s AND COALESCE(%s,completed_at::date) LIMIT 1",
            (user_id, starts_on, ends_on),
        ).fetchone())
    if rule_type == "first_post_created":
        return bool(conn.execute(
            "SELECT 1 FROM posts WHERE user_id=%s AND is_draft=FALSE AND deleted_at IS NULL "
            "AND created_at::date BETWEEN %s AND COALESCE(%s,created_at::date) LIMIT 1",
            (user_id, starts_on, ends_on),
        ).fetchone())
    raise ValueError("Unsupported challenge rule")


def get_dashboard(conn, user_id):
    today = local_today()
    question = conn.execute(
        "SELECT id,prompt,privacy,question_date FROM engagement_questions "
        "WHERE status='published' AND question_date=%s", (today,)
    ).fetchone()
    answer = None
    public_answers = []
    if question:
        answer = conn.execute(
            "SELECT answer,visibility FROM engagement_question_answers WHERE question_id=%s AND user_id=%s",
            (question[0], user_id),
        ).fetchone()
        try:
            public_answers = conn.execute(
                """SELECT a.answer,a.created_at,u.username,u.first_name,u.avatar
                   FROM engagement_question_answers a JOIN users u ON u.id=a.user_id
                   WHERE a.question_id=%s AND a.visibility='public'
                     AND u.account_status NOT IN ('suspended','blocked','rejected','deactivated','inactive','deleted')
                     AND NOT EXISTS (SELECT 1 FROM profile_blocked pb
                       WHERE (pb.blocker_id=%s AND pb.blocked_id=u.id)
                          OR (pb.blocker_id=u.id AND pb.blocked_id=%s))
                   ORDER BY a.created_at DESC LIMIT 20""", (question[0], user_id, user_id)
            ).fetchall()
        except Exception:
            # If the optional blocking schema is unavailable, fail closed by
            # showing no other responses rather than risking a privacy leak.
            conn.rollback()
            public_answers = []
    quiz = conn.execute(
        "SELECT id,title,description,publish_date FROM engagement_quizzes "
        "WHERE status='published' AND publish_date=%s", (today,)
    ).fetchone()
    quiz_done = bool(quiz and conn.execute(
        "SELECT 1 FROM engagement_quiz_attempts WHERE quiz_id=%s AND user_id=%s", (quiz[0], user_id)
    ).fetchone())
    streak = conn.execute(
        "SELECT current_streak,longest_streak,last_qualified_date FROM engagement_user_streaks WHERE user_id=%s",
        (user_id,),
    ).fetchone()
    challenges = conn.execute(
        "SELECT c.id,c.title,c.description,c.rule_type,c.ends_on,uc.completed_at "
        "FROM engagement_challenges c LEFT JOIN engagement_user_challenges uc "
        "ON uc.challenge_id=c.id AND uc.user_id=%s WHERE c.status='published' "
        "AND c.starts_on<=%s AND (c.ends_on IS NULL OR c.ends_on>=%s) ORDER BY c.ends_on NULLS LAST,c.id LIMIT 10",
        (user_id, today, today),
    ).fetchall()
    achievements = conn.execute(
        "SELECT a.code,a.name,a.description,a.icon,ua.earned_at FROM engagement_user_achievements ua "
        "JOIN engagement_achievements a ON a.id=ua.achievement_id WHERE ua.user_id=%s "
        "ORDER BY ua.earned_at DESC LIMIT 12", (user_id,)
    ).fetchall()
    leaderboard = conn.execute(
        """SELECT u.username,u.first_name,MAX(a.score) AS score,MIN(a.completed_at) AS first_completed
           FROM engagement_quiz_attempts a JOIN users u ON u.id=a.user_id
           WHERE u.account_status NOT IN ('suspended','blocked','rejected','deactivated','inactive','deleted')
           GROUP BY u.id,u.username,u.first_name ORDER BY score DESC,first_completed ASC LIMIT 10"""
    ).fetchall()
    return {"question": question, "answer": answer, "public_answers": public_answers, "quiz": quiz, "quiz_done": quiz_done,
            "streak": streak, "challenges": challenges, "achievements": achievements, "leaderboard": leaderboard}


def get_homepage_teaser(conn, user_id):
    """One bounded, user-scoped query for the authenticated homepage card."""
    today = local_today()
    row = conn.execute(
        """SELECT
             (SELECT id FROM engagement_questions WHERE status='published' AND question_date=%s LIMIT 1),
             (SELECT id FROM engagement_quizzes WHERE status='published' AND publish_date=%s LIMIT 1),
             COALESCE((SELECT current_streak FROM engagement_user_streaks WHERE user_id=%s), 0),
             COALESCE((SELECT longest_streak FROM engagement_user_streaks WHERE user_id=%s), 0)
        """, (today, today, user_id, user_id)
    ).fetchone()
    return {"question_id": row[0], "quiz_id": row[1], "current_streak": row[2], "longest_streak": row[3]} if row else {}
