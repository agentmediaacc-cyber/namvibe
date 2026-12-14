"""Gunicorn lifecycle hooks for NamVibe worker readiness."""

import time


def post_worker_init(worker):
    """Fail the worker before traffic if bounded schema readiness fails."""
    from app import initialize_schema_ready

    started = time.perf_counter()
    initialize_schema_ready()
    worker.log.info(
        "NamVibe worker ready: pid=%s elapsed_ms=%.1f",
        worker.pid,
        (time.perf_counter() - started) * 1000,
    )

# The local tunnel can reuse a socket just as gthread expires it, producing
# intermittent resets on otherwise healthy reads. Close each HTTP response
# cleanly on loopback. Upgraded WebSockets have their own lifetime.
keepalive = 0
