"""Prepare a live database: apply the migrations with the OWNER login, then give the limited application role its login.

Run it from the `backend` folder on your own computer, once for a new database and again after a release that adds migrations:

    uv run python -m scripts.setup_live_database

It asks for the owner's connection string (from the database provider; typing stays hidden) and for a new password for the
application role `chatbot_app`. Nothing is written to a file or printed. The password you choose here is the one that goes into
the backend host's POSTGRES_PASSWORD. On a later run, type the same password to keep it, or press Enter to leave it unchanged.
"""

import getpass
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import psycopg
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
ROLE = "chatbot_app"
MIN_PASSWORD_CHARS = 16


class BadConnectionString(ValueError):
    """The message never repeats what was typed: it holds a password."""


def parse_connection_string(text: str) -> dict[str, str]:
    """`postgresql://user:password@host[:port]/database[?sslmode=...]` as the backend's settings."""
    parsed = urlparse(text.strip().strip("'\""))
    database = parsed.path.lstrip("/")
    if parsed.scheme not in ("postgresql", "postgres") or not (parsed.hostname and parsed.username and parsed.password and database):
        raise BadConnectionString("That is not a connection string like postgresql://user:password@host/database.")
    if "-pooler" in parsed.hostname:
        raise BadConnectionString("That is the pooled address. Switch 'Connection pooling' off and copy the direct one.")
    return {
        "POSTGRES_HOST": parsed.hostname,
        "POSTGRES_PORT": str(parsed.port or 5432),
        "POSTGRES_DB": database,
        "POSTGRES_USER": unquote(parsed.username),
        "POSTGRES_PASSWORD": unquote(parsed.password),
        "PGSSLMODE": parse_qs(parsed.query).get("sslmode", ["require"])[0],
    }


def _connect(values: dict[str, str], user: str, password: str) -> psycopg.Connection:
    return psycopg.connect(
        host=values["POSTGRES_HOST"], port=values["POSTGRES_PORT"], dbname=values["POSTGRES_DB"], user=user, password=password,
        sslmode=values["PGSSLMODE"], connect_timeout=20,
    )


def set_application_password(values: dict[str, str], password: str) -> None:
    """Give the limited role its login. The provider checks the password's strength, so it is sent as typed (over SSL)."""
    with _connect(values, values["POSTGRES_USER"], values["POSTGRES_PASSWORD"]) as connection:
        connection.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(ROLE), sql.Literal(password)))


def check_application_login(values: dict[str, str], password: str) -> None:
    """The login works, and the role cannot ignore the rules that keep shops apart."""
    with _connect(values, ROLE, password) as connection:
        row = connection.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()
    if row is None or row[0] or row[1]:
        raise RuntimeError(f"{ROLE} is a superuser or bypasses row policies: it must not be used by the application.")


def grant_sign_in_methods(values: dict[str, str]) -> bool:
    """Let the application see HOW an account signs in (two columns of Neon Auth's table, never passwords or tokens).
    Needed only to accept invitations. False when Neon Auth is not switched on or the grant is refused."""
    try:
        with _connect(values, values["POSTGRES_USER"], values["POSTGRES_PASSWORD"]) as connection:
            connection.execute(sql.SQL("GRANT USAGE ON SCHEMA neon_auth TO {}").format(sql.Identifier(ROLE)))
            connection.execute(
                sql.SQL('GRANT SELECT ("userId", "providerId") ON neon_auth.account TO {}').format(sql.Identifier(ROLE))
            )
            allowed = connection.execute(
                "SELECT has_column_privilege(%s, 'neon_auth.account', 'providerId', 'SELECT')", (ROLE,)
            ).fetchone()
        return bool(allowed and allowed[0])
    except psycopg.Error:
        return False


def migrate(values: dict[str, str]) -> None:
    env = {**os.environ, **values, "DATABASE_SET_ROLE": ""}  # these beat anything in a .env file
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)


def _new_password() -> str | None:
    while True:
        first = getpass.getpass(f"New password for {ROLE} ({MIN_PASSWORD_CHARS}+ characters; Enter to leave it as it is): ")
        if not first:
            return None
        if len(first) < MIN_PASSWORD_CHARS:
            print("Too short.")
        elif first != getpass.getpass("Type it again: "):
            print("The two did not match.")
        else:
            return first


def main() -> int:
    try:
        values = parse_connection_string(getpass.getpass("Owner connection string (hidden): "))
    except BadConnectionString as problem:
        print(problem)
        return 2
    print(f"Database {values['POSTGRES_DB']!r} on {values['POSTGRES_HOST']}.")
    if input("Apply the migrations to this database? Type yes: ").strip().lower() != "yes":
        print("Nothing changed.")
        return 1
    try:
        migrate(values)
        if not grant_sign_in_methods(values):
            print("Note: could not read Neon Auth's accounts (is Auth switched on for this project?). Everything works except "
                  "accepting invitations; switch Auth on and run this script again.")
        password = _new_password()
        if password:
            set_application_password(values, password)
            check_application_login(values, password)
            print(f"Done. Use POSTGRES_USER={ROLE} and that password in the backend host's settings.")
        else:
            print("Done. The application role's password was not changed.")
    except subprocess.CalledProcessError:
        print("The migrations failed (the messages above say why). Nothing else was changed.")
        return 1
    except (psycopg.Error, RuntimeError) as error:
        print("Could not finish:", getattr(getattr(error, "diag", None), "message_primary", None) or type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
