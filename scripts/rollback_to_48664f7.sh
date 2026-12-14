#!/bin/zsh
set -euo pipefail
OLD_RELEASE="/Users/admin/Desktop/NamVibeReleases/48664f7-staff-control-20260930"
EXPECTED_HEAD="48664f7ef836078ac49614dad1990f5dfc1ff2e9"
test -d "$OLD_RELEASE"
test "$(git -C "$OLD_RELEASE" rev-parse HEAD)" = "$EXPECTED_HEAD"
echo "Rollback target verified: $OLD_RELEASE ($EXPECTED_HEAD)"
echo 'Restore the launcher to this release, then kickstart com.namvibe.gunicorn.'
