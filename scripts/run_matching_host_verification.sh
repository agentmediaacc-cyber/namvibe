#!/usr/bin/env bash
set -Eeuo pipefail

REPO="/Users/admin/Desktop/DatingApp"
cd "$REPO"

if [[ ! -f "venv/bin/activate" ]]; then
  echo "ERROR: virtual environment not found"
  exit 1
fi

source venv/bin/activate

mkdir -p logs run

python3 - <<'PY'
import os
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from dotenv import load_dotenv

repo = Path.cwd()
env_file = repo / ".env"
if not env_file.is_file():
    raise SystemExit(f"Missing environment file: {env_file}")

load_dotenv(dotenv_path=env_file)
url = os.getenv("DATABASE_URL", "").strip()
if not url:
    raise SystemExit("DATABASE_URL is not configured")

parsed = urlparse(url)
host = parsed.hostname
if not host:
    raise SystemExit("DATABASE_URL does not contain a hostname")

print("Host:", host)
print("Database:", parsed.path.lstrip("/"))
print("Port:", parsed.port or 5432)

with psycopg.connect(url, connect_timeout=10) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        result = cur.fetchone()

if not result or result[0] != 1:
    raise SystemExit(f"Unexpected SELECT 1 result: {result!r}")

print("Neon SELECT 1 PASS")
PY

python3 -m py_compile \
  app.py \
  api_routes/matching_routes.py \
  services/matching_service.py \
  scripts/test_matching_engine.py \
  scripts/test_matching_browser.py

python3 -m pytest \
  scripts/test_matching_engine.py \
  -v

if [[ -f run/gunicorn.pid ]]; then
  PID="$(cat run/gunicorn.pid 2>/dev/null || true)"
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    kill -TERM "$PID"
    sleep 3
  fi
  rm -f run/gunicorn.pid
fi

pkill -f "gunicorn app:app.*127.0.0.1:5000" 2>/dev/null || true
sleep 2

: > logs/gunicorn_access.log
: > logs/gunicorn_error.log

gunicorn app:app \
  --bind 127.0.0.1:5000 \
  --workers 2 \
  --threads 4 \
  --timeout 120 \
  --pid run/gunicorn.pid \
  --access-logfile logs/gunicorn_access.log \
  --error-logfile logs/gunicorn_error.log \
  --daemon

HEALTH_OK=0
for attempt in {1..15}; do
  if curl -fsS http://127.0.0.1:5000/healthz >/tmp/datingapp-matching-health.json; then
    HEALTH_OK=1
    break
  fi
  sleep 2
done

if [[ "$HEALTH_OK" -ne 1 ]]; then
  echo "Gunicorn health verification failed"
  tail -150 logs/gunicorn_error.log || true
  exit 1
fi

echo "Gunicorn health PASS"
cat /tmp/datingapp-matching-health.json
echo

python3 - <<'PY'
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
from conftest import _get_profile_cookies

cookies = _get_profile_cookies()
print("Cookies loaded:", sorted(cookies))
PY

check_redirect() {
  local path="$1"
  local status
  status="$(curl -sS -o /dev/null -w '%{http_code}' "http://127.0.0.1:5000${path}")"
  echo "${path}: ${status}"
  if [[ "$status" != "302" && "$status" != "401" ]]; then
    echo "ERROR: unauthenticated route was not blocked: ${path}"
    exit 1
  fi
}

check_redirect "/matches"
check_redirect "/matches/preferences"

python3 -m pytest scripts/test_matching_browser.py -v

grep -Ein \
  "Traceback|500 |profile/|matches|UndefinedColumn|exception" \
  logs/gunicorn_error.log || true

git diff --check
git status --short
git diff --stat

echo "Overall: PASS"
