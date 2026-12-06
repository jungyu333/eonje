"""Spark tests for eonje.storage.lake.transitions: select_pending keeps the stg.obs_status rows
inside the range of their source (after its after mark, up to and including its upto mark, in
(observed_at, run_key) order), day_marks splits those rows into one batch per KST date with the
last run of each source in that batch (by observed_at and observed_date unless other columns are
named), state_rows takes the new charger state to the driver as
StateRow values, and merge_transitions inserts transition rows into core.evt_transition, ignoring
keys that are already there.

Observation rows are stg.obs_status rows (schema taken from OBS_STATUS) of real chargers of the
getChargerStatus page in tests/fixtures/evcharger. State rows are charger_state rows (STATE_SCHEMA)
of the same chargers. Transition rows are derived from them with transform.transitions, as the
transition derivation does. core.evt_transition is created empty with create_table_sql in the
throwaway `lake` catalog of tests/spark/conftest.py and dropped when the test ends.

read_state needs Postgres and Spark together and is checked by a dev run, not here.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import EVT_TRANSITION, OBS_STATUS, create_table_sql
from eonje.storage.lake.spark import CATALOG
from eonje.storage.lake.transitions import (
    DayMarks,
    ObsRange,
    day_marks,
    merge_transitions,
    select_pending,
    state_rows,
)
from eonje.storage.postgres.charger_state import StateRow
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import run_key_from_run_id
from eonje.transform.transitions import steps, transitions

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Key of core.evt_transition, restated from design.md
TRANSITION_KEY = ("stat_id", "charger_id", "at", "run_key")

Item = Mapping[str, str]
Row = dict[str, Any]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}
# Rows of stg.obs_status, as the transition derivation reads them
OBS_SCHEMA = StructType(
    [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in OBS_STATUS.columns]
)
# ops.charger_state as the transition derivation reads it, restated here on purpose
STATE_SCHEMA = StructType(
    [
        StructField("stat_id", StringType(), nullable=False),
        StructField("charger_id", StringType(), nullable=False),
        StructField("status_code", StringType()),
        StructField("observed_at", TimestampType(), nullable=False),
        StructField("run_key", StringType(), nullable=False),
    ]
)


@dataclass(frozen=True)
class Run:
    run_key: str
    source: str
    collected_at: datetime


def _run(run_id: str, source: str, collected_at: datetime) -> Run:
    return Run(run_key_from_run_id(run_id), source, collected_at)


def _kst(day: int, hour: int, minute: int) -> datetime:
    """A KST time on 2026-10-`day`."""
    return datetime(2026, 10, day, hour, minute, tzinfo=KST)


def _scheduled(kst: datetime, source: str) -> Run:
    """The scheduled run collected at `kst`; its run_id carries the UTC time, as Airflow's does."""
    at = kst.astimezone(UTC)
    return _run(f"scheduled__{at.isoformat()}", source, at)


def _delta(kst: datetime) -> Run:
    return _scheduled(kst, "delta")


def _mark(run: Run) -> Watermark:
    return Watermark(run.collected_at, run.run_key)


# Delta runs every 10 minutes across KST midnight
D_2330 = _delta(_kst(25, 23, 30))
D_2340 = _delta(_kst(25, 23, 40))
D_2350 = _delta(_kst(25, 23, 50))
D_0000 = _delta(_kst(26, 0, 0))
D_0010 = _delta(_kst(26, 0, 10))
D_0020 = _delta(_kst(26, 0, 20))
NIGHT = (D_2330, D_2340, D_2350, D_0000, D_0010, D_0020)
# The daily master run (getChargerInfo) at 03:11 KST on 10-25 and 10-26, and delta runs around the
# second one
MASTER_25 = _scheduled(_kst(25, 3, 11), "full")
MASTER_26 = _scheduled(_kst(26, 3, 11), "full")
D_0300 = _delta(_kst(26, 3, 0))
D_0320 = _delta(_kst(26, 3, 20))
# A delta run on the next KST date, 10-27
D_27_0010 = _delta(_kst(27, 0, 10))
# Delta runs in the evening of 10-25. Two of them are collected at the same 18:20 (the scheduled
# run and a manual run); the run_key decides their order: TIE_FIRST sorts before TIE_SECOND.
D_1800 = _delta(_kst(25, 18, 0))
D_1810 = _delta(_kst(25, 18, 10))
D_1830 = _delta(_kst(25, 18, 30))
_TIE_AT = _kst(25, 18, 20).astimezone(UTC)
TIE_FIRST, TIE_SECOND = sorted(
    (
        _run(f"scheduled__{_TIE_AT.isoformat()}", "delta", _TIE_AT),
        _run(f"manual__{_TIE_AT.isoformat()}", "delta", _TIE_AT),
    ),
    key=lambda run: run.run_key,
)


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


# 10 real chargers, all distinct keys, each with status "2" or "5"
STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01
OTHER = STATUS_ITEMS[1]  # ME174027 / 01


def _api_time(text: str) -> datetime | None:
    """An API time (yyyyMMddHHmmss, KST) as stg.obs_status holds it; blank is NULL."""
    if not text.strip():
        return None
    return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=KST)


def _obs(run: Run, item: Item) -> Row:
    """The stg.obs_status row of the real charger `item` observed in `run`."""
    return {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "run_key": run.run_key,
        "observed_at": run.collected_at,
        "observed_date": run.collected_at.astimezone(KST).date(),
        "source": run.source,
        "status_code": item["stat"] or None,
        "stat_upd_dt": _api_time(item["statUpdDt"]),
        "last_ts": _api_time(item["lastTsdt"]),
        "last_te": _api_time(item["lastTedt"]),
        "now_ts": _api_time(item["nowTsdt"]),
    }


def _seen(runs: Sequence[Run], items: Sequence[Item] = (CHARGER, OTHER)) -> list[Row]:
    """The observations of every item in every run."""
    return [_obs(run, item) for run in runs for item in items]


def _known(run: Run, status_code: str | None, item: Item) -> Row:
    """The charger_state row of `item`, last seen with `status_code` in `run`."""
    return {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "status_code": status_code,
        "observed_at": run.collected_at,
        "run_key": run.run_key,
    }


def _frame(spark: SparkSession, schema: StructType, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame([tuple(r[c] for c in schema.fieldNames()) for r in rows], schema)


def _obs_df(spark: SparkSession, rows: Sequence[Row]) -> DataFrame:
    return _frame(spark, OBS_SCHEMA, rows)


def _keys(rows: Iterable[Any]) -> list[tuple[str, str, str]]:
    """(run_key, stat_id, charger_id) of each observation row, sorted."""
    return sorted((r["run_key"], r["stat_id"], r["charger_id"]) for r in rows)


def _select(
    spark: SparkSession, obs: Sequence[Row], ranges: Sequence[ObsRange]
) -> list[tuple[str, str, str]]:
    return _keys(select_pending(_obs_df(spark, obs), ranges).collect())


def _marks(spark: SparkSession, obs: Sequence[Row]) -> list[DayMarks]:
    return day_marks(_obs_df(spark, obs))


def _state_rows(spark: SparkSession, state: Sequence[Row]) -> list[StateRow]:
    return list(state_rows(_frame(spark, STATE_SCHEMA, state)))


def _by_charger(rows: Iterable[StateRow]) -> list[StateRow]:
    """State rows sorted by charger, so comparisons ignore Spark's output order."""
    return sorted(rows, key=lambda r: (r.stat_id, r.charger_id))


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows with timestamps as UTC datetimes (collect() alone gives naive local time),
    sorted by the transition key so comparisons ignore Spark's output order."""
    times = {f.name for f in df.schema.fields if isinstance(f.dataType, TimestampType)}
    as_micros = df.select(
        *[F.unix_micros(c).alias(c) if c in times else F.col(c) for c in df.columns]
    )
    rows = []
    for collected in as_micros.collect():
        row = collected.asDict()
        for c in times:
            if row[c] is not None:
                row[c] = EPOCH + timedelta(microseconds=row[c])
        rows.append(row)
    return sorted(rows, key=lambda r: tuple(r[k] for k in TRANSITION_KEY))


def _derived_transitions(spark: SparkSession) -> DataFrame:
    """Transition rows of every real charger, known as "3" at 18:00 KST and observed with its real
    status at 18:10 KST, derived with transform.transitions."""
    state = [_known(D_1800, "3", item) for item in STATUS_ITEMS]
    obs = [_obs(D_1810, item) for item in STATUS_ITEMS]
    return transitions(steps(_obs_df(spark, obs), _frame(spark, STATE_SCHEMA, state)))


@pytest.fixture
def transition_table(spark: SparkSession) -> Iterator[None]:
    """core.evt_transition, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{EVT_TRANSITION.namespace}")
    spark.sql(create_table_sql(EVT_TRANSITION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {EVT_TRANSITION.full_name}")


# POSIX TZ values, so no time zone database is needed: UTC, UTC+9 (as the Spark session), UTC-5
PROCESS_TIME_ZONES = [
    pytest.param("UTC0", id="utc"),
    pytest.param("KST-9", id="utc_plus_9"),
    pytest.param("EST+5", id="utc_minus_5"),
]


@pytest.fixture(params=PROCESS_TIME_ZONES)
def process_time_zone(request: pytest.FixtureRequest) -> Iterator[str]:
    """The Python process runs in the given local time zone during the test. The JVM keeps its
    own; only Python-side conversions see it."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TZ", request.param)
        time.tzset()
        yield request.param
    time.tzset()


# --- select_pending ---------------------------------------------------------


def test_observations_after_the_after_mark_up_to_and_including_the_upto_mark_are_kept(
    spark: SparkSession,
) -> None:
    # GIVEN two chargers observed in every delta run from 23:30 KST to 00:20 KST, and a delta
    # range after the 23:40 run up to the 00:10 run (it spans KST midnight)
    obs = _seen(NIGHT)
    ranges = [ObsRange("delta", after=_mark(D_2340), upto=_mark(D_0010))]

    # WHEN the pending observations are selected
    kept = _select(spark, obs, ranges)

    # THEN the runs at 23:50, 00:00 and 00:10 remain: the upto run is kept, the after run is not
    assert kept == _keys(_seen([D_2350, D_0000, D_0010]))


def test_without_an_after_mark_every_observation_up_to_the_upto_mark_is_kept(
    spark: SparkSession,
) -> None:
    # GIVEN two chargers observed in every delta run from 23:30 KST to 00:20 KST, and a delta
    # range with no after mark up to the 00:00 run
    obs = _seen(NIGHT)
    ranges = [ObsRange("delta", after=None, upto=_mark(D_0000))]

    # WHEN the pending observations are selected
    kept = _select(spark, obs, ranges)

    # THEN every run from 23:30 up to and including 00:00 remains
    assert kept == _keys(_seen([D_2330, D_2340, D_2350, D_0000]))


def test_run_at_the_upto_time_with_a_greater_run_key_is_not_kept(spark: SparkSession) -> None:
    # GIVEN observations of the 18:10 run and of two runs collected at the same 18:20, and a
    # delta range with no after mark up to the one with the smaller run_key
    obs = _seen([D_1810, TIE_FIRST, TIE_SECOND])
    ranges = [ObsRange("delta", after=None, upto=_mark(TIE_FIRST))]

    # WHEN the pending observations are selected
    kept = _select(spark, obs, ranges)

    # THEN the run at 18:20 with the greater run_key is past the upto mark and does not remain
    assert kept == _keys(_seen([D_1810, TIE_FIRST]))


def test_run_at_the_after_time_with_a_greater_run_key_is_kept(spark: SparkSession) -> None:
    # GIVEN observations of two runs collected at the same 18:20 and of the 18:30 run, and a
    # delta range after the 18:20 run with the smaller run_key up to the 18:30 run
    obs = _seen([TIE_FIRST, TIE_SECOND, D_1830])
    ranges = [ObsRange("delta", after=_mark(TIE_FIRST), upto=_mark(D_1830))]

    # WHEN the pending observations are selected
    kept = _select(spark, obs, ranges)

    # THEN the run at 18:20 with the greater run_key is past the after mark and remains
    assert kept == _keys(_seen([TIE_SECOND, D_1830]))


@pytest.mark.parametrize(
    ("source", "upto", "expected_runs"),
    [
        pytest.param("delta", D_0320, [D_0300, D_0320], id="delta_range"),
        pytest.param("full", MASTER_26, [MASTER_26], id="full_range"),
    ],
)
def test_observations_of_another_source_than_the_range_are_not_kept(
    spark: SparkSession, source: str, upto: Run, expected_runs: list[Run]
) -> None:
    # GIVEN delta runs at 03:00 and 03:20 KST with the 03:11 master run between them, and a range
    # of one source with no after mark up to that source's last run, so the other source's run
    # at 03:00 or 03:11 falls inside the range's times
    obs = _seen([D_0300, MASTER_26, D_0320])
    ranges = [ObsRange(source, after=None, upto=_mark(upto))]

    # WHEN the pending observations are selected
    kept = _select(spark, obs, ranges)

    # THEN only the observations of the range's source remain
    assert kept == _keys(_seen(expected_runs))


def test_no_ranges_keep_no_observations(spark: SparkSession) -> None:
    # GIVEN observations of delta runs and of the master run, and no ranges
    obs = _seen([D_0300, MASTER_26, D_0320])

    # WHEN the pending observations are selected
    kept = _select(spark, obs, [])

    # THEN nothing remains
    assert kept == []


# --- day_marks --------------------------------------------------------------


def test_one_batch_per_date_comes_out_in_ascending_date_order(spark: SparkSession) -> None:
    # GIVEN observations of several runs on each of three KST dates (23:30-23:50 on 10-25,
    # 00:00-00:20 on 10-26, 00:10 on 10-27), listed newest first
    obs = _seen([*NIGHT, D_27_0010])[::-1]

    # WHEN they are split into batches
    batches = _marks(spark, obs)

    # THEN there is one batch per date, oldest date first
    assert [b.day for b in batches] == [date(2026, 10, 25), date(2026, 10, 26), date(2026, 10, 27)]


def test_marks_of_a_batch_are_the_last_run_of_each_source_on_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN observations on 10-25 of the 03:11 master run and delta runs up to 23:50, on 10-26 of
    # delta runs from 00:00 to 03:20 with the 03:11 master run between them, and on 10-27 of one
    # delta run only
    obs = _seen([MASTER_25, *NIGHT, D_0300, MASTER_26, D_0320, D_27_0010])

    # WHEN they are split into batches
    batches = _marks(spark, obs)

    # THEN each date's marks hold, for each source seen that date, that source's last run of the
    # date (the master run is not the date's last run, yet it is the full mark)
    assert {b.day: b.marks for b in batches} == {
        date(2026, 10, 25): {"delta": _mark(D_2350), "full": _mark(MASTER_25)},
        date(2026, 10, 26): {"delta": _mark(D_0320), "full": _mark(MASTER_26)},
        date(2026, 10, 27): {"delta": _mark(D_27_0010)},
    }


def test_runs_collected_at_the_same_last_time_are_marked_with_the_greater_run_key(
    spark: SparkSession,
) -> None:
    # GIVEN observations of the 18:10 run and of two runs collected at the same 18:20, the one
    # with the greater run_key listed first
    obs = _seen([TIE_SECOND, TIE_FIRST, D_1810])

    # WHEN they are split into batches
    batches = _marks(spark, obs)

    # THEN the date's delta mark is the 18:20 run with the greater run_key
    assert [b.marks for b in batches] == [{"delta": _mark(TIE_SECOND)}]


@pytest.mark.usefixtures("process_time_zone")
def test_mark_time_is_timezone_aware_and_the_same_instant_in_any_process_time_zone(
    spark: SparkSession,
) -> None:
    # GIVEN observations of the run at 00:10 KST on 10-26 (15:10 UTC on 10-25), with the Python
    # process in a given local time zone
    obs = _seen([D_0010])

    # WHEN they are split into batches
    (batch,) = _marks(spark, obs)
    at = batch.marks["delta"].collected_at

    # THEN the mark's time carries a time zone and is the run's collection instant
    assert at.utcoffset() is not None
    assert at == D_0010.collected_at


def test_no_observations_give_an_empty_list(spark: SparkSession) -> None:
    # GIVEN no observations
    obs: list[Row] = []

    # WHEN they are split into batches
    batches = _marks(spark, obs)

    # THEN there are no batches
    assert batches == []


def test_other_time_and_date_column_names_passed_in_give_the_same_batches(
    spark: SparkSession,
) -> None:
    # GIVEN observations on three KST dates of delta runs and of the master runs, and the same
    # observations with observed_at and observed_date renamed
    obs = _seen([MASTER_25, *NIGHT, D_0300, MASTER_26, D_0320, D_27_0010])
    renamed = (
        _obs_df(spark, obs)
        .withColumnRenamed("observed_at", "seen_at")
        .withColumnRenamed("observed_date", "seen_on")
    )

    # WHEN the renamed ones are split into batches, naming the renamed columns as at and day
    batches = day_marks(renamed, at="seen_at", day="seen_on")

    # THEN the batches are the same as those of the original observations with the default names
    assert batches == _marks(spark, obs)


# --- state_rows -------------------------------------------------------------


def test_state_frame_comes_out_as_one_state_row_per_charger_with_its_values(
    spark: SparkSession,
) -> None:
    # GIVEN the new state of every real charger with its real status, the first five last seen
    # in the 18:00 run and the rest in the 18:10 run
    state = [_known(D_1800, item["stat"], item) for item in STATUS_ITEMS[:5]] + [
        _known(D_1810, item["stat"], item) for item in STATUS_ITEMS[5:]
    ]

    # WHEN it is taken to the driver
    got = _state_rows(spark, state)

    # THEN each charger comes out as a StateRow holding its id, status, time and run
    assert all(isinstance(r, StateRow) for r in got)
    assert _by_charger(got) == _by_charger(StateRow(**r) for r in state)


@pytest.mark.usefixtures("process_time_zone")
def test_state_time_is_utc_and_the_same_instant_in_any_process_time_zone(
    spark: SparkSession,
) -> None:
    # GIVEN the state of a charger last seen in the run at 00:10 KST on 10-26 (15:10 UTC on
    # 10-25), with the Python process in a given local time zone
    state = [_known(D_0010, CHARGER["stat"], CHARGER)]

    # WHEN it is taken to the driver
    (row,) = _state_rows(spark, state)

    # THEN its time carries the UTC time zone and is the run's collection instant
    assert row.observed_at.utcoffset() == timedelta(0)
    assert row.observed_at == D_0010.collected_at


def test_null_status_code_comes_out_as_none(spark: SparkSession) -> None:
    # GIVEN the state of a charger whose last observation had no status code
    state = [_known(D_1810, None, CHARGER)]

    # WHEN it is taken to the driver
    (row,) = _state_rows(spark, state)

    # THEN its status code is None
    assert row.status_code is None


def test_unknown_status_code_comes_out_unchanged(spark: SparkSession) -> None:
    # GIVEN the state of a charger last seen with "7", a status code the API does not document
    state = [_known(D_1810, "7", CHARGER)]

    # WHEN it is taken to the driver
    (row,) = _state_rows(spark, state)

    # THEN the code is kept as it is
    assert row.status_code == "7"


def test_empty_state_frame_gives_no_state_rows(spark: SparkSession) -> None:
    # GIVEN no new state
    state: list[Row] = []

    # WHEN it is taken to the driver
    got = _state_rows(spark, state)

    # THEN nothing comes out
    assert got == []


# --- merge_transitions ------------------------------------------------------


@pytest.mark.usefixtures("transition_table")
def test_transition_rows_are_inserted_into_core_evt_transition(spark: SparkSession) -> None:
    # GIVEN the empty table, and the transition rows of every real charger moving from "3" to
    # its real status
    rows = _derived_transitions(spark)

    # WHEN they are merged
    merge_transitions(spark, rows, TRANSITION_KEY)

    # THEN the table holds exactly those rows, one per charger
    got = _rows(spark.table(EVT_TRANSITION.full_name))
    assert (got, len(got)) == (_rows(rows), len(STATUS_ITEMS))


@pytest.mark.usefixtures("transition_table")
def test_merging_the_same_transition_rows_again_keeps_the_row_count(spark: SparkSession) -> None:
    # GIVEN the transition rows of every real charger already merged
    rows = _derived_transitions(spark)
    merge_transitions(spark, rows, TRANSITION_KEY)

    # WHEN the same rows are merged again
    merge_transitions(spark, rows, TRANSITION_KEY)

    # THEN the table still has one row per transition
    assert spark.table(EVT_TRANSITION.full_name).count() == len(STATUS_ITEMS)
