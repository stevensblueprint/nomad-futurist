-- Roles are cluster-wide, so the role may still hold grants in other databases.
-- Remove this database's grants and leave the role itself in place.
REVOKE ALL ON users, projects, validation FROM nomad_app;
REVOKE ALL ON SCHEMA public FROM nomad_app;
