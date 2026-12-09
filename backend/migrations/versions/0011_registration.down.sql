ALTER TABLE projects DROP CONSTRAINT ck_projects_status;
UPDATE projects SET status = 'pending' WHERE status = 'submitted';
ALTER TABLE projects ADD CONSTRAINT ck_projects_status CHECK (status IN
    ('draft', 'pending', 'under_review', 'approved', 'declined', 'archived'));
DROP INDEX idx_registration_idempotency_project_id;
DROP TABLE registration_idempotency;
ALTER TABLE projects DROP COLUMN linkedin_url;
