"""Operator tool: the retention clean-up and deleting a merchant's data (Phase 10, step 4; app/retention.py).

Run from the repository root with the OWNER database login (the limited application role only sees one project at a time, so it
would silently delete nothing across projects; this script refuses to run as that role):

    docker compose run --rm backend python -m scripts.data_retention purge --dry-run
    docker compose run --rm backend python -m scripts.data_retention purge
    docker compose run --rm backend python -m scripts.data_retention visitor-data --project <id> --yes
    docker compose run --rm backend python -m scripts.data_retention delete-project --project <id> --yes

`purge` removes visitor data older than the RETENTION_* settings (schedule it daily). `--dry-run` counts and then rolls back.
`visitor-data` removes everything visitors left in one project but keeps the project. `delete-project` removes the project and its
uploaded files. The last two print what they will remove first and do nothing without `--yes`.
"""

import argparse
import sys
import uuid

from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.knowledge.storage import LocalFileStorage
from app.models import Project
from app.retention import delete_project, delete_visitor_data, preview, purge


def _is_limited_role(db) -> bool:
    return bool(settings.database_set_role) or db.execute(text("SELECT current_user = 'chatbot_app'")).scalar_one()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retention clean-up and merchant data deletion (operator tool).")
    commands = parser.add_subparsers(dest="command", required=True)
    purge_cmd = commands.add_parser("purge", help="remove visitor data older than the retention settings")
    purge_cmd.add_argument("--dry-run", action="store_true", help="count what would be removed, then undo")
    purge_cmd.add_argument("--project", type=uuid.UUID, help="only this project")
    for name, help_text in (("visitor-data", "remove all visitor data of one project (keeps the project)"), ("delete-project", "remove a project completely, with its files")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--project", type=uuid.UUID, required=True)
        cmd.add_argument("--yes", action="store_true", help="really do it (without this, only show what would be removed)")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        if _is_limited_role(db):
            print("Refusing to run as the limited application role: it cannot see across projects. Use the owner database login.")
            return 2
        if args.command == "purge":
            counts = purge(db, project_id=args.project)
            if args.dry_run:
                db.rollback()
                print("Dry run, nothing removed. Would remove:", counts.as_dict())
            else:
                db.commit()
                print("Removed:", counts.as_dict())
            return 0

        if db.get(Project, args.project) is None:
            print("No such project.")
            return 1
        print("This project holds:", preview(db, args.project))
        if not args.yes:
            print("Nothing removed. Add --yes to remove it.")
            return 0
        if args.command == "visitor-data":
            counts = delete_visitor_data(db, args.project)
            db.commit()
        else:
            counts = delete_project(db, args.project, LocalFileStorage(settings.knowledge_storage_dir))
        print("Removed:", counts.as_dict())
        for note in counts.notes:
            print("Note:", note)
        return 1 if counts.notes else 0


if __name__ == "__main__":
    sys.exit(main())
