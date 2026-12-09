"""Development bootstrap for project members (Phase 6, task 6.9). There is no login until Phase 7, so this is how a
development user is given a role in a project (for example to own the Default project).

Run from the repository root (the backend runs in Docker):

    docker compose run --rm backend python -m scripts.manage_members --list
    docker compose run --rm backend python -m scripts.manage_members --project <project id> --user <user id> --role owner

`--user` is any UUID you choose: it is the value you then send in the development-only X-Dev-User-Id header.
Development only. The last owner of a project still cannot be demoted.
"""

import argparse
import sys
import uuid

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.members import MemberError, grant_role
from app.models import MEMBER_ROLES, Project, ProjectMember


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Give a development user a role in a project (development only).")
    parser.add_argument("--list", action="store_true", help="only list projects and their members")
    parser.add_argument("--project", type=uuid.UUID, help="project id")
    parser.add_argument("--user", type=uuid.UUID, help="user id (any UUID you choose)")
    parser.add_argument("--role", choices=MEMBER_ROLES)
    args = parser.parse_args(argv)

    if settings.environment != "development":
        print("Refusing to run: this script is for development only.")
        return 1
    with SessionLocal() as db:
        if args.list:
            for project in db.scalars(select(Project).order_by(Project.created_at)):
                print(f"{project.name}  {project.id}")
                for member in db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)):
                    print(f"    {member.role:6} {member.user_id}")
            return 0
        if not (args.project and args.user and args.role):
            print("Give --project, --user and --role (or --list).")
            return 2
        if db.get(Project, args.project) is None:
            print("No such project.")
            return 1
        try:
            grant_role(db, args.project, args.user, args.role)
        except MemberError as exc:
            db.rollback()
            print(exc.message)
            return 1
        db.commit()
        print(f"{args.user} is now {args.role} of {args.project}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
