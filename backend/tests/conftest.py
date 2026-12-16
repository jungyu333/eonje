import uuid
from collections.abc import Iterator

import pytest
from django.apps import apps
from django.core.management import call_command
from django.db import connection
from pytest_django import DjangoDbBlocker


def _create_pipeline_tables() -> None:
    """Create the tables of unmanaged pipeline models in the test schema.

    In production Alembic owns them and they live in public, which tests never see. Building them
    from the models keeps this fixture and the models from drifting apart.
    """
    with connection.schema_editor() as editor:
        for model in apps.get_app_config("pipeline").get_models():
            editor.create_model(model)


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker: DjangoDbBlocker) -> Iterator[None]:
    """Run DB tests in a throwaway schema of the configured database instead of a test database.

    The eonje role may not create databases, so pytest-django's default setup cannot run. The schema
    is the only entry in search_path: tests never see the tables or data in public.
    """
    schema = f"test_{uuid.uuid4().hex[:12]}"
    options = connection.settings_dict["OPTIONS"]
    original = options["options"]
    options["options"] = f"-c search_path={schema}"
    with django_db_blocker.unblock():
        connection.close()
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE SCHEMA "{schema}"')
        try:
            call_command("migrate", verbosity=0)
            _create_pipeline_tables()
            yield
        finally:
            connection.close()
            with connection.cursor() as cursor:
                cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            connection.close()
            options["options"] = original
