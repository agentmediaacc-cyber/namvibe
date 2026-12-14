"""Small shared helpers for provider configuration and callback URLs."""
import os
from urllib.parse import urlparse


def callback_base_url():
    """Use NamVibe's existing canonical external-base-url resolution."""
    from services.registration_service import _app_base_url
    return _app_base_url().rstrip("/")


def callback_base_is_safe(base_url):
    parsed = urlparse(base_url or "")
    if parsed.scheme == "https" and parsed.netloc:
        return True
    # Local HTTP is allowed only for isolated development/test servers.
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        return False
    environment = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or
                   os.getenv("FLASK_ENV") or "").strip().lower()
    return environment in {"", "development", "test", "testing", "local"}
