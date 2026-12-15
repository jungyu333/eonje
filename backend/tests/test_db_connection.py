import pytest
from django.db import connection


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
