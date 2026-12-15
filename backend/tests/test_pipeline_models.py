from datetime import UTC, datetime, timedelta, timezone

import pytest
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from pipeline.models import ChargerState

# The pipeline (eonje) writes charger_state and the backend only reads it, so the rows below are
# written with plain SQL, not through the model. conftest builds the table from the model in the
# throwaway schema.

STAT_ID = "ME000001"
OTHER_STAT_ID = "ME000002"
OBSERVED_AT = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
KST = timezone(timedelta(hours=9))


def _insert_state(
    stat_id: str, charger_id: str, status_code: str | None, observed_at: datetime
) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO charger_state (stat_id, charger_id, status_code, observed_at)"
            " VALUES (%s, %s, %s, %s)",
            [stat_id, charger_id, status_code, observed_at],
        )


def test_charger_state_is_not_managed_by_django() -> None:
    # GIVEN the model of a table Alembic owns
    # WHEN its managed flag is read
    # THEN Django neither creates nor alters the table
    assert ChargerState._meta.managed is False


def test_charger_state_uses_the_pipeline_table_name() -> None:
    # GIVEN the model of the pipeline's current-state table
    # WHEN its table name is read
    # THEN it is the table derive_transitions writes
    assert ChargerState._meta.db_table == "charger_state"


@pytest.mark.django_db
def test_test_schema_has_the_charger_state_table() -> None:
    # GIVEN the test database setup from conftest
    # WHEN the tables of the current (throwaway) schema are listed
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
        tables = {row[0] for row in cursor.fetchall()}

    # THEN charger_state is one of them
    assert "charger_state" in tables


@pytest.mark.django_db
def test_both_chargers_of_one_station_are_read_by_stat_id() -> None:
    # GIVEN two chargers of one station and a charger of another station
    _insert_state(STAT_ID, "01", "2", OBSERVED_AT)
    _insert_state(STAT_ID, "02", "3", OBSERVED_AT)
    _insert_state(OTHER_STAT_ID, "01", "2", OBSERVED_AT)

    # WHEN the states are filtered by the station's stat_id
    charger_ids = sorted(
        ChargerState.objects.filter(stat_id=STAT_ID).values_list("charger_id", flat=True)
    )

    # THEN both chargers of that station are read, and only those
    assert charger_ids == ["01", "02"]


@pytest.mark.django_db
def test_same_charger_id_at_two_stations_is_read_as_two_chargers() -> None:
    # GIVEN charger "01" at two stations, each with its own status
    _insert_state(STAT_ID, "01", "2", OBSERVED_AT)
    _insert_state(OTHER_STAT_ID, "01", "3", OBSERVED_AT)

    # WHEN each is read by its (stat_id, charger_id) key
    first = ChargerState.objects.get(pk=(STAT_ID, "01"))
    second = ChargerState.objects.get(pk=(OTHER_STAT_ID, "01"))

    # THEN each station's charger keeps its own status
    assert first.status_code == "2"
    assert second.status_code == "3"


@pytest.mark.django_db
def test_row_with_null_status_code_is_read_with_none() -> None:
    # GIVEN a charger whose status_code is NULL
    _insert_state(STAT_ID, "01", None, OBSERVED_AT)

    # WHEN it is read
    state = ChargerState.objects.get(stat_id=STAT_ID, charger_id="01")

    # THEN the row is read and its status_code is None
    assert state.status_code is None


@pytest.mark.django_db
def test_observed_at_is_read_as_a_utc_aware_datetime() -> None:
    # GIVEN a charger observed at 21:30 KST, written with a +09:00 offset
    _insert_state(STAT_ID, "01", "2", datetime(2026, 12, 15, 21, 30, tzinfo=KST))

    # WHEN it is read
    state = ChargerState.objects.get(stat_id=STAT_ID, charger_id="01")

    # THEN observed_at is the same instant
    assert state.observed_at == datetime(2026, 12, 15, 12, 30, tzinfo=UTC)
    # AND it is timezone-aware with a UTC offset
    assert state.observed_at.utcoffset() == timedelta(0)


@pytest.mark.django_db
@pytest.mark.parametrize("backwards", [False, True], ids=["forwards", "backwards"])
def test_pipeline_migrations_send_no_sql_to_the_database(backwards: bool) -> None:
    # GIVEN every migration of the pipeline app
    loader = MigrationLoader(connection)
    migrations = [
        loader.disk_migrations[key]
        for key in sorted(loader.disk_migrations)
        if key[0] == "pipeline"
    ]
    assert migrations

    # WHEN the SQL each migration would run is collected without running it
    collected = {
        migration.name: loader.collect_sql([(migration, backwards)]) for migration in migrations
    }

    # THEN nothing but comments is collected
    statements = {
        name: [line for line in lines if not line.startswith("--")]
        for name, lines in collected.items()
    }
    assert statements == {migration.name: [] for migration in migrations}
    # AND every operation is reported as a no-op (RunPython would not be)
    no_ops = {name: lines.count("-- (no-op)") for name, lines in collected.items()}
    assert no_ops == {migration.name: len(migration.operations) for migration in migrations}
