"""Roles and permission checks for project management (Phase 6, tasks 6.9 and 6.10; decision D-076)."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.access import ROLE_PERMISSIONS, Permission, role_allows
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.members import MemberError, grant_role
from app.models import ProjectMember
from scripts.manage_members import main as members_main

URL = "/api/projects"


def uid() -> uuid.UUID:
    return uuid.uuid4()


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
def api(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def h(user: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User-Id": str(user)}


@pytest.fixture
def team(api):
    """A project with one owner, one admin, one staff member and an outsider."""
    owner, admin, staff, outsider = uid(), uid(), uid(), uid()
    created = api.post(URL, json={"name": "Team Shop"}, headers=h(owner))
    assert created.status_code == 201
    project = created.json()
    base = f"{URL}/{project['id']}"
    assert api.post(f"{base}/members", json={"user_id": str(admin), "role": "admin"}, headers=h(owner)).status_code == 201
    assert api.post(f"{base}/members", json={"user_id": str(staff), "role": "staff"}, headers=h(owner)).status_code == 201
    return {"owner": owner, "admin": admin, "staff": staff, "outsider": outsider, "project": project, "base": base}


# ---------------------------------------------------------------- the matrix itself


def test_the_matrix_owner_all_admin_all_but_project_staff_view_only():
    assert ROLE_PERMISSIONS["owner"] == set(Permission)
    assert ROLE_PERMISSIONS["admin"] == set(Permission) - {Permission.MANAGE_PROJECT}
    assert ROLE_PERMISSIONS["staff"] == {Permission.VIEW_PROJECT, Permission.HANDLE_REQUESTS}
    assert not role_allows(None, Permission.VIEW_PROJECT)
    assert not role_allows("nonsense", Permission.VIEW_PROJECT)


# ---------------------------------------------------------------- identity and basics


def test_a_missing_or_bad_user_header_is_401(api):
    assert api.get(URL).status_code == 401
    assert api.get(URL, headers={"X-Dev-User-Id": "nope"}).status_code == 401
    assert api.post(URL, json={"name": "X"}).status_code == 401


def test_the_development_header_means_nothing_outside_development(api, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    assert api.get(URL, headers=h(uid())).status_code == 401
    assert api.post(URL, json={"name": "X"}, headers=h(uid())).status_code == 401
    assert api.get(URL).status_code == 401


def test_the_creator_becomes_the_owner(api, db):
    me = uid()
    project = api.post(URL, json={"name": "Mine"}, headers=h(me)).json()
    assert project["my_role"] == "owner"
    assert db.get(ProjectMember, (uuid.UUID(project["id"]), me)).role == "owner"


def test_the_list_shows_only_my_projects_with_my_role(api, team):
    other = uid()
    api.post(URL, json={"name": "Other Shop"}, headers=h(other))
    for who, role in (("owner", "owner"), ("admin", "admin"), ("staff", "staff")):
        listed = api.get(URL, headers=h(team[who])).json()["projects"]
        assert [(p["id"], p["my_role"]) for p in listed] == [(team["project"]["id"], role)]
    assert api.get(URL, headers=h(team["outsider"])).json()["projects"] == []


# ---------------------------------------------------------------- non-members see "not found"


def _all_calls(base):
    other = str(uid())
    return [
        ("get", base, None),
        ("patch", base, {"name": "N"}),
        ("patch", f"{base}/settings", {"greeting": "Hi"}),
        ("post", f"{base}/widget-id/rotate", None),
        ("post", f"{base}/origins", {"origin": "https://x.example.com"}),
        ("delete", f"{base}/origins/1", None),
        ("get", f"{base}/members", None),
        ("post", f"{base}/members", {"user_id": other, "role": "staff"}),
        ("patch", f"{base}/members/{other}", {"role": "staff"}),
        ("delete", f"{base}/members/{other}", None),
    ]


def test_a_non_member_gets_the_same_404_as_for_a_project_that_does_not_exist(api, team):
    missing = f"{URL}/{uuid.uuid4()}"
    for (method, path, body), (_, missing_path, _b) in zip(_all_calls(team["base"]), _all_calls(missing)):
        real = api.request(method, path, json=body, headers=h(team["outsider"]))
        none = api.request(method, missing_path, json=body, headers=h(team["outsider"]))
        assert real.status_code == 404 and none.status_code == 404, (method, path)
        assert real.json() == none.json()


# ---------------------------------------------------------------- staff: view only


def test_staff_can_view_but_not_change_anything(api, team):
    staff = h(team["staff"])
    base = team["base"]
    assert api.get(base, headers=staff).json()["my_role"] == "staff"
    assert api.get(f"{base}/members", headers=staff).status_code == 200
    for method, path, body in _all_calls(base)[1:6] + _all_calls(base)[7:]:
        assert api.request(method, path, json=body, headers=staff).status_code == 403, (method, path)
    assert api.get(base, headers=staff).json()["name"] == "Team Shop"


# ---------------------------------------------------------------- admin: everything but project-level and owners


def test_admin_can_edit_settings_origins_and_rename(api, team):
    admin, base = h(team["admin"]), team["base"]
    assert api.patch(base, json={"name": "Renamed"}, headers=admin).json()["name"] == "Renamed"
    assert api.patch(f"{base}/settings", json={"greeting": "Hi"}, headers=admin).status_code == 200
    added = api.post(f"{base}/origins", json={"origin": "https://admin.example.com"}, headers=admin)
    assert added.status_code == 201
    assert api.delete(f"{base}/origins/{added.json()['id']}", headers=admin).status_code == 204


def test_admin_cannot_suspend_or_rotate_the_widget_id(api, team):
    admin, base = h(team["admin"]), team["base"]
    assert api.patch(base, json={"status": "suspended"}, headers=admin).status_code == 403
    assert api.patch(base, json={"name": "Sneaky", "status": "suspended"}, headers=admin).status_code == 403
    after = api.get(base, headers=h(team["owner"])).json()
    assert after["status"] == "active" and after["name"] == "Team Shop"  # a refused request changed nothing
    assert api.post(f"{base}/widget-id/rotate", headers=admin).status_code == 403
    assert after["public_widget_id"] == team["project"]["public_widget_id"]


def test_admin_manages_staff_and_admins_but_never_owners(api, team):
    admin, owner, base = h(team["admin"]), team["owner"], team["base"]
    newcomer = uid()
    assert api.post(f"{base}/members", json={"user_id": str(newcomer), "role": "staff"}, headers=admin).status_code == 201
    assert api.patch(f"{base}/members/{newcomer}", json={"role": "admin"}, headers=admin).json()["role"] == "admin"
    assert api.delete(f"{base}/members/{newcomer}", headers=admin).status_code == 204
    # not an owner: cannot add one, promote to it, change one, or remove one
    assert api.post(f"{base}/members", json={"user_id": str(uid()), "role": "owner"}, headers=admin).status_code == 403
    assert api.patch(f"{base}/members/{team['staff']}", json={"role": "owner"}, headers=admin).status_code == 403
    assert api.patch(f"{base}/members/{owner}", json={"role": "staff"}, headers=admin).status_code == 403
    assert api.delete(f"{base}/members/{owner}", headers=admin).status_code == 403
    roles = {m["user_id"]: m["role"] for m in api.get(f"{base}/members", headers=admin).json()["members"]}
    assert roles[str(owner)] == "owner" and roles[str(team["staff"])] == "staff"


# ---------------------------------------------------------------- owner


def test_owner_can_suspend_rotate_and_manage_owners(api, team):
    owner, base = h(team["owner"]), team["base"]
    assert api.patch(base, json={"status": "suspended"}, headers=owner).json()["status"] == "suspended"
    assert api.patch(base, json={"status": "active"}, headers=owner).json()["status"] == "active"
    rotated = api.post(f"{base}/widget-id/rotate", headers=owner).json()
    assert rotated["public_widget_id"] != team["project"]["public_widget_id"] and rotated["public_widget_id"].startswith("wid_")
    second = uid()
    assert api.post(f"{base}/members", json={"user_id": str(second), "role": "owner"}, headers=owner).status_code == 201
    assert api.patch(f"{base}/members/{team['admin']}", json={"role": "owner"}, headers=owner).json()["role"] == "owner"


def test_member_rules_for_duplicates_unknown_people_and_bad_roles(api, team):
    owner, base = h(team["owner"]), team["base"]
    assert api.post(f"{base}/members", json={"user_id": str(team["staff"]), "role": "admin"}, headers=owner).status_code == 409
    assert api.patch(f"{base}/members/{uid()}", json={"role": "staff"}, headers=owner).status_code == 404
    assert api.delete(f"{base}/members/{uid()}", headers=owner).status_code == 404
    assert api.post(f"{base}/members", json={"user_id": str(uid()), "role": "boss"}, headers=owner).status_code == 422
    assert api.post(f"{base}/members", json={"user_id": "bad", "role": "staff"}, headers=owner).status_code == 422
    assert api.post(f"{base}/members", json={"user_id": str(uid()), "role": "staff", "x": 1}, headers=owner).status_code == 422


# ---------------------------------------------------------------- the last owner


def test_the_last_owner_cannot_be_removed_or_demoted(api, team):
    owner, base = h(team["owner"]), team["base"]
    assert api.delete(f"{base}/members/{team['owner']}", headers=owner).status_code == 409
    assert api.patch(f"{base}/members/{team['owner']}", json={"role": "admin"}, headers=owner).status_code == 409
    assert api.patch(f"{base}/members/{team['owner']}", json={"role": "owner"}, headers=owner).status_code == 200  # no change
    owners = [m for m in api.get(f"{base}/members", headers=owner).json()["members"] if m["role"] == "owner"]
    assert len(owners) == 1


def test_with_two_owners_one_may_leave_but_then_the_other_is_the_last(api, team):
    owner, base = h(team["owner"]), team["base"]
    second = uid()
    api.post(f"{base}/members", json={"user_id": str(second), "role": "owner"}, headers=owner)
    assert api.delete(f"{base}/members/{team['owner']}", headers=owner).status_code == 204
    assert api.get(base, headers=owner).status_code == 404  # the former owner is no longer a member
    assert api.delete(f"{base}/members/{second}", headers=h(second)).status_code == 409


def test_the_operator_script_helper_also_protects_the_last_owner(db, api, team):
    with pytest.raises(MemberError) as caught:
        grant_role(db, uuid.UUID(team["project"]["id"]), team["owner"], "staff")
    assert caught.value.code == "last_owner"


# ---------------------------------------------------------------- two projects, two roles


def test_one_person_has_a_different_role_in_each_project_and_projects_stay_apart(api):
    me, other = uid(), uid()
    mine = api.post(URL, json={"name": "Mine"}, headers=h(me)).json()
    theirs = api.post(URL, json={"name": "Theirs"}, headers=h(other)).json()
    api.post(f"{URL}/{theirs['id']}/members", json={"user_id": str(me), "role": "staff"}, headers=h(other))
    roles = {p["name"]: p["my_role"] for p in api.get(URL, headers=h(me)).json()["projects"]}
    assert roles == {"Mine": "owner", "Theirs": "staff"}
    assert api.patch(f"{URL}/{theirs['id']}/settings", json={"greeting": "x"}, headers=h(me)).status_code == 403
    assert api.patch(f"{URL}/{mine['id']}/settings", json={"greeting": "x"}, headers=h(me)).status_code == 200
    # a role in one project gives nothing in the other
    assert api.get(f"{URL}/{mine['id']}", headers=h(other)).status_code == 404


def test_member_endpoints_never_touch_another_projects_members(api, db):
    one_owner, two_owner = uid(), uid()
    one = api.post(URL, json={"name": "One"}, headers=h(one_owner)).json()
    two = api.post(URL, json={"name": "Two"}, headers=h(two_owner)).json()
    # the owner of One names the owner of Two, in One's url: that person is not a member of One
    assert api.delete(f"{URL}/{one['id']}/members/{two_owner}", headers=h(one_owner)).status_code == 404
    assert api.patch(f"{URL}/{one['id']}/members/{two_owner}", json={"role": "staff"}, headers=h(one_owner)).status_code == 404
    count = db.scalar(select(func.count()).select_from(ProjectMember).where(ProjectMember.project_id == uuid.UUID(two["id"])))
    assert count == 1


# ---------------------------------------------------------------- rotating the widget id


def test_a_rotated_widget_id_stops_opening_sessions(api, team):
    owner, base = h(team["owner"]), team["base"]
    origin = "https://rotate.example.com"
    assert api.post(f"{base}/origins", json={"origin": origin}, headers=owner).status_code == 201
    old = team["project"]["public_widget_id"]
    session_headers = lambda wid: {"X-Widget-Id": wid, "Origin": origin}  # noqa: E731
    assert api.post("/api/session", headers=session_headers(old)).status_code in (200, 201)
    new = api.post(f"{base}/widget-id/rotate", headers=owner).json()["public_widget_id"]
    assert api.post("/api/session", headers=session_headers(old)).status_code == 403
    assert api.post("/api/session", headers=session_headers(new)).status_code in (200, 201)


# ---------------------------------------------------------------- the operator scripts


def test_the_member_script_refuses_outside_development(capsys, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    assert members_main(["--list"]) == 1
    assert "development only" in capsys.readouterr().out
