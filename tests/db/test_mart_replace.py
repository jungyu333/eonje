"""DB tests for eonje.storage.postgres.mart: prepare_tables and replace_tables (real Postgres).

The mart tables belong to Django and are not in the Alembic schema, so the fixtures create small
stand-ins in the session's temporary schema: targets with a DB-filled id, staging tables without
one. `tables` makes two tables replaced by TRUNCATE + INSERT; `agg` makes one swapped table shaped
like Django's aggregate tables (identity id, named unique and check constraints, an index without
a constraint); `agg_with_dropped_column` rebuilds that target with a dropped column before its
indexed columns, as a migration that removed a field leaves it; `agg_station` makes a second,
plainer swapped table for a replace that swaps two. They are committed (not inside the
rolled-back `connection` fixture) because the lock tests need a second Postgres session to see and
lock them; the fixtures drop them after each test.
"""

import logging
import re
import time
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from eonje.storage.postgres.mart import (
    EmptyStagingError,
    MartShapeError,
    MartTable,
    prepare_tables,
    replace_tables,
)

pytestmark = pytest.mark.db

STATION = MartTable(name="station", columns=("stat_id", "name"))
CHARGER = MartTable(name="charger", columns=("stat_id", "charger_id", "speed"))
AGG = MartTable(
    name="agg_hourly", columns=("stat_id", "dow", "hour", "occupied_seconds"), swap=True
)
# A second swapped table, for a replace that swaps two
AGG_STATION = MartTable(
    name="agg_station_hourly", columns=("stat_id", "dow", "hour", "occupied_seconds"), swap=True
)
LOCK_TIMEOUT = timedelta(milliseconds=200)
# A replace that waits for a lock while another session reads: long enough to read meanwhile
WAITING_LOCK_TIMEOUT = timedelta(seconds=2)
# A reader gives up on a locked table after this, long before the waiting replace gives up
READER_LOCK_TIMEOUT = "200ms"
LOCK_NOT_AVAILABLE = "55P03"
DEPENDENT_OBJECTS_STILL_EXIST = "2BP01"
# The engine's own search_path is the test schema, which is also the mart schema passed to
# replace_tables. A caller path other than that schema tells a restored path from a leaked one.
CALLER_PATH = "public"

OLD_STATIONS = {("ST001", "old one"), ("ST002", "old two")}
OLD_CHARGERS = {("ST001", "01", "slow")}
NEW_STATIONS = {("ST010", "new ten"), ("ST011", "new eleven"), ("ST012", "new twelve")}
NEW_CHARGERS = {("ST010", "01", "fast"), ("ST010", "02", "slow")}

OLD_AGG = {("ST001", 1, 0, 600), ("ST001", 1, 1, 0)}
NEW_AGG = {("ST010", 1, 0, 1200), ("ST010", 7, 23, 3600), ("ST011", 3, 12, 0)}
OTHER_AGG = {("ST020", 2, 8, 900), ("ST021", 5, 18, 1800)}
# The one index on the swapped target that no constraint owns
AGG_PLAIN_INDEX = "agg_hourly_hour_idx"
# What a migration adds to the swapped target between prepare and replace
ADDED_COLUMN = "region"
ADDED_CHECK = "agg_hourly_seconds_nonnegative"
# What gets attached to the fresh table between prepare and replace: a sequence owned by a column
# that owns none on the target
EXTRA_SEQUENCE = "agg_hourly_extra_seq"
EXTRA_SEQUENCE_COLUMN = "occupied_seconds"

MART_LOGGER = replace_tables.__module__
# The line a finished replace logs, and the four times in it (seconds, one decimal)
TIMING_PREFIX = "mart replace:"
TIMING_SECONDS = re.compile(
    r"counted in (?P<counted>-?\d+\.\d+) s.*"
    r"waited (?P<waited>-?\d+\.\d+) s.*"
    r"longest (?P<longest>-?\d+\.\d+) s.*"
    r"worked (?P<worked>-?\d+\.\d+) s"
)
# The line a replace logs when it fails after the count, and the seconds since the count in it
FAILURE_PREFIX = "mart replace failed"
FAILED_SECONDS = re.compile(r"failed (?P<failed>-?\d+\.\d+) s after the count")
# How long the other session keeps its lock once the replace waits for it; well inside
# WAITING_LOCK_TIMEOUT, so the replace gets the lock instead of giving up
HELD_LOCK = timedelta(seconds=1)
# The logged wait may differ from the hold the test measures by the polling that sees the replace
# waiting, the round trip of the release and the line's rounding to one decimal. A failure's
# time since the count may differ from lock_timeout by the round trips around the lock statement
# and the same rounding.
WAIT_TOLERANCE_SECONDS = 0.25
# A TRUNCATE of small cleared tables that no other session holds takes well under this
UNCONTENDED_CLEAR_SECONDS = 0.5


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
        for table in (STATION, CHARGER):
            for name in (table.name, table.staging, table.fresh, table.retired):
                conn.execute(text(f"DROP TABLE IF EXISTS {name}"))


@pytest.fixture
def agg(engine: Engine) -> Iterator[None]:
    """A swapped target shaped like Django's aggregate tables, holding OLD_AGG; empty staging."""
    with engine.begin() as conn:
        _create_agg_target(conn)
        _create_agg_staging(conn)
        _insert(conn, AGG.name, AGG, OLD_AGG)
    yield
    with engine.begin() as conn:
        conn.execute(
            text(
                f"DROP TABLE IF EXISTS {AGG.name}, {AGG.fresh}, {AGG.retired}, {AGG.staging}, "
                "agg_parent CASCADE"
            )
        )
        conn.execute(text("DROP FUNCTION IF EXISTS agg_touch()"))


@pytest.fixture
def agg_with_dropped_column(engine: Engine, agg: None) -> None:
    """Like agg, but the target has a dropped column between id and its indexed columns."""
    with engine.begin() as conn:
        conn.execute(text(f"DROP TABLE {AGG.name}"))
        _create_agg_target(conn, dropped_column=True)
        _insert(conn, AGG.name, AGG, OLD_AGG)


@pytest.fixture
def agg_station(engine: Engine) -> Iterator[None]:
    """A second swapped target with an identity id only, holding OLD_AGG; empty staging."""
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE {AGG_STATION.name} ("
                " id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,"
                " stat_id text NOT NULL,"
                " dow smallint NOT NULL,"
                " hour smallint NOT NULL,"
                " occupied_seconds bigint NOT NULL)"
            )
        )
        _create_agg_staging(conn, AGG_STATION)
        _insert(conn, AGG_STATION.name, AGG_STATION, OLD_AGG)
    yield
    with engine.begin() as conn:
        conn.execute(
            text(
                f"DROP TABLE IF EXISTS {AGG_STATION.name}, {AGG_STATION.fresh}, "
                f"{AGG_STATION.retired}, {AGG_STATION.staging}"
            )
        )


def _create_agg_target(conn: Connection, *, dropped_column: bool = False) -> None:
    """The swapped target, empty.

    dropped_column puts a column right after id and drops it again. Its number stays a gap
    before the indexed columns, which a copy of the table numbers without.
    """
    legacy = " legacy text," if dropped_column else ""
    conn.execute(
        text(
            "CREATE TABLE agg_hourly ("
            " id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,"
            f"{legacy}"
            " stat_id text NOT NULL,"
            " dow smallint NOT NULL CHECK (dow >= 0),"
            " hour smallint NOT NULL,"
            " occupied_seconds bigint NOT NULL,"
            " CONSTRAINT agg_hourly_key_uniq UNIQUE (stat_id, dow, hour),"
            " CONSTRAINT agg_hourly_dow_range CHECK (dow >= 1 AND dow <= 7))"
        )
    )
    conn.execute(text(f"CREATE INDEX {AGG_PLAIN_INDEX} ON agg_hourly (hour)"))
    if dropped_column:
        conn.execute(text("ALTER TABLE agg_hourly DROP COLUMN legacy"))


def _create_agg_staging(conn: Connection, table: MartTable = AGG) -> None:
    conn.execute(
        text(
            f"CREATE TABLE {table.staging} "
            "(stat_id text, dow smallint, hour smallint, occupied_seconds bigint)"
        )
    )


def _insert(
    conn: Connection, name: str, table: MartTable, rows: Iterable[tuple[object, ...]]
) -> None:
    columns = ", ".join(table.columns)
    params = ", ".join(f":{c}" for c in table.columns)
    conn.execute(
        text(f"INSERT INTO {name} ({columns}) VALUES ({params})"),
        [dict(zip(table.columns, row, strict=True)) for row in rows],
    )


def _stage(engine: Engine, table: MartTable, rows: Iterable[tuple[object, ...]]) -> None:
    with engine.begin() as conn:
        _insert(conn, table.staging, table, rows)


def _rows(engine: Engine, name: str, columns: Sequence[str]) -> set[tuple[object, ...]]:
    with engine.connect() as conn:
        return {tuple(r) for r in conn.execute(text(f"SELECT {', '.join(columns)} FROM {name}"))}


def _content(engine: Engine, table: MartTable) -> set[tuple[object, ...]]:
    return _rows(engine, table.name, table.columns)


def _shape(engine: Engine, name: str) -> dict[str, set[tuple[object, ...]]]:
    """Names and definitions of the table's indexes, constraints and column-owned sequences.

    Read from the catalog independently of the code under test. Sequence definitions leave out
    the current value, which is expected to start over.
    """
    with engine.connect() as conn:
        indexes = conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND tablename = :t"
            ),
            {"t": name},
        )
        index_rows = {tuple(r) for r in indexes}
        constraints = conn.execute(
            text(
                "SELECT con.conname, con.contype::text, pg_get_constraintdef(con.oid), "
                "       coalesce(i.relname, '') "
                "FROM pg_constraint con "
                "LEFT JOIN pg_class i ON i.oid = con.conindid "
                "WHERE con.conrelid = to_regclass(:t)"
            ),
            {"t": name},
        )
        constraint_rows = {tuple(r) for r in constraints}
        sequences = conn.execute(
            text(
                "SELECT a.attname, c.relname, format_type(s.seqtypid, NULL), s.seqstart, "
                "       s.seqincrement, s.seqmin, s.seqmax, s.seqcache, s.seqcycle "
                "FROM pg_attribute a "
                "JOIN pg_sequence s "
                "     ON s.seqrelid = pg_get_serial_sequence(:t, a.attname)::regclass "
                "JOIN pg_class c ON c.oid = s.seqrelid "
                "WHERE a.attrelid = to_regclass(:t) AND a.attnum > 0 AND NOT a.attisdropped"
            ),
            {"t": name},
        )
        sequence_rows = {tuple(r) for r in sequences}
    return {"indexes": index_rows, "constraints": constraint_rows, "sequences": sequence_rows}


def _columns(engine: Engine, name: str) -> list[tuple[object, ...]]:
    """Name, type, nullability and default of the table's columns, in order."""
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t "
                "ORDER BY ordinal_position"
            ),
            {"t": name},
        )
        return [tuple(r) for r in found]


def _dropped_columns(engine: Engine, name: str) -> int:
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT count(*) FROM pg_attribute "
                "WHERE attrelid = to_regclass(:t) AND attisdropped"
            ),
            {"t": name},
        )
        return int(found.scalar_one())


def _alter_target(engine: Engine, change: str) -> None:
    """Change the swapped target and commit, as a migration would."""
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {AGG.name} {change}"))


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


def _prepare_and_commit(engine: Engine, schema: str, targets: list[MartTable]) -> None:
    with Session(engine) as session:
        prepare_tables(session, targets, schema=schema)
        session.commit()


def _swap_and_commit(engine: Engine, schema: str, targets: list[MartTable]) -> dict[str, int]:
    """Prepare, then replace in a second transaction, as the job does."""
    _prepare_and_commit(engine, schema, targets)
    return _replace_and_commit(engine, schema, targets)


def _other_engine(engine: Engine, schema: str) -> Engine:
    """A second engine on the same URL and schema: its connections are other Postgres sessions."""
    return create_engine(
        engine.url, connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema}"}
    )


def _replace_waiting(engine: Engine, schema: str, targets: list[MartTable]) -> dict[str, int]:
    """Replace with WAITING_LOCK_TIMEOUT in a new session; never commits.

    statement_timeout only stops the test from hanging if lock_timeout were ignored; it raises a
    different SQLSTATE, so an assertion on lock_not_available would still fail.
    """
    with Session(engine) as session:
        session.execute(text("SET LOCAL statement_timeout = '10s'"))
        return replace_tables(session, targets, schema=schema, lock_timeout=WAITING_LOCK_TIMEOUT)


def _wait_until_a_session_waits_for(
    engine: Engine, name: str, replacing: Future[dict[str, int]]
) -> None:
    """Return once some session waits for a lock on the table; fail if the replace ends first."""
    with engine.connect() as conn:
        while True:
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE relation = to_regclass(:t) AND NOT granted"
                ),
                {"t": name},
            ).scalar_one()
            conn.rollback()
            if waiting:
                return
            if replacing.done():
                pytest.fail(
                    f"the replace ended before waiting for {name}: {replacing.exception()!r}"
                )
            time.sleep(0.02)


def _collation(engine: Engine, name: str, column: str) -> str | None:
    """The column's collation as the catalog reports it; None for the type's default."""
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT collation_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"
            ),
            {"t": name, "c": column},
        )
        return found.scalar_one()


def _timing_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Every timing line of a replace that the test has logged so far."""
    return [r for r in caplog.records if r.getMessage().startswith(TIMING_PREFIX)]


def _seconds(record: logging.LogRecord) -> dict[str, float]:
    """The counted, waited, longest and worked seconds of a timing line."""
    found = TIMING_SECONDS.search(record.getMessage())
    assert found is not None, record.getMessage()
    return {name: float(value) for name, value in found.groupdict().items()}


def _the_timing(caplog: pytest.LogCaptureFixture) -> dict[str, float]:
    """The seconds of the one timing line logged at INFO; fails on none or more than one."""
    records = _timing_records(caplog)
    assert len(records) == 1, [r.getMessage() for r in records]
    assert records[0].levelno == logging.INFO
    return _seconds(records[0])


def _failure_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Every failure line of a replace that the test has logged so far."""
    return [r for r in caplog.records if r.getMessage().startswith(FAILURE_PREFIX)]


def _the_failure(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    """The one failure line, logged at WARNING; fails on none or more than one."""
    records = _failure_records(caplog)
    assert len(records) == 1, [r.getMessage() for r in records]
    assert records[0].levelno == logging.WARNING
    return records[0]


def _failed_seconds(record: logging.LogRecord) -> float:
    """The seconds from the count to the failure in a failure line."""
    found = FAILED_SECONDS.search(record.getMessage())
    assert found is not None, record.getMessage()
    return float(found["failed"])


def _release_after_hold(
    engine: Engine, holder: Connection, name: str, replacing: Future[dict[str, int]]
) -> float:
    """Let the holder's locks go HELD_LOCK after the replace starts waiting for the table.

    Returns how long the lock was held from then, as the test measures it.
    """
    _wait_until_a_session_waits_for(engine, name, replacing)
    waiting_since = time.monotonic()
    time.sleep(HELD_LOCK.total_seconds())
    holder.rollback()
    return time.monotonic() - waiting_since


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


# prepare_tables


@pytest.mark.usefixtures("agg")
def test_prepare_fills_a_fresh_table_with_the_staged_rows_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with old rows and a staging table with new rows
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and committed
    _prepare_and_commit(engine, schema, [AGG])

    # THEN the fresh table holds exactly the staged rows
    assert _rows(engine, AGG.fresh, AGG.columns) == NEW_AGG
    # AND the target still holds its old rows
    assert _content(engine, AGG) == OLD_AGG


@pytest.mark.usefixtures("tables")
def test_prepare_creates_nothing_for_a_table_that_is_not_swapped(
    engine: Engine, schema: str
) -> None:
    # GIVEN a target replaced by clearing, with a filled staging table
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN it is prepared and committed
    _prepare_and_commit(engine, schema, [STATION])

    # THEN no fresh table exists for it
    assert not _exists(engine, schema, STATION.fresh)
    # AND the target and its staging table are as they were
    assert _content(engine, STATION) == OLD_STATIONS
    assert _rows(engine, STATION.staging, STATION.columns) == NEW_STATIONS


@pytest.mark.usefixtures("agg")
def test_prepare_drops_a_fresh_table_left_by_an_earlier_run_and_builds_it_again(
    engine: Engine, schema: str
) -> None:
    # GIVEN a fresh table left by an earlier prepare that was never swapped in
    _stage(engine, AGG, OTHER_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a new staging table with other rows (that prepare dropped the first one)
    with engine.begin() as conn:
        _create_agg_staging(conn)
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared again
    _prepare_and_commit(engine, schema, [AGG])

    # THEN the fresh table holds only the rows staged now
    assert _rows(engine, AGG.fresh, AGG.columns) == NEW_AGG


@pytest.mark.usefixtures("agg")
def test_prepare_drops_the_staging_table_of_a_swapped_table(engine: Engine, schema: str) -> None:
    # GIVEN a swapped target with a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and committed
    _prepare_and_commit(engine, schema, [AGG])

    # THEN its staging table no longer exists
    assert not _exists(engine, schema, AGG.staging)


@pytest.mark.usefixtures("tables", "agg")
def test_prepare_leaves_the_staging_table_of_a_cleared_table_passed_with_a_swapped_one(
    engine: Engine, schema: str
) -> None:
    # GIVEN filled staging tables for a swapped target and a cleared one
    _stage(engine, AGG, NEW_AGG)
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN both are prepared together and committed
    _prepare_and_commit(engine, schema, [AGG, STATION])

    # THEN the cleared table's staging table still holds its rows for the replace
    assert _rows(engine, STATION.staging, STATION.columns) == NEW_STATIONS


@pytest.mark.usefixtures("agg")
def test_prepare_with_an_empty_staging_table_raises_and_creates_no_fresh_table(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target whose staging table is empty
    # WHEN the table is prepared, and the caller commits after the error
    with Session(engine) as session:
        with pytest.raises(EmptyStagingError):
            prepare_tables(session, [AGG], schema=schema)
        session.commit()

    # THEN no fresh table exists
    assert not _exists(engine, schema, AGG.fresh)


@pytest.mark.usefixtures("agg")
def test_prepare_refuses_a_target_with_a_foreign_key_to_another_table(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a foreign key to another table, which a copy would lose
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE agg_parent (stat_id text PRIMARY KEY)"))
        conn.execute(text(f"INSERT INTO agg_parent SELECT DISTINCT stat_id FROM {AGG.name}"))
        conn.execute(
            text(
                f"ALTER TABLE {AGG.name} ADD CONSTRAINT agg_hourly_parent_fk "
                "FOREIGN KEY (stat_id) REFERENCES agg_parent (stat_id)"
            )
        )
    # AND a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        prepare_tables(session, [AGG], schema=schema)


@pytest.mark.usefixtures("agg")
def test_prepare_refuses_a_target_with_a_trigger(engine: Engine, schema: str) -> None:
    # GIVEN a swapped target with a trigger, which a copy would lose
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE FUNCTION agg_touch() RETURNS trigger LANGUAGE plpgsql "
                "AS $$ BEGIN RETURN NEW; END $$"
            )
        )
        conn.execute(
            text(
                f"CREATE TRIGGER agg_hourly_touch BEFORE INSERT ON {AGG.name} "
                "FOR EACH ROW EXECUTE FUNCTION agg_touch()"
            )
        )
    # AND a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        prepare_tables(session, [AGG], schema=schema)


@pytest.mark.usefixtures("agg")
def test_prepare_refuses_a_target_with_a_storage_option(engine: Engine, schema: str) -> None:
    # GIVEN a swapped target with a table storage option, which a copy would lose
    _alter_target(engine, "SET (autovacuum_vacuum_scale_factor = 0.01)")
    # AND a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        prepare_tables(session, [AGG], schema=schema)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(f"ALTER TABLE {AGG.name} ENABLE ROW LEVEL SECURITY", id="row-security-on"),
        # A policy exists even while row security is off; turning it on later would apply it
        pytest.param(f"CREATE POLICY agg_hourly_all ON {AGG.name} USING (true)", id="policy"),
    ],
)
@pytest.mark.usefixtures("agg")
def test_prepare_refuses_a_target_with_row_security_on_or_a_policy(
    engine: Engine, schema: str, change: str
) -> None:
    # GIVEN a swapped target with row security turned on or a policy, which a copy would lose
    with engine.begin() as conn:
        conn.execute(text(change))
    # AND a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        prepare_tables(session, [AGG], schema=schema)


@pytest.mark.usefixtures("agg")
def test_the_callers_search_path_is_back_in_the_same_transaction_after_prepare(
    engine: Engine, schema: str
) -> None:
    # GIVEN a filled staging table
    _stage(engine, AGG, NEW_AGG)

    with Session(engine) as session:
        # AND a caller transaction whose search_path is not the mart schema
        before = _set_caller_path(session)
        assert before != schema

        # WHEN the table is prepared in that transaction
        prepare_tables(session, [AGG], schema=schema)

        # THEN the transaction's search_path is the caller's again
        assert _search_path(session) == before


# replace_tables with swapped tables


@pytest.mark.usefixtures("agg")
def test_a_swapped_target_holds_the_staged_rows_and_the_row_count_is_returned(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with old rows and a fresh table prepared from new staged rows
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])

    # WHEN the table is replaced and committed
    inserted = _replace_and_commit(engine, schema, [AGG])

    # THEN the target holds exactly the staged rows
    assert _content(engine, AGG) == NEW_AGG
    # AND the returned count is the number of staged rows
    assert inserted == {AGG.name: len(NEW_AGG)}


@pytest.mark.usefixtures("agg")
def test_index_names_and_definitions_are_the_same_after_the_swap(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a primary key, a unique constraint and an index that no
    # constraint owns
    before = _shape(engine, AGG.name)
    assert AGG_PLAIN_INDEX in {index[0] for index in before["indexes"]}
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    _swap_and_commit(engine, schema, [AGG])

    # THEN every index, the one without a constraint included, has its old name and definition
    assert _shape(engine, AGG.name)["indexes"] == before["indexes"]


@pytest.mark.usefixtures("agg")
def test_constraint_names_and_definitions_are_the_same_after_the_swap(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a primary key, a unique constraint and check constraints
    before = _shape(engine, AGG.name)
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    _swap_and_commit(engine, schema, [AGG])

    # THEN every constraint has its old name, definition and index
    assert _shape(engine, AGG.name)["constraints"] == before["constraints"]


@pytest.mark.usefixtures("agg")
def test_the_id_sequence_name_and_definition_are_the_same_after_the_swap(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target whose identity id owns a sequence
    before = _shape(engine, AGG.name)
    assert before["sequences"]
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    _swap_and_commit(engine, schema, [AGG])

    # THEN the id column owns a sequence with the old name and definition
    assert _shape(engine, AGG.name)["sequences"] == before["sequences"]


@pytest.mark.usefixtures("agg")
def test_a_second_swap_in_a_row_keeps_the_same_names_and_definitions(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target that has been swapped once
    before = _shape(engine, AGG.name)
    _stage(engine, AGG, NEW_AGG)
    _swap_and_commit(engine, schema, [AGG])
    # AND a new staging table with other rows (the first swap dropped the old one)
    with engine.begin() as conn:
        _create_agg_staging(conn)
    _stage(engine, AGG, OTHER_AGG)

    # WHEN the table is prepared and swapped again
    _swap_and_commit(engine, schema, [AGG])

    # THEN indexes, constraints and sequences have the names and definitions they had at first
    assert _shape(engine, AGG.name) == before
    # AND the target holds the rows staged for the second swap
    assert _content(engine, AGG) == OTHER_AGG


@pytest.mark.usefixtures("agg")
def test_no_fresh_retired_or_staging_table_is_left_after_the_swap(
    engine: Engine, schema: str
) -> None:
    # GIVEN a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    _swap_and_commit(engine, schema, [AGG])

    # THEN none of the helper tables exists
    assert not _exists(engine, schema, AGG.fresh)
    assert not _exists(engine, schema, AGG.retired)
    assert not _exists(engine, schema, AGG.staging)


@pytest.mark.usefixtures("agg")
def test_ids_start_again_at_one_after_the_swap(engine: Engine, schema: str) -> None:
    # GIVEN a swapped target whose id sequence has moved far past one
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {AGG.name} ALTER COLUMN id RESTART WITH 1000"))
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    _swap_and_commit(engine, schema, [AGG])

    # THEN the target's ids are 1 to the number of staged rows
    with engine.connect() as conn:
        ids = [r[0] for r in conn.execute(text(f"SELECT id FROM {AGG.name} ORDER BY id"))]
    assert ids == list(range(1, len(NEW_AGG) + 1))


@pytest.mark.usefixtures("tables", "agg")
def test_a_swapped_and_a_cleared_table_passed_together_are_both_replaced(
    engine: Engine, schema: str
) -> None:
    # GIVEN filled staging tables for a swapped target and a cleared one
    _stage(engine, AGG, NEW_AGG)
    _stage(engine, STATION, NEW_STATIONS)

    # WHEN both are prepared, then replaced in one call
    inserted = _swap_and_commit(engine, schema, [AGG, STATION])

    # THEN both targets hold their staged rows and both counts are returned
    assert _content(engine, AGG) == NEW_AGG
    assert _content(engine, STATION) == NEW_STATIONS
    assert inserted == {AGG.name: len(NEW_AGG), STATION.name: len(NEW_STATIONS)}


@pytest.mark.usefixtures("tables", "agg")
def test_a_constraint_violation_in_one_table_leaves_every_table_passed_together_as_it_was(
    engine: Engine, schema: str
) -> None:
    # GIVEN a cleared target with a check constraint and a staged row that breaks it
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE charger ADD CONSTRAINT charger_speed_known "
                "CHECK (speed IN ('fast', 'slow'))"
            )
        )
    _stage(engine, CHARGER, {("ST010", "01", "fast"), ("ST010", "02", "warp")})
    # AND a swapped target listed before it, with a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG, CHARGER])

    # WHEN both are replaced together
    # THEN the constraint violation is raised
    with Session(engine) as session, pytest.raises(IntegrityError):
        replace_tables(session, [AGG, CHARGER], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND both targets still hold their old rows
    assert _content(engine, AGG) == OLD_AGG
    assert _content(engine, CHARGER) == OLD_CHARGERS


@pytest.mark.usefixtures("tables", "agg")
def test_an_empty_fresh_table_raises_and_touches_nothing(engine: Engine, schema: str) -> None:
    # GIVEN a cleared target with a filled staging table
    _stage(engine, STATION, NEW_STATIONS)
    # AND a swapped target with a filled staging table but an empty fresh table
    _stage(engine, AGG, NEW_AGG)
    with engine.begin() as conn:
        conn.execute(text(f"CREATE TABLE {AGG.fresh} (LIKE {AGG.name} INCLUDING ALL)"))

    # WHEN both are replaced, the swapped one last, and the caller commits after the error
    with Session(engine) as session:
        with pytest.raises(EmptyStagingError):
            replace_tables(session, [STATION, AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)
        session.commit()

    # THEN both targets still hold their old rows
    assert _content(engine, STATION) == OLD_STATIONS
    assert _content(engine, AGG) == OLD_AGG
    # AND both staging tables and the fresh table are still there
    assert _exists(engine, schema, STATION.staging)
    assert _exists(engine, schema, AGG.staging)
    assert _exists(engine, schema, AGG.fresh)


@pytest.mark.usefixtures("agg")
def test_an_index_added_to_the_target_after_prepare_raises_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND an index added to the target afterwards, which the fresh table does not have
    with engine.begin() as conn:
        conn.execute(text(f"CREATE INDEX agg_hourly_stat_id_idx ON {AGG.name} (stat_id)"))
    before = _shape(engine, AGG.name)

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows and its indexes, the added one included
    assert _content(engine, AGG) == OLD_AGG
    assert _shape(engine, AGG.name) == before


@pytest.mark.usefixtures("agg")
def test_a_column_added_to_the_target_after_prepare_raises_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a column added to the target afterwards, which the fresh table does not have
    _alter_target(engine, f"ADD COLUMN {ADDED_COLUMN} text")
    before = _columns(engine, AGG.name)
    assert ADDED_COLUMN in {column[0] for column in before}

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows and its columns, the added one included
    assert _content(engine, AGG) == OLD_AGG
    assert _columns(engine, AGG.name) == before


@pytest.mark.usefixtures("agg")
def test_a_check_constraint_added_to_the_target_after_prepare_raises_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a check constraint added to the target afterwards, which the fresh table does not have
    _alter_target(engine, f"ADD CONSTRAINT {ADDED_CHECK} CHECK (occupied_seconds >= 0)")
    before = _shape(engine, AGG.name)
    assert ADDED_CHECK in {constraint[0] for constraint in before["constraints"]}

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows and its constraints, the added one included
    assert _content(engine, AGG) == OLD_AGG
    assert _shape(engine, AGG.name) == before


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("ALTER COLUMN occupied_seconds TYPE integer", id="type"),
        pytest.param("ALTER COLUMN occupied_seconds DROP NOT NULL", id="not-null"),
    ],
)
@pytest.mark.usefixtures("agg")
def test_a_column_type_or_not_null_changed_on_the_target_after_prepare_raises(
    engine: Engine, schema: str, change: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a column of the target changed afterwards, which the fresh table still has as it was
    _alter_target(engine, change)

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)


@pytest.mark.usefixtures("agg")
def test_a_column_collation_changed_on_the_target_after_prepare_raises_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a text column that no index covers, so that only the column
    # comparison can see a change to it
    _alter_target(engine, f"ADD COLUMN {ADDED_COLUMN} text")
    assert _collation(engine, AGG.name, ADDED_COLUMN) is None
    # AND a prepared fresh table, which copies that column with its default collation
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND the column's collation changed on the target afterwards
    _alter_target(engine, f'ALTER COLUMN {ADDED_COLUMN} TYPE text COLLATE "C"')

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows and the changed collation
    assert _content(engine, AGG) == OLD_AGG
    assert _collation(engine, AGG.name, ADDED_COLUMN) == "C"


@pytest.mark.usefixtures("agg")
def test_a_sequence_attached_to_a_fresh_table_column_after_prepare_raises_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    before = _shape(engine, AGG.name)
    # AND a sequence attached afterwards to one of its columns that owns none, which changes
    # neither its columns nor its indexes, so that only the sequence comparison can see it
    with engine.begin() as conn:
        conn.execute(
            text(f"CREATE SEQUENCE {EXTRA_SEQUENCE} OWNED BY {AGG.fresh}.{EXTRA_SEQUENCE_COLUMN}")
        )
    assert _columns(engine, AGG.fresh) == _columns(engine, AGG.name)
    target_owners = {sequence[0] for sequence in before["sequences"]}
    fresh_owners = {sequence[0] for sequence in _shape(engine, AGG.fresh)["sequences"]}
    assert fresh_owners == target_owners | {EXTRA_SEQUENCE_COLUMN}

    # WHEN the table is replaced
    # THEN MartShapeError is raised
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # AND the target still holds its old rows, indexes, constraints and sequences
    assert _content(engine, AGG) == OLD_AGG
    assert _shape(engine, AGG.name) == before


# A target with a dropped column


@pytest.mark.usefixtures("agg_with_dropped_column")
def test_a_target_with_a_dropped_column_is_prepared_and_swapped(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a dropped column before its indexed columns
    assert _dropped_columns(engine, AGG.name) == 1
    # AND a filled staging table
    _stage(engine, AGG, NEW_AGG)

    # WHEN the table is prepared and swapped
    inserted = _swap_and_commit(engine, schema, [AGG])

    # THEN the target holds exactly the staged rows and their count is returned
    assert _content(engine, AGG) == NEW_AGG
    assert inserted == {AGG.name: len(NEW_AGG)}


@pytest.mark.usefixtures("agg_with_dropped_column")
def test_a_target_with_a_dropped_column_is_swapped_twice_in_a_row(
    engine: Engine, schema: str
) -> None:
    # GIVEN a swapped target with a dropped column before its indexed columns, swapped once
    assert _dropped_columns(engine, AGG.name) == 1
    _stage(engine, AGG, NEW_AGG)
    _swap_and_commit(engine, schema, [AGG])
    # AND a new staging table with other rows
    with engine.begin() as conn:
        _create_agg_staging(conn)
    _stage(engine, AGG, OTHER_AGG)

    # WHEN the table is prepared and swapped again
    inserted = _swap_and_commit(engine, schema, [AGG])

    # THEN the target holds the rows staged for the second swap and their count is returned
    assert _content(engine, AGG) == OTHER_AGG
    assert inserted == {AGG.name: len(OTHER_AGG)}


@pytest.mark.usefixtures("agg")
def test_a_swapped_target_locked_by_another_session_fails_after_lock_timeout_and_is_left(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND another Postgres session holding a read lock on the target, as a long query would
    other = create_engine(
        engine.url, connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema}"}
    )
    try:
        with other.connect() as holder:
            holder.execute(text(f"LOCK TABLE {AGG.name} IN ACCESS SHARE MODE"))

            # WHEN the table is replaced with a short lock_timeout
            # (statement_timeout only stops the test from hanging if lock_timeout were ignored;
            # it raises a different SQLSTATE, so the assertion below would still fail)
            with Session(engine) as session:
                session.execute(text("SET LOCAL statement_timeout = '5s'"))
                with pytest.raises(OperationalError) as excinfo:
                    replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

            holder.rollback()
    finally:
        other.dispose()

    # THEN the error is Postgres' lock_not_available
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == LOCK_NOT_AVAILABLE  # type: ignore[attr-defined]
    # AND the target still holds its old rows
    assert _content(engine, AGG) == OLD_AGG


@pytest.mark.usefixtures("tables", "agg")
def test_a_cleared_table_stays_readable_while_a_swapped_one_waits_out_its_lock_timeout(
    engine: Engine, schema: str
) -> None:
    # GIVEN a cleared target and a swapped one, both prepared from filled staging tables
    _stage(engine, STATION, NEW_STATIONS)
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [STATION, AGG])
    other = _other_engine(engine, schema)
    try:
        with other.connect() as holder, other.connect() as reader:
            # AND another Postgres session holding a read lock on the swapped target, as a long
            # query would
            holder.execute(text(f"LOCK TABLE {AGG.name} IN ACCESS SHARE MODE"))

            # WHEN both are replaced in another thread, the cleared one listed first
            with ThreadPoolExecutor(max_workers=1) as pool:
                replacing = pool.submit(_replace_waiting, engine, schema, [STATION, AGG])
                # AND, while that replace waits for the lock, a third session reads the cleared
                # target, giving up after READER_LOCK_TIMEOUT if the replace has locked it
                _wait_until_a_session_waits_for(engine, AGG.name, replacing)
                reader.execute(text(f"SET LOCAL lock_timeout = '{READER_LOCK_TIMEOUT}'"))
                read = {tuple(r) for r in reader.execute(text("SELECT stat_id, name FROM station"))}
                reader.rollback()
                with pytest.raises(OperationalError) as excinfo:
                    replacing.result()
            holder.rollback()
    finally:
        other.dispose()

    # THEN the read got the cleared target's old rows without waiting for the replace
    assert read == OLD_STATIONS
    # AND the replace then failed with Postgres' lock_not_available
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == LOCK_NOT_AVAILABLE  # type: ignore[attr-defined]
    # AND both targets still hold their old rows
    assert _content(engine, STATION) == OLD_STATIONS
    assert _content(engine, AGG) == OLD_AGG


@pytest.mark.usefixtures("agg")
def test_a_view_reading_the_swapped_target_makes_the_replace_fail_and_leaves_the_target(
    engine: Engine, schema: str
) -> None:
    # GIVEN a view that reads the swapped target
    with engine.begin() as conn:
        conn.execute(text(f"CREATE VIEW agg_hourly_view AS SELECT stat_id, dow FROM {AGG.name}"))
    # AND a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])

    # WHEN the table is replaced
    # THEN Postgres refuses to drop the old table the view depends on
    with Session(engine) as session, pytest.raises(DBAPIError) as excinfo:
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == DEPENDENT_OBJECTS_STILL_EXIST  # type: ignore[attr-defined]
    # AND the target still holds its old rows
    assert _content(engine, AGG) == OLD_AGG


# What a failed swap leaves


@pytest.mark.usefixtures("agg")
def test_a_swap_that_fails_after_the_renames_leaves_the_fresh_table_after_the_rollback(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a view reading the target, so that dropping the old table fails after both renames
    with engine.begin() as conn:
        conn.execute(text(f"CREATE VIEW agg_hourly_view AS SELECT stat_id, dow FROM {AGG.name}"))

    # WHEN the replace fails there and the caller rolls back
    with Session(engine) as session:
        with pytest.raises(DBAPIError) as excinfo:
            replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)
        session.rollback()
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == DEPENDENT_OBJECTS_STILL_EXIST  # type: ignore[attr-defined]

    # THEN the fresh table is still there with the staged rows
    assert _rows(engine, AGG.fresh, AGG.columns) == NEW_AGG


@pytest.mark.usefixtures("agg")
def test_the_next_prepare_drops_the_fresh_table_left_by_a_failed_swap_and_builds_it_again(
    engine: Engine, schema: str
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a column added to the target afterwards, as a migration would
    _alter_target(engine, f"ADD COLUMN {ADDED_COLUMN} text")
    # AND a replace that failed on it and was rolled back, leaving the fresh table
    with Session(engine) as session:
        with pytest.raises(MartShapeError):
            replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)
        session.rollback()
    assert _exists(engine, schema, AGG.fresh)
    # AND a new staging table with other rows
    with engine.begin() as conn:
        _create_agg_staging(conn)
    _stage(engine, AGG, OTHER_AGG)

    # WHEN the table is prepared again
    _prepare_and_commit(engine, schema, [AGG])

    # THEN the fresh table holds only the rows staged now
    assert _rows(engine, AGG.fresh, AGG.columns) == OTHER_AGG
    # AND it has the target's current columns, the added one included
    assert _columns(engine, AGG.fresh) == _columns(engine, AGG.name)


# The timing line of a replace


@pytest.mark.usefixtures("agg")
def test_a_swap_logs_one_info_line_with_the_seconds_counted_waited_longest_and_worked(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a swapped target with a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    caplog.set_level(logging.INFO, logger=MART_LOGGER)

    # WHEN the table is replaced and committed
    _replace_and_commit(engine, schema, [AGG])

    # THEN exactly one timing line is logged, at INFO
    records = _timing_records(caplog)
    assert len(records) == 1, [r.getMessage() for r in records]
    assert records[0].levelno == logging.INFO
    # AND none of its four times is negative
    seconds = _seconds(records[0])
    assert min(seconds.values()) >= 0, seconds
    # AND the longest single wait is not more than the total wait
    assert seconds["longest"] <= seconds["waited"], seconds


@pytest.mark.usefixtures("tables")
def test_replacing_only_cleared_tables_logs_one_timing_line_with_a_short_truncate_wait(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN two cleared targets with filled staging tables, no swapped table, and no other
    # session holding either target
    _stage(engine, STATION, NEW_STATIONS)
    _stage(engine, CHARGER, NEW_CHARGERS)
    caplog.set_level(logging.INFO, logger=MART_LOGGER)

    # WHEN both are replaced in one call
    _replace_and_commit(engine, schema, [STATION, CHARGER])

    # THEN one timing line is logged, and its wait for locks (the TRUNCATE's time) is short
    waited = _the_timing(caplog)["waited"]
    assert 0 <= waited < UNCONTENDED_CLEAR_SECONDS, waited


@pytest.mark.usefixtures("agg")
def test_the_logged_lock_wait_is_how_long_another_session_held_the_swapped_target(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    caplog.set_level(logging.INFO, logger=MART_LOGGER)
    other = _other_engine(engine, schema)
    try:
        with other.connect() as holder:
            # AND another Postgres session holding a read lock on the target, as a long query
            # would
            holder.execute(text(f"LOCK TABLE {AGG.name} IN ACCESS SHARE MODE"))

            # WHEN the table is replaced in another thread
            with ThreadPoolExecutor(max_workers=1) as pool:
                replacing = pool.submit(_replace_waiting, engine, schema, [AGG])
                # AND the other session lets go of its lock HELD_LOCK after the replace starts
                # waiting for it
                held = _release_after_hold(engine, holder, AGG.name, replacing)
                replacing.result()
    finally:
        other.dispose()

    # THEN the logged wait for locks is the time the other session held the lock
    waited = _the_timing(caplog)["waited"]
    assert waited == pytest.approx(held, abs=WAIT_TOLERANCE_SECONDS)


@pytest.mark.usefixtures("agg", "agg_station")
def test_the_logged_longest_wait_is_the_one_lock_another_session_held_of_two_swapped_targets(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN two swapped targets with prepared fresh tables
    _stage(engine, AGG, NEW_AGG)
    _stage(engine, AGG_STATION, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG, AGG_STATION])
    caplog.set_level(logging.INFO, logger=MART_LOGGER)
    other = _other_engine(engine, schema)
    try:
        with other.connect() as holder:
            # AND another Postgres session holding a read lock on the second target only, as a
            # long query would
            holder.execute(text(f"LOCK TABLE {AGG_STATION.name} IN ACCESS SHARE MODE"))

            # WHEN both are replaced in another thread, the held one listed second
            with ThreadPoolExecutor(max_workers=1) as pool:
                replacing = pool.submit(_replace_waiting, engine, schema, [AGG, AGG_STATION])
                # AND the other session lets go of its lock HELD_LOCK after the replace starts
                # waiting for it
                held = _release_after_hold(engine, holder, AGG_STATION.name, replacing)
                replacing.result()
    finally:
        other.dispose()

    # THEN the logged longest wait is the time the other session held the lock
    seconds = _the_timing(caplog)
    assert seconds["longest"] == pytest.approx(held, abs=WAIT_TOLERANCE_SECONDS), seconds
    # AND the logged total wait is not less than it
    assert seconds["waited"] >= seconds["longest"], seconds


@pytest.mark.usefixtures("tables")
def test_the_logged_lock_wait_is_how_long_another_session_held_a_cleared_target(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a cleared target with a filled staging table
    _stage(engine, STATION, NEW_STATIONS)
    caplog.set_level(logging.INFO, logger=MART_LOGGER)
    other = _other_engine(engine, schema)
    try:
        with other.connect() as holder:
            # AND another Postgres session holding a read lock on the target, as a long query
            # would
            holder.execute(text(f"LOCK TABLE {STATION.name} IN ACCESS SHARE MODE"))

            # WHEN the table is replaced in another thread
            with ThreadPoolExecutor(max_workers=1) as pool:
                replacing = pool.submit(_replace_waiting, engine, schema, [STATION])
                # AND the other session lets go of its lock HELD_LOCK after the replace's
                # TRUNCATE starts waiting for it
                held = _release_after_hold(engine, holder, STATION.name, replacing)
                replacing.result()
    finally:
        other.dispose()

    # THEN the logged wait for locks is the time the other session held the lock
    waited = _the_timing(caplog)["waited"]
    assert waited == pytest.approx(held, abs=WAIT_TOLERANCE_SECONDS)


@pytest.mark.usefixtures("agg")
def test_a_lock_timeout_logs_one_failure_warning_with_the_lock_timeout_after_the_count_and_raises(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    caplog.set_level(logging.INFO, logger=MART_LOGGER)
    other = _other_engine(engine, schema)
    try:
        with other.connect() as holder:
            # AND another Postgres session holding a read lock on the target and never letting
            # go of it during the replace
            holder.execute(text(f"LOCK TABLE {AGG.name} IN ACCESS SHARE MODE"))

            # WHEN the table is replaced with WAITING_LOCK_TIMEOUT
            # THEN the Postgres error is raised as it is
            with pytest.raises(OperationalError) as excinfo:
                _replace_waiting(engine, schema, [AGG])
            holder.rollback()
    finally:
        other.dispose()
    # AND it is Postgres' lock_not_available
    assert excinfo.value.orig is not None
    assert excinfo.value.orig.sqlstate == LOCK_NOT_AVAILABLE  # type: ignore[attr-defined]
    # AND one failure line is logged at WARNING, failing the lock timeout after the count
    failed = _failed_seconds(_the_failure(caplog))
    lock_timeout = WAITING_LOCK_TIMEOUT.total_seconds()
    assert failed == pytest.approx(lock_timeout, abs=WAIT_TOLERANCE_SECONDS)


@pytest.mark.usefixtures("tables")
def test_an_empty_staging_error_logs_neither_a_timing_line_nor_a_failure_line(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN an empty station staging table
    caplog.set_level(logging.INFO, logger=MART_LOGGER)

    # WHEN the replace fails on it, before anything is locked
    with Session(engine) as session, pytest.raises(EmptyStagingError):
        replace_tables(session, [STATION], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # THEN no timing line is logged at INFO
    assert _timing_records(caplog) == []
    # AND no failure line is logged at WARNING
    assert _failure_records(caplog) == []


@pytest.mark.usefixtures("agg")
def test_a_shape_error_logs_one_failure_warning_and_no_timing_line(
    engine: Engine, schema: str, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a prepared fresh table
    _stage(engine, AGG, NEW_AGG)
    _prepare_and_commit(engine, schema, [AGG])
    # AND a column added to the target afterwards, which the fresh table does not have
    _alter_target(engine, f"ADD COLUMN {ADDED_COLUMN} text")
    caplog.set_level(logging.INFO, logger=MART_LOGGER)

    # WHEN the replace fails on the changed shape, after locking the target
    with Session(engine) as session, pytest.raises(MartShapeError):
        replace_tables(session, [AGG], schema=schema, lock_timeout=LOCK_TIMEOUT)

    # THEN no timing line is logged
    assert _timing_records(caplog) == []
    # AND exactly one failure line is logged, at WARNING
    _the_failure(caplog)
