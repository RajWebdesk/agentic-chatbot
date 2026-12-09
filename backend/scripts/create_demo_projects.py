"""Creates the two demo projects used to prove that businesses do not mix (Phase 6, task 6.15).

Run from the repository root (the backend runs in Docker):

    docker compose run --rm backend python -m scripts.create_demo_projects
    docker compose run --rm backend python -m scripts.create_demo_projects --status

Safe to run again: a demo project that already exists (same name) is left as it is. Only development: the script
refuses to run anywhere else. It prints each project's PUBLIC widget id (which is safe to show) and nothing secret.
It does not connect a store; the demo projects are for isolation tests and the multi-project demo.
"""

import argparse
import sys
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.members import grant_role
from app.models import Project
from app.projects import create_project

DEMO_PROJECTS = (
    {
        "name": "Demo Shop One",
        "business_name": "Demo Shop One",
        "chatbot_name": "Shop One Assistant",
        "greeting": "Welcome to Demo Shop One! How can I help?",
        "support_email": "support@shop-one.example.test",
    },
    {
        "name": "Demo Shop Two",
        "business_name": "Demo Shop Two",
        "chatbot_name": "Shop Two Assistant",
        "greeting": "Hello from Demo Shop Two. What are you looking for?",
        "support_email": "support@shop-two.example.test",
    },
)


def create_demo_projects(db: Session, owner: uuid.UUID | None = None) -> list[tuple[str, str, bool]]:
    """Create the demo projects that do not exist yet. Returns (name, widget id, was_created) for each.
    If `owner` is given, that user becomes an owner of each project (new or existing)."""
    results: list[tuple[str, str, bool]] = []
    for spec in DEMO_PROJECTS:
        values = {key: value for key, value in spec.items() if key != "name"}
        existing = db.scalar(select(Project).where(Project.name == spec["name"]))
        if existing is not None:
            if owner is not None:
                grant_role(db, existing.id, owner, "owner")
            results.append((existing.name, existing.public_widget_id, False))
            continue
        project = create_project(db, spec["name"], **values)
        if owner is not None:
            grant_role(db, project.id, owner, "owner")
        results.append((project.name, project.public_widget_id, True))
    db.commit()
    return results


def show_status(db: Session) -> list[tuple[str, str, str]]:
    """(name, widget id, status) of every project."""
    return [(p.name, p.public_widget_id, p.status) for p in db.scalars(select(Project).order_by(Project.created_at))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the two demo projects (development only).")
    parser.add_argument("--status", action="store_true", help="only list the projects")
    parser.add_argument("--owner", type=uuid.UUID, help="user id to make owner of the demo projects")
    args = parser.parse_args(argv)

    if settings.environment != "development":
        print("Refusing to run: this script is for development only.")
        return 1
    with SessionLocal() as db:
        if args.status:
            for name, widget_id, status in show_status(db):
                print(f"{name}: {widget_id} ({status})")
            return 0
        for name, widget_id, created in create_demo_projects(db, args.owner):
            print(f"{'created' if created else 'exists '}  {name}: {widget_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
