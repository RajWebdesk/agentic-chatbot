"""Alembic environment: connects migrations to our settings and table models.

The database URL is NOT stored in alembic.ini. It comes from app.config, so
the password stays in the Git-ignored .env file.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool

from app import models  # noqa: F401  (importing registers the tables on Base)
from app.config import settings
from app.db import Base
from sqlalchemy import create_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Alembic compares this metadata with the real database to generate migrations.
target_metadata = Base.metadata


def run_migrations_online() -> None:
    """Connect to the database and apply migrations."""
    connectable = create_engine(settings.database_url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
