ALTER TABLE projects ADD COLUMN linkedin_url text;
CREATE TABLE registration_idempotency (
    user_id uuid NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    idempotency_key text NOT NULL,
    request_hash text NOT NULL,
    project_id uuid NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, idempotency_key)
);
CREATE INDEX idx_registration_idempotency_project_id ON registration_idempotency(project_id);
ALTER TABLE projects DROP CONSTRAINT ck_projects_status;
UPDATE projects SET status = 'submitted' WHERE status = 'pending';
ALTER TABLE projects ADD CONSTRAINT ck_projects_status CHECK (status IN
    ('draft', 'submitted', 'under_review', 'approved', 'declined', 'archived'));
