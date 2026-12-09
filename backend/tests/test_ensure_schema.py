import uuid

import pytest
from django.core.management import call_command
from django.db import connection
from pytest_django import Settings


def _schema_exists(name: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", [name])
        return cursor.fetchone() is not None


@pytest.fixture
def mart_schema(settings: Settings) -> str:
    # A fresh name per test; the test transaction rolls the CREATE SCHEMA back.
    name = f"test_mart_{uuid.uuid4().hex[:12]}"
    settings.MART_SCHEMA = name
    return name


@pytest.mark.django_db
def test_ensure_schema_creates_a_missing_schema(mart_schema: str) -> None:
    # GIVEN a mart schema name that does not exist
    assert not _schema_exists(mart_schema)

    # WHEN the command runs
    call_command("ensure_schema", verbosity=0)

    # THEN the schema exists
    assert _schema_exists(mart_schema)


@pytest.mark.django_db
def test_ensure_schema_succeeds_when_the_schema_already_exists(mart_schema: str) -> None:
    # GIVEN the command has already created the schema
    call_command("ensure_schema", verbosity=0)

    # WHEN it runs a second time
    call_command("ensure_schema", verbosity=0)

    # THEN it ends without error and the schema is still there
    assert _schema_exists(mart_schema)


@pytest.mark.django_db
def test_tests_run_in_a_temporary_schema_without_public_on_the_search_path() -> None:
    # GIVEN the test database setup from conftest
    # WHEN the connection's current schema and search path are read
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_schema()")
        row = cursor.fetchone()
        cursor.execute("SHOW search_path")
        path_row = cursor.fetchone()
    assert row is not None
    assert path_row is not None
    current, search_path = row[0], path_row[0]

    # THEN the current schema is the throwaway test schema and public is not searched
    assert current is not None
    assert current.startswith("test_")
    entries = [entry.strip().strip('"') for entry in search_path.split(",")]
    assert "public" not in entries
