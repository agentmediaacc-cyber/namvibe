"""WebRTC/API route tests for the calling system (via test_client)."""
import pytest

from conftest import _ensure_test_user


class TestCallRoutes:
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
                cur.execute("DELETE FROM call_events WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM call_history WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM missed_calls WHERE user_id = %s OR caller_id = %s", (uid, uid))
                cur.execute("DELETE FROM call_recordings WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM call_devices WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM calls WHERE caller_id = %s", (uid,))
                cur.execute("DELETE FROM call_members WHERE user_id = %s", (uid,))

    def _client(self, uid, username="callee"):
        from app import app
        client = app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = uid
            s["username"] = username
            s["_csrf_token"] = "test-csrf-token"
        return client

    def _csrf(self):
        return {"X-CSRF-Token": "test-csrf-token"}

    def test_create_requires_auth(self):
        from app import app
        client = app.test_client()
        r = client.post("/api/calls/create", json={"callee_id": 1})
        assert r.status_code in (401, 403)

    def test_create_missing_csrf_fails(self):
        from app import app
        from app import _db
        a = self._u("wr_nocsrf_a")
        b = self._u("wr_nocsrf_b")
        with _db() as conn:
            self._clean(conn, a, b)
        client = self._client(a)
        r = client.post("/api/calls/create", json={"callee_id": b})
        assert r.status_code == 403

    def test_create_call_route(self):
        from app import app, _db
        a = self._u("wr_cr_a")
        b = self._u("wr_cr_b")
        with _db() as conn:
            self._clean(conn, a, b)
        client = self._client(a)
        r = client.post("/api/calls/create", json={"callee_ids": [b], "call_type": "voice"}, headers=self._csrf())
        assert r.status_code == 201
        data = r.get_json()
        assert data["ok"] is True
        call_id = data["call_id"]
        return call_id

    def test_get_call_route(self):
        from app import app, _db
        a = self._u("wr_get_a")
        b = self._u("wr_get_b")
        with _db() as conn:
            self._clean(conn, a, b)
        client = self._client(a)
        r = client.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        r = client.get(f"/api/calls/{call_id}")
        assert r.status_code == 200
        assert r.get_json()["status"] == "ringing"

    def test_get_call_not_member(self):
        from app import app, _db
        a = self._u("wr_gnm_a")
        b = self._u("wr_gnm_b")
        c = self._u("wr_gnm_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
        ca = self._client(a)
        r = ca.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        cc = self._client(c)
        r = cc.get(f"/api/calls/{call_id}")
        assert r.status_code == 404

    def test_accept_route(self):
        from app import app, _db
        a = self._u("wr_acc_a")
        b = self._u("wr_acc_b")
        with _db() as conn:
            self._clean(conn, a, b)
        ca = self._client(a)
        r = ca.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        cb = self._client(b)
        r = cb.post(f"/api/calls/{call_id}/accept", headers=self._csrf())
        assert r.status_code == 200
        assert r.get_json()["ok"] is True
        r = cb.get(f"/api/calls/{call_id}")
        assert r.get_json()["status"] == "ongoing"

    def test_end_route(self):
        from app import app, _db
        a = self._u("wr_end_a")
        b = self._u("wr_end_b")
        with _db() as conn:
            self._clean(conn, a, b)
        ca = self._client(a)
        r = ca.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        r = ca.post(f"/api/calls/{call_id}/end", headers=self._csrf())
        assert r.status_code == 200
        r = ca.get(f"/api/calls/{call_id}")
        assert r.get_json()["status"] == "ended"

    def test_token_route_403_for_outsider(self):
        from app import app, _db
        a = self._u("wr_tok_a")
        b = self._u("wr_tok_b")
        c = self._u("wr_tok_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
        ca = self._client(a)
        r = ca.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        cc = self._client(c)
        r = cc.get(f"/api/calls/{call_id}/token")
        assert r.status_code == 403

    def test_history_route(self):
        from app import app, _db
        a = self._u("wr_hist_a")
        b = self._u("wr_hist_b")
        with _db() as conn:
            self._clean(conn, a, b)
        ca = self._client(a)
        r = ca.post("/api/calls/create", json={"callee_ids": [b]}, headers=self._csrf())
        call_id = r.get_json()["call_id"]
        ca.post(f"/api/calls/{call_id}/end", headers=self._csrf())
        r = ca.get("/api/calls/history")
        assert r.status_code == 200
        assert any(c["call_id"] == call_id for c in r.get_json()["history"])

    def test_webrtc_config_route(self):
        from app import app
        client = app.test_client()
        r = client.get("/api/calls/webrtc-config")
        assert r.status_code == 200
        data = r.get_json()
        assert data
        import os
        secret = os.environ.get("LIVEKIT_API_SECRET")
        if secret:
            assert secret not in r.get_data(as_text=True)

    def test_history_page(self):
        from app import app
        a = self._u("wr_page_a")
        with app.app_context():
            from app import _db
            with _db() as conn:
                self._clean(conn, a)
        client = self._client(a)
        r = client.get("/calls/history")
        assert r.status_code == 200
        assert "Call History" in r.get_data(as_text=True)

    def test_devices_route(self):
        from app import app, _db
        a = self._u("wr_dev_a")
        with _db() as conn:
            self._clean(conn, a)
        client = self._client(a)
        r = client.post("/api/calls/devices",
                        json={"device_type": "audio_input", "device_id": "mic-x", "device_label": "Test Mic"},
                        headers=self._csrf())
        assert r.status_code == 200
        r = client.get("/api/calls/devices")
        assert any(d["device_type"] == "audio_input" for d in r.get_json()["devices"])
