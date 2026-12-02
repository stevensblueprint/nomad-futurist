"""Validation handler and repository tests. No database or AWS calls are used."""

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, Mock
from uuid import UUID

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_SPEC = importlib.util.spec_from_file_location(
    "functions.validation.main", ROOT / "functions/validation/main.py"
)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)

PROJECT_ID = "00000000-0000-0000-0000-000000000001"
USER_ID = "00000000-0000-0000-0000-000000000002"
REVIEWER_ID = "00000000-0000-0000-0000-000000000003"
VALIDATION_ID = "00000000-0000-0000-0000-000000000004"
NOW = datetime(2026, 11, 23, tzinfo=timezone.utc)
BODY = {"decision": "needs-changes", "feedback": "Feedback", "questions": "Questions", "nextSteps": "Next"}
ROUTES = (
    ("GET", "/validation/projects"), ("GET", "/validation/projects/{projectId}"),
    ("POST", "/validation/projects/{projectId}"), ("PATCH", "/validation/projects/{projectId}"),
)


def event(body=None, project_id=PROJECT_ID, method="POST", groups="TechnicalStaff"):
    return {
        "httpMethod": method, "resource": "/validation/projects/{projectId}",
        "pathParameters": {"projectId": project_id},
        "body": json.dumps(BODY if body is None else body),
        "requestContext": {"authorizer": {"claims": {
            "cognito:groups": groups, "sub": "caller-sub", "email": "reviewer@example.test", "name": "Reviewer",
        }}},
    }


def validation_row():
    return {
        "validation_id": UUID(VALIDATION_ID), "project_id": UUID(PROJECT_ID),
        "reviewer_id": UUID(REVIEWER_ID), "updated_by": None,
        "verdict": "needs_revision", "feedback": "Feedback", "probing_questions": "Questions",
        "next_steps": "Next", "created_at": NOW, "updated_at": NOW,
    }


def project_row(with_validation=True, status="pending"):
    row = {
        "project_id": UUID(PROJECT_ID), "project_name": "Project", "description": "Description",
        "support_type": "both", "needs": "Needs", "funding_min": Decimal("12.50"),
        "funding_max": Decimal("25.00"), "status": status, "submitted_at": NOW,
        "validation_id": None,
    }
    if with_validation:
        validation = validation_row()
        row.update({key: value for key, value in validation.items() if key not in {"created_at", "updated_at"}})
        row.update(validation_created_at=NOW, validation_updated_at=NOW)
    return row


class FakeConnection:
    def __init__(self):
        self.transactions = []

    @contextmanager
    def transaction(self):
        self.transactions.append("begin")
        try:
            yield
        except Exception:
            self.transactions.append("rollback")
            raise
        else:
            self.transactions.append("commit")


class FakeRepository:
    def __init__(self):
        self.calls = []
        self.project = project_row()
        self.validation = validation_row()
        self.error = None

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if self.error:
            raise self.error

    def upsert_reviewer(self, conn, sub, email, name):
        self._call("upsert_reviewer", conn, sub, email, name)
        return UUID(USER_ID)

    def list_projects(self, conn):
        self._call("list_projects", conn)
        return [self.project] if self.project else []

    def get_project(self, conn, project_id):
        self._call("get_project", conn, project_id)
        return self.project

    def get_project_for_update(self, conn, project_id):
        self._call("get_project_for_update", conn, project_id)
        return {"status": self.project["status"]} if self.project else None

    def insert_validation(self, conn, project_id, reviewer_id, fields):
        self._call("insert_validation", conn, project_id, reviewer_id, fields)
        return {**self.validation, **fields, "reviewer_id": reviewer_id}

    def update_validation(self, conn, project_id, updated_by, fields):
        self._call("update_validation", conn, project_id, updated_by, fields)
        return {**self.validation, **fields, "updated_by": updated_by} if self.validation else None


@pytest.fixture
def app():
    repo, conn = FakeRepository(), FakeConnection()
    connect = Mock(return_value=conn)
    return _MODULE.make_handler(repo, connect), repo, conn, connect


@pytest.mark.parametrize("method,resource", ROUTES)
@pytest.mark.parametrize("groups", [
    "Admin", "TechnicalStaff", "Mentors", "Founders,Admin", "Founders,TechnicalStaff",
    '["Admin", "Mentors"]', "[Admin, TechnicalStaff]", "[Mentors, Founders]", ["Mentors"],
])
def test_allowed_groups_on_all_routes(app, method, resource, groups):
    handler, _, _, _ = app
    request = event(method=method, groups=groups)
    request["resource"] = resource
    assert handler(request, None)["statusCode"] in (200, 201)


@pytest.mark.parametrize("method,resource", ROUTES)
@pytest.mark.parametrize("groups", ["Founders", "Other", "Founders,Other", "", None, "[broken"])
def test_denied_groups_never_open_database(app, method, resource, groups):
    handler, repo, _, connect = app
    request = event(method=method, groups=groups)
    request["resource"] = resource
    assert handler(request, None)["statusCode"] == 403
    connect.assert_not_called()
    assert repo.calls == []


@pytest.mark.parametrize("context", [None, {}, {"authorizer": {}}, {"authorizer": {"claims": "bad"}}])
def test_missing_authorizer_claims_return_401(app, context):
    handler, _, _, connect = app
    request = event()
    request["requestContext"] = context
    assert handler(request, None)["statusCode"] == 401
    connect.assert_not_called()


@pytest.mark.parametrize("claim,status", [("sub", 401), ("email", 403)])
@pytest.mark.parametrize("value", [None, "", "   ", 17])
def test_identity_is_required_before_database_access(app, claim, status, value):
    handler, _, _, connect = app
    request = event()
    request["requestContext"]["authorizer"]["claims"][claim] = value
    result = handler(request, None)
    assert result["statusCode"] == status
    if claim == "email":
        assert json.loads(result["body"])["message"] == "Reviewer email is required"
    connect.assert_not_called()


@pytest.mark.parametrize("decision,verdict", [
    ("approved", "approved"), ("needs-changes", "needs_revision"), ("rejected", "declined"),
])
def test_post_maps_fields_and_returns_persisted_validation(app, decision, verdict):
    handler, repo, conn, _ = app
    result = handler(event({**BODY, "decision": f" {decision} ", "feedback": " Feedback "}), None)
    assert result["statusCode"] == 201
    payload = json.loads(result["body"])
    assert payload == {"projectId": PROJECT_ID, "action": "created", "validation": {
        "validationId": VALIDATION_ID, "decision": decision, "feedback": "Feedback",
        "questions": "Questions", "nextSteps": "Next", "reviewerId": USER_ID,
        "updatedBy": None, "createdAt": NOW.isoformat(), "updatedAt": NOW.isoformat(),
    }}
    assert [call[0] for call in repo.calls] == ["upsert_reviewer", "get_project_for_update", "insert_validation"]
    assert repo.calls[0][2:] == ("caller-sub", "reviewer@example.test", "Reviewer")
    assert repo.calls[-1][3] == UUID(USER_ID)
    assert repo.calls[-1][4] == {"verdict": verdict, "feedback": "Feedback", "probing_questions": "Questions", "next_steps": "Next"}
    assert conn.transactions == ["begin", "commit"]


def test_post_duplicate_returns_409_and_rolls_back(app, monkeypatch):
    handler, repo, conn, _ = app
    monkeypatch.setattr(repo, "insert_validation", Mock(side_effect=_MODULE.repository.ValidationExists()))
    result = handler(event(), None)
    assert result["statusCode"] == 409
    assert json.loads(result["body"]) == {"message": "Validation report already exists."}
    assert conn.transactions == ["begin", "rollback"]


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("status", [None, "draft", "archived", "approved", "declined"])
def test_writes_reject_missing_or_ineligible_projects(app, method, status):
    handler, repo, conn, _ = app
    repo.project = project_row(with_validation=False, status=status) if status else None
    repo.validation = None
    result = handler(event(method=method), None)
    assert result["statusCode"] == 404
    assert conn.transactions == ["begin", "rollback"]


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
@pytest.mark.parametrize("project_id", ["project-123", "missing", "", None])
def test_malformed_project_ids_return_404_without_database_access(app, method, project_id):
    handler, _, _, connect = app
    result = handler(event(project_id=project_id, method=method), None)
    assert result["statusCode"] == 404
    assert json.loads(result["body"]) == {"message": "Project not found."}
    connect.assert_not_called()


@pytest.mark.parametrize("field,value,column", [
    ("decision", "rejected", "verdict"), ("feedback", "Changed", "feedback"),
    ("questions", "Changed", "probing_questions"), ("nextSteps", "Changed", "next_steps"),
])
def test_partial_patch_preserves_reviewer_and_sets_updated_by(app, field, value, column):
    handler, repo, conn, _ = app
    result = handler(event({field: value}, method="PATCH"), None)
    assert result["statusCode"] == 200
    payload = json.loads(result["body"])
    assert payload["action"] == "updated"
    assert payload["validation"]["reviewerId"] == REVIEWER_ID
    assert payload["validation"]["updatedBy"] == USER_ID
    assert repo.calls[-1][3:] == (UUID(USER_ID), {column: "declined" if field == "decision" else value})
    assert conn.transactions == ["begin", "commit"]


@pytest.mark.parametrize("status", ["approved", "declined"])
def test_patch_allows_closed_projects_with_existing_validation(app, status):
    handler, repo, _, _ = app
    repo.project = project_row(status=status)
    assert handler(event({"feedback": "Changed"}, method="PATCH"), None)["statusCode"] == 200


def test_patch_missing_report_returns_404(app):
    handler, repo, conn, _ = app
    repo.validation = None
    result = handler(event({"feedback": "Changed"}, method="PATCH"), None)
    assert result["statusCode"] == 404
    assert json.loads(result["body"]) == {"message": "Validation report not found."}
    assert conn.transactions == ["begin", "rollback"]


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("body", ["{", "[]", '"not an object"', "123", "true", "null", None])
def test_malformed_and_non_object_json_return_400(app, method, body):
    handler, _, _, connect = app
    request = event(method=method)
    request["body"] = body
    result = handler(request, None)
    assert result["statusCode"] == 400
    assert json.loads(result["body"]) == {"message": "Request body must be a JSON object."}
    connect.assert_not_called()


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("body", [
    {}, {"decision": "unknown"}, {"decision": []}, {"feedback": " "}, {"feedback": 1},
    {"feedback": None}, {"feedback": "x" * 10001}, {**BODY, "reviewerId": "spoofed"},
    {**BODY, "cognito:groups": "Admin"}, {**BODY, "userId": "spoofed"},
    {**BODY, "role": "Admin"}, {**BODY, "unexpected": "data"},
])
def test_invalid_fields_never_reach_repository(app, method, body):
    handler, repo, _, connect = app
    assert handler(event(body, method=method), None)["statusCode"] == 400
    assert repo.calls == []
    connect.assert_not_called()


@pytest.mark.parametrize("field", BODY)
def test_post_requires_every_field(app, field):
    handler, _, _, connect = app
    body = {key: value for key, value in BODY.items() if key != field}
    assert handler(event(body), None)["statusCode"] == 400
    connect.assert_not_called()


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("field", BODY)
@pytest.mark.parametrize("value", [" ", None, 123, "x" * 10001])
def test_every_field_rejects_invalid_values_in_a_complete_body(app, method, field, value):
    handler, repo, _, connect = app
    assert handler(event({**BODY, field: value}, method=method), None)["statusCode"] == 400
    assert repo.calls == []
    connect.assert_not_called()


def test_post_rejects_unknown_decision_in_a_complete_body(app):
    handler, _, _, connect = app
    assert handler(event({**BODY, "decision": "unknown"}), None)["statusCode"] == 400
    connect.assert_not_called()


def test_patch_accepts_10000_characters(app):
    handler, _, _, _ = app
    assert handler(event({"feedback": "x" * 10000}, method="PATCH"), None)["statusCode"] == 200


@pytest.mark.parametrize("with_validation", [False, True])
@pytest.mark.parametrize("collection", [False, True])
def test_get_returns_project_dto_and_closes_read_transaction(app, with_validation, collection):
    handler, repo, conn, _ = app
    repo.project = project_row(with_validation)
    request = event(method="GET")
    if collection:
        request["resource"] = "/validation/projects"
    result = handler(request, None)
    assert result["statusCode"] == 200
    payload = json.loads(result["body"])
    project = payload["projects"][0] if collection else payload["project"]
    assert set(project) == {"projectId", "name", "description", "supportType", "needs", "fundingMin", "fundingMax", "status", "submittedAt", "hasValidation", "validation"}
    assert project["name"] == "Project"
    assert project["projectId"] == PROJECT_ID
    assert project["fundingMin"] == 12.5
    assert project["fundingMax"] == 25.0
    assert project["submittedAt"] == NOW.isoformat()
    assert project["hasValidation"] is with_validation
    if with_validation:
        assert project["validation"]["reviewerId"] == REVIEWER_ID
        assert project["validation"]["decision"] == "needs-changes"
        assert project["validation"]["createdAt"] == NOW.isoformat()
    else:
        assert project["validation"] is None
    assert not any(call[0] == "upsert_reviewer" for call in repo.calls)
    assert conn.transactions == ["begin", "commit"]


def test_get_missing_project_returns_404(app):
    handler, repo, _, _ = app
    repo.project = None
    assert handler(event(method="GET"), None)["statusCode"] == 404


@pytest.mark.parametrize("stage", ["connect", "query"])
def test_database_outage_returns_503(app, stage):
    handler, repo, conn, connect = app
    if stage == "connect":
        connect.side_effect = _MODULE.DatabaseUnavailable("Database is unavailable.")
    else:
        repo.error = psycopg.errors.QueryCanceled("sensitive SQL")
    result = handler(event(), None)
    assert result["statusCode"] == 503
    assert "sensitive" not in result["body"]
    if stage == "query":
        assert conn.transactions == ["begin", "rollback"]


def test_unexpected_error_is_generic_and_logs_no_sensitive_data(app, caplog):
    handler, repo, conn, _ = app
    repo.error = RuntimeError("private-password secret-value request-body SELECT sensitive_sql")
    result = handler(event({**BODY, "feedback": "request-body"}), None)
    assert result["statusCode"] == 500
    assert json.loads(result["body"]) == {"message": "Unable to process the validation request."}
    assert "Unexpected project validation failure" in caplog.text
    for text in ("private-password", "secret-value", "request-body", "SELECT sensitive_sql"):
        assert text not in caplog.text + result["body"]
    assert conn.transactions == ["begin", "rollback"]


def test_insert_failure_rolls_back_the_reviewer_upsert(app, monkeypatch):
    handler, repo, conn, _ = app
    monkeypatch.setattr(repo, "insert_validation", Mock(side_effect=RuntimeError("write failed")))
    assert handler(event(), None)["statusCode"] == 500
    assert repo.calls[0][0] == "upsert_reviewer"
    assert conn.transactions == ["begin", "rollback"]


def test_cors_uses_frontend_origin(app, monkeypatch):
    handler, _, _, _ = app
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://frontend.example.test")
    assert handler(event(), None)["headers"]["Access-Control-Allow-Origin"] == "https://frontend.example.test"


def test_unsupported_route_returns_405_without_database_access(app):
    handler, _, _, connect = app
    result = handler(event(method="DELETE"), None)
    assert result["statusCode"] == 405
    assert json.loads(result["body"]) == {"message": "Method not allowed."}
    connect.assert_not_called()


def test_source_module_can_be_loaded_by_path_without_package_name():
    spec = importlib.util.spec_from_file_location(
        "validation_lambda_by_path", ROOT / "functions/validation/main.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    handler = module.make_handler(FakeRepository(), Mock(return_value=FakeConnection()))
    assert handler(event(), None)["statusCode"] == 201


def test_flat_lambda_bundle_imports_without_database_access(tmp_path):
    import shutil
    import subprocess

    for source in (
        ROOT / "functions/validation/main.py", ROOT / "functions/validation/repository.py",
        ROOT / "functions/shared/db.py", ROOT / "functions/shared/rds-global-bundle.crt",
    ):
        shutil.copyfile(source, tmp_path / source.name)
    result = subprocess.run(
        [str(Path(sys.executable).absolute()), "-c", "import main; assert main.handler({}, None)['statusCode'] == 401"],
        cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def cursor_connection():
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    return conn, cursor


def test_repository_upserts_identity_using_parameters(cursor_connection):
    conn, cursor = cursor_connection
    cursor.fetchone.return_value = {"user_id": UUID(USER_ID)}
    assert _MODULE.repository.upsert_reviewer(conn, "subject", "email", None) == UUID(USER_ID)
    sql, params = cursor.execute.call_args.args
    assert params == ("subject", "email", None)
    assert "ON CONFLICT (cognito_sub)" in sql
    assert "COALESCE(EXCLUDED.name, users.name)" in sql
    conn.commit.assert_not_called()


@pytest.mark.parametrize("single", [False, True])
def test_repository_reads_use_join_filter_and_parameters(cursor_connection, single):
    conn, cursor = cursor_connection
    if single:
        cursor.fetchone.return_value = None
        assert _MODULE.repository.get_project(conn, PROJECT_ID) is None
    else:
        cursor.fetchall.return_value = [project_row()]
        assert _MODULE.repository.list_projects(conn) == [project_row()]
    sql, params = cursor.execute.call_args.args
    assert "LEFT JOIN validation" in sql
    assert "'draft'" in sql and "'archived'" in sql
    assert "'pending'" in sql and "'under_review'" in sql
    assert "v.validation_id IS NOT NULL" in sql
    assert "ORDER BY p.submitted_at DESC NULLS LAST" in sql
    assert params == ((PROJECT_ID,) if single else ())


def test_repository_locks_project_for_eligibility_check(cursor_connection):
    conn, cursor = cursor_connection
    cursor.fetchone.return_value = {"status": "pending"}
    assert _MODULE.repository.get_project_for_update(conn, PROJECT_ID) == {"status": "pending"}
    sql, params = cursor.execute.call_args.args
    assert "SELECT status FROM projects WHERE project_id=%s" in sql
    assert params == (PROJECT_ID,)


def test_repository_insert_returns_persisted_row(cursor_connection):
    conn, cursor = cursor_connection
    cursor.fetchone.return_value = validation_row()
    fields = {"verdict": "approved", "feedback": "Feedback", "probing_questions": "Questions", "next_steps": "Next"}
    assert _MODULE.repository.insert_validation(conn, PROJECT_ID, USER_ID, fields) == validation_row()
    sql, params = cursor.execute.call_args.args
    assert "RETURNING *" in sql
    assert params == (PROJECT_ID, USER_ID, "approved", "Feedback", "Questions", "Next")
    assert PROJECT_ID not in sql
    conn.commit.assert_not_called()


@pytest.mark.parametrize("constraint", ["uq_validation_project_id", "other_unique_constraint"])
def test_repository_maps_only_project_unique_violation(cursor_connection, constraint):
    conn, cursor = cursor_connection
    error = psycopg.errors.UniqueViolation("sensitive SQL")
    error._info = {ord("n"): constraint.encode()}
    cursor.execute.side_effect = error
    fields = {"verdict": "approved", "feedback": "f", "probing_questions": "q", "next_steps": "n"}
    expected = _MODULE.repository.ValidationExists if constraint == "uq_validation_project_id" else psycopg.errors.UniqueViolation
    with pytest.raises(expected):
        _MODULE.repository.insert_validation(conn, PROJECT_ID, USER_ID, fields)


def test_repository_patch_uses_fixed_allowlist_and_preserves_reviewer(cursor_connection):
    conn, cursor = cursor_connection
    cursor.fetchone.return_value = validation_row()
    assert _MODULE.repository.update_validation(conn, PROJECT_ID, USER_ID, {"feedback": "Changed"}) == validation_row()
    sql, params = cursor.execute.call_args.args
    assert "feedback=%s" in sql and "updated_by=%s" in sql
    assert "reviewer_id=" not in sql and "updated_at=" not in sql
    assert params == ("Changed", USER_ID, PROJECT_ID)
    with pytest.raises(ValueError):
        _MODULE.repository.update_validation(conn, PROJECT_ID, USER_ID, {"reviewer_id": REVIEWER_ID})
    with pytest.raises(ValueError):
        _MODULE.repository.update_validation(conn, PROJECT_ID, USER_ID, {"feedback; DROP TABLE users": "x"})
    with pytest.raises(ValueError):
        _MODULE.repository.update_validation(conn, PROJECT_ID, USER_ID, {})
