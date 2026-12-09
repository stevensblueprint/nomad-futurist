"""Persist authenticated project registration requests."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import os
import uuid
import hashlib
from decimal import Decimal, ROUND_HALF_UP

import database
from typing import Any
from urllib.parse import urlsplit


_ALLOWED_FIELDS = {
    "projectName", "description", "linkedInUrl", "supportType", "needs",
    "fundingRange", "visionDocument",
}
_SUPPORT_TYPES = {"funding", "human_capital", "both"}
LOGGER = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    try:
        return _handle(event, context)
    except Exception:
        LOGGER.exception("Unexpected project registration failure")
        return _response(500, {"message": "Unable to process the registration request."})


def _handle(event: dict[str, Any], context: Any) -> dict[str, Any]:
    method = event.get("httpMethod")
    resource = event.get("resource")
    supported = {("POST", "/projects"), ("GET", "/projects"),
              ("GET", "/projects/{projectId}"), ("PATCH", "/projects/{projectId}"),
              ("POST", "/projects/{projectId}/submit")}
    if (method, resource) not in supported:
        return _response(404, {"message": "Route not found."})
    claims = _claims(event)
    if not claims or not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        return _response(401, {"message": "Authentication is required."})
    groups = _groups(claims.get("cognito:groups"))
    founder = "Founders" in groups
    staff = bool(groups & {"Admin", "TechnicalStaff", "Mentors"})
    if (method != "GET" and not founder) or (method == "GET" and not (founder or staff)):
        return _response(403, {"message": "Access denied."})
    project_id = None
    if "{projectId}" in resource:
        try:
            project_id = str(uuid.UUID((event.get("pathParameters") or {}).get("projectId", "")))
        except (ValueError, TypeError, AttributeError):
            return _response(400, {"message": "Invalid project ID."})
    request = None
    if (method, resource) in {("POST", "/projects"), ("PATCH", "/projects/{projectId}")}:
        try:
            request = _parse_body(event)
        except (ValueError, UnicodeDecodeError, binascii.Error):
            return _response(400, {"message": "Request body must be a JSON object."})
    with database.connect() as conn:
        with conn.cursor() as cur:
            if method == "POST" and resource == "/projects":
                normalized, errors = _validate(request)
                if errors:
                    return _response(400, {"message": "Invalid registration request.", "errors": errors})
                email = claims.get("email")
                if not isinstance(email, str) or not email.strip():
                    return _response(400, {"message": "An email claim is required."})
                cur.execute("INSERT INTO users (cognito_sub, email, name) VALUES (%s, %s, %s) ON CONFLICT (cognito_sub) DO UPDATE SET email = EXCLUDED.email RETURNING user_id", (claims["sub"], email, claims.get("name")))
                user_id = cur.fetchone()["user_id"]
                cur.execute("INSERT INTO founder_profiles (user_id) VALUES (%s) ON CONFLICT (user_id) DO UPDATE SET user_id = EXCLUDED.user_id RETURNING founder_id", (user_id,))
                founder_id = cur.fetchone()["founder_id"]
                headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
                key = headers.get("idempotency-key")
                if key is not None and (not isinstance(key, str) or not key.strip() or len(key) > 255):
                    return _response(400, {"message": "Invalid idempotency key."})
                digest = hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()
                if key:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(user_id) + key,))
                    cur.execute("SELECT request_hash, project_id FROM registration_idempotency WHERE user_id=%s AND idempotency_key=%s", (user_id, key))
                    existing = cur.fetchone()
                    if existing:
                        if existing["request_hash"] != digest:
                            return _response(409, {"message": "Idempotency key was already used for a different request."})
                        cur.execute("SELECT * FROM projects WHERE project_id=%s", (existing["project_id"],))
                        return _response(200, _project(cur.fetchone()))
                funding = normalized["fundingRange"] or {}
                cur.execute("""INSERT INTO projects (created_by_user_id, project_name, description, support_type, needs, funding_min, funding_max, linkedin_url)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""", (user_id, normalized["projectName"], normalized["description"], normalized["supportType"], normalized["needs"], funding.get("minimum"), funding.get("maximum"), normalized["linkedInUrl"]))
                project = cur.fetchone()
                cur.execute("INSERT INTO project_founders (project_id, founder_id, founder_role) VALUES (%s,%s,'primary')", (project["project_id"], founder_id))
                if key:
                    cur.execute("INSERT INTO registration_idempotency VALUES (%s,%s,%s,%s)", (user_id, key, digest, project["project_id"]))
                return _response(201, _project(project))
            access = "EXISTS (SELECT 1 FROM project_founders pf JOIN founder_profiles fp ON fp.founder_id=pf.founder_id JOIN users u ON u.user_id=fp.user_id WHERE pf.project_id=p.project_id AND u.cognito_sub=%s)"
            if method == "GET" and resource == "/projects":
                if staff:
                    cur.execute("SELECT p.* FROM projects p ORDER BY p.created_at DESC")
                else:
                    cur.execute("SELECT p.* FROM projects p WHERE " + access + " ORDER BY p.created_at DESC", (claims["sub"],))
                return _response(200, {"projects": [_project(row) for row in cur.fetchall()]})
            # Lock before checking state and applying changes to serialize updates/submissions.
            if method == "GET" and staff:
                cur.execute("SELECT p.* FROM projects p WHERE p.project_id=%s", (project_id,))
            else:
                cur.execute("SELECT p.* FROM projects p WHERE p.project_id=%s AND " + access + (" FOR UPDATE" if method != "GET" else ""), (project_id, claims["sub"]))
            project = cur.fetchone()
            if not project:
                return _response(404, {"message": "Project not found."})
            if method == "GET":
                return _response(200, _project(project))
            if project["status"] != "draft":
                return _response(409, {"message": "Only draft projects can be modified or submitted."})
            if resource.endswith("/submit"):
                stored = {k: v for k, v in _project(project).items() if k in _ALLOWED_FIELDS}
                if project["funding_min"] is None and project["funding_max"] is not None:
                    stored["fundingRange"] = {"minimum": None, "maximum": float(project["funding_max"])}
                _, errors = _validate(stored)
                if errors:
                    return _response(400, {"message": "Invalid registration request.", "errors": errors})
                cur.execute("UPDATE projects SET status='submitted', submitted_at=now() WHERE project_id=%s RETURNING *", (project_id,))
            else:
                merged = {k: v for k, v in _project(project).items() if k in _ALLOWED_FIELDS}
                merged.update(request)
                normalized, errors = _validate(merged)
                if errors:
                    return _response(400, {"message": "Invalid registration request.", "errors": errors})
                funding = normalized["fundingRange"] or {}
                cur.execute("""UPDATE projects SET project_name=%s, description=%s, support_type=%s, needs=%s,
                    funding_min=%s, funding_max=%s, linkedin_url=%s WHERE project_id=%s RETURNING *""", (normalized["projectName"], normalized["description"], normalized["supportType"], normalized["needs"], funding.get("minimum"), funding.get("maximum"), normalized["linkedInUrl"], project_id))
            return _response(200, _project(cur.fetchone()))


def _project(row):
    funding = None if row["funding_min"] is None else {"minimum": float(row["funding_min"]), "maximum": float(row["funding_max"]) if row["funding_max"] is not None else None}
    return {"projectId": str(row["project_id"]), "projectName": row["project_name"],
            "description": row["description"], "supportType": row["support_type"], "needs": row["needs"],
            "fundingRange": funding, "linkedInUrl": row["linkedin_url"], "visionDocument": None, "status": row["status"]}

def _claims(event: dict[str, Any]) -> dict[str, Any] | None:
    context = event.get("requestContext")
    if not isinstance(context, dict):
        return None
    authorizer = context.get("authorizer")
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
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return set()
        return {group for group in parsed if isinstance(group, str)} if isinstance(parsed, list) else set()
    return {group.strip() for group in value.split(",") if group.strip()}


def _parse_body(event: dict[str, Any]) -> dict[str, Any]:
    body = event.get("body")
    if not isinstance(body, str) or not body:
        raise ValueError("missing body")
    if event.get("isBase64Encoded") is True:
        body = base64.b64decode(body, validate=True).decode("utf-8")
    request = json.loads(body)
    if not isinstance(request, dict):
        raise ValueError("body must be an object")
    return request


def _validate(request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    errors: dict[str, str] = {}
    for key in request.keys() - _ALLOWED_FIELDS:
        errors[key] = "This field is not allowed."

    normalized: dict[str, Any] = {}
    for field in ("projectName", "description", "needs"):
        value = request.get(field)
        if not isinstance(value, str) or not value.strip():
            errors[field] = "Enter a nonempty value."
        else:
            normalized[field] = value.strip()

    support_type = request.get("supportType")
    if not isinstance(support_type, str) or support_type not in _SUPPORT_TYPES:
        errors["supportType"] = "Choose funding, human_capital, or both."
    else:
        normalized["supportType"] = support_type

    url = request.get("linkedInUrl")
    if url is None:
        normalized["linkedInUrl"] = None
    elif not isinstance(url, str):
        errors["linkedInUrl"] = "Enter an absolute HTTP or HTTPS URL."
    else:
        url = url.strip()
        if not url:
            normalized["linkedInUrl"] = None
        else:
            try:
                parsed = urlsplit(url)
                valid_url = (
                    parsed.scheme.lower() in {"http", "https"}
                    and bool(parsed.hostname)
                    and not any(character.isspace() for character in parsed.netloc)
                    and "\\" not in parsed.netloc
                )
                # Accessing port detects malformed/out-of-range ports.
                _ = parsed.port
            except ValueError:
                valid_url = False
            if valid_url:
                normalized["linkedInUrl"] = url
            else:
                errors["linkedInUrl"] = "Enter an absolute HTTP or HTTPS URL."

    vision = request.get("visionDocument")
    if vision is not None:
        errors["visionDocument"] = "Vision document uploads are not supported yet."
    normalized["visionDocument"] = None

    funding = request.get("fundingRange")
    if support_type == "human_capital":
        if funding is not None:
            errors["fundingRange"] = "Funding range must be omitted or null for human capital support."
        normalized["fundingRange"] = None
    elif isinstance(support_type, str) and support_type in {"funding", "both"}:
        if not isinstance(funding, dict):
            errors["fundingRange"] = "Provide minimum and maximum funding values."
        else:
            for key in funding.keys() - {"minimum", "maximum"}:
                errors[f"fundingRange.{key}"] = "This field is not allowed."
            bounds: dict[str, int | float] = {}
            for bound in ("minimum", "maximum"):
                value = funding.get(bound)
                try:
                    finite = math.isfinite(value)
                except (OverflowError, TypeError):
                    finite = False
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not finite or value < 0 or value >= 10**12:
                    errors[f"fundingRange.{bound}"] = "Enter a finite, nonnegative number."
                elif Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) >= 10**12:
                    # numeric(14,2) rounds to cents before checking its precision.
                    errors[f"fundingRange.{bound}"] = "Funding must round to at most 999999999999.99."
                else:
                    bounds[bound] = value
            if len(bounds) == 2 and bounds["minimum"] > bounds["maximum"]:
                errors["fundingRange"] = "Minimum funding must not exceed maximum funding."
            if len(bounds) == 2:
                normalized["fundingRange"] = bounds

    return normalized, errors


def _response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    frontend_origin = os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000")
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": frontend_origin,
            "Access-Control-Allow-Headers": "Content-Type,Authorization,Idempotency-Key",
            "Access-Control-Allow-Methods": "GET,POST,PATCH,OPTIONS",
        },
        "body": json.dumps(body, allow_nan=False),
    }
