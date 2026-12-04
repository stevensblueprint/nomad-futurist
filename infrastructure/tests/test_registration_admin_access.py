"""Reviewer reads must not grant Founder mutation privileges."""

import uuid

from .test_registration_integration import PAYLOAD, call, db, pytestmark


def test_admin_can_review_projects_without_owning_them(db):
    code, project = call("POST", "/projects", body=PAYLOAD)
    assert code == 201
    project_id = project["projectId"]

    assert call("GET", "/projects", sub="reviewer", groups="Admin") == (
        200, {"projects": [project]}
    )
    assert call(
        "GET", "/projects/{projectId}", sub="reviewer", groups="Admin",
        project_id=project_id,
    ) == (200, project)
    assert call(
        "GET", "/projects/{projectId}", sub="reviewer", groups="Admin",
        project_id=str(uuid.uuid4()),
    )[0] == 404


def test_admin_review_access_does_not_allow_mutations(db):
    code, project = call("POST", "/projects", body=PAYLOAD)
    assert code == 201
    project_id = project["projectId"]

    for method, route, body in (
        ("POST", "/projects", PAYLOAD),
        ("PATCH", "/projects/{projectId}", {"needs": "Changed"}),
        ("POST", "/projects/{projectId}/submit", None),
    ):
        assert call(
            method, route, sub="reviewer", groups="Admin", body=body,
            project_id=project_id,
        )[0] == 403

    # A reviewer who is also a Founder may mutate only their own projects.
    for method, route, body in (
        ("PATCH", "/projects/{projectId}", {"needs": "Changed"}),
        ("POST", "/projects/{projectId}/submit", None),
    ):
        assert call(
            method, route, sub="reviewer", groups="Admin,Founders", body=body,
            project_id=project_id,
        )[0] == 404

    assert call("GET", "/projects/{projectId}", project_id=project_id) == (200, project)
