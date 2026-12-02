"""Authenticated project validation routes backed by PostgreSQL."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sys
from typing import Any
from uuid import UUID

if __package__:
    from . import repository
    from .repository import ValidationExists
    from ..shared.db import DatabaseUnavailable, get_connection, transaction
elif (Path(__file__).resolve().parents[1] / "shared/db.py").is_file():
    # Support local integration tests that load this source file by path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from functions.validation import repository
    from functions.validation.repository import ValidationExists
    from functions.shared.db import DatabaseUnavailable, get_connection, transaction
else:
    # Lambda bundles place the validation and shared files at the package root.
    import repository
    from repository import ValidationExists
    from db import DatabaseUnavailable, get_connection, transaction


LOGGER = logging.getLogger(__name__)
DECISION_TO_VERDICT = {"approved": "approved", "needs-changes": "needs_revision", "rejected": "declined"}
VERDICT_TO_DECISION = {verdict: decision for decision, verdict in DECISION_TO_VERDICT.items()}
_FIELD_COLUMNS = {"decision": "verdict", "feedback": "feedback", "questions": "probing_questions", "nextSteps": "next_steps"}
_PROJECT_ROUTE = "/validation/projects/{projectId}"


class _RequestError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def make_handler(repository, get_connection):
    """Build an API Gateway handler with explicit database dependencies."""
    def handle(event: dict[str, Any], context: Any) -> dict[str, Any]:
        try:
            return _handle(event, repository, get_connection)
        except _RequestError as error:
            return _response(error.status, {"message": error.message})
        except ValidationExists:
            return _response(409, {"message": "Validation report already exists."})
        except DatabaseUnavailable:
            return _response(503, {"message": "Database is unavailable."})
        except Exception:
            # Driver exceptions can include SQL, values, and credentials. Log a
            # replacement exception, without the original text or traceback.
            safe_error = RuntimeError("Unexpected project validation failure")
            LOGGER.exception(
                "Unexpected project validation failure",
                exc_info=(RuntimeError, safe_error, None),
            )
            return _response(500, {"message": "Unable to process the validation request."})
    return handle


def _handle(event: dict[str, Any], repository, get_connection) -> dict[str, Any]:
    method = event.get("httpMethod")
    resource = event.get("resource")

    claims = _claims(event)
    if claims is None:
        return _response(401, {"message": "Authentication is required."})
    if not {"Admin", "TechnicalStaff", "Mentors"}.intersection(
        _groups(claims.get("cognito:groups"))
    ):
        return _response(403, {"message": "Project Validation access is required."})

    sub, email = claims.get("sub"), claims.get("email")
    if not isinstance(sub, str) or not sub.strip():
        return _response(401, {"message": "Authentication is required."})
    if not isinstance(email, str) or not email.strip():
        return _response(403, {"message": "Reviewer email is required"})

    collection = method == "GET" and resource == "/validation/projects"
    if not collection and not (resource == _PROJECT_ROUTE and method in {"GET", "POST", "PATCH"}):
        return _response(405, {"message": "Method not allowed."})

    project_id = None
    if not collection:
        try:
            project_id = str(UUID((event.get("pathParameters") or {}).get("projectId")))
        except (ValueError, TypeError, AttributeError):
            raise _RequestError(404, "Project not found.") from None

    fields = _parse_fields(event, method) if method in {"POST", "PATCH"} else None
    conn = get_connection()
    with transaction(conn):
        if collection:
            return _response(200, {"projects": [_project_dto(row) for row in repository.list_projects(conn)]})
        if method == "GET":
            project = repository.get_project(conn, project_id)
            if project is None:
                raise _RequestError(404, "Project not found.")
            return _response(200, {"project": _project_dto(project)})

        name = claims.get("name")
        reviewer_id = repository.upsert_reviewer(conn, sub, email, name if isinstance(name, str) else None)
        project = repository.get_project_for_update(conn, project_id)
        if project is None or project["status"] in {"draft", "archived"}:
            raise _RequestError(404, "Project not found.")
        if project["status"] not in {"pending", "under_review"}:
            existing = repository.get_project(conn, project_id)
            if existing is None or existing["validation_id"] is None:
                raise _RequestError(404, "Project not found.")

        if method == "POST":
            row = repository.insert_validation(conn, project_id, reviewer_id, fields)
        else:
            row = repository.update_validation(conn, project_id, reviewer_id, fields)
            if row is None:
                raise _RequestError(404, "Validation report not found.")
        return _response(201 if method == "POST" else 200, {
            "projectId": project_id,
            "action": "created" if method == "POST" else "updated",
            "validation": _validation_dto(row),
        })


def _parse_fields(event: dict[str, Any], method: str) -> dict[str, str]:
    try:
        body = json.loads(event.get("body"))
    except (TypeError, json.JSONDecodeError):
        raise _RequestError(400, "Request body must be a JSON object.") from None
    if not isinstance(body, dict):
        raise _RequestError(400, "Request body must be a JSON object.")
    if not body or body.keys() - _FIELD_COLUMNS.keys() or (method == "POST" and body.keys() != _FIELD_COLUMNS.keys()):
        raise _RequestError(400, "Invalid validation request.")
    fields = {}
    for field, value in body.items():
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 10000:
            raise _RequestError(400, "Invalid validation request.")
        value = value.strip()
        if field == "decision":
            if value not in DECISION_TO_VERDICT:
                raise _RequestError(400, "Invalid validation request.")
            value = DECISION_TO_VERDICT[value]
        fields[_FIELD_COLUMNS[field]] = value
    return fields


def _validation_dto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "validationId": str(row["validation_id"]),
        "decision": VERDICT_TO_DECISION[row["verdict"]],
        "feedback": row["feedback"], "questions": row["probing_questions"], "nextSteps": row["next_steps"],
        "reviewerId": str(row["reviewer_id"]),
        "updatedBy": str(row["updated_by"]) if row["updated_by"] is not None else None,
        "createdAt": row["created_at"].isoformat(), "updatedAt": row["updated_at"].isoformat(),
    }


def _project_dto(row: dict[str, Any]) -> dict[str, Any]:
    has_validation = row["validation_id"] is not None
    validation = _validation_dto({
        **row, "created_at": row["validation_created_at"], "updated_at": row["validation_updated_at"],
    }) if has_validation else None
    return {
        "projectId": str(row["project_id"]), "name": row["project_name"], "description": row["description"],
        "supportType": row["support_type"], "needs": row["needs"],
        "fundingMin": float(row["funding_min"]) if row["funding_min"] is not None else None,
        "fundingMax": float(row["funding_max"]) if row["funding_max"] is not None else None,
        "status": row["status"], "submittedAt": row["submitted_at"].isoformat() if row["submitted_at"] else None,
        "hasValidation": has_validation, "validation": validation,
    }


def _claims(event: dict[str, Any]) -> dict[str, Any] | None:
    request_context = event.get("requestContext")
    if not isinstance(request_context, dict):
        return None
    authorizer = request_context.get("authorizer")
    if not isinstance(authorizer, dict):
        return None
    claims = authorizer.get("claims")
    return claims if isinstance(claims, dict) else None


def _groups(value: Any) -> set[str]:
    if isinstance(value, list):
        return {group for group in value if isinstance(group, str)}
    if not isinstance(value, str):
        return set()
    value = value.strip()
    if not value:
        return set()
    if value.startswith("["):
        if not value.endswith("]"):
            return set()
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            # API Gateway can stringify Cognito's group list without JSON quotes.
            groups = [group.strip() for group in value[1:-1].split(",")]
            return set(groups) if all(group and '"' not in group for group in groups) else set()
        return (
            {group for group in parsed if isinstance(group, str)}
            if isinstance(parsed, list) else set()
        )
    return {group.strip() for group in value.split(",") if group.strip()}


def _response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000"),
        },
        "body": json.dumps(body),
    }


handler = make_handler(repository, get_connection)
