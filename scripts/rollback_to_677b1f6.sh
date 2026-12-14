#!/bin/zsh
set -euo pipefail
OLD_RELEASE="/Users/admin/Desktop/NamVibeReleases/677b1f6-login-routing-20260930"
EXPECTED_HEAD="677b1f6c0c497d227f14e4e2ef7c72ca6662f002"
test -d "$OLD_RELEASE"
test "$(git -C "$OLD_RELEASE" rev-parse HEAD)" = "$EXPECTED_HEAD"
echo "Rollback target verified: $OLD_RELEASE ($EXPECTED_HEAD)"
echo 'Restore the launcher to this release, then kickstart com.namvibe.gunicorn.'
