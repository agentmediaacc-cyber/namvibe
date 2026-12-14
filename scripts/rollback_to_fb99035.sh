#!/bin/zsh
set -euo pipefail
OLD_RELEASE="/Users/admin/Desktop/NamVibeReleases/fb99035-platform-owner-rbac-20260930"
EXPECTED_HEAD="fb9903543cdaeee8c8893e4848c8389bd21cbf06"
test -d "$OLD_RELEASE"
test "$(git -C "$OLD_RELEASE" rev-parse HEAD)" = "$EXPECTED_HEAD"
echo "Rollback target verified: $OLD_RELEASE ($EXPECTED_HEAD)"
echo 'Restore the launcher to this release, then kickstart com.namvibe.gunicorn.'
