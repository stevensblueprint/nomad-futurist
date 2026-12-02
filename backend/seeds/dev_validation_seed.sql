-- Development data only. Apply the schema migrations before this file.
-- Fixed IDs let a developer remove these rows after real registrations exist.
-- Do not insert validations: a reviewer must create them through the API.
INSERT INTO users (user_id, cognito_sub, email, name)
VALUES (
    '54000000-0000-4000-8000-000000000001',
    'dev-validation-placeholder',
    'validation-dev@example.test',
    'Placeholder Dev User'
)
ON CONFLICT DO NOTHING;

INSERT INTO projects (
    project_id, created_by_user_id, project_name, description, support_type,
    needs, funding_min, funding_max, status, submitted_at
)
VALUES
(
    '54000000-0000-4000-8000-000000000101',
    '54000000-0000-4000-8000-000000000001',
    'Dev Validation: Pending Project',
    'Development project for the first validation report.',
    'funding', 'Funds for a prototype', 1000, 5000,
    'pending', '2026-01-01T12:00:00Z'
),
(
    '54000000-0000-4000-8000-000000000102',
    '54000000-0000-4000-8000-000000000001',
    'Dev Validation: Project Under Review',
    'Development project for a technical review.',
    'both', 'Technical support and funds for a trial', 2000, 10000,
    'under_review', '2026-01-02T12:00:00Z'
)
ON CONFLICT DO NOTHING;
