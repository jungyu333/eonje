"""DB tests for eonje.storage.postgres.mart: replace_tables (real Postgres).

The mart tables belong to Django and are not in the Alembic schema, so the fixture creates small
stand-ins in the session's temporary schema: targets with a DB-filled id, staging tables without
one. They are committed (not inside the rolled-back `connection` fixture) because the lock test
needs a second Postgres session to see and lock them; the fixture drops them after each test.
"""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from eonje.storage.postgres.mart import EmptyStagingError, MartTable, replace_tables

pytestmark = pytest.mark.db

STATION = MartTable(name="station", columns=("stat_id", "name"))
CHARGER = MartTable(name="charger", columns=("stat_id", "charger_id", "speed"))
LOCK_TIMEOUT = timedelta(milliseconds=200)
LOCK_NOT_AVAILABLE = "55P03"
# The engine's own search_path is the test schema, which is also the mart schema passed to
# replace_tables. A caller path other than that schema tells a restored path from a leaked one.
CALLER_PATH = "public"

OLD_STATIONS = {("ST001", "old one"), ("ST002", "old two")}
OLD_CHARGERS = {("ST001", "01", "slow")}
NEW_STATIONS = {("ST010", "new ten"), ("ST011", "new eleven"), ("ST012", "new twelve")}
NEW_CHARGERS = {("ST010", "01", "fast"), ("ST010", "02", "slow")}


@pytest.fixture
def tables(engine: Engine) -> Iterator[None]:
    """Targets hold OLD_* rows; staging tables exist and are empty."""
    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE station (id bigserial PRIMARY KEY, stat_id text, name text)")
        )
        conn.execute(
            text(
                "CREATE TABLE charger "
                "(id bigserial PRIMARY KEY, stat_id text, charger_id text, speed text)"
            )
        )
        conn.execute(text("CREATE TABLE station__stg (stat_id text, name text)"))
        conn.execute(text("CREATE TABLE charger__stg (stat_id text, charger_id text, speed text)"))
        _insert(conn, "station", STATION, OLD_STATIONS)
        _insert(conn, "charger", CHARGER, OLD_CHARGERS)
    yield
    with engine.begin() as conn:
        for name in ("station", "charger", "station__stg", "charger__stg"):
            conn.execute(text(f"DROP TABLE IF EXISTS {name}"))


def _insert(conn: Connection, name: str, table: MartTable, rows: set[tuple[str, ...]]) -> None:
    columns = ", ".join(table.columns)
    params = ", ".join(f":{c}" for c in table.columns)
    conn.execute(
        text(f"INSERT INTO {name} ({columns}) VALUES ({params})"),
        [dict(zip(table.columns, row, strict=True)) for row in rows],
    )


def _stage(engine: Engine, table: MartTable, rows: set[tuple[str, ...]]) -> None:
    with engine.begin() as conn:
        _insert(conn, table.staging, table, rows)


def _content(engine: Engine, table: MartTable) -> set[tuple[str, ...]]:
    columns = ", ".join(table.columns)
    with engine.connect() as conn:
        return {tuple(r) for r in conn.execute(text(f"SELECT {columns} FROM {table.name}"))}


def _exists(engine: Engine, schema: str, name: str) -> bool:
    with engine.connect() as conn:
        found = conn.execute(text("SELECT to_regclass(:n)"), {"n": f"{schema}.{name}"}).scalar()
    return found is not None


def _search_path(session: Session) -> str:
    return str(session.execute(text("SELECT current_setting('search_path')")).scalar_one())


def _set_caller_path(session: Session) -> str:
    """Set CALLER_PATH for the session's transaction; return search_path as Postgres reports it."""
    session.execute(text("SELECT set_config('search_path', :path, true)"), {"path": CALLER_PATH})
    return _search_path(session)


def _replace_and_commit(engine: Engine, schema: str, targets: list[MartTable]) -> dict[str, int]:
    with Session(engine) as session:
        inserted = replace_tables(session, targets, schema=schema, lock_timeout=LOCK_TIMEOUT)
        session.commit()
    return inserted


@pytest.mark.usefixtures("tables")
def test_old_rows_are_replaced_by_the_staged_rows_and_the_row_count_is_returned(
    engine: Engine, schema: str
) -> None:
    # GIVEN a station target with old rows and a staging table with new rows
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN the station table is replaced and committed
    inserted = _replace_and_commit(engine, schema, [STATION])

    # THEN the target holds exactly the staged rows
    assert _content(engine, STATION) == NEW_STATIONS
    # AND the returned count is the number of staged rows
    assert inserted == {"station": len(NEW_STATIONS)}


@pytest.mark.usefixtures("tables")
def test_the_database_fills_the_id_of_replaced_rows(engine: Engine, schema: str) -> None:
    # GIVEN a staging table that has no id column
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN the station table is replaced
    _replace_and_commit(engine, schema, [STATION])

    # THEN every target row has a distinct id filled by the database
    with engine.connect() as conn:
        ids = [r[0] for r in conn.execute(text("SELECT id FROM station"))]
    assert len(ids) == len(NEW_STATIONS)
    assert None not in ids
    assert len(set(ids)) == len(ids)


@pytest.mark.usefixtures("tables")
def test_the_staging_table_is_dropped_after_the_replace(engine: Engine, schema: str) -> None:
    # GIVEN a filled staging table
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN the station table is replaced
    _replace_and_commit(engine, schema, [STATION])

    # THEN the staging table no longer exists
    assert not _exists(engine, schema, STATION.staging)


@pytest.mark.usefixtures("tables")
def test_two_tables_passed_together_are_both_replaced(engine: Engine, schema: str) -> None:
    # GIVEN filled staging tables for station and charger
    _stage(engine, STATION, NEW_STATIONS)
    _stage(engine, CHARGER, NEW_CHARGERS)

    # WHEN both are replaced in one call
    inserted = _replace_and_commit(engine, schema, [STATION, CHARGER])

    # THEN both targets hold their staged rows and both counts are returned
    assert _content(engine, STATION) == NEW_STATIONS
    assert _content(engine, CHARGER) == NEW_CHARGERS
    assert inserted == {"station": len(NEW_STATIONS), "charger": len(NEW_CHARGERS)}
    # AND both staging tables are gone
    assert not _exists(engine, schema, STATION.staging)
    assert not _exists(engine, schema, CHARGER.staging)


@pytest.mark.usefixtures("tables")
def test_one_empty_staging_table_raises_and_leaves_every_target_and_staging_table(
    engine: Engine, schema: str
) -> None:
    # GIVEN a filled station staging table and an empty charger staging table
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN both are replaced together
    # THEN EmptyStagingError is raised
    with Session(engine) as session, pytest.raises(EmptyStagingError):
        replace_tables(session, [STATION, CHARGER], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND both targets still hold their old rows, including the one with a filled staging table
    assert _content(engine, STATION) == OLD_STATIONS
    assert _content(engine, CHARGER) == OLD_CHARGERS
    # AND both staging tables are still there
    assert _exists(engine, schema, STATION.staging)
    assert _exists(engine, schema, CHARGER.staging)


@pytest.mark.usefixtures("tables")
def test_the_callers_search_path_is_back_in_the_same_transaction_after_the_replace(
    engine: Engine, schema: str
) -> None:
    # GIVEN a filled staging table
    _stage(engine, STATION, NEW_STATIONS)

    with Session(engine) as session:
        # AND a caller transaction whose search_path is not the mart schema
        before = _set_caller_path(session)
        assert before != schema

        # WHEN the station table is replaced in that transaction
        replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)

        # THEN the transaction's search_path is the caller's again
        assert _search_path(session) == before


@pytest.mark.usefixtures("tables")
def test_the_callers_search_path_is_back_in_the_same_transaction_after_an_empty_staging_error(
    engine: Engine, schema: str
) -> None:
    # GIVEN an empty station staging table
    with Session(engine) as session:
        # AND a caller transaction whose search_path is not the mart schema
        before = _set_caller_path(session)
        assert before != schema

        # WHEN the replace fails on the empty staging table
        with pytest.raises(EmptyStagingError):
            replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)

        # THEN the transaction's search_path is the caller's again
        assert _search_path(session) == before


@pytest.mark.usefixtures("tables")
def test_a_missing_staging_table_raises_and_leaves_the_target(engine: Engine, schema: str) -> None:
    # GIVEN a station target whose staging table does not exist
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE station__stg"))

    # WHEN the station table is replaced
    # THEN a database error is raised
    with Session(engine) as session, pytest.raises(ProgrammingError):
        replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows
    assert _content(engine, STATION) == OLD_STATIONS


def test_an_empty_table_list_raises_value_error(engine: Engine, schema: str) -> None:
    # GIVEN no tables to replace
    # WHEN replace_tables is called
    # THEN it raises ValueError
    with Session(engine) as session, pytest.raises(ValueError, match="empty"):
        replace_tables(session, [], schema=schema, lock_timeout=LOCK_TIMEOUT)


@pytest.mark.usefixtures("tables")
def test_rolling_back_after_the_replace_restores_the_old_rows(engine: Engine, schema: str) -> None:
    # GIVEN a filled staging table
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN the replace runs and its transaction is rolled back instead of committed
    with Session(engine) as session:
        replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)
        session.rollback()

    # THEN the target holds its old rows again
    assert _content(engine, STATION) == OLD_STATIONS
    # AND the staging table is back with its rows
    assert _exists(engine, schema, STATION.staging)


@pytest.mark.usefixtures("tables")
def test_a_target_locked_by_another_session_fails_after_lock_timeout_and_is_left(
    engine: Engine, schema: str
) -> None:
    # GIVEN a filled staging table
    _stage(engine, STATION, NEW_STATIONS)
    # AND another Postgres session holding a read lock on the target, as a long query would
    other = create_engine(
        engine.url, connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema}"}
    )
    try:
        with other.connect() as holder:
            holder.execute(text("LOCK TABLE station IN ACCESS SHARE MODE"))

            # WHEN the station table is replaced with a short lock_timeout
            # (statement_timeout only stops the test from hanging if lock_timeout were ignored;
            # it raises a different SQLSTATE, so the assertion below would still fail)
            with Session(engine) as session:
                session.execute(text("SET LOCAL statement_timeout = '5s'"))
                with pytest.raises(OperationalError) as excinfo:
                    replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)

            holder.rollback()
    finally:
        other.dispose()

    # THEN the error is Postgres' lock_not_available
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == LOCK_NOT_AVAILABLE  # type: ignore[attr-defined]
    # AND the target still holds its old rows
    assert _content(engine, STATION) == OLD_STATIONS
