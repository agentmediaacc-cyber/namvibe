"""Real user engagement and admin content routes."""

from __future__ import annotations

import json
import re
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from services import engagement_service as engagement
import services.staff_authz_service as staff_authz

engagement_bp = Blueprint("engagement_bp", __name__)


def _app():
    import app
    return app


def _db():
    return _app()._db()


def _auth():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login", next=request.url)), None
    return None, int(user_id)


def _admin():
    if not session.get("user_id"):
        return redirect(url_for("login", next=request.path)), None
    with _db() as conn:
        _context, status = staff_authz.require_capability(conn, session["user_id"], "engagement.manage")
    if status:
        abort(status)
    return None, int(session["user_id"])


def _today():
    return engagement.local_today()


def _invalidate_engagement_homepage():
    """Make newly published engagement content visible to member homepages."""
    try:
        _app()._cache_invalidate("home:")
    except Exception:
        _app().logger.exception("engagement homepage cache invalidation failed")


def _parse_quiz_form(form):
    publish_date = date.fromisoformat(form["publish_date"])
    title = (form.get("title") or "").strip()
    description = (form.get("description") or "").strip()
    status = (form.get("status") or "draft").strip()
    payload = json.loads(form.get("questions_json") or "[]")
    if (status not in ("draft", "published", "archived") or not title or len(title) > 180
            or len(description) > 1000):
        raise ValueError("Enter a title and supported status.")
    if not isinstance(payload, list) or not payload:
        raise ValueError("A quiz must contain at least one question.")
    normalized = []
    for item in payload:
        options = item.get("options") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or not str(item.get("prompt", "")).strip()
                or len(str(item.get("prompt", "")).strip()) > 500
                or not isinstance(options, list) or len(options) < 2
                or sum(bool(option.get("correct")) for option in options if isinstance(option, dict)) != 1):
            raise ValueError("Each question needs at least two options and exactly one correct option.")
        clean_options = []
        for option in options:
            text = str(option.get("text", "")).strip() if isinstance(option, dict) else ""
            if not text or len(text) > 300:
                raise ValueError("Quiz options must be non-empty and short.")
            clean_options.append({"text": text, "correct": bool(option.get("correct"))})
        normalized.append({"prompt": str(item["prompt"]).strip(), "options": clean_options})
    return publish_date, title, description, status, normalized


def _quiz_payload(conn, quiz_id):
    quiz = conn.execute(
        "SELECT id,title,description,publish_date,status FROM engagement_quizzes WHERE id=%s",
        (quiz_id,),
    ).fetchone()
    if not quiz:
        return None
    questions = conn.execute(
        "SELECT id,prompt,position FROM engagement_quiz_questions WHERE quiz_id=%s ORDER BY position",
        (quiz_id,),
    ).fetchall()
    options = conn.execute(
        "SELECT question_id,option_text,position,is_correct FROM engagement_quiz_options "
        "WHERE question_id IN (SELECT id FROM engagement_quiz_questions WHERE quiz_id=%s) "
        "ORDER BY question_id,position", (quiz_id,),
    ).fetchall()
    by_question = {}
    for question_id, text, position, correct in options:
        by_question.setdefault(question_id, []).append({"text": text, "correct": correct})
    payload = [{"prompt": row[1], "options": by_question.get(row[0], [])} for row in questions]
    return {"row": quiz, "payload": payload}


@engagement_bp.get("/games")
def games():
    if not session.get("user_id"):
        return redirect("/auth/login?next=/games")
    user_id = int(session["user_id"])
    game_setup = None
    try:
        from services.authz_service import feature_access
        with _db() as conn:
            allowed, _, state = feature_access(conn, user_id)
            if not allowed:
                game_setup = state.get("next_path") or "/profile/setup"
            data = engagement.get_dashboard(conn, user_id)
    except Exception as exc:
        _app().logger.error("engagement dashboard unavailable: %s", exc)
        data = {"question": None, "answer": None, "public_answers": [], "quiz": None, "quiz_done": False, "streak": None, "challenges": [], "achievements": [], "leaderboard": []}
    return render_template("engagement/games.html", game_setup=game_setup, **data)


@engagement_bp.post("/games/question/<int:question_id>/answer")
def answer_question(question_id):
    denied, user_id = _auth()
    if denied:
        return denied
    answer = (request.form.get("answer") or "").strip()
    visibility = request.form.get("visibility", "public")
    if not answer or len(answer) > 2000 or visibility not in ("public", "connections", "private"):
        flash("Please provide a valid answer.", "error")
        return redirect(url_for("engagement_bp.games"))
    with _db() as conn:
        row = conn.execute("SELECT id FROM engagement_questions WHERE id=%s AND status='published' AND question_date=%s", (question_id, _today())).fetchone()
        if not row:
            abort(404)
        conn.execute("INSERT INTO engagement_question_answers(question_id,user_id,answer,visibility) VALUES(%s,%s,%s,%s) ON CONFLICT(question_id,user_id) DO UPDATE SET answer=EXCLUDED.answer,visibility=EXCLUDED.visibility,updated_at=NOW()", (question_id,user_id,answer,visibility))
        streak = engagement.record_daily_engagement(conn, user_id)
        engagement.award_for_activity(conn, user_id, "daily_question_answered", streak)
        conn.commit()
    flash("Your answer is saved.", "success")
    return redirect(url_for("engagement_bp.games"))


@engagement_bp.get("/games/quiz/<int:quiz_id>")
def quiz(quiz_id):
    denied, user_id = _auth()
    if denied:
        return denied
    with _db() as conn:
        quiz_row = conn.execute("SELECT id,title,description,publish_date FROM engagement_quizzes WHERE id=%s AND status='published' AND publish_date<=%s", (quiz_id,_today())).fetchone()
        if not quiz_row:
            abort(404)
        questions = conn.execute("SELECT id,prompt,position FROM engagement_quiz_questions WHERE quiz_id=%s ORDER BY position", (quiz_id,)).fetchall()
        options = conn.execute("SELECT id,question_id,option_text,position FROM engagement_quiz_options WHERE question_id IN (SELECT id FROM engagement_quiz_questions WHERE quiz_id=%s) ORDER BY question_id,position", (quiz_id,)).fetchall()
        attempted = conn.execute("SELECT score,correct_count FROM engagement_quiz_attempts WHERE quiz_id=%s AND user_id=%s", (quiz_id,user_id)).fetchone()
    grouped = {}
    for row in options:
        grouped.setdefault(row[1], []).append(row)
    return render_template("engagement/quiz.html", quiz=quiz_row, questions=questions, options=grouped, attempted=attempted)


@engagement_bp.post("/games/quiz/<int:quiz_id>/submit")
def submit_quiz(quiz_id):
    denied, user_id = _auth()
    if denied:
        return denied
    with _db() as conn:
        qrow = conn.execute("SELECT id FROM engagement_quizzes WHERE id=%s AND status='published' AND publish_date<=%s", (quiz_id,_today())).fetchone()
        if not qrow:
            abort(404)
        if conn.execute("SELECT 1 FROM engagement_quiz_attempts WHERE quiz_id=%s AND user_id=%s", (quiz_id,user_id)).fetchone():
            flash("You have already completed this quiz.", "info")
            return redirect(url_for("engagement_bp.quiz", quiz_id=quiz_id))
        questions = conn.execute("SELECT id FROM engagement_quiz_questions WHERE quiz_id=%s ORDER BY position", (quiz_id,)).fetchall()
        if not questions:
            abort(404)
        answers = {}
        for question_id, in questions:
            raw = request.form.get(f"question_{question_id}")
            try:
                answers[question_id] = int(raw)
            except (TypeError, ValueError):
                answers[question_id] = None
        correct = 0
        selected = []
        for question_id, option_id in answers.items():
            option = conn.execute("SELECT id,is_correct FROM engagement_quiz_options WHERE id=%s AND question_id=%s", (option_id,question_id)).fetchone() if option_id else None
            is_correct = bool(option and option[1])
            correct += int(is_correct)
            if option:
                selected.append((question_id, option_id, is_correct))
        try:
            attempt = conn.execute("INSERT INTO engagement_quiz_attempts(quiz_id,user_id,score,correct_count) VALUES(%s,%s,%s,%s) RETURNING id", (quiz_id,user_id,correct,correct)).fetchone()[0]
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                conn.rollback()
                flash("You have already completed this quiz.", "info")
                return redirect(url_for("engagement_bp.quiz", quiz_id=quiz_id))
            raise
        for question_id, option_id, is_correct in selected:
            conn.execute("INSERT INTO engagement_quiz_attempt_answers(attempt_id,question_id,option_id,is_correct) VALUES(%s,%s,%s,%s)", (attempt,question_id,option_id,is_correct))
        streak = engagement.record_daily_engagement(conn, user_id)
        engagement.award_for_activity(conn, user_id, "quiz_completed", streak)
        conn.commit()
    flash(f"Quiz complete: {correct}/{len(questions)} correct.", "success")
    return redirect(url_for("engagement_bp.games"))


@engagement_bp.post("/games/challenges/<int:challenge_id>/complete")
def complete_challenge(challenge_id):
    denied, user_id = _auth()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT rule_type,starts_on,ends_on FROM engagement_challenges WHERE id=%s AND status='published'", (challenge_id,)).fetchone()
        if not row or row[1] > _today() or (row[2] and row[2] < _today()):
            abort(404)
        if not engagement.user_has_completed_rule(conn, user_id, row[0], row[1], row[2]):
            flash("Complete the activity first to claim this challenge.", "error")
        else:
            conn.execute("INSERT INTO engagement_user_challenges(challenge_id,user_id,completed_at) VALUES(%s,%s,NOW()) ON CONFLICT(challenge_id,user_id) DO UPDATE SET completed_at=COALESCE(engagement_user_challenges.completed_at,NOW())", (challenge_id,user_id))
            streak = engagement.record_daily_engagement(conn, user_id)
            conn.commit()
            flash("Challenge completed.", "success")
    return redirect(url_for("engagement_bp.games"))


@engagement_bp.get("/games/achievements")
def achievements():
    denied, user_id = _auth()
    if denied:
        return denied
    with _db() as conn:
        rows = conn.execute("SELECT a.code,a.name,a.description,a.icon,ua.earned_at FROM engagement_user_achievements ua JOIN engagement_achievements a ON a.id=ua.achievement_id WHERE ua.user_id=%s ORDER BY ua.earned_at DESC LIMIT 50", (user_id,)).fetchall()
    return render_template("engagement/achievements.html", achievements=rows)


@engagement_bp.get("/admin/engagement")
def admin_dashboard():
    denied, admin_id = _admin()
    if denied:
        return denied
    with _db() as conn:
        questions = conn.execute("SELECT id,question_date,prompt,privacy,status FROM engagement_questions ORDER BY question_date DESC LIMIT 50").fetchall()
        quizzes = conn.execute("SELECT id,publish_date,title,status FROM engagement_quizzes ORDER BY publish_date DESC LIMIT 50").fetchall()
        challenges = conn.execute("SELECT id,title,rule_type,status,starts_on,ends_on FROM engagement_challenges ORDER BY starts_on DESC LIMIT 50").fetchall()
        achievements = conn.execute("SELECT id,code,name,status FROM engagement_achievements ORDER BY id DESC LIMIT 50").fetchall()
        stats = conn.execute("SELECT (SELECT COUNT(*) FROM engagement_question_answers), (SELECT COUNT(*) FROM engagement_quiz_attempts), (SELECT COUNT(*) FROM engagement_user_challenges WHERE completed_at IS NOT NULL)").fetchone()
    return render_template("engagement/admin_dashboard.html", questions=questions, quizzes=quizzes, challenges=challenges, achievements=achievements, stats=stats)


@engagement_bp.route("/admin/engagement/questions/new", methods=["GET", "POST"])
def admin_question_new():
    denied, admin_id = _admin()
    if denied:
        return denied
    if request.method == "POST":
        prompt = (request.form.get("prompt") or "").strip()
        privacy = request.form.get("privacy", "public")
        status = request.form.get("status", "draft")
        try:
            question_date = date.fromisoformat(request.form["question_date"])
            if (not prompt or len(prompt) > 500
                    or privacy not in ("public", "connections", "private")
                    or status not in ("draft", "published", "archived")):
                raise ValueError
            with _db() as conn:
                conn.execute("INSERT INTO engagement_questions(question_date,prompt,privacy,status,created_by,published_at) VALUES(%s,%s,%s,%s,%s,CASE WHEN %s='published' THEN NOW() END)", (question_date,prompt,privacy,status,admin_id,status))
                conn.commit()
            _invalidate_engagement_homepage()
            flash("Daily question saved.", "success")
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError):
            flash("Enter a valid date and question.", "error")
    return render_template("engagement/admin_question_form.html")


@engagement_bp.post("/admin/engagement/questions/<int:question_id>/archive")
def admin_question_archive(question_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        conn.execute("UPDATE engagement_questions SET status='archived',updated_at=NOW() WHERE id=%s", (question_id,))
        conn.commit()
    _invalidate_engagement_homepage()
    return redirect(url_for("engagement_bp.admin_dashboard"))


@engagement_bp.route("/admin/engagement/questions/<int:question_id>/edit", methods=["GET", "POST"])
def admin_question_edit(question_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,question_date,prompt,privacy,status FROM engagement_questions WHERE id=%s", (question_id,)).fetchone()
        if not row:
            abort(404)
        if request.method == "GET":
            return render_template("engagement/admin_question_form.html", question=row)
        participation = conn.execute("SELECT COUNT(*) FROM engagement_question_answers WHERE question_id=%s", (question_id,)).fetchone()[0]
        prompt = (request.form.get("prompt") or "").strip()
        privacy = request.form.get("privacy", "public")
        status = request.form.get("status", "draft")
        try:
            question_date = date.fromisoformat(request.form["question_date"])
            if (not prompt or len(prompt) > 500
                    or privacy not in ("public", "connections", "private")
                    or status not in ("draft", "published", "archived")):
                raise ValueError
            if participation and (question_date != row[1] or prompt != row[2] or privacy != row[3] or status not in (row[4], "archived")):
                raise ValueError("This question has participation; archive it instead of rewriting its history.")
            conn.execute("UPDATE engagement_questions SET question_date=%s,prompt=%s,privacy=%s,status=%s,published_at=CASE WHEN %s='published' THEN COALESCE(published_at,NOW()) ELSE published_at END,updated_at=NOW() WHERE id=%s", (question_date,prompt,privacy,status,status,question_id))
            conn.commit()
            _invalidate_engagement_homepage()
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError):
            conn.rollback()
            flash("Enter a valid date and question.", "error")
            return render_template("engagement/admin_question_form.html", question=(question_date,prompt,privacy,status) if 'question_date' in locals() else row)


@engagement_bp.get("/admin/engagement/questions/<int:question_id>/preview")
def admin_question_preview(question_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,question_date,prompt,privacy,status FROM engagement_questions WHERE id=%s", (question_id,)).fetchone()
    if not row:
        abort(404)
    return render_template("engagement/admin_preview.html", preview_type="question", question=row)


@engagement_bp.route("/admin/engagement/quizzes/new", methods=["GET", "POST"])
def admin_quiz_new():
    denied, admin_id = _admin()
    if denied:
        return denied
    if request.method == "POST":
        try:
            publish_date, title, description, status, payload = _parse_quiz_form(request.form)
            with _db() as conn:
                quiz_id = conn.execute("INSERT INTO engagement_quizzes(title,description,publish_date,status,created_by) VALUES(%s,%s,%s,%s,%s) RETURNING id", (title,description,publish_date,status,admin_id)).fetchone()[0]
                for pos, item in enumerate(payload, 1):
                    qid = conn.execute("INSERT INTO engagement_quiz_questions(quiz_id,prompt,position) VALUES(%s,%s,%s) RETURNING id", (quiz_id,item["prompt"].strip(),pos)).fetchone()[0]
                    for opos, option in enumerate(item["options"], 1):
                        conn.execute("INSERT INTO engagement_quiz_options(question_id,option_text,position,is_correct) VALUES(%s,%s,%s,%s)", (qid,str(option.get("text", "")).strip(),opos,bool(option.get("correct"))))
                conn.commit()
            _invalidate_engagement_homepage()
            flash("Quiz saved.", "success")
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            flash("Use valid quiz content with exactly one correct option per question.", "error")
    return render_template("engagement/admin_quiz_form.html", quiz=None, questions_json="")


@engagement_bp.route("/admin/engagement/quizzes/<int:quiz_id>/edit", methods=["GET", "POST"])
def admin_quiz_edit(quiz_id):
    denied, admin_id = _admin()
    if denied:
        return denied
    with _db() as conn:
        current = _quiz_payload(conn, quiz_id)
        if not current:
            abort(404)
        row = current["row"]
        if request.method == "GET":
            return render_template(
                "engagement/admin_quiz_form.html",
                quiz=row,
                questions_json=json.dumps(current["payload"], ensure_ascii=False),
            )
        try:
            publish_date, title, description, status, payload = _parse_quiz_form(request.form)
            attempts = conn.execute("SELECT COUNT(*) FROM engagement_quiz_attempts WHERE quiz_id=%s", (quiz_id,)).fetchone()[0]
            if attempts and payload != current["payload"]:
                raise ValueError("This quiz has attempts; archive it instead of rewriting its questions.")
            conn.execute(
                "UPDATE engagement_quizzes SET title=%s,description=%s,publish_date=%s,status=%s,updated_at=NOW() WHERE id=%s",
                (title, description, publish_date, status, quiz_id),
            )
            if not attempts:
                conn.execute("DELETE FROM engagement_quiz_questions WHERE quiz_id=%s", (quiz_id,))
                for pos, item in enumerate(payload, 1):
                    qid = conn.execute("INSERT INTO engagement_quiz_questions(quiz_id,prompt,position) VALUES(%s,%s,%s) RETURNING id", (quiz_id,item["prompt"],pos)).fetchone()[0]
                    for opos, option in enumerate(item["options"], 1):
                        conn.execute("INSERT INTO engagement_quiz_options(question_id,option_text,position,is_correct) VALUES(%s,%s,%s,%s)", (qid,option["text"],opos,option["correct"]))
            conn.commit()
            _invalidate_engagement_homepage()
            flash("Quiz updated.", "success")
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            conn.rollback()
            flash(str(exc), "error")
            return render_template("engagement/admin_quiz_form.html", quiz=row, questions_json=request.form.get("questions_json", ""))


@engagement_bp.get("/admin/engagement/quizzes/<int:quiz_id>/preview")
def admin_quiz_preview(quiz_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        current = _quiz_payload(conn, quiz_id)
    if not current:
        abort(404)
    return render_template("engagement/admin_preview.html", preview_type="quiz", quiz=current["row"], questions=current["payload"])


@engagement_bp.post("/admin/engagement/quizzes/<int:quiz_id>/archive")
def admin_quiz_archive(quiz_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        conn.execute("UPDATE engagement_quizzes SET status='archived',updated_at=NOW() WHERE id=%s", (quiz_id,))
        conn.commit()
    _invalidate_engagement_homepage()
    return redirect(url_for("engagement_bp.admin_dashboard"))


@engagement_bp.route("/admin/engagement/challenges/new", methods=["GET", "POST"])
def admin_challenge_new():
    denied, admin_id = _admin()
    if denied:
        return denied
    if request.method == "POST":
        try:
            values = [request.form.get(k, "").strip() for k in ("code","title","description","rule_type","starts_on","ends_on")]
            code,title,description,rule_type,starts_on,ends_on = values
            status = request.form.get("status", "draft")
            start_date = date.fromisoformat(starts_on)
            end_date = date.fromisoformat(ends_on) if ends_on else None
            if (rule_type not in engagement.SUPPORTED_RULES or not code or
                not re.fullmatch(r"[a-z0-9_]{2,80}", code) or not title or len(title) > 180 or len(description) > 1000 or
                status not in ("draft", "published", "archived") or
                (end_date and end_date < start_date)):
                raise ValueError
            with _db() as conn:
                conn.execute("INSERT INTO engagement_challenges(code,title,description,rule_type,starts_on,ends_on,status,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)", (code,title,description,rule_type,start_date,end_date,status,admin_id))
                conn.commit()
            _invalidate_engagement_homepage()
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError):
            flash("Enter valid challenge details.", "error")
    return render_template("engagement/admin_challenge_form.html", rule_types=sorted(engagement.SUPPORTED_RULES))


@engagement_bp.route("/admin/engagement/challenges/<int:challenge_id>/edit", methods=["GET", "POST"])
def admin_challenge_edit(challenge_id):
    denied, admin_id = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,code,title,description,rule_type,starts_on,ends_on,status FROM engagement_challenges WHERE id=%s", (challenge_id,)).fetchone()
        if not row:
            abort(404)
        if request.method == "GET":
            return render_template("engagement/admin_challenge_form.html", challenge=row, rule_types=sorted(engagement.SUPPORTED_RULES))
        try:
            code,title,description,rule_type,starts_on,ends_on = [request.form.get(k, "").strip() for k in ("code","title","description","rule_type","starts_on","ends_on")]
            status = request.form.get("status", "draft")
            start_date = date.fromisoformat(starts_on)
            end_date = date.fromisoformat(ends_on) if ends_on else None
            if (not re.fullmatch(r"[a-z0-9_]{2,80}", code) or not title or len(title) > 180 or len(description) > 1000 or rule_type not in engagement.SUPPORTED_RULES
                    or status not in ("draft", "published", "archived") or (end_date and end_date < start_date)):
                raise ValueError("Enter valid challenge details.")
            completed = conn.execute("SELECT COUNT(*) FROM engagement_user_challenges WHERE challenge_id=%s AND completed_at IS NOT NULL", (challenge_id,)).fetchone()[0]
            if completed and (code, rule_type, start_date, end_date) != (row[1], row[4], row[5], row[6]):
                raise ValueError("This challenge has completions; archive it instead of rewriting its rule.")
            conn.execute("UPDATE engagement_challenges SET code=%s,title=%s,description=%s,rule_type=%s,starts_on=%s,ends_on=%s,status=%s WHERE id=%s", (code,title,description,rule_type,start_date,end_date,status,challenge_id))
            conn.commit()
            _invalidate_engagement_homepage()
            return redirect(url_for("engagement_bp.admin_dashboard"))
        except (ValueError, KeyError):
            conn.rollback()
            flash("Enter valid challenge details.", "error")
            return render_template("engagement/admin_challenge_form.html", challenge=row, rule_types=sorted(engagement.SUPPORTED_RULES))


@engagement_bp.get("/admin/engagement/challenges/<int:challenge_id>/preview")
def admin_challenge_preview(challenge_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,code,title,description,rule_type,starts_on,ends_on,status FROM engagement_challenges WHERE id=%s", (challenge_id,)).fetchone()
    if not row:
        abort(404)
    return render_template("engagement/admin_preview.html", preview_type="challenge", challenge=row)


@engagement_bp.post("/admin/engagement/challenges/<int:challenge_id>/archive")
def admin_challenge_archive(challenge_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        conn.execute("UPDATE engagement_challenges SET status='archived' WHERE id=%s", (challenge_id,))
        conn.commit()
    _invalidate_engagement_homepage()
    return redirect(url_for("engagement_bp.admin_dashboard"))


@engagement_bp.route("/admin/engagement/achievements/new", methods=["GET", "POST"])
def admin_achievement_new():
    denied, _ = _admin()
    if denied:
        return denied
    if request.method == "POST":
        code=(request.form.get("code") or "").strip(); name=(request.form.get("name") or "").strip()
        description=(request.form.get("description") or "").strip(); icon=(request.form.get("icon") or "✦").strip()
        status=request.form.get("status", "active")
        if re.fullmatch(r"[a-z0-9_]{2,80}", code) and name and len(name) <= 120 and len(description) <= 500 and len(icon) <= 8 and status in ("active", "disabled"):
            with _db() as conn:
                conn.execute("INSERT INTO engagement_achievements(code,name,description,icon,status) VALUES(%s,%s,%s,%s,%s)", (code,name,description,icon,status))
                conn.commit()
            _invalidate_engagement_homepage()
            return redirect(url_for("engagement_bp.admin_dashboard"))
        flash("Code and name are required.", "error")
    return render_template("engagement/admin_achievement_form.html")


@engagement_bp.route("/admin/engagement/achievements/<int:achievement_id>/edit", methods=["GET", "POST"])
def admin_achievement_edit(achievement_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,code,name,description,icon,status FROM engagement_achievements WHERE id=%s", (achievement_id,)).fetchone()
        if not row:
            abort(404)
        if request.method == "GET":
            return render_template("engagement/admin_achievement_form.html", achievement=row)
        code=(request.form.get("code") or "").strip(); name=(request.form.get("name") or "").strip()
        description=(request.form.get("description") or "").strip(); icon=(request.form.get("icon") or "✦").strip()
        status=request.form.get("status", "active")
        if not (re.fullmatch(r"[a-z0-9_]{2,80}", code) and name and len(name) <= 120 and len(description) <= 500 and len(icon) <= 8 and status in ("active", "disabled")):
            flash("Enter valid achievement details.", "error")
            return render_template("engagement/admin_achievement_form.html", achievement=row)
        conn.execute("UPDATE engagement_achievements SET code=%s,name=%s,description=%s,icon=%s,status=%s WHERE id=%s", (code,name,description,icon,status,achievement_id))
        conn.commit()
    _invalidate_engagement_homepage()
    return redirect(url_for("engagement_bp.admin_dashboard"))


@engagement_bp.get("/admin/engagement/achievements/<int:achievement_id>/preview")
def admin_achievement_preview(achievement_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT id,code,name,description,icon,status FROM engagement_achievements WHERE id=%s", (achievement_id,)).fetchone()
    if not row:
        abort(404)
    return render_template("engagement/admin_preview.html", preview_type="achievement", achievement=row)


@engagement_bp.post("/admin/engagement/achievements/<int:achievement_id>/disable")
def admin_achievement_disable(achievement_id):
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        conn.execute("UPDATE engagement_achievements SET status='disabled' WHERE id=%s", (achievement_id,))
        conn.commit()
    _invalidate_engagement_homepage()
    return redirect(url_for("engagement_bp.admin_dashboard"))


@engagement_bp.get("/admin/engagement/reporting")
def admin_reporting():
    denied, _ = _admin()
    if denied:
        return denied
    with _db() as conn:
        stats = conn.execute("""
            SELECT
              (SELECT COUNT(*) FROM engagement_question_answers),
              (SELECT COUNT(*) FROM engagement_quiz_attempts),
              (SELECT COUNT(*) FROM engagement_user_challenges WHERE completed_at IS NOT NULL),
              (SELECT COUNT(*) FROM engagement_user_achievements),
              (SELECT COUNT(*) FROM engagement_user_streaks)
        """).fetchone()
        answers = conn.execute("SELECT question_id,user_id,visibility,created_at FROM engagement_question_answers ORDER BY created_at DESC LIMIT 50").fetchall()
        attempts = conn.execute("SELECT quiz_id,user_id,score,correct_count,completed_at FROM engagement_quiz_attempts ORDER BY completed_at DESC LIMIT 50").fetchall()
        completions = conn.execute("SELECT challenge_id,user_id,completed_at FROM engagement_user_challenges WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 50").fetchall()
        unlocks = conn.execute("SELECT achievement_id,user_id,earned_at FROM engagement_user_achievements ORDER BY earned_at DESC LIMIT 50").fetchall()
        streaks = conn.execute("SELECT user_id,current_streak,longest_streak,last_qualified_date FROM engagement_user_streaks ORDER BY current_streak DESC LIMIT 50").fetchall()
    return render_template("engagement/admin_reporting.html", stats=stats, answers=answers, attempts=attempts, completions=completions, unlocks=unlocks, streaks=streaks)
