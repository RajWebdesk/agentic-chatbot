"""Application settings.

Settings are read from environment variables, or from `.env` files.
`.env` files are ignored by Git, so secrets are never committed.

Two files are read (the second one wins if a value appears in both):
  1. the project-root `.env`  (shared with docker-compose: POSTGRES_* values)
  2. `backend/.env`           (backend-only overrides)
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    app_name: str = "Central AI Commerce Assistant"
    environment: str = "development"

    # Origins (websites) allowed to call this API from a browser.
    # The dashboard runs on port 3000 during development.
    cors_origins: list[str] = ["http://localhost:3000"]

    # Database. The user, password and name match docker-compose.yml.
    postgres_user: str = "chatbot"
    postgres_password: str  # required: no default, so a missing password fails loudly
    postgres_db: str = "chatbot"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432

    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def database_url(self) -> URL:
        """Build the connection URL safely (handles special characters in the password)."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
