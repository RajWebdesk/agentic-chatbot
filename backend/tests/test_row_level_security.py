"""Row-Level Security (Phase 10, step 2; plan task 10.3; decision D-081).

Every other test runs as the owner login, which ignores row policies. These tests switch to the limited role the
application is meant to use in production (`SET LOCAL ROLE chatbot_app`) and prove that:
  * every table that holds a project has Row-Level Security switched on and a policy;
  * with no context the role sees and writes nothing;
  * with a project's context it sees and writes only that project;
  * the real code paths (opening a session, the dashboard, invitations) still work under the role.
"""

import uuid
from datetime import datetime, timedelta, timezone
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import rls
from app.db import engine, get_db
from app.invites import accept_invites
from app.main import app
from app.models import (
    Project,
    ProjectInvite,
    ProjectMember,
    User,
)
from app.projects import add_origin, create_project

ROLE = "chatbot_app"
URL = "/api/projects"
SITE = "https://shop-a.example.test"
SOON = datetime.now(timezone.utc) + timedelta(days=3)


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


def as_app(db: Session) -> None:
    """From now on act as the limited application role, with no project, user or widget context at all."""
    db.info.pop("rls_context", None)
    for name in rls.SETTING_NAMES.values():
        db.execute(text("SELECT set_config(:n, '', true)"), {"n": name})
    db.execute(text(f"SET LOCAL ROLE {ROLE}"))


def as_owner(db: Session) -> None:
    db.execute(text("RESET ROLE"))


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


@pytest.fixture
def two(db):
    """Two projects, each with settings, an allowed website, a member (made as owner)."""
    out = {}
    for key, origin in (("a", SITE), ("b", "https://shop-b.example.test")):
        project = create_project(db, f"Shop {key}")
        add_origin(db, project.id, origin)
        user = User(id=uuid.uuid4(), clerk_user_id=f"user_{uuid.uuid4().hex}", email=f"owner-{key}@example.test")
        db.add(user)
        db.flush()
        db.add(ProjectMember(project_id=project.id, user_id=user.id, role="owner"))
        out[key] = {"project": project, "user": user}
    db.flush()
    return out


# ---------------------------------------------------------------- the guard: no project table may be forgotten


def test_every_table_with_a_project_has_row_level_security_and_a_policy(db):
    tables = [t for t in inspect(db.connection()).get_table_names() if t != "alembic_version"]
    carrying = [
        t for t in tables if "project_id" in {c["name"] for c in inspect(db.connection()).get_columns(t)}
    ] + ["projects"]
    assert len(carrying) >= 18
    for table in carrying:
        on = db.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:t)"), {"t": table}).scalar_one()
        policies = db.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = :t"), {"t": table}).scalar_one()
        assert on, f"{table} has a project but Row-Level Security is off"
        assert policies >= 1, f"{table} has Row-Level Security on but no policy"


def test_the_application_role_is_limited(db):
    row = db.execute(
        text("SELECT rolsuper, rolbypassrls, rolcanlogin, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = :r"), {"r": ROLE}
    ).one()
    assert tuple(row) == (False, False, False, False, False)


def test_the_role_cannot_change_the_schema(db):
    as_app(db)
    with pytest.raises(DBAPIError):
        db.execute(text("CREATE TABLE sneaky (id int)"))


# ---------------------------------------------------------------- fail closed


def test_with_no_context_the_role_sees_nothing(db, two):
    as_owner(db)
    assert count(db, "projects") >= 2
    as_app(db)
    for table in ("projects", "project_settings", "project_origins", "project_members", "project_invites"):
        assert count(db, table) == 0, table


def test_with_no_context_the_role_cannot_write(db, two):
    pid = two["a"]["project"].id
    as_app(db)
    with pytest.raises(DBAPIError):
        db.execute(text("INSERT INTO project_origins (project_id, origin) VALUES (:p, 'https://x.example.test')"), {"p": pid})


# ---------------------------------------------------------------- one project at a time


def test_a_project_context_shows_only_that_project(db, two):
    a, b = two["a"]["project"].id, two["b"]["project"].id
    as_app(db)
    rls.use(db, project_id=a)
    assert [r[0] for r in db.execute(text("SELECT id FROM projects"))] == [a]
    assert {r[0] for r in db.execute(text("SELECT project_id FROM project_origins"))} == {a}
    assert {r[0] for r in db.execute(text("SELECT project_id FROM project_members"))} == {a}
    assert db.execute(text("SELECT count(*) FROM project_settings WHERE project_id = :b"), {"b": b}).scalar_one() == 0


def test_a_project_context_cannot_write_into_another_project(db, two):
    a, b = two["a"]["project"].id, two["b"]["project"].id
    as_app(db)
    rls.use(db, project_id=a)
    with pytest.raises(DBAPIError):
        db.execute(text("INSERT INTO project_origins (project_id, origin) VALUES (:p, 'https://x.example.test')"), {"p": b})


def test_a_project_context_cannot_change_or_delete_another_projects_rows(db, two):
    a, b = two["a"]["project"].id, two["b"]["project"].id
    as_app(db)
    rls.use(db, project_id=a)
    assert db.execute(text("UPDATE project_settings SET business_name = 'hacked' WHERE project_id = :b"), {"b": b}).rowcount == 0
    assert db.execute(text("DELETE FROM project_origins WHERE project_id = :b"), {"b": b}).rowcount == 0
    assert db.execute(text("UPDATE projects SET name = 'hacked' WHERE id = :b"), {"b": b}).rowcount == 0
    as_owner(db)
    assert db.get(Project, b).name == "Shop b"


def test_a_row_cannot_be_moved_to_another_project(db, two):
    a, b = two["a"]["project"].id, two["b"]["project"].id
    as_app(db)
    rls.use(db, project_id=a)
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE project_origins SET project_id = :b WHERE project_id = :a"), {"a": a, "b": b})


def test_the_context_does_not_survive_the_transaction(db, two):
    """The setting is transaction-local, so a pooled connection never carries a project into the next request."""
    a = two["a"]["project"].id
    as_app(db)
    rls.use(db, project_id=a)
    assert db.execute(text("SELECT current_setting('app.project_id', true)")).scalar_one() == str(a)
    outer = db.connection().get_transaction()
    assert outer is not None  # the test shares one outer transaction; a real request ends its own (checked below)
    with engine.connect() as fresh:
        with fresh.begin():
            fresh.execute(text("SELECT set_config('app.project_id', :p, true)"), {"p": str(a)})
        assert fresh.execute(text("SELECT coalesce(current_setting('app.project_id', true), '')")).scalar_one() == ""


# ---------------------------------------------------------------- widget id, user and email


def test_a_widget_id_finds_only_its_own_project(db, two):
    a = two["a"]["project"]
    as_app(db)
    rls.use(db, widget_id=a.public_widget_id)
    assert [r[0] for r in db.execute(text("SELECT id FROM projects"))] == [a.id]
    assert count(db, "project_settings") == 0  # a widget id opens the project row only, nothing inside it


def test_a_user_sees_the_projects_they_belong_to(db, two):
    a_user, b = two["a"]["user"], two["b"]["project"]
    as_app(db)
    rls.use(db, user_id=a_user.id)
    assert {r[0] for r in db.execute(text("SELECT id FROM projects"))} == {two["a"]["project"].id}
    assert b.id not in {r[0] for r in db.execute(text("SELECT id FROM projects"))}
    assert {r[0] for r in db.execute(text("SELECT user_id FROM project_members"))} == {a_user.id}


def test_an_email_sees_only_invitations_addressed_to_it(db, two):
    a, b = two["a"]["project"].id, two["b"]["project"].id
    as_owner(db)
    db.add_all(
        [
            ProjectInvite(project_id=a, email="me@example.test", role="staff", invited_by=two["a"]["user"].id, expires_at=SOON),
            ProjectInvite(project_id=b, email="someone-else@example.test", role="staff", invited_by=two["b"]["user"].id, expires_at=SOON),
        ]
    )
    db.flush()
    as_app(db)
    rls.use(db, user_email="Me@Example.test")
    assert [r[0] for r in db.execute(text("SELECT email FROM project_invites"))] == ["me@example.test"]
    as_app(db)
    assert count(db, "project_invites") == 0


# ---------------------------------------------------------------- the real code paths under the role


@pytest.fixture
def api(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def h(user: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User-Id": str(user)}


def test_the_dashboard_works_under_the_role_and_keeps_projects_apart(api, db):
    as_app(db)
    alice, bob = uuid.uuid4(), uuid.uuid4()
    pa = api.post(URL, json={"name": "Alice Shop"}, headers=h(alice))
    pb = api.post(URL, json={"name": "Bob Shop"}, headers=h(bob))
    assert pa.status_code == 201 and pb.status_code == 201
    mine = api.get(URL, headers=h(alice))
    assert [p["name"] for p in mine.json()["projects"]] == ["Alice Shop"]
    assert api.get(f"{URL}/{pb.json()['id']}", headers=h(alice)).status_code == 404
    assert api.get(f"{URL}/{pa.json()['id']}", headers=h(alice)).status_code == 200
    # members, allowed websites and settings of one's own project
    base = f"{URL}/{pa.json()['id']}"
    assert api.get(f"{base}/members", headers=h(alice)).status_code == 200
    assert api.post(f"{base}/origins", json={"origin": SITE}, headers=h(alice)).status_code in (200, 201)
    assert api.get(base, headers=h(alice)).json()["origins"][0]["origin"] == SITE


def test_a_visitor_session_opens_and_resolves_under_the_role(api, db):
    as_app(db)
    owner = uuid.uuid4()
    project = api.post(URL, json={"name": "Widget Shop"}, headers=h(owner)).json()
    base = f"{URL}/{project['id']}"
    assert api.post(f"{base}/origins", json={"origin": SITE}, headers=h(owner)).status_code in (200, 201)
    widget = project["public_widget_id"]

    as_app(db)  # a new request: nothing remembered
    opened = api.post("/api/session", headers={"X-Widget-Id": widget, "Origin": SITE})
    assert opened.status_code == 201
    token = opened.json()["session_token"]

    as_app(db)
    from app.sessions import resolve_session

    resolved = resolve_session(db, token)
    assert str(resolved.project_id) == project["id"]


def test_a_wrong_widget_id_or_website_is_still_refused_under_the_role(api, db):
    as_app(db)
    owner = uuid.uuid4()
    project = api.post(URL, json={"name": "Widget Shop"}, headers=h(owner)).json()
    api.post(f"{URL}/{project['id']}/origins", json={"origin": SITE}, headers=h(owner))
    as_app(db)
    assert api.post("/api/session", headers={"X-Widget-Id": "nope", "Origin": SITE}).status_code == 403
    as_app(db)
    assert api.post("/api/session", headers={"X-Widget-Id": project["public_widget_id"], "Origin": "https://evil.example.test"}).status_code == 403


def test_accepting_an_invitation_works_under_the_role(db, two):
    a, user_b = two["a"]["project"].id, two["b"]["user"]
    as_owner(db)
    db.add(ProjectInvite(project_id=a, email=user_b.email, role="staff", invited_by=two["a"]["user"].id, expires_at=SOON))
    db.flush()
    as_app(db)
    rls.use(db, user_id=user_b.id, user_email=user_b.email)
    assert accept_invites(db, user_b, email_verified=True) == 1
    as_owner(db)
    assert db.get(ProjectMember, (a, user_b.id)).role == "staff"
    assert db.query(ProjectInvite).filter_by(project_id=a).count() == 0


def _scope_for(db):
    from contextlib import contextmanager

    @contextmanager
    def scope():
        db.info.pop("rls_context", None)  # each service call starts as a new request with nothing remembered
        yield db

    return scope


def test_the_services_work_under_the_role_and_stay_inside_their_project(api, db):
    from app.carts import CartStore
    from app.sessions import resolve_session
    from app.support import SupportService

    as_app(db)
    owner = uuid.uuid4()
    project = api.post(URL, json={"name": "Service Shop"}, headers=h(owner)).json()
    api.post(f"{URL}/{project['id']}/origins", json={"origin": SITE}, headers=h(owner))
    as_app(db)
    token = api.post("/api/session", headers={"X-Widget-Id": project["public_widget_id"], "Origin": SITE}).json()["session_token"]
    as_app(db)
    visitor = resolve_session(db, token)
    pid, sid = visitor.project_id, visitor.session_id

    carts = CartStore(_scope_for(db))
    as_app(db)
    carts.set(pid, sid, "cart-123")
    as_app(db)
    assert carts.get(pid, sid) == "cart-123"
    other_project = uuid.uuid4()
    as_app(db)
    assert carts.get(other_project, sid) is None  # a different project never sees it

    support = SupportService(_scope_for(db))
    as_app(db)
    support.request_help(pid, sid, "Where is my parcel?")
    as_app(db)
    assert support.count_open(pid) == 1
    as_app(db)
    assert support.count_open(other_project) == 0
