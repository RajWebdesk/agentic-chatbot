"""GET /api/widget-config (D-093): the name and greeting saved in the dashboard reach the chat bubble, only on allowed websites."""

from sqlalchemy import select

from app.models import Project, ProjectSettings
from tests.test_widget_cors import SHOP, STRANGER, client, db, widget_id  # noqa: F401 - shared fixtures

PATH = "/api/widget-config"


def ask(client, widget_id, origin=SHOP):
    return client.get(PATH, headers={"X-Widget-Id": widget_id, "Origin": origin})


def settings_of(db, widget_id) -> ProjectSettings:
    project = db.scalar(select(Project).where(Project.public_widget_id == widget_id))
    return db.scalar(select(ProjectSettings).where(ProjectSettings.project_id == project.id))


def test_the_saved_name_and_greeting_are_returned(client, db, widget_id):
    row = settings_of(db, widget_id)
    row.chatbot_name, row.greeting = "Morph", "Welcome to Skate!"
    db.commit()
    response = ask(client, widget_id)
    assert response.status_code == 200
    assert response.json() == {"chatbot_name": "Morph", "greeting": "Welcome to Skate!"}
    assert response.headers["access-control-allow-origin"] == SHOP


def test_nothing_saved_means_empty_values_so_the_widget_uses_its_defaults(client, widget_id):
    assert ask(client, widget_id).json() == {"chatbot_name": None, "greeting": None}


def test_another_website_or_an_unknown_widget_id_learns_nothing(client, widget_id):
    assert ask(client, widget_id, STRANGER).status_code == 403
    assert ask(client, "wid_unknown").status_code == 403
    assert client.get(PATH).status_code == 403


def test_a_suspended_project_is_refused(client, db, widget_id):
    db.scalar(select(Project).where(Project.public_widget_id == widget_id)).status = "suspended"
    db.commit()
    assert ask(client, widget_id).status_code == 403
