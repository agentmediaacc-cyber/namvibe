#!/bin/zsh
set -euo pipefail

TARGET="/Users/admin/Desktop/NamVibeReleases/0ffe78b-prod-20260930-r6"
EXPECTED="0ffe78bfdd75a3c840fa024d47e9ebfc03dc9bff"

actual=$(git -C "$TARGET" rev-parse HEAD)
if [[ "$actual" != "$EXPECTED" ]]; then
  print -u2 "Refusing rollback: verified live target changed"
  exit 1
fi

print "Rollback target verified: $TARGET ($actual)"
print "Restore the launcher's release target to this directory, then run:"
print 'launchctl kickstart -k gui/$(id -u)/com.namvibe.gunicorn'
