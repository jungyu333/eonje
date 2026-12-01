"""Spark tests for eonje.storage.lake.merge: insert_missing inserts the rows whose key is not yet in
an append-only Iceberg table partitioned by one date column, leaves rows already there as they are,
and rejects a table that is not partitioned by exactly one column.

The table under test is core.evt_transition, created empty with create_table_sql in the throwaway
`lake` catalog of tests/spark/conftest.py and dropped when the test ends. Transition rows are built
for the real chargers of the getChargerStatus page in tests/fixtures/evcharger: each charger moved
from 3 to its real status at its real statUpdDt (around 2026-10-25 18:04 KST), found by the run
collected at 18:10 KST.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import EVT_TRANSITION, create_table_sql
from eonje.storage.lake.merge import insert_missing
from eonje.storage.lake.spark import CATALOG
from eonje.storage.raw.paths import run_key_from_run_id

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Key of core.evt_transition, restated from design.md
TRANSITION_KEY = ("stat_id", "charger_id", "at", "run_key")

Item = Mapping[str, str]
Row = dict[str, Any]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}
# Rows as core.evt_transition holds them
SCHEMA = StructType(
    [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in EVT_TRANSITION.columns]
)
TIME_COLUMNS = tuple(c.name for c in EVT_TRANSITION.columns if c.type == "TIMESTAMP")


@dataclass(frozen=True)
class Run:
    run_key: str
    collected_at: datetime


def _run(collected_at: datetime) -> Run:
    return Run(run_key_from_run_id(f"scheduled__{collected_at.isoformat()}"), collected_at)


# 18:10 KST on 2026-10-25, after every real statUpdDt of the page
RUN = _run(datetime(2026, 10, 25, 9, 10, tzinfo=UTC))
# 23:50 KST on 2026-10-25 and 00:10 KST on 2026-10-26: two at_date partitions
LATE_DAY_1 = _run(datetime(2026, 10, 25, 14, 50, tzinfo=UTC))
EARLY_DAY_2 = _run(datetime(2026, 10, 25, 15, 10, tzinfo=UTC))


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


# 10 real chargers, all distinct keys.
STATUS_ITEMS = _load_items()


def _api_time(text: str) -> datetime:
    """An API time (yyyyMMddHHmmss, KST)."""
    return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=KST)


def _transition(item: Item, run: Run, at: datetime | None = None, **overrides: Any) -> Row:
    """The core.evt_transition row of the real charger `item` moving from 3 to its real status,
    found by `run`. `at` is the item's real statUpdDt unless given; other columns overridden."""
    when = _api_time(item["statUpdDt"]) if at is None else at
    row: Row = {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "at": when,
        "at_date": when.astimezone(KST).date(),
        "run_key": run.run_key,
        "from_status": "3",
        "to_status": item["stat"],
        "detected_at": run.collected_at,
        "source": "observed",
    }
    unknown = set(overrides) - set(row)
    if unknown:
        raise KeyError(f"not a core.evt_transition column: {sorted(unknown)}")
    row.update(overrides)
    return row


def _found_by(run: Run) -> list[Row]:
    """A transition of every real charger, found by `run`."""
    return [_transition(item, run) for item in STATUS_ITEMS]


def _frame(spark: SparkSession, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame([tuple(r[c] for c in SCHEMA.fieldNames()) for r in rows], SCHEMA)


def _sorted(rows: Sequence[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: tuple(r[k] for k in TRANSITION_KEY))


def _table_rows(spark: SparkSession) -> list[Row]:
    """The table's rows with timestamps as UTC datetimes (collect() alone gives naive local time),
    sorted by key so comparisons ignore Spark's output order."""
    df = spark.table(EVT_TRANSITION.full_name)
    as_micros = df.select(
        *[F.unix_micros(c).alias(c) if c in TIME_COLUMNS else F.col(c) for c in df.columns]
    )
    rows = []
    for collected in as_micros.collect():
        row = collected.asDict()
        for c in TIME_COLUMNS:
            if row[c] is not None:
                row[c] = EPOCH + timedelta(microseconds=row[c])
        rows.append(row)
    return _sorted(rows)


def _rows_per_partition(spark: SparkSession) -> dict[date, int]:
    """Record count of each at_date partition, from the table's partitions metadata table."""
    partitions = spark.table(f"{EVT_TRANSITION.full_name}.partitions").select(
        F.col("partition.at_date").alias("at_date"), "record_count"
    )
    return {r["at_date"]: r["record_count"] for r in partitions.collect()}


def _commits(spark: SparkSession) -> int:
    return spark.table(f"{EVT_TRANSITION.full_name}.snapshots").count()


def _insert(spark: SparkSession, rows: Sequence[Row]) -> int:
    return insert_missing(spark, EVT_TRANSITION, TRANSITION_KEY, _frame(spark, rows))


@pytest.fixture
def table(spark: SparkSession) -> Iterator[None]:
    """core.evt_transition, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{EVT_TRANSITION.namespace}")
    spark.sql(create_table_sql(EVT_TRANSITION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {EVT_TRANSITION.full_name}")


# --- insert_missing ---------------------------------------------------------


@pytest.mark.usefixtures("table")
def test_inserting_into_an_empty_table_adds_every_row_and_returns_the_row_count(
    spark: SparkSession,
) -> None:
    # GIVEN the empty table and a transition of each real charger found by one run
    rows = _found_by(RUN)

    # WHEN they are inserted
    count = _insert(spark, rows)

    # THEN the table holds exactly those rows, and the count is the number of rows passed
    assert (_table_rows(spark), count) == (_sorted(rows), len(STATUS_ITEMS))


@pytest.mark.usefixtures("table")
def test_inserting_the_same_rows_again_keeps_the_table_row_count(spark: SparkSession) -> None:
    # GIVEN transitions of the real chargers already inserted
    rows = _found_by(RUN)
    _insert(spark, rows)

    # WHEN the same rows are inserted again
    _insert(spark, rows)

    # THEN the table still has one row per transition
    assert spark.table(EVT_TRANSITION.full_name).count() == len(STATUS_ITEMS)


@pytest.mark.usefixtures("table")
def test_existing_row_with_the_same_key_is_not_changed_by_different_values(
    spark: SparkSession,
) -> None:
    # GIVEN a charger's transition already inserted
    first = _transition(STATUS_ITEMS[0], RUN)
    _insert(spark, [first])

    # WHEN a row with the same key (charger, at, run) but other statuses and source is inserted
    changed = _transition(
        STATUS_ITEMS[0], RUN, from_status=None, to_status="7", source="reconciled"
    )
    _insert(spark, [changed])

    # THEN the table still holds only the first row, every column as it was
    assert _table_rows(spark) == [first]


@pytest.mark.usefixtures("table")
def test_rows_of_several_at_dates_go_into_each_date_partition(spark: SparkSession) -> None:
    # GIVEN transitions found at 23:50 KST on 2026-10-25 and at 00:10 KST on 2026-10-26, each
    # placed at its run's collection time
    rows = [
        _transition(item, LATE_DAY_1, at=LATE_DAY_1.collected_at) for item in STATUS_ITEMS[:3]
    ] + [_transition(item, EARLY_DAY_2, at=EARLY_DAY_2.collected_at) for item in STATUS_ITEMS[3:7]]

    # WHEN they are inserted in one call
    _insert(spark, rows)

    # THEN each KST date partition holds that date's rows
    assert _rows_per_partition(spark) == {date(2026, 10, 25): 3, date(2026, 10, 26): 4}


@pytest.mark.usefixtures("table")
def test_inserting_no_rows_returns_zero_and_leaves_the_table_as_it_was(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding the real chargers' transitions, and no rows to insert
    _insert(spark, _found_by(RUN))
    before = (_table_rows(spark), _commits(spark))

    # WHEN the empty rows are inserted
    count = _insert(spark, [])

    # THEN nothing is counted, and the table has the same rows and no new commit
    assert (count, (_table_rows(spark), _commits(spark))) == (0, before)


@pytest.mark.parametrize(
    "partitioned_by",
    [
        pytest.param((), id="no_partition_column"),
        pytest.param(("at_date", "stat_id"), id="two_partition_columns"),
    ],
)
def test_table_not_partitioned_by_exactly_one_column_is_rejected(
    spark: SparkSession, partitioned_by: tuple[str, ...]
) -> None:
    # GIVEN the transition table definition partitioned by no column or by two, and real rows
    table = replace(EVT_TRANSITION, partitioned_by=partitioned_by)
    rows = _frame(spark, _found_by(RUN))

    # WHEN / THEN inserting into it raises ValueError
    with pytest.raises(ValueError, match="exactly one partition column"):
        insert_missing(spark, table, TRANSITION_KEY, rows)
