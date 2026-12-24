"""Phase 6, step 1 (plan tasks 6.1 to 6.4, 6.9): projects, widget ids, settings, allowed websites, members.

These tests use the real PostgreSQL database inside a transaction that is rolled back, so nothing is kept.
They need migration 0007 to be applied.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import (
    DEFAULT_PROJECT_ID,
    Project,
    ProjectMember,
    ProjectOrigin,
    ProjectSettings,
    new_widget_id,
)
from app.projects import (
    ProjectError,
    add_origin,
    create_project,
    list_origins,
    normalize_origin,
    remove_origin,
    update_settings,
)
from scripts.create_demo_projects import DEMO_PROJECTS, create_demo_projects, main as demo_main

URL = "/api/projects"
ME = uuid.UUID("00000000-0000-4000-8000-0000000000aa")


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
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        # Everything here is done by one development user, who becomes the owner of each project they create.
        yield TestClient(app, headers={"X-Dev-User-Id": str(ME)})
    finally:
        app.dependency_overrides.clear()


def make(client, name="Shop A", **body):
    response = client.post(URL, json={"name": name, **body})
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------- widget ids and the Default project


def test_a_widget_id_is_long_random_and_has_the_prefix():
    ids = {new_widget_id() for _ in range(200)}
    assert len(ids) == 200
    assert all(i.startswith("wid_") and len(i) >= 26 for i in ids)


def test_the_default_project_got_a_widget_id_and_a_settings_row_from_the_migration(db):
    project = db.get(Project, DEFAULT_PROJECT_ID)
    assert project.public_widget_id and project.public_widget_id.startswith("wid_")
    assert project.status == "active"
    assert db.get(ProjectSettings, DEFAULT_PROJECT_ID) is not None


def test_every_project_has_a_different_widget_id(db):
    first, second = create_project(db, "One"), create_project(db, "Two")
    assert first.public_widget_id != second.public_widget_id != db.get(Project, DEFAULT_PROJECT_ID).public_widget_id


def test_the_database_refuses_a_duplicate_widget_id(db):
    first = create_project(db, "One")
    db.add(Project(name="Copycat", public_widget_id=first.public_widget_id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_the_database_refuses_an_unknown_status(db):
    db.add(Project(name="Odd", status="deleted"))
    with pytest.raises(IntegrityError):
        db.flush()


# ---------------------------------------------------------------- creating projects (service)


def test_a_new_project_is_active_and_has_an_empty_settings_row(db):
    project = create_project(db, "Fresh")
    assert project.status == "active"
    row = db.get(ProjectSettings, project.id)
    assert row is not None and row.business_name is None and row.ai_temperature is None


def test_a_project_can_be_created_with_settings(db):
    project = create_project(db, "Configured", business_name="Configured Ltd", knowledge_top_k=3)
    row = db.get(ProjectSettings, project.id)
    assert (row.business_name, row.knowledge_top_k) == ("Configured Ltd", 3)


def test_an_unknown_setting_is_refused(db):
    with pytest.raises(ProjectError) as caught:
        create_project(db, "Bad", project_id=uuid.uuid4())
    assert caught.value.code == "unknown_setting"


# ---------------------------------------------------------------- settings rules in the database


@pytest.mark.parametrize(
    "field,value",
    [
        ("ai_temperature", 2.5),
        ("ai_temperature", -0.1),
        ("ai_top_p", 0),
        ("ai_top_p", 1.5),
        ("knowledge_similarity_cutoff", 1.1),
        ("knowledge_top_k", 0),
        ("knowledge_top_k", 21),
        ("project_instructions", "x" * 2001),
    ],
)
def test_the_database_refuses_out_of_range_settings(db, field, value):
    project = create_project(db, "Limits")
    with pytest.raises(IntegrityError):
        update_settings(db, project.id, {field: value})


def test_update_changes_only_what_is_named_and_none_clears(db):
    project = create_project(db, "Partial", business_name="Old", greeting="Hi", ai_temperature=0.5)
    update_settings(db, project.id, {"greeting": "Hello"})
    row = db.get(ProjectSettings, project.id)
    assert (row.business_name, row.greeting, row.ai_temperature) == ("Old", "Hello", 0.5)
    update_settings(db, project.id, {"ai_temperature": None})
    assert db.get(ProjectSettings, project.id).ai_temperature is None


def test_settings_of_one_project_never_change_another(db):
    one, two = create_project(db, "One", greeting="One"), create_project(db, "Two", greeting="Two")
    update_settings(db, one.id, {"greeting": "Changed"})
    assert db.get(ProjectSettings, two.id).greeting == "Two"


# ---------------------------------------------------------------- allowed websites


@pytest.mark.parametrize(
    "typed,stored",
    [
        ("https://Shop.Example.com", "https://shop.example.com"),
        ("  https://shop.example.com/  ", "https://shop.example.com"),
        ("https://shop.example.com:443", "https://shop.example.com"),
        ("http://shop.example.com:80", "http://shop.example.com"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("https://shop.example.com:8443", "https://shop.example.com:8443"),
        ("http://[::1]:3000", "http://[::1]:3000"),
    ],
)
def test_websites_are_stored_in_the_form_a_browser_sends(typed, stored):
    assert normalize_origin(typed) == stored


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "   ",
        "shop.example.com",
        "ftp://shop.example.com",
        "javascript:alert(1)",
        "https://",
        "https://shop.example.com/products",
        "https://shop.example.com?x=1",
        "https://shop.example.com#top",
        "https://user:pass@shop.example.com",
        "https://shop example.com",
        "https://shop.example.com:99999",
        "https://shop.example.com:abc",
        "https://shop.example.com\x00",
    ],
)
def test_odd_website_addresses_are_refused(typed):
    with pytest.raises(ProjectError) as caught:
        normalize_origin(typed)
    assert caught.value.code == "invalid_origin"


def test_a_website_is_listed_once_per_project_and_nobody_can_reserve_it(db):
    one, two = create_project(db, "One"), create_project(db, "Two")
    add_origin(db, one.id, "https://shop.example.com")
    with pytest.raises(ProjectError) as caught:
        add_origin(db, one.id, "HTTPS://SHOP.EXAMPLE.COM/")
    assert caught.value.code == "origin_taken"
    add_origin(db, two.id, "https://shop.example.com")  # listing it first gives no hold over it (security report R4)
    assert [o.origin for o in list_origins(db, two.id)] == ["https://shop.example.com"]


def test_the_database_itself_refuses_a_duplicate_or_malformed_origin(db):
    one, two = create_project(db, "One"), create_project(db, "Two")
    db.add(ProjectOrigin(project_id=one.id, origin="https://a.example.com"))
    db.flush()
    for project, bad in ((one, "https://a.example.com"), (two, "https://UPPER.example.com"), (two, "a.example.com"), (two, "https://a.example.com/x")):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(ProjectOrigin(project_id=project.id, origin=bad))
                db.flush()


def test_removing_an_origin_works_only_inside_its_own_project(db):
    one, two = create_project(db, "One"), create_project(db, "Two")
    row = add_origin(db, one.id, "https://one.example.com")
    assert remove_origin(db, two.id, row.id) is False
    assert [o.origin for o in list_origins(db, one.id)] == ["https://one.example.com"]
    assert remove_origin(db, one.id, row.id) is True
    assert list_origins(db, one.id) == []


# ---------------------------------------------------------------- members (table only; roles come later)


def test_a_member_has_one_of_the_three_roles(db):
    project = create_project(db, "Team")
    user = uuid.uuid4()
    for role in ("owner", "admin", "staff"):
        db.add(ProjectMember(project_id=project.id, user_id=uuid.uuid4(), role=role))
    db.flush()
    with pytest.raises(IntegrityError):
        db.add(ProjectMember(project_id=project.id, user_id=user, role="superuser"))
        db.flush()


def test_a_person_is_a_member_of_a_project_only_once(db):
    project = create_project(db, "Team")
    user = uuid.uuid4()
    db.add(ProjectMember(project_id=project.id, user_id=user, role="staff"))
    db.flush()
    with pytest.raises(IntegrityError):
        db.add(ProjectMember(project_id=project.id, user_id=user, role="admin"))
        db.flush()


def test_one_person_can_belong_to_two_projects_with_different_roles(db):
    one, two = create_project(db, "One"), create_project(db, "Two")
    user = uuid.uuid4()
    db.add_all([ProjectMember(project_id=one.id, user_id=user, role="owner"), ProjectMember(project_id=two.id, user_id=user, role="staff")])
    db.flush()
    roles = dict(db.execute(select(ProjectMember.project_id, ProjectMember.role).where(ProjectMember.user_id == user)).all())
    assert roles == {one.id: "owner", two.id: "staff"}


def test_deleting_a_project_removes_its_settings_origins_and_members(db):
    project = create_project(db, "Doomed")
    add_origin(db, project.id, "https://doomed.example.com")
    db.add(ProjectMember(project_id=project.id, user_id=uuid.uuid4(), role="owner"))
    db.flush()
    project_id = project.id
    db.delete(project)
    db.flush()
    for model in (ProjectSettings, ProjectOrigin, ProjectMember):
        assert db.scalar(select(func.count()).select_from(model).where(model.project_id == project_id)) == 0


# ---------------------------------------------------------------- the API


def test_the_development_header_is_not_a_login_outside_development(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")  # the client still sends X-Dev-User-Id
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={"name": "X"}).status_code == 401
    assert client.get(f"{URL}/{DEFAULT_PROJECT_ID}").status_code == 401
    assert client.patch(f"{URL}/{DEFAULT_PROJECT_ID}", json={"status": "suspended"}).status_code == 401
    assert client.patch(f"{URL}/{DEFAULT_PROJECT_ID}/settings", json={}).status_code == 401
    assert client.post(f"{URL}/{DEFAULT_PROJECT_ID}/origins", json={"origin": "https://a.example.com"}).status_code == 401
    assert client.delete(f"{URL}/{DEFAULT_PROJECT_ID}/origins/1").status_code == 401


def test_create_then_read_a_project(client):
    created = make(client, "Shop A", settings={"business_name": "Shop A Ltd", "support_email": "help@shop-a.example.test"})
    assert created["status"] == "active" and created["public_widget_id"].startswith("wid_")
    assert created["settings"]["business_name"] == "Shop A Ltd" and created["origins"] == []
    read = client.get(f"{URL}/{created['id']}")
    assert read.status_code == 200 and read.json()["id"] == created["id"]


def test_the_list_holds_only_my_projects(client):
    made = make(client, "Listed")
    ids = {p["id"] for p in client.get(URL).json()["projects"]}
    assert ids == {made["id"]}  # the Default project is not mine


def test_the_list_never_includes_settings_or_origins(client):
    make(client, "Listed")
    assert all(
        set(p) == {"id", "name", "public_widget_id", "status", "created_at", "updated_at", "my_role"}
        for p in client.get(URL).json()["projects"]
    )


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 201},
        {"name": "A\x00B"},
        {"name": "A", "public_widget_id": "wid_chosen"},
        {"name": "A", "id": str(uuid.uuid4())},
        {"name": "A", "status": "suspended"},
        {"name": "A", "settings": {"project_id": str(uuid.uuid4())}},
        {"name": "A", "settings": {"ai_temperature": 3}},
        {"name": "A", "settings": {"support_email": "not an email"}},
        {"name": "A", "settings": {"knowledge_top_k": 0}},
        {"name": "A", "settings": {"project_instructions": "x" * 2001}},
    ],
)
def test_a_bad_create_request_is_refused_and_nothing_is_created(client, body):
    before = len(client.get(URL).json()["projects"])
    assert client.post(URL, json=body).status_code == 422
    assert len(client.get(URL).json()["projects"]) == before


def test_an_unknown_project_is_404_everywhere(client):
    missing = uuid.uuid4()
    assert client.get(f"{URL}/{missing}").status_code == 404
    assert client.patch(f"{URL}/{missing}", json={"name": "N"}).status_code == 404
    assert client.patch(f"{URL}/{missing}/settings", json={"greeting": "Hi"}).status_code == 404
    assert client.post(f"{URL}/{missing}/origins", json={"origin": "https://a.example.com"}).status_code == 404
    assert client.delete(f"{URL}/{missing}/origins/1").status_code == 404
    assert client.get(f"{URL}/not-a-uuid").status_code == 422


def test_rename_and_suspend_and_reactivate(client):
    project = make(client)
    renamed = client.patch(f"{URL}/{project['id']}", json={"name": "Renamed"}).json()
    assert renamed["name"] == "Renamed" and renamed["status"] == "active"
    assert client.patch(f"{URL}/{project['id']}", json={"status": "suspended"}).json()["status"] == "suspended"
    assert client.patch(f"{URL}/{project['id']}", json={"status": "active"}).json()["status"] == "active"
    assert client.patch(f"{URL}/{project['id']}", json={"status": "deleted"}).status_code == 422
    assert client.patch(f"{URL}/{project['id']}", json={"public_widget_id": "wid_x"}).status_code == 422


def test_the_widget_id_never_changes_through_the_api(client):
    project = make(client)
    client.patch(f"{URL}/{project['id']}", json={"name": "Renamed"})
    client.patch(f"{URL}/{project['id']}/settings", json={"greeting": "Hi"})
    assert client.get(f"{URL}/{project['id']}").json()["public_widget_id"] == project["public_widget_id"]


def test_only_the_settings_that_are_sent_change(client):
    project = make(client, settings={"business_name": "Keep", "greeting": "Old", "ai_temperature": 0.7})
    changed = client.patch(f"{URL}/{project['id']}/settings", json={"greeting": "New"}).json()["settings"]
    assert (changed["business_name"], changed["greeting"], changed["ai_temperature"]) == ("Keep", "New", 0.7)
    cleared = client.patch(f"{URL}/{project['id']}/settings", json={"ai_temperature": None}).json()["settings"]
    assert cleared["ai_temperature"] is None and cleared["greeting"] == "New"


def test_settings_updates_cannot_touch_another_project(client):
    one, two = make(client, "One", settings={"greeting": "One"}), make(client, "Two", settings={"greeting": "Two"})
    client.patch(f"{URL}/{one['id']}/settings", json={"greeting": "Changed"})
    assert client.get(f"{URL}/{two['id']}").json()["settings"]["greeting"] == "Two"


def test_origins_through_the_api(client):
    project = make(client)
    added = client.post(f"{URL}/{project['id']}/origins", json={"origin": "HTTPS://Shop.Example.com/"})
    assert added.status_code == 201 and added.json()["origin"] == "https://shop.example.com"
    assert [o["origin"] for o in client.get(f"{URL}/{project['id']}").json()["origins"]] == ["https://shop.example.com"]
    assert client.post(f"{URL}/{project['id']}/origins", json={"origin": "https://shop.example.com"}).status_code == 409
    assert client.post(f"{URL}/{project['id']}/origins", json={"origin": "https://shop.example.com/x"}).status_code == 422
    assert client.delete(f"{URL}/{project['id']}/origins/{added.json()['id']}").status_code == 204
    assert client.get(f"{URL}/{project['id']}").json()["origins"] == []


def test_an_origin_of_another_project_cannot_be_taken_or_removed(client):
    one, two = make(client, "One"), make(client, "Two")
    added = client.post(f"{URL}/{one['id']}/origins", json={"origin": "https://one.example.com"}).json()
    same = client.post(f"{URL}/{two['id']}/origins", json={"origin": "https://one.example.com"})
    assert same.status_code == 201  # no project can reserve a website (security report R4)
    assert client.delete(f"{URL}/{two['id']}/origins/{added['id']}").status_code == 404
    assert [o["origin"] for o in client.get(f"{URL}/{one['id']}").json()["origins"]] == ["https://one.example.com"]


def test_a_failed_origin_request_leaves_the_session_usable(client):
    project = make(client)
    assert client.post(f"{URL}/{project['id']}/origins", json={"origin": "bad"}).status_code == 422
    assert client.post(f"{URL}/{project['id']}/origins", json={"origin": "https://ok.example.com"}).status_code == 201


# ---------------------------------------------------------------- the demo script


def test_the_demo_script_creates_two_projects_once(db):
    # The development database may already hold the real demo projects: remove them inside this rolled-back transaction.
    db.execute(delete(Project).where(Project.name.in_([s["name"] for s in DEMO_PROJECTS])))
    first = create_demo_projects(db)
    assert [name for name, _, created in first if created] == [spec["name"] for spec in DEMO_PROJECTS]
    second = create_demo_projects(db)
    assert not any(created for _, _, created in second)
    assert {w for _, w, _ in first} == {w for _, w, _ in second} and len({w for _, w, _ in first}) == 2
    assert db.scalar(select(func.count()).select_from(Project).where(Project.name.in_([s["name"] for s in DEMO_PROJECTS]))) == 2


def test_the_demo_script_refuses_outside_development(monkeypatch, capsys):
    monkeypatch.setattr(settings, "environment", "production")
    assert demo_main([]) == 1
    assert "development only" in capsys.readouterr().out


# ---------------------------------------------------------------- projects per account (security report R2)


def test_one_account_can_create_only_so_many_projects(client, monkeypatch):
    monkeypatch.setattr(settings, "limit_projects_per_account", 2)
    me = {"X-Dev-User-Id": str(uuid.uuid4())}
    for number in range(2):
        assert client.post(URL, json={"name": f"Mine {number}"}, headers=me).status_code == 201
    refused = client.post(URL, json={"name": "One too many"}, headers=me)
    assert refused.status_code == 403 and "at most 2 projects" in refused.json()["detail"]
    assert client.post(URL, json={"name": "Theirs"}, headers={"X-Dev-User-Id": str(uuid.uuid4())}).status_code == 201


def test_leaving_a_project_does_not_free_up_a_place(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_projects_per_account", 1)
    user = uuid.uuid4()
    me = {"X-Dev-User-Id": str(user)}
    assert client.post(URL, json={"name": "Mine"}, headers=me).status_code == 201
    db.execute(delete(ProjectMember).where(ProjectMember.user_id == user))
    db.commit()
    assert client.post(URL, json={"name": "Again"}, headers=me).status_code == 403
