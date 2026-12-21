"""Gunicorn lifecycle hooks for NamVibe worker readiness."""

import time


def post_worker_init(worker):
    """Fail the worker before traffic if bounded schema readiness fails."""
    from app import initialize_schema_ready

    started = time.perf_counter()
    initialize_schema_ready()
    post_worker_background(worker)
    worker.log.info(
        "NamVibe worker ready: pid=%s elapsed_ms=%.1f",
        worker.pid,
        (time.perf_counter() - started) * 1000,
    )

# The local tunnel can reuse a socket just as gthread expires it, producing
# intermittent resets on otherwise healthy reads. Close each HTTP response
# cleanly on loopback. Upgraded WebSockets have their own lifetime.
keepalive = 0


def post_worker_background(worker):
    """Run the single-worker cloud service's maintenance jobs."""
    import os
    import threading
    if os.getenv("NAMVIBE_CLOUD_JOBS") != "1":
        return
    from app import _db
    from services.deposit_window import expire
    from services.post_service import publish_scheduled_posts
    from scripts.campaign_sync import sync_campaigns

    def maintain():
        while worker.alive:
            try:
                with _db() as conn:
                    expire(conn)
                with _db() as conn:
                    publish_scheduled_posts(conn)
            except Exception as exc:
                worker.log.error("Cloud maintenance failure: %s", type(exc).__name__)
            time.sleep(45)

    threading.Thread(target=maintain, daemon=True).start()
    if os.getenv("NV_CAMPAIGN_INDEX") and not os.path.isfile("/data/marketing/.complete"):
        threading.Thread(target=sync_campaigns, daemon=True).start()
