-- Preflight only. Base schemas are provisioned separately and are never
-- applied automatically by the migration runner.
DO $$
BEGIN
  IF to_regclass('public.users') IS NULL
     OR to_regclass('public.messages') IS NULL
     OR to_regclass('public.matches') IS NULL THEN
    RAISE EXCEPTION 'Base schema is missing; apply the approved base schema before migrations';
  END IF;
END $$;
