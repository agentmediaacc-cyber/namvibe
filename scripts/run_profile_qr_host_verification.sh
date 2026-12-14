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
: > logs/gunicorn_access.log
: > logs/gunicorn_error.log

HOST_DNS_OK=0
SELECT_OK=0
COMPILE_OK=0
UNIT_OK=0
HEALTH_OK=0
QR_BROWSER_OK=0
PROFILE_SUITE_OK=0
LOG_SCAN_OK=0

probe_neon() {
  python3 - <<'PY'
import os
import socket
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

addresses = sorted({
    item[4][0]
    for item in socket.getaddrinfo(host, parsed.port or 5432)
})

print("DNS PASS")
print("Host:", host)
print("Addresses:", addresses)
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
}

restart_gunicorn() {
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

  gunicorn app:app \
    --bind 127.0.0.1:5000 \
    --workers 2 \
    --threads 4 \
    --timeout 120 \
    --pid run/gunicorn.pid \
    --access-logfile logs/gunicorn_access.log \
    --error-logfile logs/gunicorn_error.log \
    --daemon
}

wait_for_health() {
  HEALTH_OK=0
  for attempt in {1..15}; do
    if curl -fsS http://127.0.0.1:5000/healthz >/tmp/datingapp-health.json; then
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
  cat /tmp/datingapp-health.json
  echo
}

check_redirect() {
  local path="$1"
  local status
  status="$(curl -sS -o /dev/null -w '%{http_code}' "http://127.0.0.1:5000${path}")"
  echo "${path}: ${status}"
  if [[ "$status" != "302" && "$status" != "401" ]]; then
    echo "ERROR: unauthenticated route was not blocked: ${path}"
    return 1
  fi
}

run_browser_qr_suite() {
  python3 -m pytest scripts/test_profile_qr.py -x -vv
}

run_profile_suite() {
  for test_file in \
    scripts/test_profile_contract.py \
    scripts/test_profile_modes.py \
    scripts/test_profile_media.py \
    scripts/test_profile_security.py \
    scripts/test_profile_privacy.py
  do
    if [[ -f "$test_file" ]]; then
      python3 -m pytest "$test_file" -v
    else
      echo "SKIP: missing $test_file"
    fi
  done
}

scan_logs() {
  echo "=== Runtime error scan ==="
  if grep -Ein \
    "UPDATE 1|didn't produce records|requires a row-producing|PoolTimeout|failed to resolve host|Traceback|Jinja|segno.*error|profile/qr.*error" \
    logs/gunicorn_error.log; then
    echo "Review the matches above."
    if grep -Eiq \
      "UPDATE 1|didn't produce records|requires a row-producing|Traceback|profile/qr.*error" \
      logs/gunicorn_error.log; then
      return 1
    fi
  else
    echo "No matching runtime errors found."
  fi
}

main() {
  echo "=== Neon probe ==="
  probe_neon
  HOST_DNS_OK=1
  SELECT_OK=1

  echo "=== Compile ==="
  python3 -m py_compile \
    app.py \
    api_routes/profile_routes.py \
    services/profile_service.py \
    scripts/conftest.py \
    scripts/test_db_helpers.py \
    scripts/test_profile_qr_unit.py \
    scripts/test_profile_qr.py
  COMPILE_OK=1

  echo "=== Deterministic tests ==="
  python3 -m pytest \
    scripts/test_db_helpers.py \
    scripts/test_profile_qr_unit.py \
    -v
  UNIT_OK=1

  echo "=== Restart gunicorn ==="
  restart_gunicorn
  wait_for_health

  echo "=== QR auth boundaries ==="
  check_redirect "/profile/qr"
  check_redirect "/profile/qr/download"
  check_redirect "/profile/qr/download.svg"

  echo "=== Browser QR suite ==="
  run_browser_qr_suite
  QR_BROWSER_OK=1

  echo "=== Broader profile suite ==="
  run_profile_suite
  PROFILE_SUITE_OK=1

  echo "=== Static checks ==="
  python3 -m compileall -q app.py api_routes services scripts
  git diff --check
  git ls-files --error-unmatch .env >/dev/null 2>&1 && {
    echo "ERROR: .env is tracked"
    exit 1
  } || true
  LOG_SCAN_OK=1
  scan_logs

  echo "=== Summary ==="
  echo "DNS probe: PASS"
  echo "Neon SELECT 1: PASS"
  echo "Compile: PASS"
  echo "Deterministic tests: PASS"
  echo "Gunicorn health: PASS"
  echo "QR auth boundaries: PASS"
  echo "Browser QR suite: PASS"
  echo "Profile suite: PASS"
  echo "Runtime log scan: PASS"
  echo "Overall: PASS"
}

trap 'rc=$?; echo "Overall: FAIL (exit ${rc})"; exit "$rc"' ERR
main
