import psycopg
import pytest

import migrate
from conftest import REAL_VERSIONS


def test_status_migration_preserves_projects_and_reverses(fresh_db_url):
    migrations = migrate.load_migrations(REAL_VERSIONS)
    with psycopg.connect(fresh_db_url, autocommit=True) as conn:
        migrate.migrate_up(conn, migrations[:-1])
        before = conn.execute(
            "INSERT INTO projects (project_name, description, support_type, needs, status, submitted_at) "
            "VALUES ('Existing', 'Description', 'human_capital', 'Mentorship', 'pending', now()) "
            "RETURNING project_id, submitted_at"
        ).fetchone()
        draft_id = conn.execute(
            "INSERT INTO projects (project_name, description, support_type, needs) "
            "VALUES ('Draft', 'Description', 'human_capital', 'Mentorship') RETURNING project_id"
        ).fetchone()[0]

        assert migrate.migrate_up(conn, migrations) == ['0011']
        assert conn.execute(
            "SELECT project_id, submitted_at FROM projects WHERE status='submitted'"
        ).fetchone() == before
        assert conn.execute("SELECT status FROM projects WHERE project_id=%s", (draft_id,)).fetchone() == ('draft',)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE projects SET status='pending' WHERE project_id=%s", (before[0],))
        assert migrate.migrate_up(conn, migrations) == []

        assert migrate.migrate_down(conn, migrations, steps=1) == ['0011']
        assert conn.execute(
            "SELECT project_id, submitted_at FROM projects WHERE status='pending'"
        ).fetchone() == before
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE projects SET status='submitted' WHERE project_id=%s", (before[0],))
        assert migrate.migrate_up(conn, migrations) == ['0011']
