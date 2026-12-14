# NamVibe on Northflank

Create a Combined service from main with BuildKit, context /, Dockerfile
/Dockerfile and the default image command. Use one instance and public HTTP
port 8080. The image runs a single threaded Gunicorn worker to keep Socket.IO
connections on one process. TLS terminates at the ingress.

## Runtime secrets

Use a Northflank runtime secret group. Never put keys in build arguments,
Git or image layers. Start with a staging database at the current schema and
isolated storage. Set SECRET_KEY to a strong random secret and DATABASE_URL
to the TLS PostgreSQL connection string. The worker checks the migration
ledger on startup. It does not run migrations. If configured, match
NAMVIBE_EXPECTED_DATABASE to the target database.

Configure the integrations that are enabled in the target environment.

- Set SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY,
  SUPABASE_BUCKET and SUPABASE_PROFILE_MEDIA_BUCKET for media.
- Set LIVEKIT_URL, LIVEKIT_WS_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET
  for calls. Use a public TLS endpoint reachable from the container.
- Use a reachable REDIS_URL for Redis. A loopback URL points inside
  the container. Review mail and verification settings before signups.
- Keep secure cookies enabled. Leave debug and test endpoints disabled.

## Checks before routing traffic

1. Set an HTTP readiness probe on /readyz and liveness on /healthz, port
   8080. Allow at least 60 seconds for startup. Readiness reports the
   cached startup schema check.
2. Use the temporary HTTPS domain to test sign-in, uploads, stories,
   two-account chat and calls. Watch memory during image and video processing.
3. Container storage is temporary. Before accepting real uploads, mount
   persistent storage at /app/instance/private writable by UID 10001, or
   migrate all local file handlers to durable storage. Copy existing private
   files securely outside Git. Check access after a restart.
4. Verify scheduled jobs run in only one environment. Coordinate background
   cleanup and a final media sync before switching either public hostname.
   Keep the previous server available for rollback.
