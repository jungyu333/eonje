import pytest
from django.db import connection

# The harness (conftest.py) replaces the connection options with the throwaway schema's search_path
# alone, so the test connection runs without a statement timeout. This checks that override; the
# settings side (database_config and DJANGO_DB_STATEMENT_TIMEOUT_MS) is covered by test_settings.py.


@pytest.mark.django_db
def test_test_connection_has_no_statement_timeout() -> None:
    # GIVEN the test database setup from conftest
    # WHEN the connection's statement timeout is read
    with connection.cursor() as cursor:
        cursor.execute("SHOW statement_timeout")
        row = cursor.fetchone()

    # THEN there is no limit
    assert row is not None
    assert row[0] == "0"
