#!/usr/bin/env bash
set -Eeuo pipefail

REPO="/Users/admin/Desktop/DatingApp"
ROOT_OUT="${ROOT_OUT:-/private/tmp/datingapp-messaging-verification}"
RUN_ID="$(date +%Y%m%d-%H%M%S)-$$"
OUT_DIR="${ROOT_OUT}/${RUN_ID}"
WORKTREE="${OUT_DIR}/repo"
LOG_FILE="${OUT_DIR}/verification.log"
STATUS_FILE="${OUT_DIR}/status.txt"
HEAD_FILE="${OUT_DIR}/git-head.txt"
PATCH_FILE="${OUT_DIR}/working-tree.patch"

mkdir -p "$OUT_DIR"

if [[ ! -d "$REPO/.git" ]]; then
  echo "ERROR: repository not found at $REPO" | tee -a "$LOG_FILE"
  exit 1
fi

EXPECTED_BRANCH="$(git -C "$REPO" branch --show-current)"
EXPECTED_COMMIT="$(git -C "$REPO" rev-parse HEAD)"
SOURCE_DIRTY="$(git -C "$REPO" status --short)"

if [[ -n "$SOURCE_DIRTY" ]]; then
  git -C "$REPO" diff --binary > "$PATCH_FILE"
fi

{
  echo "Branch: $EXPECTED_BRANCH"
  echo "Commit: $EXPECTED_COMMIT"
  echo "Run ID: $RUN_ID"
  echo "Verification repository: $WORKTREE"
  echo "Verification commit: $EXPECTED_COMMIT"
  echo "Gunicorn bind: 127.0.0.1:5000"
  echo "Base commit: $EXPECTED_COMMIT"
  echo "Source tree dirty before launch: $([[ -n "$SOURCE_DIRTY" ]] && echo yes || echo no)"
  echo "Patch applied: pending"
} > "$OUT_DIR/run-info.txt"

if [[ ! -f "$REPO/.env" ]]; then
  echo "ERROR: missing .env in repository root" | tee -a "$LOG_FILE"
  exit 1
fi

git clone --local "$REPO" "$WORKTREE" >/dev/null
cp "$REPO/.env" "$WORKTREE/.env"

git -C "$WORKTREE" checkout "$EXPECTED_BRANCH" >/dev/null

BASE_COMMIT="$(git -C "$WORKTREE" rev-parse HEAD)"
BASE_BRANCH="$(git -C "$WORKTREE" branch --show-current)"

if [[ "$BASE_BRANCH" != "$EXPECTED_BRANCH" ]]; then
  echo "ERROR: branch mismatch: $BASE_BRANCH" | tee -a "$LOG_FILE"
  exit 1
fi

if [[ "$BASE_COMMIT" != "$EXPECTED_COMMIT" ]]; then
  echo "ERROR: commit mismatch: $BASE_COMMIT != $EXPECTED_COMMIT" | tee -a "$LOG_FILE"
  exit 1
fi

if [[ -f "$PATCH_FILE" ]]; then
  git -C "$WORKTREE" apply --binary "$PATCH_FILE"
  git -C "$WORKTREE" add -A
  git -C "$WORKTREE" -c user.name="NamVibe Verification" -c user.email="verification@namvibe.local" commit -m "temp messaging verification patch" >/dev/null
  {
    echo "Patch applied: yes"
  } >> "$OUT_DIR/run-info.txt"
else
  {
    echo "Patch applied: no"
  } >> "$OUT_DIR/run-info.txt"
fi

ACTUAL_COMMIT="$(git -C "$WORKTREE" rev-parse HEAD)"
{
  echo "$ACTUAL_COMMIT"
} > "$HEAD_FILE"

ACTUAL_STATUS="$(git -C "$WORKTREE" status --short)"

if [[ -n "$ACTUAL_STATUS" ]]; then
  echo "ERROR: cloned worktree is dirty" | tee -a "$LOG_FILE"
  git -C "$WORKTREE" status --short | tee -a "$LOG_FILE"
  exit 1
fi

pushd "$WORKTREE" >/dev/null
echo "=== Launching messaging host verification ===" | tee -a "$LOG_FILE"
if bash scripts/run_messaging_host_verification.sh 2>&1 | tee -a "$LOG_FILE"; then
  rc=0
else
  rc="${PIPESTATUS[0]}"
fi
echo "$rc" > "$STATUS_FILE"
popd >/dev/null

if [[ "$rc" -eq 0 ]]; then
  echo "Overall: PASS"
else
  echo "Overall: FAIL"
fi

exit "$rc"
