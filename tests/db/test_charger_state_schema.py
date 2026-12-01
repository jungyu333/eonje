"""DB tests for the charger_state table (ChargerState, migration cccd01ba3d26) on real Postgres.

Runs against the session schema migrated to head by tests/db/conftest.py, rolled back per test.
Every timestamp is passed explicitly.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import Connection, func, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError

from eonje.storage.postgres.models import ChargerState, TransformWatermark

pytestmark = pytest.mark.db

TABLE = "charger_state"
T0 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 1, 1, 10, tzinfo=UTC)
NOT_NULL_COLUMNS = ["stat_id", "charger_id", "observed_at", "run_key", "updated_at"]
# Run keys are path-safe [0-9A-Za-z_.-]. These differ in case and punctuation, where byte order and
# a linguistic collation (the postgres image default, en_US.utf8) disagree.
RUN_KEYS = ["run_a", "run-b", "run-B", "run-a", "run.a", "Run-a", "20261201T010000"]


def _state(**overrides: object) -> dict[str, object]:
    # stat_id, charger_id and status_code as in tests/fixtures/evcharger/real_status_page.json
    row: dict[str, object] = {
        "stat_id": "ME174013",
        "charger_id": "01",
        "status_code": "2",
        "observed_at": T0,
        "run_key": "run-a",
        "updated_at": NOW,
    }
    return row | overrides


def _insert_state(conn: Connection, row: dict[str, object]) -> None:
    conn.execute(insert(ChargerState).values(**row))


def _count_states(conn: Connection) -> int:
    return conn.execute(select(func.count()).select_from(ChargerState)).scalar_one()


def _state_run_keys_in_order(conn: Connection) -> list[str]:
    stmt = select(ChargerState.run_key).order_by(ChargerState.run_key)
    return list(conn.execute(stmt).scalars())


def _watermark_run_keys_in_order(conn: Connection) -> list[str]:
    stmt = select(TransformWatermark.run_key).order_by(TransformWatermark.run_key)
    return list(conn.execute(stmt).scalars())


# --- table and primary key ---------------------------------------------------


def test_charger_state_table_exists_after_migrating_to_head(
    connection: Connection, schema: str
) -> None:
    # GIVEN the session schema migrated to head by the engine fixture
    # WHEN the schema is inspected
    exists = inspect(connection).has_table(TABLE, schema=schema)

    # THEN charger_state is there
    assert exists


def test_primary_key_is_stat_id_then_charger_id(connection: Connection, schema: str) -> None:
    # GIVEN the migrated charger_state table
    # WHEN its primary key is inspected
    pk = inspect(connection).get_pk_constraint(TABLE, schema=schema)

    # THEN it is (stat_id, charger_id), in that order
    assert pk["constrained_columns"] == ["stat_id", "charger_id"]


# --- nullability -------------------------------------------------------------


def test_row_with_null_status_code_is_stored(connection: Connection) -> None:
    # GIVEN a charger state with no status code
    row = _state(status_code=None)

    # WHEN it is inserted
    _insert_state(connection, row)

    # THEN the row is stored with status_code NULL
    assert list(connection.execute(select(ChargerState.status_code)).scalars()) == [None]


@pytest.mark.parametrize("column", NOT_NULL_COLUMNS)
def test_null_in_any_column_other_than_status_code_is_rejected(
    connection: Connection, column: str
) -> None:
    # GIVEN a charger state with NULL in one column other than status_code
    row = _state(**{column: None})

    # WHEN it is inserted THEN Postgres rejects it with a not-null violation on that column
    with (
        pytest.raises(IntegrityError, match=f'null value in column "{column}"'),
        connection.begin_nested(),
    ):
        _insert_state(connection, row)

    # AND nothing was stored
    assert _count_states(connection) == 0


# --- column types ------------------------------------------------------------


@pytest.mark.parametrize("column", ["observed_at", "updated_at"])
def test_time_column_is_timestamp_with_time_zone(
    connection: Connection, schema: str, column: str
) -> None:
    # GIVEN the migrated charger_state table
    # WHEN the column's type is looked up
    data_type = connection.execute(
        text(
            "SELECT data_type FROM information_schema.columns"
            " WHERE table_schema = :schema AND table_name = :table AND column_name = :column"
        ),
        {"schema": schema, "table": TABLE, "column": column},
    ).scalar_one()

    # THEN it holds an instant with a time zone (timestamptz), not a wall-clock time
    assert data_type == "timestamp with time zone"


# --- run_key ordering --------------------------------------------------------


def test_run_key_sorts_in_byte_order_so_uppercase_z_comes_before_lowercase_a(
    connection: Connection,
) -> None:
    # GIVEN two chargers whose run keys differ only by 'Z' (0x5A) vs 'a' (0x61)
    _insert_state(connection, _state(charger_id="01", run_key="run-a"))
    _insert_state(connection, _state(charger_id="02", run_key="run-Z"))

    # WHEN the rows are ordered by run_key in SQL
    got = _state_run_keys_in_order(connection)

    # THEN 'Z' comes first, as in byte order (a linguistic collation would put 'a' first)
    assert got == ["run-Z", "run-a"]


def test_run_key_sorts_the_same_as_the_watermark_run_key(connection: Connection) -> None:
    # GIVEN the same run keys stored in charger_state and in transform_watermark
    for i, key in enumerate(RUN_KEYS):
        _insert_state(connection, _state(charger_id=f"{i:02d}", run_key=key))
        connection.execute(
            insert(TransformWatermark).values(
                task=f"task-{i}", collected_at=T0, run_key=key, updated_at=NOW
            )
        )

    # WHEN each table's run keys are ordered in SQL
    state_order = _state_run_keys_in_order(connection)
    watermark_order = _watermark_run_keys_in_order(connection)

    # THEN both tables order them identically
    assert state_order == watermark_order
