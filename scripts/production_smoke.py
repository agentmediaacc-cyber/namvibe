"""Single-run, resumable production smoke-test primitives.

This module deliberately contains no credentials and does not invent a
cleanup path.  The operator supplies an explicit run id; the database lock
and deterministic username make a retry safe after an ambiguous HTTP result.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql


SMOKE_LOCK_KEY = 782341908
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
SMOKE_USERNAME_RE = re.compile(r"^prod_smoke_[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")


class SmokeRunError(RuntimeError):
    """A fail-closed smoke-run condition."""


def deterministic_username(run_id: str) -> str:
    if not RUN_ID_RE.fullmatch(run_id):
        raise SmokeRunError("run id must be an explicit safe identifier")
    username = f"prod_smoke_{run_id}"
    if len(username) > 30 or not SMOKE_USERNAME_RE.fullmatch(username):
        raise SmokeRunError("deterministic smoke username is not valid")
    return username


@dataclass
class SmokeLock:
    conn: psycopg.Connection
    key: int = SMOKE_LOCK_KEY
    acquired: bool = False

    def acquire(self) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (self.key,))
            self.acquired = bool(cur.fetchone()[0])
        return self.acquired

    def release(self) -> None:
        if not self.acquired:
            return
        with self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(%s)", (self.key,))
        self.acquired = False

    def __enter__(self):
        if not self.acquire():
            raise SmokeRunError("another production smoke run already holds the lock")
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.release()


def existing_user_count(conn, username: str, table: str = "users") -> int:
    if not SMOKE_USERNAME_RE.fullmatch(username):
        raise SmokeRunError("refusing to query a non-smoke username")
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT COUNT(*) FROM {} WHERE username = %s").format(
                sql.Identifier(table)
            ),
            (username,),
        )
        return int(cur.fetchone()[0])


def registration_decision(conn, username: str, table: str = "users") -> str:
    """Return CREATE or RESUME; refuse duplicate deterministic identities."""
    count = existing_user_count(conn, username, table)
    if count == 0:
        return "CREATE"
    if count == 1:
        return "RESUME"
    raise SmokeRunError("more than one deterministic smoke account exists")


def verify_created_once(conn, username: str, table: str = "users") -> None:
    if existing_user_count(conn, username, table) != 1:
        raise SmokeRunError("smoke registration did not produce exactly one account")


def post_once(url: str, data: bytes, headers: dict[str, str] | None = None,
              timeout: float = 30.0) -> tuple[int, bytes]:
    """Submit one request.  Transport ambiguity is never retried here."""
    request = urllib.request.Request(url, data=data, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SmokeRunError(
            "registration response was ambiguous; query the deterministic username before any retry"
        ) from exc


def write_state(path: Path, state: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"state": state}) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_state(path: Path) -> str:
    if not path.exists():
        return "NOT_STARTED"
    try:
        return str(json.loads(path.read_text(encoding="utf-8"))["state"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise SmokeRunError("invalid smoke state file") from exc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--check-existing", action="store_true")
    args = parser.parse_args(argv)
    username = deterministic_username(args.run_id)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        with SmokeLock(conn):
            decision = registration_decision(conn, username)
            if args.check_existing:
                print(f"{decision} {username}")
                return 0
            if decision == "CREATE":
                raise SmokeRunError("registration flow must be explicitly implemented by the operator")
            if args.state_file:
                print(f"RESUME {username} state={read_state(args.state_file)}")
            else:
                print(f"RESUME {username}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SmokeRunError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        raise SystemExit(75)
