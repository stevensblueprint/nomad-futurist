"""Run against a disposable database named by TEST_DATABASE_URL."""
import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from psycopg.conninfo import make_conninfo
from .test_project_registration import registration

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires disposable TEST_DATABASE_URL")

@pytest.fixture
def db(monkeypatch):
    # Create an isolated database; never drop tables in the supplied database.
    global DSN
    admin_dsn = DSN
    name = "registration_test_" + uuid.uuid4().hex
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    DSN = make_conninfo(admin_dsn, dbname=name)
    try:
        with psycopg.connect(DSN, autocommit=True) as conn:
            for path in sorted((Path(__file__).parents[2] / "backend/migrations/versions").glob("*.up.sql")):
                conn.execute(path.read_text())
        with patch.object(registration.database, "connect", side_effect=lambda: psycopg.connect(DSN, row_factory=dict_row)):
            yield
    finally:
        DSN = admin_dsn
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def call(method, route, sub="alice", body=None, project_id=None, headers=None, groups="Founders"):
    event = {"httpMethod": method, "resource": route, "requestContext": {"authorizer": {"claims": {"sub": sub, "email": sub + "@example.com", "cognito:groups": groups}}}, "body": json.dumps(body) if body is not None else None, "pathParameters": {"projectId": project_id}, "headers": headers or {}}
    result = registration.handler(event, None)
    return result["statusCode"], json.loads(result["body"])

PAYLOAD = {"projectName": "Example", "description": "Description", "needs": "Help", "supportType": "both", "fundingRange": {"minimum": 10, "maximum": 20}, "linkedInUrl": "https://example.com"}

def test_create_ownership_updates_and_submission(db):
    code, first = call("POST", "/projects", body=PAYLOAD, headers={"Idempotency-Key": "one"})
    assert code == 201
    assert call("POST", "/projects", body=PAYLOAD, headers={"Idempotency-Key": "one"}) == (200, first)
    assert call("POST", "/projects", body=PAYLOAD | {"needs": "Other"}, headers={"Idempotency-Key": "one"})[0] == 409
    code, second = call("POST", "/projects", body=PAYLOAD)
    assert code == 201 and first["projectId"] != second["projectId"]
    assert len(call("GET", "/projects")[1]["projects"]) == 2
    pid = first["projectId"]
    assert call("GET", "/projects/{projectId}", sub="bob", project_id=pid)[0] == 404
    assert call("PATCH", "/projects/{projectId}", sub="bob", project_id=pid, body={"needs": "x"})[0] == 404
    assert call("GET", "/projects/{projectId}", sub="staff", groups="TechnicalStaff", project_id=pid)[0] == 200
    assert call("PATCH", "/projects/{projectId}", project_id=pid, body={"needs": "More help"})[1]["needs"] == "More help"
    assert call("POST", "/projects/{projectId}/submit", project_id=pid)[1]["status"] == "submitted"
    assert call("POST", "/projects/{projectId}/submit", project_id=pid)[0] == 409
    assert call("PATCH", "/projects/{projectId}", project_id=pid, body={"needs": "x"})[0] == 409
    with psycopg.connect(DSN) as conn:
        assert conn.execute("SELECT count(*) FROM project_founders WHERE founder_role='primary'").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM users JOIN founder_profiles USING (user_id)").fetchone()[0] == 1

def test_failed_association_rolls_back_creation(db):
    with psycopg.connect(DSN) as conn:
        conn.execute("ALTER TABLE project_founders ADD CONSTRAINT reject_primary CHECK (founder_role <> 'primary')")
    assert call("POST", "/projects", body=PAYLOAD)[0] == 500
    with psycopg.connect(DSN) as conn:
        assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0
