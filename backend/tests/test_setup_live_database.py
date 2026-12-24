"""The live-database setup script (scripts/setup_live_database.py): reading the connection string. The database steps
themselves are checked by running the script against a throwaway database."""

import pytest

from scripts.setup_live_database import BadConnectionString, parse_connection_string

SECRET = "s3cr%40t-Passw0rd"


def test_a_providers_connection_string_becomes_settings():
    values = parse_connection_string(f"  postgresql://neondb_owner:{SECRET}@ep-cool-1.aws.neon.tech/neondb?sslmode=require  ")
    assert values == {
        "POSTGRES_HOST": "ep-cool-1.aws.neon.tech", "POSTGRES_PORT": "5432", "POSTGRES_DB": "neondb",
        "POSTGRES_USER": "neondb_owner", "POSTGRES_PASSWORD": "s3cr@t-Passw0rd", "PGSSLMODE": "require",
    }


def test_encryption_is_required_unless_the_string_says_otherwise():
    assert parse_connection_string("postgres://a:b@localhost:5433/db")["PGSSLMODE"] == "require"


@pytest.mark.parametrize(
    "text",
    ["", "neondb_owner", f"mysql://a:{SECRET}@h/db", f"postgresql://a:{SECRET}@h/", "postgresql://a@h/db",
     f"postgresql://a:{SECRET}@ep-cool-1-pooler.aws.neon.tech/db"],
)
def test_anything_else_is_refused_without_repeating_it(text):
    with pytest.raises(BadConnectionString) as error:
        parse_connection_string(text)
    assert "s3cr" not in str(error.value)
