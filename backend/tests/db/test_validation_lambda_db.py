"""Run the Validation Lambda against a disposable, migrated PostgreSQL database.

These tests commit data and truncate tables. Never use INTEGRITY_TARGET_DSN.
"""
from __future__ import annotations

from datetime import datetime, timezone
import importlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
import pytest

ROOT = Path(__file__).resolve().parents[3]
BODY = {
    "decision": "needs-changes",
    "feedback": "Build a prototype.",
    "questions": "Who will test it?",
    "nextSteps": "Arrange a trial.",
}
SEED_USER_ID = UUID("54000000-0000-4000-8000-000000000001")
SEED_PROJECT_IDS = (
    UUID("54000000-0000-4000-8000-000000000101"),
    UUID("54000000-0000-4000-8000-000000000102"),
)


def rows(dsn, sql, params=()):
    """Read committed data through a new connection, not the Lambda cache."""
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        return conn.execute(sql, params).fetchall()


@pytest.fixture
def database(migrated_dsn):
    if os.environ.get("INTEGRITY_TARGET_DSN"):
        pytest.skip("Validation Lambda tests require a disposable database, not INTEGRITY_TARGET_DSN")

    def clear():
        with psycopg.connect(migrated_dsn) as conn:
            conn.execute("TRUNCATE users, projects CASCADE")

    clear()
    try:
        yield migrated_dsn
    finally:
        clear()


@pytest.fixture
def app(database, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.syspath_prepend(str(ROOT / "infrastructure"))
    spec = importlib.util.spec_from_file_location(
        "functions.validation.main", ROOT / "infrastructure/functions/validation/main.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    db = importlib.import_module("functions.shared.db")

    def reset_connection():
        if db._connection is not None:
            db._connection.close()
        db._connection = None

    # Run the Lambda as the real least-privilege user: SET ROLE after each connect.
    real_psycopg = db.psycopg

    class AppRolePsycopg:
        def __getattr__(self, name):
            return getattr(real_psycopg, name)

        @staticmethod
        def connect(*args, **kwargs):
            conn = real_psycopg.connect(*args, **kwargs)
            conn.execute("SET ROLE nomad_app")
            conn.commit()
            return conn

    monkeypatch.setattr(db, "psycopg", AppRolePsycopg())
    reset_connection()
    projects = {}
    with psycopg.connect(database) as conn:
        creator, reviewer = uuid4(), uuid4()
        for user_id, sub in ((creator, "founder-sub"), (reviewer, "original-reviewer-sub")):
            conn.execute(
                "INSERT INTO users (user_id, cognito_sub, email, name) VALUES (%s,%s,%s,%s)",
                (user_id, sub, f"{sub}@example.test", sub),
            )
        for index, key in enumerate((
            "draft", "pending", "under_review", "archived", "approved", "declined",
            "approved_without_validation", "declined_without_validation",
        )):
            project_id = uuid4()
            projects[key] = str(project_id)
            status = key.removesuffix("_without_validation")
            submitted = None if key == "pending" else datetime(2026, 1, index + 1, tzinfo=timezone.utc)
            conn.execute(
                """INSERT INTO projects
                (project_id, created_by_user_id, project_name, description, support_type,
                 needs, funding_min, funding_max, status, submitted_at)
                VALUES (%s,%s,%s,'A test project','both','Prototype support',12.50,25.00,%s,%s)""",
                (project_id, creator, key, status, submitted),
            )
            # Even a validation must not make draft or archived projects visible.
            if key in {"draft", "under_review", "archived", "approved", "declined"}:
                conn.execute(
                    """INSERT INTO validation
                    (project_id, reviewer_id, verdict, feedback, probing_questions, next_steps)
                    VALUES (%s,%s,'needs_revision','Original feedback','Original question','Original next step')""",
                    (project_id, reviewer),
                )
    try:
        yield SimpleNamespace(
            module=module, db=db, dsn=database, projects=projects,
            reviewer=reviewer, reset_connection=reset_connection,
        )
    finally:
        reset_connection()


def invoke(app, method="GET", project="pending", body=None, sub="caller-sub", email="caller@example.test", name="Caller"):
    project_id = app.projects.get(project, project)
    event = {
        "httpMethod": method,
        "resource": "/validation/projects" if project is None else "/validation/projects/{projectId}",
        "pathParameters": {"projectId": project_id},
        "requestContext": {"authorizer": {"claims": {
            "cognito:groups": "TechnicalStaff", "sub": sub, "email": email, "name": name,
        }}},
    }
    if method in {"POST", "PATCH"}:
        event["body"] = json.dumps(BODY if body is None else body)
    response = app.module.handler(event, None)
    return response["statusCode"], json.loads(response["body"])


def test_list_returns_only_eligible_projects(app):
    status, body = invoke(app, project=None)
    assert status == 200
    projects = body["projects"]
    assert [p["projectId"] for p in projects] == [
        app.projects[key] for key in ("declined", "approved", "under_review", "pending")
    ]
    for project in projects:
        expected = project["status"] != "pending"
        assert project["hasValidation"] is expected
        if expected:
            assert project["validation"]["decision"] == "needs-changes"
            assert project["validation"]["reviewerId"] == str(app.reviewer)
        else:
            assert project["validation"] is None
        assert project["fundingMin"] == 12.5
        assert project["fundingMax"] == 25.0


@pytest.mark.parametrize("project,has_validation", [("pending", False), ("under_review", True)])
def test_get_by_uuid_with_and_without_validation(app, project, has_validation):
    status, body = invoke(app, project=project)
    assert status == 200
    result = body["project"]
    assert result["projectId"] == app.projects[project]
    assert result["hasValidation"] is has_validation
    if has_validation:
        assert result["validation"]["feedback"] == "Original feedback"
        assert result["validation"]["questions"] == "Original question"
        assert result["validation"]["nextSteps"] == "Original next step"
    else:
        assert result["validation"] is None


def test_get_nonexistent_uuid_returns_404(app):
    assert invoke(app, project=str(uuid4())) == (404, {"message": "Project not found."})


@pytest.mark.parametrize("project", ["draft", "archived", "approved_without_validation", "declined_without_validation"])
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
def test_ineligible_projects_return_404(app, project, method):
    assert invoke(app, method, project)[0] == 404


def test_post_is_committed_with_the_claims_reviewer(app):
    status, body = invoke(app, "POST")
    assert status == 201
    assert body["action"] == "created"
    saved = rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (app.projects["pending"],))[0]
    reviewer = rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='caller-sub'")[0]
    assert saved["reviewer_id"] == reviewer["user_id"]
    assert saved["updated_by"] is None
    assert saved["verdict"] == "needs_revision"
    assert saved["feedback"] == BODY["feedback"]
    assert saved["probing_questions"] == BODY["questions"]
    assert saved["next_steps"] == BODY["nextSteps"]
    assert body["validation"]["validationId"] == str(saved["validation_id"])
    assert body["validation"]["reviewerId"] == str(reviewer["user_id"])
    assert rows(app.dsn, "SELECT status FROM projects WHERE project_id=%s", (app.projects["pending"],))[0]["status"] == "pending"


def test_second_post_returns_409_and_keeps_one_validation(app):
    assert invoke(app, "POST")[0] == 201
    before = rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (app.projects["pending"],))
    status, body = invoke(app, "POST", body={**BODY, "feedback": "Must not replace the report"})
    assert (status, body) == (409, {"message": "Validation report already exists."})
    assert rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (app.projects["pending"],)) == before
    assert len(before) == 1
    # The failed write must not leave the cached connection in an aborted transaction.
    assert invoke(app)[0] == 200


def test_patch_by_different_reviewer_preserves_author_and_updates_timestamp(app):
    project_id = app.projects["under_review"]
    before = rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (project_id,))[0]
    status, body = invoke(app, "PATCH", "under_review", {"feedback": "Updated feedback"}, sub="second-reviewer-sub")
    assert status == 200
    assert body["action"] == "updated"
    after = rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (project_id,))[0]
    second = rows(app.dsn, "SELECT user_id FROM users WHERE cognito_sub='second-reviewer-sub'")[0]["user_id"]
    assert second != before["reviewer_id"]
    assert after["reviewer_id"] == before["reviewer_id"] == app.reviewer
    assert after["updated_by"] == second
    assert after["updated_at"] > before["updated_at"]
    assert after["created_at"] == before["created_at"]
    assert after["probing_questions"] == before["probing_questions"]
    assert after["feedback"] == "Updated feedback"
    assert body["validation"]["updatedBy"] == str(second)
    assert body["validation"]["reviewerId"] == str(app.reviewer)
    assert datetime.fromisoformat(body["validation"]["updatedAt"]) == after["updated_at"]


def test_patch_without_validation_returns_404_and_creates_no_row(app):
    assert invoke(app, "PATCH", body={"feedback": "No report"}) == (
        404, {"message": "Validation report not found."},
    )
    assert rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (app.projects["pending"],)) == []
    assert rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='caller-sub'") == []


@pytest.mark.parametrize("decision,verdict", [
    ("approved", "approved"), ("needs-changes", "needs_revision"), ("rejected", "declined"),
])
def test_decision_round_trip(app, decision, verdict):
    status, created = invoke(app, "POST", body={**BODY, "decision": decision})
    assert status == 201
    assert created["validation"]["decision"] == decision
    saved = rows(app.dsn, "SELECT verdict FROM validation WHERE project_id=%s", (app.projects["pending"],))[0]
    assert saved["verdict"] == verdict
    status, loaded = invoke(app)
    assert status == 200
    assert loaded["project"]["validation"] == created["validation"]
    status, updated = invoke(app, "PATCH", "under_review", {"decision": decision})
    assert status == 200
    assert updated["validation"]["decision"] == decision
    assert rows(app.dsn, "SELECT verdict FROM validation WHERE project_id=%s", (app.projects["under_review"],))[0]["verdict"] == verdict


def test_insert_failure_rolls_back_new_reviewer_and_validation(app, monkeypatch):
    reached_insert = []

    def fail_after_upsert(conn, project_id, reviewer_id, fields):
        assert conn.execute("SELECT user_id FROM users WHERE cognito_sub='rollback-new-sub'").fetchone()[0] == reviewer_id
        reached_insert.append(True)
        raise RuntimeError("Simulated insert failure")

    monkeypatch.setattr(app.module.repository, "insert_validation", fail_after_upsert)
    assert invoke(app, "POST", sub="rollback-new-sub") == (
        500, {"message": "Unable to process the validation request."},
    )
    assert reached_insert == [True]
    assert rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='rollback-new-sub'") == []
    assert rows(app.dsn, "SELECT * FROM validation WHERE project_id=%s", (app.projects["pending"],)) == []
    assert invoke(app)[0] == 200


def test_persistence_across_invocations_with_connection_cache_reset(app):
    status, created = invoke(app, "POST")
    assert status == 201
    old_connection = app.db._connection
    app.reset_connection()
    status, loaded = invoke(app)
    assert status == 200
    assert app.db._connection is not old_connection
    assert old_connection.closed
    assert loaded["project"]["hasValidation"] is True
    assert loaded["project"]["validation"] == created["validation"]


def test_first_time_reviewer_is_reused_and_email_change_is_applied(app):
    assert rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='caller-sub'") == []
    assert invoke(app, "POST")[0] == 201
    first = rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='caller-sub'")[0]
    assert first["email"] == "caller@example.test"
    assert first["name"] == "Caller"
    status, body = invoke(app, "PATCH", body={"feedback": "Second review"}, email="new@example.test", name=None)
    assert status == 200
    repeated = rows(app.dsn, "SELECT * FROM users WHERE cognito_sub='caller-sub'")
    assert len(repeated) == 1
    assert repeated[0]["user_id"] == first["user_id"]
    assert repeated[0]["email"] == "new@example.test"
    assert repeated[0]["name"] == "Caller"
    assert body["validation"]["reviewerId"] == body["validation"]["updatedBy"] == str(first["user_id"])


def test_dev_seed_is_idempotent_and_inserts_no_validations(database):
    sql = (ROOT / "backend/seeds/dev_validation_seed.sql").read_text()
    with psycopg.connect(database) as conn:
        conn.execute(sql)
    first_users = rows(database, "SELECT * FROM users ORDER BY user_id")
    first_projects = rows(database, "SELECT * FROM projects ORDER BY project_id")
    assert [user["user_id"] for user in first_users] == [SEED_USER_ID]
    assert [project["project_id"] for project in first_projects] == list(SEED_PROJECT_IDS)
    assert {project["status"] for project in first_projects} == {"pending", "under_review"}
    assert all(project["created_by_user_id"] == SEED_USER_ID for project in first_projects)
    assert rows(database, "SELECT * FROM validation") == []
    with psycopg.connect(database) as conn:
        conn.execute(sql)
    assert rows(database, "SELECT * FROM users ORDER BY user_id") == first_users
    assert rows(database, "SELECT * FROM projects ORDER BY project_id") == first_projects
    assert rows(database, "SELECT * FROM validation") == []


@pytest.mark.parametrize("sql", [
    "DELETE FROM projects",
    "DELETE FROM validation",
    "INSERT INTO projects (created_by_user_id, project_name, description, support_type, needs, funding_min, funding_max, status) "
    "SELECT user_id, 'x', 'x', 'both', 'x', 1, 2, 'pending' FROM users LIMIT 1",
    "SELECT * FROM tasks",
    "DROP TABLE validation",
])
def test_app_role_has_only_the_granted_privileges(app, sql):
    conn = app.db.get_connection()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(sql)
    conn.rollback()
