from app import app, notify_me


def test_missing_and_retired_pages():
    with app.test_client() as client:
        for url in ("/this-page-is-missing", "/coming-soon/no-such-feature"):
            response = client.get(url)
            assert response.status_code == 404
            assert b'Back to NamVibe' in response.data
            assert b'Notify Me' not in response.data
        response = client.get("/api/this-page-is-missing")
        assert response.status_code == 404 and response.json["error"] == "not_found"
        for feature in ("dating", "live", "reels", "events", "communities"):
            response = client.get("/coming-soon/" + feature)
            assert response.status_code == 302 and response.location == "/" + feature
        assert client.get("/report").location == "/help"


def test_old_form_never_confirms_subscription():
    with app.test_request_context("/api/notify-me", method="POST"):
        response, status = notify_me()
        assert status == 410 and response.json.get("error")
