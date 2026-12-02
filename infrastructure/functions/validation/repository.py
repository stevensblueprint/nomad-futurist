"""PostgreSQL operations for validation. The caller owns the transaction."""

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row


class ValidationExists(Exception):
    """A validation already exists for this project."""


_FIELDS = ("verdict", "feedback", "probing_questions", "next_steps")
_PROJECT_SELECT = """
SELECT p.project_id, p.project_name, p.description, p.support_type, p.needs,
       p.funding_min, p.funding_max, p.status, p.submitted_at,
       v.validation_id, v.reviewer_id, v.updated_by, v.verdict, v.feedback,
       v.probing_questions, v.next_steps,
       v.created_at AS validation_created_at, v.updated_at AS validation_updated_at
FROM projects p LEFT JOIN validation v USING (project_id)
WHERE p.status NOT IN ('draft', 'archived')
  AND (p.status IN ('pending', 'under_review') OR v.validation_id IS NOT NULL)
"""
_PROJECT_ORDER = " ORDER BY p.submitted_at DESC NULLS LAST"


def upsert_reviewer(conn: Connection, sub: str, email: str, name: str | None) -> UUID:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """INSERT INTO users (cognito_sub,email,name) VALUES (%s,%s,%s)
            ON CONFLICT (cognito_sub) DO UPDATE SET
                email=EXCLUDED.email, name=COALESCE(EXCLUDED.name, users.name)
            RETURNING user_id""",
            (sub, email, name),
        )
        return cursor.fetchone()["user_id"]


def list_projects(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_PROJECT_SELECT + _PROJECT_ORDER, ())
        return cursor.fetchall()


def get_project(conn: Connection, project_id: str | UUID) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_PROJECT_SELECT + " AND p.project_id=%s" + _PROJECT_ORDER, (project_id,))
        return cursor.fetchone()


def get_project_for_update(conn: Connection, project_id: str | UUID) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT status FROM projects WHERE project_id=%s", (project_id,))  # no row lock: nomad_app has SELECT only
        return cursor.fetchone()


def insert_validation(
    conn: Connection, project_id: str | UUID, reviewer_id: str | UUID, fields: dict[str, str],
) -> dict[str, Any]:
    try:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """INSERT INTO validation
                (project_id, reviewer_id, verdict, feedback, probing_questions, next_steps)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                (project_id, reviewer_id, *(fields[column] for column in _FIELDS)),
            )
            return cursor.fetchone()
    except UniqueViolation as error:
        if error.diag.constraint_name == "uq_validation_project_id":
            raise ValidationExists("Validation report already exists.") from None
        raise


def update_validation(
    conn: Connection, project_id: str | UUID, updated_by: str | UUID, fields: dict[str, str],
) -> dict[str, Any] | None:
    if not fields or fields.keys() - set(_FIELDS):
        raise ValueError("Invalid validation fields.")
    # Column names come only from this fixed allowlist, never from client keys.
    columns = [column for column in _FIELDS if column in fields]
    assignments = ", ".join(f"{column}=%s" for column in columns)
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            f"UPDATE validation SET {assignments}, updated_by=%s WHERE project_id=%s RETURNING *",
            (*(fields[column] for column in columns), updated_by, project_id),
        )
        return cursor.fetchone()
