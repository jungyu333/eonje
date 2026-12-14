"""Spark tests for eonje.load.occupancy.aggregate_occupancy: the chargers of the served regions
are picked, their hourly occupancy over the window is computed from sessions and the observed
time of delta-run manifests, charger rows, station rows and one period row are staged, and the
three mart tables are prepared and then replaced together. The result holds the row counts that
replace returned and the observed seconds inside the window.

Expected values follow docs/design.md section 6 ("집계 규칙의 세부", "집계 잡의 규칙"): a run saw
[collected_at - API window, collected_at), a truncated run saw nothing, the chargers are the
current chargers of the current stations of the served regions, and the three tables change in
one replace. The detail of the computation is checked by tests/spark/transform/test_occupancy.py;
here one cell is enough.

Stations and chargers are core.dim_station / core.dim_charger rows (every Iceberg column) of real
chargers of the getChargerInfo page in tests/fixtures/evcharger; the keys, zcode, del_yn and the
SCD2 columns are filled, the attributes the flow does not read are NULL. They are handed over as
DataFrames, so no table is created. stage, prepare and replace are a fake (FakeMart) that records
every call in call order and collects the rows it is asked to stage.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import TimestampType

from eonje.client.paging import page_count
from eonje.load.observed import agg_window
from eonje.load.occupancy import (
    CHARGER_HOURLY,
    PERIOD,
    STATION_HOURLY,
    AggResult,
    NothingObservedError,
    aggregate_occupancy,
)
from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION, IcebergTable
from eonje.storage.postgres.mart import EmptyStagingError, MartTable
from eonje.storage.raw.paths import Dataset, partition_date
from eonje.storage.raw.run import MANIFEST_VERSION, RunManifest
from eonje.timeutil import KST
from eonje.transform.occupancy import CHARGER_HOURLY_COLUMNS

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
OPEN_END = datetime(9999, 12, 31, tzinfo=KST)
DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
MON = 1

STATUS_PERIOD = timedelta(minutes=10)  # EONJE_STATUS_PERIOD_MIN default
WEEK_MIN_SECONDS = 1800  # EONJE_AGG_WEEK_MIN_SECONDS default
# Not the window's 2 weeks, so the period row shows which value went where
MIN_OBSERVABLE_WEEKS = 1
PAGE_SIZE = 10

SEOUL, BUSAN = "11", "26"
SERVED = [SEOUL]

# 2026-11-30 (Mon) .. 2026-12-13 (Sun), KST
WINDOW = agg_window(datetime(2026, 12, 14, 4, 0, tzinfo=KST), weeks=2)
# The calculation time handed to the flow (agg_period.computed_at)
NOW = datetime(2026, 12, 14, 4, 7, 31, 250_000, tzinfo=KST)
# collected_at of the master run that made every dimension version, well before the window
FIRST_LOAD = datetime(2026, 11, 9, 18, 11, tzinfo=UTC)

# What the fake replace reports, unlike the 504 / 336 / 1 rows staged, so the result's counts can
# only come from replace
INSERTED = {"agg_occupancy_hourly": 1_290_240, "agg_station_hourly": 221_088, "agg_period": 1}

Item = Mapping[str, str]
Row = dict[str, Any]


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_info_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


INFO_ITEMS = _load_items()


def _info(stat_id: str, charger_id: str) -> Item:
    (item,) = [i for i in INFO_ITEMS if (i["statId"], i["chgerId"]) == (stat_id, charger_id)]
    return item


def _key(item: Item) -> tuple[str, str]:
    return (item["statId"], item["chgerId"])


# Real chargers, all in Seoul and not marked deleted: ME174013 and ME174027 have one charger
# each, ME178009 has 01 and 02
A = _info("ME174013", "01")
B = _info("ME174027", "01")
D1 = _info("ME178009", "01")
D2 = _info("ME178009", "02")


# --- dimensions -------------------------------------------------------------


def _current(table: IcebergTable, filled: Mapping[str, Any]) -> Row:
    """The current SCD2 version in `table` with the `filled` attributes. Other attributes are
    NULL: aggregate_occupancy reads none of them."""
    row: Row = {c.name: None for c in table.columns}
    row.update(
        valid_from=FIRST_LOAD,
        valid_to=OPEN_END,
        is_current=True,
        row_hash="hash of the current version",
        source_run_key="master run that made this version",
    )
    assert set(filled) <= set(row), filled
    row.update(filled)
    return row


def _station(item: Item, *, zcode: str | None = None) -> Row:
    """The current dim_station version of the item's station, in its own region unless zcode."""
    return _current(DIM_STATION, {"stat_id": item["statId"], "zcode": zcode or item["zcode"]})


def _charger(item: Item) -> Row:
    """The current dim_charger version of the item's charger."""
    return _current(
        DIM_CHARGER,
        {"stat_id": item["statId"], "charger_id": item["chgerId"], "del_yn": item["delYn"]},
    )


# Stations A and D (ME178009) in Seoul, B moved to Busan; one charger each for A and B, two for D
STATIONS = [_station(A), _station(B, zcode=BUSAN), _station(D1)]
CHARGERS = [_charger(A), _charger(B), _charger(D1), _charger(D2)]


def _frame(spark: SparkSession, table: IcebergTable, rows: Sequence[Row]) -> DataFrame:
    """Rows as the dim table reads: its Iceberg columns, with their types, in table order."""
    ddl = ", ".join(f"`{c.name}` {c.type}" for c in table.columns)
    data = [tuple(row[c.name] for c in table.columns) for row in rows]
    return spark.createDataFrame(data, ddl)


# --- sessions ---------------------------------------------------------------

MON_10 = datetime(2026, 11, 30, 10, 0, tzinfo=KST)
SESSION_START = MON_10 + 10 * MINUTE
# One 30-minute session, Monday 10:10-10:40 KST of the first week, on D1 and on Busan's B
SESSIONS = [
    (*_key(D1), SESSION_START, SESSION_START + 30 * MINUTE),
    (*_key(B), SESSION_START, SESSION_START + 30 * MINUTE),
]
SESSION_DDL = "stat_id string, charger_id string, started_at timestamp, ended_at timestamp"


# --- manifests --------------------------------------------------------------


def _run(collected: datetime, *, truncated: bool = False) -> RunManifest:
    """A charger_status run scheduled at `collected`. A truncated run wrote 1 of its 2 pages."""
    collected_at = collected.astimezone(UTC).isoformat()
    total_count = PAGE_SIZE + 5 if truncated else PAGE_SIZE
    return RunManifest(
        version=MANIFEST_VERSION,
        dataset=str(Dataset.CHARGER_STATUS),
        operation="getChargerStatus",
        dt=f"{partition_date(collected):%Y-%m-%d}",
        run_key=f"scheduled__{collected_at}",
        collected_at=collected_at,
        total_count=total_count,
        row_count=PAGE_SIZE,
        page_size=PAGE_SIZE,
        expected_pages=page_count(total_count, PAGE_SIZE),
        pages=[1],
    )


# Runs inside the window: 10:10 .. 11:00 KST on the first Monday (together they saw
# 10:00-11:00, 3600 s), and the run at the window end (it saw Sunday 23:50-24:00, 600 s)
IN_WINDOW_TIMES = [*(MON_10 + k * STATUS_PERIOD for k in range(1, 7)), WINDOW.end]
# Runs whose observed time lies wholly outside the window: a day before it, a day after it
OUTSIDE_RUNS = [_run(WINDOW.start - DAY), _run(WINDOW.end + DAY)]
MANIFESTS = [
    *(_run(t) for t in IN_WINDOW_TIMES),
    # a truncated run on Wednesday 12:00 KST: seen nothing
    _run(datetime(2026, 12, 2, 12, 0, tzinfo=KST), truncated=True),
    *OUTSIDE_RUNS,
]
OBSERVED_SECONDS = 3600 + 600


# --- the fake mart ----------------------------------------------------------


@dataclass(frozen=True)
class Staged:
    """One stage call: the table, and the columns and rows of the DataFrame it was given."""

    table: MartTable
    columns: list[str]
    rows: list[Row]


def _collected(df: DataFrame) -> list[Row]:
    """The rows as dicts, timestamps as UTC datetimes (collect() alone gives naive local time)."""
    stamps = {f.name for f in df.schema.fields if isinstance(f.dataType, TimestampType)}
    picked = df.select(
        *(F.unix_micros(c).alias(c) if c in stamps else F.col(c) for c in df.columns)
    )
    rows = [r.asDict() for r in picked.collect()]
    for row in rows:
        for c in stamps:
            if row[c] is not None:
                row[c] = EPOCH + timedelta(microseconds=row[c])
    return rows


class FakeMart:
    """stage, prepare and replace as aggregate_occupancy takes them.

    Every call is recorded in `calls`, in call order: ("stage", table), ("prepare", tables) or
    ("replace", tables). stage also collects the rows it is given into `staged`. replace returns
    INSERTED; with `error` it raises that error instead (after recording the call).
    """

    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.staged: list[Staged] = []
        self._error = error

    def stage(self, rows: DataFrame, table: MartTable) -> None:
        self.calls.append(("stage", table))
        self.staged.append(Staged(table, rows.columns, _collected(rows)))

    def prepare(self, tables: Sequence[MartTable]) -> None:
        self.calls.append(("prepare", list(tables)))

    def replace(self, tables: Sequence[MartTable]) -> Mapping[str, int]:
        self.calls.append(("replace", list(tables)))
        if self._error is not None:
            raise self._error
        return INSERTED


def _aggregate(
    spark: SparkSession,
    mart: FakeMart,
    *,
    manifests: Sequence[RunManifest] = MANIFESTS,
    zcodes: Sequence[str] = SERVED,
    now: datetime = NOW,
) -> AggResult:
    """aggregate_occupancy over STATIONS, CHARGERS and SESSIONS for WINDOW, into `mart`."""
    return aggregate_occupancy(
        _frame(spark, DIM_STATION, STATIONS),
        _frame(spark, DIM_CHARGER, CHARGERS),
        spark.createDataFrame(SESSIONS, SESSION_DDL),
        manifests,
        window=WINDOW,
        status_period=STATUS_PERIOD,
        zcodes=zcodes,
        week_min_seconds=WEEK_MIN_SECONDS,
        min_observable_weeks=MIN_OBSERVABLE_WEEKS,
        now=now,
        stage=mart.stage,
        prepare=mart.prepare,
        replace=mart.replace,
    )


def _staged_for(mart: FakeMart, table: MartTable) -> Staged:
    """The one stage call made for `table`."""
    staged = [s for s in mart.staged if s.table == table]
    assert len(staged) == 1, [s.table for s in mart.staged]
    return staged[0]


@dataclass(frozen=True)
class Aggregated:
    mart: FakeMart
    result: AggResult


@pytest.fixture(scope="module")
def aggregated(spark: SparkSession) -> Aggregated:
    """One aggregation over the sample inputs, shared by the tests that only read what it did."""
    mart = FakeMart()
    return Aggregated(mart, _aggregate(spark, mart))


# --- stage, prepare, replace ------------------------------------------------


def test_stage_writes_charger_rows_then_station_rows_then_one_period_row(
    aggregated: Aggregated,
) -> None:
    # GIVEN the sample stations, chargers, sessions and manifests, aggregated into a fake mart
    mart = aggregated.mart

    # WHEN the stage calls are read
    tables = [s.table for s in mart.staged]

    # THEN there were three, for CHARGER_HOURLY, STATION_HOURLY, then PERIOD, which got one row
    assert tables == [CHARGER_HOURLY, STATION_HOURLY, PERIOD]
    assert len(_staged_for(mart, PERIOD).rows) == 1


def test_prepare_then_replace_get_the_three_tables_in_order_after_every_stage(
    aggregated: Aggregated,
) -> None:
    # GIVEN the sample aggregated into a fake mart
    # WHEN the calls are read in call order
    calls = aggregated.mart.calls

    # THEN the three stages come first, then prepare, then replace, both given the three tables
    # in the order they were staged
    tables = [CHARGER_HOURLY, STATION_HOURLY, PERIOD]
    assert calls == [
        ("stage", CHARGER_HOURLY),
        ("stage", STATION_HOURLY),
        ("stage", PERIOD),
        ("prepare", tables),
        ("replace", tables),
    ]


# --- staged rows ------------------------------------------------------------


def test_charger_rows_are_168_per_picked_charger_in_charger_hourly_columns(
    aggregated: Aggregated,
) -> None:
    # GIVEN the Seoul chargers A, D1 and D2 (and B, whose station is in Busan)
    # WHEN the rows staged for CHARGER_HOURLY are read
    staged = _staged_for(aggregated.mart, CHARGER_HOURLY)

    # THEN they are in CHARGER_HOURLY_COLUMNS, 168 for each of A, D1 and D2
    assert staged.columns == list(CHARGER_HOURLY_COLUMNS)
    per_charger = Counter((r["stat_id"], r["charger_id"]) for r in staged.rows)
    assert per_charger == {_key(A): 168, _key(D1): 168, _key(D2): 168}


def test_station_outside_the_served_regions_and_its_charger_are_in_no_table(
    aggregated: Aggregated,
) -> None:
    # GIVEN station B in Busan with its charger and a session on it, while only Seoul is served
    # WHEN the rows staged for the charger and station tables are read
    chargers = _staged_for(aggregated.mart, CHARGER_HOURLY).rows
    stations = _staged_for(aggregated.mart, STATION_HOURLY).rows

    # THEN neither has B: the charger table holds Seoul's chargers only, the station table
    # Seoul's stations A and D only
    charger_keys = {(r["stat_id"], r["charger_id"]) for r in chargers}
    station_ids = {r["stat_id"] for r in stations}
    assert _key(B) not in charger_keys
    assert B["statId"] not in station_ids
    assert {k[0] for k in charger_keys} == station_ids == {A["statId"], D1["statId"]}


def test_cell_with_a_session_holds_its_occupied_seconds_and_session_count(
    aggregated: Aggregated,
) -> None:
    # GIVEN a 30-minute session on D1 from Monday 10:10 KST, inside the observed 10:00-11:00
    rows = _staged_for(aggregated.mart, CHARGER_HOURLY).rows

    # WHEN D1's Monday 10:00 row is read
    (row,) = [
        r
        for r in rows
        if (r["stat_id"], r["charger_id"], r["dow"], r["hour"]) == (*_key(D1), MON, 10)
    ]

    # THEN it holds the 1800 occupied seconds and one session
    assert (row["occupied_seconds"], row["session_count"]) == (1800, 1)


def test_period_row_holds_the_window_the_given_now_and_min_observable_weeks(
    aggregated: Aggregated,
) -> None:
    # GIVEN the 2-week window 2026-11-30..2026-12-13, NOW and min_observable_weeks 1
    # WHEN the row staged for PERIOD is read
    staged = _staged_for(aggregated.mart, PERIOD)

    # THEN it is the window's dates and weeks, NOW as computed_at, and the given threshold
    assert staged.rows == [
        {
            "period_start": WINDOW.start_date,
            "period_end": WINDOW.end_date,
            "weeks": WINDOW.weeks,
            "computed_at": NOW,
            "min_observable_weeks": MIN_OBSERVABLE_WEEKS,
        }
    ]


# --- result -----------------------------------------------------------------


def test_result_row_counts_are_the_ones_replace_returned(aggregated: Aggregated) -> None:
    # GIVEN a replace that reports 1,290,240 charger rows and 221,088 station rows (unlike the
    # 504 and 336 staged)
    # WHEN the result is read
    result = aggregated.result

    # THEN its counts are replace's, each for its own table
    assert (result.charger_rows, result.station_rows) == (1_290_240, 221_088)


def test_result_observed_seconds_is_the_observed_time_inside_the_window(
    aggregated: Aggregated,
) -> None:
    # GIVEN runs that saw Monday 10:00-11:00 (3600 s) and Sunday 23:50-24:00 (600 s) inside the
    # window, a truncated run, and two runs whose observed time lies outside the window
    # WHEN the result is read
    result = aggregated.result

    # THEN observed_seconds is 3600 + 600
    assert result.observed_seconds == OBSERVED_SECONDS == 4200


# --- nothing observed -------------------------------------------------------


def test_no_manifest_inside_the_window_raises_nothing_observed_and_writes_nothing(
    spark: SparkSession,
) -> None:
    # GIVEN only runs a day before and a day after the window, and a fake mart
    mart = FakeMart()

    # WHEN the occupancy is aggregated
    # THEN it fails with NothingObservedError, and stage, prepare and replace were never called
    with pytest.raises(NothingObservedError):
        _aggregate(spark, mart, manifests=OUTSIDE_RUNS)
    assert mart.calls == []


def test_only_truncated_runs_inside_the_window_raise_nothing_observed_and_write_nothing(
    spark: SparkSession,
) -> None:
    # GIVEN the runs at the same times as the in-window runs of the sample, all truncated
    mart = FakeMart()
    truncated = [_run(t, truncated=True) for t in IN_WINDOW_TIMES]

    # WHEN the occupancy is aggregated
    # THEN it fails with NothingObservedError, and stage, prepare and replace were never called
    with pytest.raises(NothingObservedError):
        _aggregate(spark, mart, manifests=truncated)
    assert mart.calls == []


# --- invalid input and failures ---------------------------------------------


def test_empty_region_list_raises_value_error_and_writes_nothing(spark: SparkSession) -> None:
    # GIVEN the sample inputs and a fake mart
    mart = FakeMart()

    # WHEN the occupancy is aggregated with no region
    # THEN it fails with ValueError, and stage, prepare and replace were never called
    with pytest.raises(ValueError):
        _aggregate(spark, mart, zcodes=[])
    assert mart.calls == []


def test_replace_error_propagates_unchanged(spark: SparkSession) -> None:
    # GIVEN a replace that fails because a staging table is empty
    failure = EmptyStagingError("agg_period__stg is empty: agg_period is left unchanged")
    mart = FakeMart(error=failure)

    # WHEN the occupancy is aggregated, the error propagates
    with pytest.raises(EmptyStagingError) as caught:
        _aggregate(spark, mart)

    # THEN it is replace's own error
    assert caught.value is failure


def test_naive_now_raises_value_error(spark: SparkSession) -> None:
    # GIVEN the sample inputs and a calculation time without a timezone
    mart = FakeMart()

    # WHEN / THEN the aggregation fails with ValueError
    with pytest.raises(ValueError):
        _aggregate(spark, mart, now=NOW.replace(tzinfo=None))


# --- mart tables ------------------------------------------------------------


def test_only_the_two_large_tables_are_swapped() -> None:
    # GIVEN the three mart tables the flow replaces
    # WHEN their swap flags are read
    # THEN agg_occupancy_hourly and agg_station_hourly are swapped, agg_period is not
    assert (CHARGER_HOURLY.swap, STATION_HOURLY.swap, PERIOD.swap) == (True, True, False)
