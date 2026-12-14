def _register(username):
    """Create a real account row + server-signed session cookie directly, then
    exercise the live HTTP report flow with it.

    Registering through the wizard is intentionally avoided here: the wizard is
    rate-limited to a handful of account creations per device/hour, which would
    make the suite environment-dependent. The reporting surface under test is
    unchanged — it still hits the live server with a genuine session, CSRF
    token, and real report rows.
    """
    uid = _ensure_test_user(username)
    cookie = _get_profile_cookies(username)
    client = Session()
    if cookie.get("session"):
        client.cookies["session"] = cookie["session"]
    client.uid = uid
    return client
