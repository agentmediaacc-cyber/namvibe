-- Runtime DDL transition marker.
-- The former request-time DDL is already represented by the approved base
-- schema and messaging/support migrations. This marker is recorded only after
-- the explicit migration runner verifies and applies the migration set.
SELECT 1;
