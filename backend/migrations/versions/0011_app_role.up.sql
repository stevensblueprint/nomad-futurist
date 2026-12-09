-- Least-privilege database user for the Validation Lambda (issue #54).
-- No password: it signs in with a short-lived IAM token (rds_iam role on RDS).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nomad_app') THEN
        CREATE ROLE nomad_app LOGIN;
    END IF;
    -- rds_iam exists on RDS only; the local test Postgres does not have it.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rds_iam') THEN
        GRANT rds_iam TO nomad_app;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO nomad_app;
GRANT SELECT, INSERT, UPDATE ON users      TO nomad_app;
GRANT SELECT                 ON projects   TO nomad_app;
GRANT SELECT, INSERT, UPDATE ON validation TO nomad_app;
