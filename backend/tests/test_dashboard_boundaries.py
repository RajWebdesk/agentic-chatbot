"""Phase 7, step 7 (plan task 7.13): who may call every dashboard endpoint, and that no id crosses a project boundary.

The matrix is built from the application's own routes, so a NEW project endpoint without a row in EXPECTED fails the
first test: nobody can add an endpoint and forget to say who may call it.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.access import ROLE_PERMISSIONS, Permission
from app.db import engine, get_db
from app.main import app
from app.members import grant_role

P = Permission
ANY = uuid.uuid4()  # an id that exists nowhere

# (method, route template) -> (permission needed, request body or None)
EXPECTED: dict[tuple[str, str], tuple[Permission, dict | None]] = {
    ("GET", "/api/projects/{project_id}"): (P.VIEW_PROJECT, None),
    ("PATCH", "/api/projects/{project_id}"): (P.EDIT_SETTINGS, {"name": "Renamed"}),
    ("PATCH", "/api/projects/{project_id}/settings"): (P.EDIT_SETTINGS, {}),
    ("POST", "/api/projects/{project_id}/widget-id/rotate"): (P.MANAGE_PROJECT, None),
    ("POST", "/api/projects/{project_id}/origins"): (P.EDIT_SETTINGS, {"origin": "https://matrix.example.com"}),
    ("DELETE", "/api/projects/{project_id}/origins/{origin_id}"): (P.EDIT_SETTINGS, None),
    ("GET", "/api/projects/{project_id}/members"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/invites"): (P.MANAGE_MEMBERS, None),
    ("POST", "/api/projects/{project_id}/invites"): (P.MANAGE_MEMBERS, {"email": "new@example.com", "role": "staff"}),
    ("DELETE", "/api/projects/{project_id}/invites/{invite_id}"): (P.MANAGE_MEMBERS, None),
    ("POST", "/api/projects/{project_id}/members"): (P.MANAGE_MEMBERS, {"user_id": str(uuid.uuid4()), "role": "staff"}),
    ("PATCH", "/api/projects/{project_id}/members/{member_id}"): (P.MANAGE_MEMBERS, {"role": "staff"}),
    ("DELETE", "/api/projects/{project_id}/members/{member_id}"): (P.MANAGE_MEMBERS, None),
    ("GET", "/api/projects/{project_id}/knowledge/documents"): (P.VIEW_PROJECT, None),
    ("POST", "/api/projects/{project_id}/knowledge/documents"): (P.MANAGE_KNOWLEDGE, None),
    ("DELETE", "/api/projects/{project_id}/knowledge/documents/{document_id}"): (P.MANAGE_KNOWLEDGE, None),
    ("GET", "/api/projects/{project_id}/store"): (P.VIEW_PROJECT, None),
    ("PUT", "/api/projects/{project_id}/store"): (P.MANAGE_STORE, None),
    ("DELETE", "/api/projects/{project_id}/store"): (P.MANAGE_STORE, None),
    ("GET", "/api/projects/{project_id}/store/identity"): (P.VIEW_PROJECT, None),
    ("PUT", "/api/projects/{project_id}/store/identity"): (P.MANAGE_STORE, None),
    ("DELETE", "/api/projects/{project_id}/store/identity"): (P.MANAGE_STORE, None),
    ("GET", "/api/projects/{project_id}/conversations"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/conversations/{conversation_id}"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/usage"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/attachments/{attachment_id}"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/ai-config"): (P.VIEW_PROJECT, None),
    ("GET", "/api/projects/{project_id}/support-requests"): (P.VIEW_PROJECT, None),
    ("PATCH", "/api/projects/{project_id}/support-requests/{request_id}"): (P.HANDLE_REQUESTS, {"status": "handled"}),
    ("GET", "/api/projects/{project_id}/return-requests"): (P.VIEW_PROJECT, None),
    ("PATCH", "/api/projects/{project_id}/return-requests/{action_id}"): (P.HANDLE_REQUESTS, {"reviewed": True}),
}

ROLES = ["owner", "admin", "staff"]


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def api(db) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()


def h(user) -> dict[str, str]:
    return {"X-Dev-User-Id": str(user)}


def make_project(api, db, name):
    people = {role: uuid.uuid4() for role in ROLES}
    project = uuid.UUID(api.post("/api/projects", json={"name": name}, headers=h(people["owner"])).json()["id"])
    grant_role(db, project, people["admin"], "admin")
    grant_role(db, project, people["staff"], "staff")
    db.commit()
    return {"id": project, **people}


def call(api, method, template, project, actor, body):
    url = template.format(project_id=project, origin_id=1, invite_id=ANY, member_id=ANY, document_id=ANY, conversation_id=ANY, request_id=ANY, action_id=ANY, attachment_id=ANY)
    headers = h(actor) if actor else {}
    if template.endswith("/knowledge/documents") and method == "POST":
        return api.post(url, headers=headers)  # no file: authorization must answer first
    return api.request(method, url, headers=headers, json=body)


def project_routes() -> set[tuple[str, str]]:
    """Every method and path template under /api/projects/{project_id}, read from the generated API description."""
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path == "/api/projects/{project_id}" or path.startswith("/api/projects/{project_id}/")
        for method in operations
    }


def test_every_project_endpoint_has_a_row_in_the_matrix():
    assert project_routes() == set(EXPECTED), "a project endpoint was added or removed: update EXPECTED"


def test_every_role_gets_exactly_what_its_permissions_allow(api, db):
    shop = make_project(api, db, "Matrix Shop")
    for (method, template), (permission, body) in EXPECTED.items():
        for role in ROLES:
            response = call(api, method, template, shop["id"], shop[role], body)
            label = f"{role} {method} {template} -> {response.status_code} {response.text[:120]}"
            if permission in ROLE_PERMISSIONS[role]:
                assert response.status_code not in (401, 403), label
                assert response.json().get("detail") != "Project not found" if response.content else True, label
            else:
                assert response.status_code == 403, label


def test_strangers_and_anonymous_callers_get_nothing(api, db):
    shop = make_project(api, db, "Matrix Shop")
    other = make_project(api, db, "Someone Else's Shop")  # its owner is a stranger to `shop`
    stranger = uuid.uuid4()
    for (method, template), (_, body) in EXPECTED.items():
        for who in (stranger, other["owner"], other["admin"]):  # a role in ANOTHER project gives nothing here
            response = call(api, method, template, shop["id"], who, body)
            assert response.status_code == 404, f"{method} {template} -> {response.status_code}"
            assert response.json()["detail"] == "Project not found"
        anonymous = call(api, method, template, shop["id"], None, body)
        assert anonymous.status_code == 401, f"{method} {template} -> {anonymous.status_code}"


def test_a_project_that_does_not_exist_looks_the_same_as_one_you_are_not_in(api, db):
    shop = make_project(api, db, "Matrix Shop")
    missing = call(api, "GET", "/api/projects/{project_id}", uuid.uuid4(), shop["owner"], None)
    foreign = call(api, "GET", "/api/projects/{project_id}", shop["id"], uuid.uuid4(), None)
    assert (missing.status_code, missing.json()) == (foreign.status_code, foreign.json()) == (404, {"detail": "Project not found"})


def test_the_development_header_is_ignored_outside_development(api, db, monkeypatch):
    from app.config import settings

    shop = make_project(api, db, "Matrix Shop")
    monkeypatch.setattr(settings, "environment", "production")
    for (method, template), (_, body) in EXPECTED.items():
        response = call(api, method, template, shop["id"], shop["owner"], body)
        assert response.status_code == 401, f"{method} {template} -> {response.status_code}"


# ---------------------------------------------------------------- ids from another project

def test_ids_of_another_project_do_not_work_through_this_projects_address(api, db):
    mine = make_project(api, db, "Mine")
    theirs = make_project(api, db, "Theirs")
    # the same person owns both, so only the id-to-project link can stop these
    owner = mine["owner"]
    grant_role(db, theirs["id"], owner, "owner")
    db.commit()

    origin = api.post(f"/api/projects/{theirs['id']}/origins", json={"origin": "https://theirs.example.com"}, headers=h(owner)).json()
    invite = api.post(f"/api/projects/{theirs['id']}/invites", json={"email": "x@example.com", "role": "staff"}, headers=h(owner)).json()
    member_id = theirs["staff"]  # the member id in an address is the person's user id

    base = f"/api/projects/{mine['id']}"
    assert api.delete(f"{base}/origins/{origin['id']}", headers=h(owner)).status_code == 404
    assert api.delete(f"{base}/invites/{invite['id']}", headers=h(owner)).status_code == 404
    assert api.delete(f"{base}/members/{member_id}", headers=h(owner)).status_code == 404
    assert api.patch(f"{base}/members/{member_id}", json={"role": "admin"}, headers=h(owner)).status_code == 404
    assert api.get(f"{base}/conversations/{uuid.uuid4()}", headers=h(owner)).status_code == 404

    # nothing of theirs was touched
    assert [o["id"] for o in api.get(f"/api/projects/{theirs['id']}", headers=h(owner)).json()["origins"]] == [origin["id"]]
    assert [i["id"] for i in api.get(f"/api/projects/{theirs['id']}/invites", headers=h(owner)).json()["invites"]] == [invite["id"]]
    roles = {m["user_id"]: m["role"] for m in api.get(f"/api/projects/{theirs['id']}/members", headers=h(owner)).json()["members"]}
    assert roles[str(theirs["staff"])] == "staff"


def test_the_project_list_shows_only_my_projects_and_my_role_in_each(api, db):
    mine = make_project(api, db, "Mine")
    make_project(api, db, "Not Mine")
    listed = api.get("/api/projects", headers=h(mine["staff"])).json()["projects"]
    assert [(p["id"], p["my_role"]) for p in listed] == [(str(mine["id"]), "staff")]
