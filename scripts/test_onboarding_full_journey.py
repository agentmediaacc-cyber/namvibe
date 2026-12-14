"""Two deterministic local users through verification, onboarding and social use."""
import io
import json
import os
import re
import sys
import uuid

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import _db, app
from services import human_verification_service as hvs
from services.matching_service import like_user
from services.messaging_service import send_message
from test_registration_flow import _WaEnv, _csrf, _csrf_headers, _pass_whatsapp, _submit_review, _wizard


def _jpeg():
    out = io.BytesIO()
    Image.new("RGB", (320, 240), (90, 140, 190)).save(out, "JPEG")
    return out.getvalue()


def _delete_named(names):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE username = ANY(%s)", (list(names),))
        conn.commit()


def _human_pass(uid):
    with _db() as conn:
        ok, started = hvs.begin_human_verification(conn, uid)
        assert ok, started
        ok, started = hvs.submit_human_verification(conn, uid, ip="127.0.0.1")
        assert ok and started.get("state") == "pending", started
        image = _jpeg()
        while True:
            status = hvs.namvibe_human_challenge_status(conn, uid)
            if status["status"] == "passed":
                return
            step = status["step"]
            evidence = {
                "detector": "local_landmarker", "face_count": 1,
                "landmarks_present": True, "confidence": 0.9,
                "consecutive_frames": 5, "yaw": 0.0,
            }
            if step == "CENTER":
                evidence["centered"] = True
            elif step in ("TURN_LEFT", "TURN_RIGHT"):
                evidence.update({
                    "baseline_yaw": 0.0,
                    "peak_yaw_delta": -0.5 if step == "TURN_LEFT" else 0.5,
                    "supporting_signals": 2, "valid_frame_count": 4,
                    "duration_ms": 600,
                })
            elif step == "RECENTER":
                evidence.update({"centered": True, "delta_yaw": 0.0, "consecutive_frames": 4})
            else:
                evidence["object"] = status["object_target"]
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE namvibe_human_challenge SET step_started_at=NOW()-INTERVAL '1 second' "
                    "WHERE user_id=%s", (uid,)
                )
            ok, result = hvs.submit_namvibe_human_action(
                conn, uid, step, evidence,
                challenge_nonce=status["challenge_nonce"], step_index=status["step_index"],
            )
            assert ok, result
            if result.get("pending_evidence_type"):
                ok, _ = hvs.store_namvibe_human_evidence(
                    conn, uid, result["pending_evidence_type"],
                    status["challenge_nonce"], image, "image/jpeg",
                )
                assert ok


def _complete_onboarding(client, username):
    # Each POST is the same supported onboarding route; no database flags are
    # changed directly by this test.
    forms = [
        {"step": "0", "username": username},
        {"step": "1", "first_name": "Journey", "age": "31", "gender": "other", "location": "Windhoek"},
        {"step": "2", "location": "Windhoek", "country": "Namibia"},
        {"step": "3", "photo_url": "https://example.test/local-avatar.jpg"},
        {"step": "4", "bio": "Local journey test profile."},
        {"step": "5", "personal_story": "A local test story."},
        {"step": "6"}, {"step": "7"}, {"step": "8"}, {"step": "9"}, {"step": "10"}, {"step": "11"},
    ]
    for form in forms:
        page = client.get("/profile/onboarding")
        assert page.status_code == 200
        with client.session_transaction() as sess:
            form["_csrf_token"] = sess.get("_csrf_token", "")
        assert form["_csrf_token"]
        response = client.post("/profile/onboarding", data=form,
                               headers={"X-CSRF-Token": form["_csrf_token"]})
        assert response.status_code == 302


def _login(client, email, password):
    page = client.get("/auth/login")
    assert page.status_code == 200
    token = _csrf(page.get_data(as_text=True))
    response = client.post(
        "/auth/login",
        data={"email": email, "password": password, "_csrf_token": token},
        headers={"X-CSRF-Token": token},
    )
    assert response.status_code in (302, 303)


def test_two_users_complete_supported_journey_and_social_access():
    names = ("nv_e2e_user_a", "nv_e2e_user_b")
    _delete_named(names)
    with _WaEnv(active=True):
        clients = []
        user_ids = []
        try:
            for index, username in enumerate(names):
                client = app.test_client()
                clients.append(client)
                ip = {"environ_base": {"REMOTE_ADDR": f"10.240.{index + 30}.{int(uuid.uuid4().hex[:2], 16) + 1}"}}
                uid = _wizard(client, ip, username, f"{username}@namvibe.test", password="Journey-Pass-2026!")
                user_ids.append(uid)
                _human_pass(uid)
                _pass_whatsapp(client, ip, uid)
                assert _submit_review(client, ip) == 302

                # Verification + consent now unlocks the onboarding route but
                # not finished-user features.
                assert "/profile/onboarding" in client.get("/profile").headers["Location"]
                assert "/profile/onboarding" in client.get("/matches").headers["Location"]
                assert "/profile/onboarding" in client.get("/messages").headers["Location"]
                assert client.get("/profile/onboarding").status_code == 200

                _login(client, f"{username}@namvibe.test", "Journey-Pass-2026!")
                _complete_onboarding(client, username)
                with _db() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT completed, step FROM profile_onboarding WHERE user_id=%s", (uid,))
                        onboarding_row = cur.fetchone()
                assert onboarding_row == (True, 11), onboarding_row
                with client.session_transaction() as sess:
                    session_uid = sess.get("user_id")
                with _db() as conn:
                    from services.authz_service import resolve_user_state
                    resolved_state = resolve_user_state(conn, uid)
                    with conn.cursor() as cur:
                        cur.execute("SELECT account_status, verified FROM users WHERE id=%s", (uid,))
                        account_row = cur.fetchone()
                profile_response = client.get("/profile", follow_redirects=False)
                assert profile_response.status_code == 200, (profile_response.headers.get("Location"), account_row, resolved_state, session_uid)
                assert client.get("/matches").status_code == 200
                assert client.get("/messages").status_code == 200

            with _db() as conn:
                like_user(conn, user_ids[0], user_ids[1], "like")
                like_user(conn, user_ids[1], user_ids[0], "like")
                conn.commit()
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM matches WHERE (user_id_1=%s AND user_id_2=%s) "
                        "OR (user_id_1=%s AND user_id_2=%s)",
                        (user_ids[0], user_ids[1], user_ids[1], user_ids[0]),
                    )
                    assert cur.fetchone(), "mutual match was not created"
                message = send_message(conn, user_ids[0], user_ids[1], "journey message", idempotency_key="journey-a-b")
                assert message
                conn.commit()
                with conn.cursor() as cur:
                    cur.execute("SELECT content FROM messages WHERE id=%s", (message["message_id"],))
                    assert cur.fetchone()[0] == "journey message"
        finally:
            _delete_named(names)
