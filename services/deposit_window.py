"""Database time controls acceptance. The countdown only guides the user."""
from datetime import timedelta
from functools import wraps

import psycopg
from flask import flash, redirect


def expire(db):
    return db.execute("SELECT expire_wallet_deposits()").fetchone()[0]


def deadline(created):
    return created + timedelta(minutes=5)


def on_timeout(path):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            try:
                return view(*args, **kwargs)
            except psycopg.Error as exc:
                if exc.sqlstate != "NV005":
                    raise
                # The transaction (including any provisional wallet credit) rolled back.
                from api_routes.staff_admin_routes import _db
                with _db() as db:
                    expire(db)
                flash("Deposit closed. If money was sent, contact support before sending again.")
                return redirect(path,303)
        return wrapped
    return decorate
