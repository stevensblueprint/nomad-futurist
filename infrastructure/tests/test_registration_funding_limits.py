"""Funding validation must respect PostgreSQL's numeric(14,2) storage limit."""

from decimal import Decimal

import psycopg
import pytest

from . import test_registration_integration as integration
from .test_registration_integration import PAYLOAD, call, db

pytestmark = integration.pytestmark


@pytest.mark.parametrize("bound", ["minimum", "maximum"])
@pytest.mark.parametrize("value", [999999999999.995, 999999999999.999])
def test_create_rejects_funding_that_overflows_after_rounding(db, bound, value):
    funding = {"minimum": 0, "maximum": value}
    funding[bound] = value

    code, body = call("POST", "/projects", body=PAYLOAD | {"fundingRange": funding})

    assert code == 400
    assert f"fundingRange.{bound}" in body["errors"]
    with psycopg.connect(integration.DSN) as conn:
        for table in ("projects", "users", "founder_profiles", "project_founders"):
            assert conn.execute(
                psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
            ).fetchone()[0] == 0


@pytest.mark.parametrize("bound", ["minimum", "maximum"])
def test_patch_rejects_overflow_without_changing_project(db, bound):
    code, project = call("POST", "/projects", body=PAYLOAD)
    assert code == 201
    funding = {"minimum": 0, "maximum": 999999999999.999}
    funding[bound] = 999999999999.999

    code, body = call(
        "PATCH", "/projects/{projectId}", project_id=project["projectId"],
        body={"projectName": "Must not persist", "fundingRange": funding},
    )

    assert code == 400
    assert f"fundingRange.{bound}" in body["errors"]
    assert call("GET", "/projects/{projectId}", project_id=project["projectId"]) == (200, project)


@pytest.mark.parametrize("value", [999999999999.99, 999999999999.994])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_funding_at_upper_cents_boundary_persists(db, value, method):
    funding = {"minimum": value, "maximum": value}
    if method == "POST":
        code, project = call("POST", "/projects", body=PAYLOAD | {"fundingRange": funding})
        assert code == 201
    else:
        code, project = call("POST", "/projects", body=PAYLOAD)
        assert code == 201
        code, project = call(
            "PATCH", "/projects/{projectId}", project_id=project["projectId"],
            body={"fundingRange": funding},
        )
        assert code == 200
    with psycopg.connect(integration.DSN) as conn:
        stored = conn.execute(
            "SELECT funding_min, funding_max FROM projects WHERE project_id=%s",
            (project["projectId"],),
        ).fetchone()
    assert stored == (Decimal("999999999999.99"), Decimal("999999999999.99"))
