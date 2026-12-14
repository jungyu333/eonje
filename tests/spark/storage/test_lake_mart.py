"""Spark tests for eonje.storage.lake.mart: read_sessions reads the core.fact_session rows that
overlap the aggregation window [start, end): started before end, and ended after start or still
open (docs/design.md section 6, "집계 잡의 규칙").

The window is one week, 2026-12-07 (Mon) to 2026-12-13 (Sun) KST: start is 12-07 00:00 KST, end is
12-14 00:00 KST, and last_date (the last KST day of the window) is 12-13.

Session rows are core.fact_session rows (schema taken from FACT_SESSION) of real chargers of the
getChargerStatus page in tests/fixtures/evcharger. core.fact_session is created empty with
create_table_sql in the throwaway `lake` catalog of tests/spark/conftest.py and dropped when the
test ends. Rows are put there with a plain append; started_date is the KST date of started_at, as
the session load writes it.

read_stations and read_chargers only name a table, and write_staging needs Postgres; they are not
tested here.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import FACT_SESSION, create_table_sql
from eonje.storage.lake.mart import read_sessions
from eonje.storage.lake.spark import CATALOG
from eonje.timeutil import KST

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)

Item = Mapping[str, str]
Row = dict[str, Any]
# (stat_id, charger_id, started_at, ended_at) of a session as read_sessions gives it
Read = tuple[str, str, datetime, datetime | None]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}
SESSION_SCHEMA = StructType(
    [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in FACT_SESSION.columns]
)


def _kst(day: int, hour: int, minute: int = 0) -> datetime:
    """A KST time on 2026-12-`day`."""
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


START = _kst(7, 0)
END = _kst(14, 0)
LAST_DATE = date(2026, 12, 13)


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


# Real chargers, all distinct keys
STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01
OTHER = STATUS_ITEMS[1]  # ME174027 / 01


def _session(started_at: datetime, ended_at: datetime | None, item: Item = CHARGER) -> Row:
    """The core.fact_session row of the item's session 2 -> 3 -> 2, still open when ended_at is
    None. The status, source and run_key columns are not read by read_sessions; any value of the
    stored type does."""
    closed = ended_at is not None
    return {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "started_at": started_at,
        "started_date": started_at.astimezone(KST).date(),
        "ended_at": ended_at,
        "start_from_status": "2",
        "end_to_status": "2" if closed else None,
        "start_source": "observed",
        "end_source": "observed" if closed else None,
        "start_run_key": "run that opened it",
        "end_run_key": "run that closed it" if closed else None,
    }


# A session inside the window, on OTHER: what a test that leaves a session out still reads, so
# an empty result cannot pass it
CONTROL = _session(_kst(10, 9), _kst(10, 10), OTHER)


def _expected(session: Row) -> Read:
    return (
        session["stat_id"],
        session["charger_id"],
        session["started_at"],
        session["ended_at"],
    )


def _seed(spark: SparkSession, rows: Sequence[Row]) -> None:
    """Put session rows into core.fact_session with a plain append."""
    data = [tuple(r[c] for c in SESSION_SCHEMA.fieldNames()) for r in rows]
    spark.createDataFrame(data, SESSION_SCHEMA).writeTo(FACT_SESSION.full_name).append()


def _from_micros(micros: int | None) -> datetime | None:
    return None if micros is None else EPOCH + timedelta(microseconds=micros)


def _read(spark: SparkSession) -> list[Read]:
    """read_sessions over the window, timestamps as UTC datetimes (collect() alone gives naive
    local time), sorted by the session key so comparisons ignore Spark's output order."""
    out = read_sessions(spark, start=START, end=END, last_date=LAST_DATE)
    as_micros = out.select(
        "stat_id",
        "charger_id",
        F.unix_micros("started_at").alias("started_at"),
        F.unix_micros("ended_at").alias("ended_at"),
    )
    rows: list[Read] = []
    for r in as_micros.collect():
        started_at = _from_micros(r["started_at"])
        assert started_at is not None
        rows.append((r["stat_id"], r["charger_id"], started_at, _from_micros(r["ended_at"])))
    return sorted(rows, key=lambda row: row[:3])


@pytest.fixture
def session_table(spark: SparkSession) -> Iterator[None]:
    """core.fact_session, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{FACT_SESSION.namespace}")
    spark.sql(create_table_sql(FACT_SESSION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {FACT_SESSION.full_name}")


# --- read_sessions ----------------------------------------------------------


@pytest.mark.usefixtures("session_table")
@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_session(_kst(9, 10), _kst(9, 11, 30)), id="started_and_ended_inside"),
        pytest.param(_session(_kst(6, 23), _kst(7, 1)), id="started_before_ended_inside"),
        pytest.param(_session(_kst(1, 18), None), id="started_days_before_still_open"),
        pytest.param(_session(_kst(13, 23, 30), _kst(14, 0, 30)), id="started_inside_ended_after"),
    ],
)
def test_session_overlapping_the_window_is_read_as_stored(
    spark: SparkSession, session: Row
) -> None:
    # GIVEN a table holding one session of CHARGER that overlaps the window: inside it, started
    # before it (one day or several days before, so outside the window's started_date partitions)
    # and ended inside it or still open, or started on its last day and ended after it
    _seed(spark, [session])

    # WHEN the sessions of the window are read
    got = _read(spark)

    # THEN the session comes out once, with its times as stored (not clipped to the window)
    assert got == [_expected(session)]


@pytest.mark.usefixtures("session_table")
@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_session(_kst(6, 20), _kst(6, 22)), id="ended_before_start"),
        pytest.param(_session(_kst(6, 23), START), id="ended_exactly_at_start"),
    ],
)
def test_session_ended_before_or_exactly_at_the_window_start_is_not_read(
    spark: SparkSession, session: Row
) -> None:
    # GIVEN a table holding a session of CHARGER that ended before the window start or exactly at
    # it, and a session of OTHER inside the window
    _seed(spark, [session, CONTROL])

    # WHEN the sessions of the window are read
    got = _read(spark)

    # THEN only the session of OTHER comes out
    assert got == [_expected(CONTROL)]


@pytest.mark.usefixtures("session_table")
@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_session(END, END + HOUR), id="closed_started_at_end"),
        pytest.param(_session(END, None), id="open_started_at_end"),
        pytest.param(_session(_kst(15, 10), _kst(15, 11)), id="closed_started_after_end"),
        pytest.param(_session(_kst(15, 10), None), id="open_started_after_end"),
    ],
)
def test_session_started_at_or_after_the_window_end_is_not_read(
    spark: SparkSession, session: Row
) -> None:
    # GIVEN a table holding a session of CHARGER, closed or still open, that started exactly at
    # the window end or after it, and a session of OTHER inside the window
    _seed(spark, [session, CONTROL])

    # WHEN the sessions of the window are read
    got = _read(spark)

    # THEN only the session of OTHER comes out
    assert got == [_expected(CONTROL)]


@pytest.mark.usefixtures("session_table")
def test_columns_are_stat_id_charger_id_started_at_and_ended_at(spark: SparkSession) -> None:
    # GIVEN the empty core.fact_session, which has more columns than these four
    # WHEN the sessions of the window are read
    out = read_sessions(spark, start=START, end=END, last_date=LAST_DATE)

    # THEN the columns are exactly stat_id, charger_id, started_at and ended_at, in that order
    assert out.columns == ["stat_id", "charger_id", "started_at", "ended_at"]


@pytest.mark.usefixtures("session_table")
@pytest.mark.parametrize("naive", ["start", "end"])
def test_naive_window_boundary_is_rejected(spark: SparkSession, naive: str) -> None:
    # GIVEN the window boundaries with one of them stripped of its time zone
    bounds = {"start": START, "end": END}
    bounds[naive] = bounds[naive].replace(tzinfo=None)

    # WHEN / THEN reading the sessions raises ValueError
    with pytest.raises(ValueError):
        read_sessions(spark, start=bounds["start"], end=bounds["end"], last_date=LAST_DATE)
