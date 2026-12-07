"""Spark tests for eonje.storage.lake.merge on Iceberg tables partitioned by one date column.

insert_missing inserts the rows whose key is not yet in an append-only table and leaves rows already
there as they are. upsert also inserts the rows whose key is missing, and for a key already there
changes only the `update` columns when the `when` condition holds. Both reject a table that is not
partitioned by exactly one column. upsert drops the temp view it registers its rows under, also
when its MERGE fails. freeze computes rows now and returns a DataFrame that no longer reads the
table the rows came from.

insert_missing is tested on core.evt_transition, created empty with create_table_sql in the
throwaway `lake` catalog of tests/spark/conftest.py and dropped when the test ends. Transition rows
are built for the real chargers of the getChargerStatus page in tests/fixtures/evcharger: each
charger moved from 3 to its real status at its real statUpdDt (around 2026-10-25 18:04 KST), found
by the run collected at 18:10 KST.

upsert is tested on a small probe table (id, event_date, value, note) created and dropped the same
way, with update=("value",) and when="t.value IS NULL AND s.value IS NOT NULL": a row's value is
filled once and kept after that. The probe is keyed by id alone, so a row with the same id in
another date partition is kept apart only by upsert's partition filter. Rows already in the probe
are put there with a plain append, so the setup does not go through the function under test.

freeze is tested on probe rows, and on rows read from the probe table that then gains a row.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.errors import AnalysisException
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import EVT_TRANSITION, Column, IcebergTable, create_table_sql
from eonje.storage.lake.merge import freeze, insert_missing, upsert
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


# --- upsert -----------------------------------------------------------------

# Keyed by id alone (not id and event_date), so a same-id row in another date partition is a
# different row only because upsert limits the match to the dates in rows.
PROBE = IcebergTable(
    namespace="test",
    name="upsert_probe",
    columns=(
        Column("id", "STRING", nullable=False),
        Column("event_date", "DATE", nullable=False),
        Column("value", "STRING"),
        Column("note", "STRING"),
    ),
    partitioned_by=("event_date",),
)
PROBE_KEY = ("id",)
PROBE_SCHEMA = StructType(
    [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in PROBE.columns]
)
# value is filled once and kept after that: the "not changed yet" condition upsert's docstring
# names as the way to make a rerun leave the table as it is
UPDATE = ("value",)
FILL_ONCE = "t.value IS NULL AND s.value IS NOT NULL"
DAY_1 = date(2026, 11, 22)
DAY_2 = date(2026, 11, 23)
# The temp view upsert registers its rows under: eonje_upsert_<table name>
UPSERT_VIEW = f"eonje_upsert_{PROBE.name}"


def _probe(key: str, day: date, value: str | None, note: str) -> Row:
    """A probe table row."""
    return {"id": key, "event_date": day, "value": value, "note": note}


def _by_date_and_id(rows: Sequence[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: (r["event_date"], r["id"]))


def _probe_frame(spark: SparkSession, rows: Sequence[Row]) -> DataFrame:
    data = [tuple(r[c] for c in PROBE_SCHEMA.fieldNames()) for r in rows]
    return spark.createDataFrame(data, PROBE_SCHEMA)


def _seed(spark: SparkSession, rows: Sequence[Row]) -> None:
    """Put rows into the probe table with a plain append (one commit), not through upsert."""
    _probe_frame(spark, rows).writeTo(PROBE.full_name).append()


def _upsert(spark: SparkSession, rows: Sequence[Row]) -> int:
    frame = _probe_frame(spark, rows)
    return upsert(spark, PROBE, PROBE_KEY, frame, update=UPDATE, when=FILL_ONCE)


def _probe_rows(spark: SparkSession) -> list[Row]:
    """The probe table's rows, sorted so comparisons ignore Spark's output order."""
    return _by_date_and_id([r.asDict() for r in spark.table(PROBE.full_name).collect()])


def _probe_commits(spark: SparkSession) -> int:
    return spark.table(f"{PROBE.full_name}.snapshots").count()


@pytest.fixture
def probe(spark: SparkSession) -> Iterator[None]:
    """The probe table, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{PROBE.namespace}")
    spark.sql(create_table_sql(PROBE))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {PROBE.full_name}")


@pytest.mark.usefixtures("probe")
def test_upsert_inserts_a_row_whose_key_is_not_in_the_table(spark: SparkSession) -> None:
    # GIVEN a table holding one row, and a row with another key
    existing = _probe("a", DAY_1, None, "first")
    _seed(spark, [existing])
    new = _probe("b", DAY_1, "filled", "new")

    # WHEN the new row is upserted
    _upsert(spark, [new])

    # THEN it is added with every column as passed, next to the existing row
    assert _probe_rows(spark) == _by_date_and_id([existing, new])


@pytest.mark.usefixtures("probe")
def test_upsert_changes_only_the_update_columns_of_a_row_the_condition_holds_for(
    spark: SparkSession,
) -> None:
    # GIVEN a row whose value is not filled yet
    _seed(spark, [_probe("a", DAY_1, None, "first")])

    # WHEN a row with the same key, a value and a different note is upserted
    _upsert(spark, [_probe("a", DAY_1, "filled", "other note")])

    # THEN value is taken from the passed row, and note stays as it was
    assert _probe_rows(spark) == [_probe("a", DAY_1, "filled", "first")]


@pytest.mark.usefixtures("probe")
def test_upsert_leaves_a_row_the_condition_does_not_hold_for_as_it_was(
    spark: SparkSession,
) -> None:
    # GIVEN a row whose value is already filled
    existing = _probe("a", DAY_1, "old", "first")
    _seed(spark, [existing])

    # WHEN a row with the same key, another value and another note is upserted
    _upsert(spark, [_probe("a", DAY_1, "new", "other note")])

    # THEN the row keeps every column
    assert _probe_rows(spark) == [existing]


@pytest.mark.usefixtures("probe")
def test_upserting_the_same_rows_twice_leaves_the_table_as_after_the_first_upsert(
    spark: SparkSession,
) -> None:
    # GIVEN a row not filled yet, and rows that fill it and add another key, upserted once
    _seed(spark, [_probe("a", DAY_1, None, "first")])
    rows = [_probe("a", DAY_1, "filled", "other note"), _probe("b", DAY_1, "filled", "new")]
    _upsert(spark, rows)
    after_first = _probe_rows(spark)

    # WHEN the same rows are upserted again
    _upsert(spark, rows)

    # THEN the table has the same rows as after the first upsert
    assert _probe_rows(spark) == after_first


@pytest.mark.usefixtures("probe")
def test_one_upsert_both_inserts_a_new_key_and_updates_an_existing_row(
    spark: SparkSession,
) -> None:
    # GIVEN a row not filled yet
    _seed(spark, [_probe("a", DAY_1, None, "first")])

    # WHEN one call passes a row that fills it and a row with a new key
    _upsert(spark, [_probe("a", DAY_1, "filled", "other note"), _probe("b", DAY_1, "v", "new")])

    # THEN the existing row is filled and the new row is added
    assert _probe_rows(spark) == [
        _probe("a", DAY_1, "filled", "first"),
        _probe("b", DAY_1, "v", "new"),
    ]


@pytest.mark.usefixtures("probe")
def test_upsert_does_not_touch_a_row_with_the_same_key_in_another_date_partition(
    spark: SparkSession,
) -> None:
    # GIVEN a row not filled yet on the first day
    existing = _probe("a", DAY_1, None, "first")
    _seed(spark, [existing])

    # WHEN a row with the same key on the second day is upserted, with a value that would fill it
    _upsert(spark, [_probe("a", DAY_2, "filled", "other note")])

    # THEN the first day's row is as it was
    assert [r for r in _probe_rows(spark) if r["event_date"] == DAY_1] == [existing]


@pytest.mark.usefixtures("probe")
def test_rows_of_several_dates_in_one_upsert_update_the_row_of_each_date(
    spark: SparkSession,
) -> None:
    # GIVEN rows not filled yet on two days
    _seed(spark, [_probe("a", DAY_1, None, "first"), _probe("b", DAY_2, None, "second")])

    # WHEN one call passes rows filling both
    _upsert(spark, [_probe("a", DAY_1, "filled 1", "x"), _probe("b", DAY_2, "filled 2", "y")])

    # THEN the row of each day is filled
    assert _probe_rows(spark) == [
        _probe("a", DAY_1, "filled 1", "first"),
        _probe("b", DAY_2, "filled 2", "second"),
    ]


@pytest.mark.usefixtures("probe")
def test_upserting_no_rows_returns_zero_and_leaves_the_table_as_it_was(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding rows, and no rows to upsert
    _seed(spark, [_probe("a", DAY_1, None, "first"), _probe("b", DAY_2, "filled", "second")])
    before = (_probe_rows(spark), _probe_commits(spark))

    # WHEN the empty rows are upserted
    count = _upsert(spark, [])

    # THEN nothing is counted, and the table has the same rows and no new commit
    assert (count, (_probe_rows(spark), _probe_commits(spark))) == (0, before)


@pytest.mark.usefixtures("probe")
def test_upsert_returns_the_number_of_rows_passed_including_rows_left_unchanged(
    spark: SparkSession,
) -> None:
    # GIVEN a row not filled yet and a row already filled
    _seed(spark, [_probe("a", DAY_1, None, "first"), _probe("b", DAY_1, "old", "second")])
    rows = [
        _probe("a", DAY_1, "filled", "x"),  # updated
        _probe("b", DAY_1, "new", "y"),  # condition false: left unchanged
        _probe("c", DAY_2, "filled", "z"),  # inserted
    ]

    # WHEN they are upserted in one call
    count = _upsert(spark, rows)

    # THEN the count is the number of rows passed
    assert count == 3


@pytest.mark.usefixtures("probe")
def test_rows_built_by_reading_the_target_table_are_upserted_without_failing(
    spark: SparkSession,
) -> None:
    # GIVEN rows not filled yet, and rows to upsert built by reading the table itself and filling
    # its unfilled rows
    _seed(
        spark,
        [
            _probe("a", DAY_1, None, "first"),
            _probe("b", DAY_2, None, "second"),
            _probe("c", DAY_2, "kept", "third"),
        ],
    )
    rows = (
        spark.table(PROBE.full_name)
        .where(F.col("value").isNull())
        .withColumn("value", F.lit("filled"))
    )

    # WHEN they are upserted
    upsert(spark, PROBE, PROBE_KEY, rows, update=UPDATE, when=FILL_ONCE)

    # THEN the call goes through and the rows read are filled
    assert _probe_rows(spark) == [
        _probe("a", DAY_1, "filled", "first"),
        _probe("b", DAY_2, "filled", "second"),
        _probe("c", DAY_2, "kept", "third"),
    ]


@pytest.mark.parametrize(
    "partitioned_by",
    [
        pytest.param((), id="no_partition_column"),
        pytest.param(("event_date", "id"), id="two_partition_columns"),
    ],
)
def test_upsert_rejects_a_table_not_partitioned_by_exactly_one_column(
    spark: SparkSession, partitioned_by: tuple[str, ...]
) -> None:
    # GIVEN the probe table definition partitioned by no column or by two, and rows
    table = replace(PROBE, partitioned_by=partitioned_by)
    rows = _probe_frame(spark, [_probe("a", DAY_1, "filled", "first")])

    # WHEN / THEN upserting into it raises ValueError
    with pytest.raises(ValueError, match="exactly one partition column"):
        upsert(spark, table, PROBE_KEY, rows, update=UPDATE, when=FILL_ONCE)


@pytest.mark.usefixtures("probe")
def test_one_upsert_adds_exactly_one_snapshot(spark: SparkSession) -> None:
    # GIVEN a table holding rows on two days
    _seed(spark, [_probe("a", DAY_1, None, "first"), _probe("b", DAY_2, None, "second")])
    before = _probe_commits(spark)

    # WHEN one call fills a row on each day and adds a new row
    _upsert(
        spark,
        [
            _probe("a", DAY_1, "filled", "x"),
            _probe("b", DAY_2, "filled", "y"),
            _probe("c", DAY_2, "new", "z"),
        ],
    )

    # THEN the table has one more snapshot
    assert _probe_commits(spark) == before + 1


@pytest.mark.usefixtures("probe")
def test_upsert_leaves_no_temp_view_behind(spark: SparkSession) -> None:
    # GIVEN a row not filled yet
    _seed(spark, [_probe("a", DAY_1, None, "first")])

    # WHEN a row filling it and a row with a new key are upserted
    _upsert(spark, [_probe("a", DAY_1, "filled", "x"), _probe("b", DAY_1, "new", "y")])

    # THEN the temp view the rows were registered under is gone
    assert not spark.catalog.tableExists(UPSERT_VIEW)


@pytest.mark.usefixtures("probe")
def test_upsert_whose_merge_fails_leaves_no_temp_view_behind(spark: SparkSession) -> None:
    # GIVEN a row to upsert, and a condition naming a column the table does not have
    rows = _probe_frame(spark, [_probe("a", DAY_1, "filled", "x")])
    broken = "t.no_such_column IS NULL"

    # WHEN the upsert's MERGE fails on that condition
    with pytest.raises(AnalysisException, match="no_such_column"):
        upsert(spark, PROBE, PROBE_KEY, rows, update=UPDATE, when=broken)

    # THEN the temp view the rows were registered under is gone
    assert not spark.catalog.tableExists(UPSERT_VIEW)


# --- freeze -----------------------------------------------------------------


def test_freeze_returns_the_same_rows(spark: SparkSession) -> None:
    # GIVEN rows on two days, one without a value
    rows = [_probe("a", DAY_1, None, "first"), _probe("b", DAY_2, "filled", "second")]

    # WHEN they are frozen
    frozen = freeze(_probe_frame(spark, rows))

    # THEN the frozen DataFrame holds the same rows
    assert _by_date_and_id([r.asDict() for r in frozen.collect()]) == _by_date_and_id(rows)


@pytest.mark.usefixtures("probe")
def test_frozen_rows_read_from_a_table_keep_their_count_after_the_table_gains_a_row(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding two rows, read and frozen
    _seed(spark, [_probe("a", DAY_1, None, "first"), _probe("b", DAY_2, "filled", "second")])
    frozen = freeze(spark.table(PROBE.full_name))

    # WHEN a row is added to the table
    _seed(spark, [_probe("c", DAY_2, "new", "third")])

    # THEN the frozen rows still number two, while a fresh read of the table finds three
    assert (frozen.count(), spark.table(PROBE.full_name).count()) == (2, 3)
