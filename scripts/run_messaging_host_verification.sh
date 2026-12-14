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
BASE_URL="${BASE_URL:-http://127.0.0.1:5000}"
VERIFICATION_REPO="${VERIFICATION_REPO:-$REPO}"

python3 -m py_compile scripts/messaging_host_verifier.py scripts/test_messaging_host_verifier.py

assert_schema() {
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

checks = {
    "messages.content": "SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'content'",
    "messages.client_request_id": "SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'client_request_id'",
    "messages.is_read": "SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'is_read'",
    "messages.delivered_at": "SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'delivered_at'",
    "messages.read_at": "SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'read_at'",
    "conversation_participants.last_read_message_id": "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversation_participants' AND column_name = 'last_read_message_id'",
    "conversation_participants.last_seen_at": "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversation_participants' AND column_name = 'last_seen_at'",
    "conversation_participants.archived_at": "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversation_participants' AND column_name = 'archived_at'",
    "conversation_participants.muted_until": "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversation_participants' AND column_name = 'muted_until'",
    "conversation_participants.pinned_at": "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversation_participants' AND column_name = 'pinned_at'",
    "message_read_receipts": "SELECT 1 FROM information_schema.tables WHERE table_name = 'message_read_receipts'",
    "message_reactions": "SELECT 1 FROM information_schema.tables WHERE table_name = 'message_reactions'",
    "message_drafts": "SELECT 1 FROM information_schema.tables WHERE table_name = 'message_drafts'",
    "message_typing_state": "SELECT 1 FROM information_schema.tables WHERE table_name = 'message_typing_state'",
    "conversation_pair_unique": "SELECT 1 FROM pg_indexes WHERE tablename = 'conversations' AND indexname = 'idx_conversations_pair_unique'",
    "message_request_unique": "SELECT 1 FROM pg_indexes WHERE tablename = 'messages' AND indexname = 'idx_messages_sender_request_unique'",
}

with psycopg.connect(url, connect_timeout=10) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        if cur.fetchone() != (1,):
            raise SystemExit("SELECT 1 failed")
        print("Neon SELECT 1 PASS")
        print("Hostname:", host)
        for label, sql in checks.items():
            cur.execute(sql)
            ok = cur.fetchone() is not None
            print(f"{label}: {'PASS' if ok else 'FAIL'}")
            if not ok:
                raise SystemExit(f"Missing schema object: {label}")
PY
}

check_socketio_handshake() {
python3 - <<'PY'
import os
import tempfile
import urllib.request
import sys
from pathlib import Path

repo = Path.cwd()
sys.path.insert(0, str(repo / "scripts"))

from messaging_host_verifier import parse_socketio_open_packet

base_url = os.getenv("BASE_URL", "http://127.0.0.1:5000").rstrip("/")
url = f"{base_url}/socket.io/?EIO=4&transport=polling"

headers_fd, headers_path = tempfile.mkstemp(prefix="messaging-handshake-", suffix=".headers")
body_fd, body_path = tempfile.mkstemp(prefix="messaging-handshake-", suffix=".body")
os.close(headers_fd)
os.close(body_fd)

request = urllib.request.Request(url)
with urllib.request.urlopen(request, timeout=15) as response:
    status = response.status
    body = response.read().decode("utf-8", "replace")

    with Path(body_path).open("w", encoding="utf-8") as fh:
        fh.write(body)
    with Path(headers_path).open("w", encoding="utf-8") as fh:
        for key, value in response.headers.items():
            fh.write(f"{key}: {value}\n")

handshake = parse_socketio_open_packet(status, body)
print("Socket.IO polling handshake: PASS")
print("Transport: polling")
print("Upgrade advertised:", ",".join(handshake.upgrades) if handshake.upgrades else "none")
print("Session issued: yes")
print("Ping timeout:", handshake.ping_timeout)
print("Ping interval:", handshake.ping_interval)

try:
    Path(headers_path).unlink(missing_ok=True)
    Path(body_path).unlink(missing_ok=True)
except Exception:
    pass
PY
}

python3 -m py_compile app.py api_routes/messages_routes.py api_routes/messages_socket.py services/messaging_service.py scripts/test_messages_engine.py scripts/test_messages_socket.py scripts/test_messages_browser.py
python3 -m pytest scripts/test_messages_engine.py -v
python3 -m pytest scripts/test_messages_socket.py -v

assert_schema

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

gunicorn app:app --bind 127.0.0.1:5000 --workers 1 --threads 4 --timeout 120 --pid run/gunicorn.pid --access-logfile logs/gunicorn_access.log --error-logfile logs/gunicorn_error.log --daemon

GUNICORN_PID="$(cat run/gunicorn.pid 2>/dev/null || true)"
for attempt in $(seq 1 30); do
  if curl -fsS "${BASE_URL}/healthz" >/tmp/datingapp-messaging-health.json 2>/dev/null; then
    break
  fi

  if [[ -n "${GUNICORN_PID}" ]] && ! kill -0 "${GUNICORN_PID}" 2>/dev/null; then
    echo "Gunicorn exited during startup"
    tail -n 200 logs/gunicorn_error.log || true
    exit 1
  fi

  if [[ "${attempt}" -eq 30 ]]; then
    echo "Gunicorn did not become healthy"
    tail -n 200 logs/gunicorn_error.log || true
    exit 1
  fi

  sleep 1
done

curl -fsS "${BASE_URL}/healthz" >/dev/null
curl -I "${BASE_URL}/messages" >/dev/null
curl -I "${BASE_URL}/messages/otheruser" >/dev/null

check_socketio_handshake

python3 -m pytest scripts/test_messages_browser.py -v

grep -Ein "Traceback|ERROR|CRITICAL|Socket.IO|messages|exception" logs/gunicorn_error.log || true
git diff --check
rm -rf run
git status --short
echo "Overall: PASS"
