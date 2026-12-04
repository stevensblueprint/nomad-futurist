"""Submission validates persisted drafts before changing their lifecycle state."""

import pytest
import psycopg

from . import test_registration_integration as integration
from .test_registration_integration import PAYLOAD, call, db


pytestmark = pytest.mark.skipif(
    not integration.DSN, reason="requires disposable TEST_DATABASE_URL"
)


@pytest.mark.parametrize(
    ("description", "minimum", "maximum", "support_type", "error_field"),
    [
        ("", 10, 20, "both", "description"),
        ("   ", 10, 20, "both", "description"),
        ("Description", None, None, "both", "fundingRange"),
        ("Description", None, 20, "both", "fundingRange.minimum"),
        ("Description", 10, None, "both", "fundingRange.maximum"),
        ("Description", None, 20, "human_capital", "fundingRange"),
        ("Description", 10, 20, "human_capital", "fundingRange"),
    ],
)
def test_invalid_persisted_draft_cannot_be_submitted(
    db, description, minimum, maximum, support_type, error_field
):
    code, project = call("POST", "/projects", body=PAYLOAD)
    assert code == 201
    project_id = project["projectId"]
    with psycopg.connect(integration.DSN) as conn:
        conn.execute(
            "UPDATE projects SET description=%s, funding_min=%s, funding_max=%s, support_type=%s "
            "WHERE project_id=%s",
            (description, minimum, maximum, support_type, project_id),
        )

    code, response = call(
        "POST", "/projects/{projectId}/submit", project_id=project_id
    )

    assert code == 400
    assert response["message"] == "Invalid registration request."
    assert error_field in response["errors"]
    with psycopg.connect(integration.DSN) as conn:
        assert conn.execute(
            "SELECT status, submitted_at FROM projects WHERE project_id=%s",
            (project_id,),
        ).fetchone() == ("draft", None)


def test_non_draft_rejection_precedes_content_validation(db):
    code, project = call("POST", "/projects", body=PAYLOAD)
    assert code == 201
    project_id = project["projectId"]
    code, submitted = call(
        "POST", "/projects/{projectId}/submit", project_id=project_id
    )
    assert code == 200
    assert submitted["status"] == "submitted"
    with psycopg.connect(integration.DSN) as conn:
        submitted_at = conn.execute(
            "SELECT submitted_at FROM projects WHERE project_id=%s", (project_id,)
        ).fetchone()[0]
        assert submitted_at is not None
        conn.execute(
            "UPDATE projects SET description='' WHERE project_id=%s", (project_id,)
        )

    code, response = call(
        "POST", "/projects/{projectId}/submit", project_id=project_id
    )

    assert code == 409
    assert response["message"] == "Only draft projects can be modified or submitted."
    with psycopg.connect(integration.DSN) as conn:
        assert conn.execute(
            "SELECT status, submitted_at FROM projects WHERE project_id=%s",
            (project_id,),
        ).fetchone() == ("submitted", submitted_at)
