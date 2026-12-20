"""Spark tests for eonje.transform.occupancy: sessions plus observed time -> mart rows
(occupancy, charger_rows, station_rows, station_speed_rows), and core.dim_charger -> the chargers
to aggregate (known_chargers).

Expected values are computed from docs/design.md section 6 ("집계 규칙" and "집계 규칙의 세부"):
- observable time is observed time from the first full hour at or after the charger first
  appeared in the dimension (the hour it appeared in is skipped unless it appeared on the hour);
  sessions are clipped and counted from that hour too
- occupied time is the part of a session inside observable time (and inside the window)
- session count and average length go to the cell where the session started; only sessions
  started inside the window, in observable time, are counted; the average uses the full length of
  closed sessions
- station rows sum the chargers that are not marked deleted; observable_weeks is the largest
  charger value

Station speed rows follow design.md section 6 ("속도별 충전소 집계"): the same sums per station
and speed, fast from fast_min_kw and slow below it (the split of mart.charger.speed); a charger
with unknown output is in neither speed, and a speed with no charger left (not marked deleted)
has no rows.

Inputs are built by hand: cells and intervals come from eonje.load.observed (hour_cells,
Interval), chargers and sessions are rows in the shapes the module docstring gives.

known_chargers is fed core.dim_charger versions (every DIM_CHARGER column) of real chargers of the
getChargerInfo page in tests/fixtures/evcharger, and the stations in the shape mart_stations
gives them (STATION_COLUMNS). Its expected values follow design.md section 6 ("집계 잡의 규칙"):
the current chargers of the given stations, first seen at the earliest valid_from of all their
versions, with the del_yn and output_kw of the current version.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    IntegerType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

from eonje.load.observed import AggWindow, Interval, agg_window, hour_cells
from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION
from eonje.timeutil import KST
from eonje.transform.mart_dims import STATION_COLUMNS
from eonje.transform.occupancy import (
    CHARGER_HOURLY_COLUMNS,
    STATION_HOURLY_COLUMNS,
    STATION_SPEED_HOURLY_COLUMNS,
    charger_rows,
    known_chargers,
    occupancy,
    station_rows,
    station_speed_rows,
)

WEEK_MIN_SECONDS = 1800
FAST_MIN_KW = 40  # EONJE_FAST_CHARGER_MIN_KW default (design.md section 6, "copy-dims")
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
MICROSECOND = timedelta(microseconds=1)
MON, TUE, THU, SUN = 1, 2, 4, 7

CELL_SCHEMA = StructType(
    [
        StructField("cell_start", TimestampType(), False),
        StructField("dow", IntegerType(), False),
        StructField("hour", IntegerType(), False),
        StructField("week", IntegerType(), False),
        StructField("observed_seconds", IntegerType(), False),
    ]
)
INTERVAL_SCHEMA = StructType(
    [
        StructField("obs_start", TimestampType(), False),
        StructField("obs_end", TimestampType(), False),
    ]
)
CHARGER_SCHEMA = StructType(
    [
        StructField("stat_id", StringType(), False),
        StructField("charger_id", StringType(), False),
        StructField("first_seen_at", TimestampType(), False),
        StructField("del_yn", StringType(), True),
        StructField("output_kw", IntegerType(), True),
    ]
)
SESSION_SCHEMA = StructType(
    [
        StructField("stat_id", StringType(), False),
        StructField("charger_id", StringType(), False),
        StructField("started_at", TimestampType(), False),
        StructField("ended_at", TimestampType(), True),
    ]
)

Row = dict[str, Any]


@dataclass(frozen=True)
class Charger:
    stat_id: str
    charger_id: str
    first_seen_at: datetime
    del_yn: str | None = "N"
    # The output of every real charger in tests/fixtures/evcharger
    output_kw: int | None = 50


@dataclass(frozen=True)
class Session:
    stat_id: str
    charger_id: str
    started_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True)
class Result:
    chargers: dict[tuple[str, str, int, int], Row]
    stations: dict[tuple[str, int, int], Row]
    charger_columns: list[str]
    station_columns: list[str]


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


@dataclass(frozen=True)
class SpeedResult:
    # (stat_id, speed, dow, hour) -> station_speed_rows row
    rows: dict[tuple[str, str, int, int], Row]
    # (stat_id, dow, hour) -> station_rows row of the same input
    stations: dict[tuple[str, int, int], Row]
    columns: list[str]


def _occupancy(
    spark: SparkSession,
    window: AggWindow,
    intervals: Sequence[Interval],
    chargers: Iterable[Charger],
    sessions: Iterable[Session],
) -> tuple[DataFrame, DataFrame]:
    """occupancy over the inputs, and the chargers table it was given."""
    cells = hour_cells(intervals, window=window)
    cells_df = spark.createDataFrame(
        [(c.start, c.dow, c.hour, c.week, c.observed_seconds) for c in cells], CELL_SCHEMA
    )
    intervals_df = spark.createDataFrame([(i.start, i.end) for i in intervals], INTERVAL_SCHEMA)
    chargers_df = spark.createDataFrame(
        [(c.stat_id, c.charger_id, c.first_seen_at, c.del_yn, c.output_kw) for c in chargers],
        CHARGER_SCHEMA,
    )
    sessions_df = spark.createDataFrame(
        [(s.stat_id, s.charger_id, s.started_at, s.ended_at) for s in sessions], SESSION_SCHEMA
    )
    occ = occupancy(
        chargers_df,
        sessions_df,
        cells_df,
        intervals_df,
        start=window.start,
        end=window.end,
        week_min_seconds=WEEK_MIN_SECONDS,
    )
    return occ, chargers_df


def _station_map(per_station: DataFrame) -> dict[tuple[str, int, int], Row]:
    station_list = [r.asDict() for r in per_station.collect()]
    station_map = {(r["stat_id"], r["dow"], r["hour"]): r for r in station_list}
    # Keys must be unique: a duplicate would be hidden by the dict
    assert len(station_map) == len(station_list)
    return station_map


def _compute(
    spark: SparkSession,
    window: AggWindow,
    intervals: Sequence[Interval],
    chargers: Iterable[Charger],
    sessions: Iterable[Session],
) -> Result:
    occ, chargers_df = _occupancy(spark, window, intervals, chargers, sessions)
    per_charger: DataFrame = charger_rows(occ)
    per_station: DataFrame = station_rows(occ, chargers_df)
    charger_list = [r.asDict() for r in per_charger.collect()]
    charger_map = {(r["stat_id"], r["charger_id"], r["dow"], r["hour"]): r for r in charger_list}
    # Keys must be unique: a duplicate would be hidden by the dict
    assert len(charger_map) == len(charger_list)
    station_map = _station_map(per_station)
    return Result(charger_map, station_map, per_charger.columns, per_station.columns)


def _compute_speeds(
    spark: SparkSession,
    window: AggWindow,
    intervals: Sequence[Interval],
    chargers: Iterable[Charger],
    sessions: Iterable[Session],
    *,
    fast_min_kw: int = FAST_MIN_KW,
) -> SpeedResult:
    """station_speed_rows over the inputs, with the station_rows of the same occupancy."""
    occ, chargers_df = _occupancy(spark, window, intervals, chargers, sessions)
    per_speed = station_speed_rows(occ, chargers_df, fast_min_kw=fast_min_kw)
    speed_list = [r.asDict() for r in per_speed.collect()]
    speed_map = {(r["stat_id"], r["speed"], r["dow"], r["hour"]): r for r in speed_list}
    # Keys must be unique: a duplicate would be hidden by the dict
    assert len(speed_map) == len(speed_list)
    station_map = _station_map(station_rows(occ, chargers_df))
    return SpeedResult(speed_map, station_map, per_speed.columns)


def _measures(row: Row) -> tuple[int, int, int, int, int | None]:
    return (
        row["occupied_seconds"],
        row["observable_seconds"],
        row["observable_weeks"],
        row["session_count"],
        row["avg_session_seconds"],
    )


# --- the four-week sample ---

# 2026-11-16 (Mon) .. 2026-12-13 (Sun), KST
WINDOW = agg_window(datetime(2026, 12, 14, 4, 0, tzinfo=KST), weeks=4)
T0 = _utc(WINDOW.start)
END = _utc(WINDOW.end)
LONG_AGO = T0 - 100 * DAY
# Everything observed except Monday 02:00-03:00 KST of the first week
SAMPLE_INTERVALS = [Interval(T0, T0 + 2 * HOUR), Interval(T0 + 3 * HOUR, END)]
SAMPLE_CHARGERS = [
    Charger("S1", "01", LONG_AGO, "N"),
    # Appears 00:30 KST on the first Monday of the third week, so it is seen from 01:00
    Charger("S1", "02", T0 + 14 * DAY + 30 * MINUTE, "N"),
    Charger("S1", "03", LONG_AGO, "Y"),
    Charger("S2", "01", LONG_AGO, None),
]
SAMPLE_SESSIONS = [
    # 1. crosses the unobserved hour
    Session("S1", "01", T0 + HOUR + 30 * MINUTE, T0 + 4 * HOUR + 15 * MINUTE),
    # 2. started before the window
    Session("S1", "01", T0 - HOUR, T0 + 20 * MINUTE),
    # 3. second week, Monday 01:00-01:40
    Session("S1", "01", T0 + 7 * DAY + HOUR, T0 + 7 * DAY + HOUR + 40 * MINUTE),
    # 4. still open at the window end
    Session("S1", "01", END - 30 * MINUTE, None),
    # 5. started before the charger is seen (00:00; appeared 00:30, seen from 01:00)
    Session("S1", "02", T0 + 14 * DAY, T0 + 14 * DAY + 2 * HOUR),
    # 6. on a charger marked deleted
    Session("S1", "03", T0 + 5 * HOUR, T0 + 6 * HOUR),
    # 7. on a charger missing from the dimension
    Session("S9", "99", T0 + 5 * HOUR, T0 + 6 * HOUR),
    # 8. entirely inside the unobserved hour
    Session("S1", "01", T0 + 2 * HOUR + 10 * MINUTE, T0 + 2 * HOUR + 20 * MINUTE),
]


@pytest.fixture(scope="module")
def sample(spark: SparkSession) -> Result:
    return _compute(spark, WINDOW, SAMPLE_INTERVALS, SAMPLE_CHARGERS, SAMPLE_SESSIONS)


def test_charger_table_has_168_rows_for_each_charger_in_the_dimension(sample: Result) -> None:
    # GIVEN the sample (four chargers in the dimension, S9/99 only in sessions)
    # WHEN charger rows are computed
    keys = sample.chargers.keys()

    # THEN there are 4 x 168 rows, 168 per known charger, none for S9/99
    assert len(keys) == 672
    per_charger: dict[tuple[str, str], int] = {}
    for stat_id, charger_id, _, _ in keys:
        per_charger[(stat_id, charger_id)] = per_charger.get((stat_id, charger_id), 0) + 1
    assert per_charger == {
        ("S1", "01"): 168,
        ("S1", "02"): 168,
        ("S1", "03"): 168,
        ("S2", "01"): 168,
    }


def test_station_table_has_168_rows_for_each_station(sample: Result) -> None:
    # GIVEN the sample (stations S1 and S2 in the dimension)
    # WHEN station rows are computed
    keys = sample.stations.keys()

    # THEN there are 2 x 168 rows and no S9
    assert len(keys) == 336
    assert {k[0] for k in keys} == {"S1", "S2"}
    assert {(k[1], k[2]) for k in keys} == {(d, h) for d in range(1, 8) for h in range(24)}


def test_result_columns_match_the_mart_column_lists(sample: Result) -> None:
    # GIVEN the sample
    # WHEN rows are computed
    # THEN the columns are exactly the mart column lists, in order
    assert sample.charger_columns == list(CHARGER_HOURLY_COLUMNS)
    assert sample.station_columns == list(STATION_HOURLY_COLUMNS)


def test_charger_without_sessions_still_gets_every_cell_with_zero_occupancy(
    sample: Result,
) -> None:
    # GIVEN S2/01, a charger with no sessions
    # WHEN charger rows are computed
    rows = [r for k, r in sample.chargers.items() if k[:2] == ("S2", "01")]

    # THEN all 168 cells are there with nothing occupied and no average
    assert len(rows) == 168
    assert {(r["occupied_seconds"], r["session_count"]) for r in rows} == {(0, 0)}
    assert {r["avg_session_seconds"] for r in rows} == {None}


def test_old_charger_observable_time_skips_only_the_unobserved_hour(sample: Result) -> None:
    # GIVEN S1/01, in the dimension since before the window
    rows = {k[2:]: r for k, r in sample.chargers.items() if k[:2] == ("S1", "01")}

    # WHEN / THEN Monday 02:00 was seen in 3 weeks, every other cell in all 4
    assert (rows[(MON, 2)]["observable_seconds"], rows[(MON, 2)]["observable_weeks"]) == (
        10800,
        3,
    )
    others = {
        (r["observable_seconds"], r["observable_weeks"]) for c, r in rows.items() if c != (MON, 2)
    }
    assert others == {(14400, 4)}


def test_session_across_the_unobserved_hour_fills_only_observed_cells(sample: Result) -> None:
    # GIVEN session 1 on S1/01: Monday 01:30-04:15 of week 0, with 02:00-03:00 unobserved
    rows = sample.chargers

    # WHEN / THEN 02:00 gets nothing (session 8 inside it is not counted either),
    # 03:00 the full hour and 04:00 fifteen minutes
    assert (
        rows[("S1", "01", MON, 2)]["occupied_seconds"],
        rows[("S1", "01", MON, 2)]["session_count"],
    ) == (0, 0)
    assert rows[("S1", "01", MON, 3)]["occupied_seconds"] == 3600
    assert rows[("S1", "01", MON, 4)]["occupied_seconds"] == 900


def test_monday_one_oclock_sums_two_weeks_and_averages_full_session_lengths(
    sample: Result,
) -> None:
    # GIVEN session 1 (1800 s inside 01:00, 9900 s long) and session 3 (2400 s) on S1/01
    row = sample.chargers[("S1", "01", MON, 1)]

    # WHEN / THEN the cell holds 1800 + 2400 s, two sessions, average (9900 + 2400) / 2
    assert _measures(row) == (4200, 14400, 4, 2, 6150)


def test_session_started_before_the_window_is_clipped_and_not_counted(sample: Result) -> None:
    # GIVEN session 2 on S1/01, from one hour before the window to 00:20 of its first day
    row = sample.chargers[("S1", "01", MON, 0)]

    # WHEN / THEN only the 20 minutes inside the window count, and it is not a session start
    assert _measures(row) == (1200, 14400, 4, 0, None)


def test_open_session_is_clipped_at_the_window_end_and_counted_without_average(
    sample: Result,
) -> None:
    # GIVEN session 4 on S1/01, open since 30 minutes before the window end
    row = sample.chargers[("S1", "01", SUN, 23)]

    # WHEN / THEN 1800 s are occupied, one session, no closed session to average
    assert _measures(row) == (1800, 14400, 4, 1, None)


def test_new_charger_observable_time_starts_at_the_next_full_hour(sample: Result) -> None:
    # GIVEN S1/02, first seen 00:30 KST on the first Monday of week 2 (seen from 01:00)
    row = sample.chargers[("S1", "02", MON, 0)]

    # WHEN / THEN Monday 00:00 of week 2 is skipped; only week 3 counts
    assert (row["observable_seconds"], row["observable_weeks"]) == (3600, 1)


def test_new_charger_other_cells_count_the_last_two_weeks(sample: Result) -> None:
    # GIVEN S1/02, first seen in week 2
    rows = {k[2:]: r for k, r in sample.chargers.items() if k[:2] == ("S1", "02")}

    # WHEN / THEN every cell except Monday 00:00 was seen fully in weeks 2 and 3
    others = {
        (r["observable_seconds"], r["observable_weeks"]) for c, r in rows.items() if c != (MON, 0)
    }
    assert others == {(7200, 2)}


def test_session_started_before_the_charger_is_seen_is_clipped_and_not_counted(
    sample: Result,
) -> None:
    # GIVEN session 5 on S1/02, 00:00-02:00 while the charger is seen from 01:00
    rows = sample.chargers

    # WHEN / THEN only 01:00-02:00 is occupied; the start is not a counted session
    assert (
        rows[("S1", "02", MON, 0)]["occupied_seconds"],
        rows[("S1", "02", MON, 0)]["session_count"],
    ) == (0, 0)
    assert (
        rows[("S1", "02", MON, 1)]["occupied_seconds"],
        rows[("S1", "02", MON, 1)]["session_count"],
    ) == (3600, 0)


def test_deleted_charger_keeps_its_own_rows(sample: Result) -> None:
    # GIVEN session 6 on S1/03, which is marked deleted
    row = sample.chargers[("S1", "03", MON, 5)]

    # WHEN / THEN the charger table still has it
    assert _measures(row) == (3600, 14400, 4, 1, 3600)


def test_station_sum_leaves_out_the_deleted_charger(sample: Result) -> None:
    # GIVEN S1 with chargers 01, 02 alive and 03 deleted (session 6 at Monday 05:00)
    row = sample.stations[("S1", MON, 5)]

    # WHEN / THEN only 01 and 02 add up: nothing occupied, 14400 + 7200 observable
    assert _measures(row) == (0, 21600, 4, 0, None)


def test_station_s1_monday_midnight_sums_both_alive_chargers(sample: Result) -> None:
    # GIVEN S1/01 (1200 s of session 2, 14400 s observable, 4 weeks) and S1/02 (0 s occupied,
    # 3600 s observable, 1 week)
    row = sample.stations[("S1", MON, 0)]

    # WHEN / THEN occupied and observable add up, weeks is the larger value
    assert _measures(row) == (1200, 18000, 4, 0, None)


@pytest.mark.parametrize(
    ("hour_key", "expected"),
    [
        ((MON, 1), (7800, 21600, 4, 2, 6150)),
        ((MON, 2), (0, 18000, 3, 0, None)),
        ((MON, 3), (3600, 21600, 4, 0, None)),
        ((MON, 4), (900, 21600, 4, 0, None)),
        ((SUN, 23), (1800, 21600, 4, 1, None)),
    ],
)
def test_station_s1_cells_add_up_alive_chargers(
    sample: Result, hour_key: tuple[int, int], expected: tuple[int, int, int, int, int | None]
) -> None:
    # GIVEN station S1 of the sample
    # WHEN station rows are computed
    row = sample.stations[("S1", *hour_key)]

    # THEN the cell matches the values computed from the design rules
    assert _measures(row) == expected


def test_station_s2_monday_two_oclock_was_seen_in_three_weeks(sample: Result) -> None:
    # GIVEN S2 with one charger and the unobserved hour in week 0
    row = sample.stations[("S2", MON, 2)]

    # WHEN / THEN
    assert (row["observable_seconds"], row["observable_weeks"]) == (10800, 3)


def test_charger_table_total_observable_seconds(sample: Result) -> None:
    # GIVEN three old chargers (28 days minus one hour each) and S1/02 (14 days minus one hour)
    expected = 3 * (28 * 86400 - 3600) + (14 * 86400 - 3600)

    # WHEN / THEN the charger table adds up to that
    assert sum(r["observable_seconds"] for r in sample.chargers.values()) == expected == 8_452_800


def test_charger_table_total_occupied_seconds(sample: Result) -> None:
    # GIVEN sessions 1..8 clipped to observable time: 6300 + 1200 + 2400 + 1800 + 3600 + 3600
    expected = 6300 + 1200 + 2400 + 1800 + 3600 + 3600

    # WHEN / THEN the charger table adds up to that
    assert sum(r["occupied_seconds"] for r in sample.chargers.values()) == expected == 18_900


def test_no_cell_is_occupied_longer_than_it_was_observable(sample: Result) -> None:
    # GIVEN the sample
    # WHEN / THEN occupancy never exceeds 1, in either table
    rows = [*sample.chargers.values(), *sample.stations.values()]
    assert [r for r in rows if r["occupied_seconds"] > r["observable_seconds"]] == []


# --- small scenarios on one fully observed week ---

# 2026-12-07 (Mon) .. 2026-12-13 (Sun), KST
ONE_WEEK = AggWindow(start_date=date(2026, 12, 7), end_date=date(2026, 12, 13), weeks=1)
W_START = _utc(ONE_WEEK.start)
W_END = _utc(ONE_WEEK.end)
WHOLE_WEEK = [Interval(W_START, W_END)]
OLD = W_START - 100 * DAY


def _kst(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return _utc(datetime(2026, 12, day, hour, minute, second, tzinfo=KST))


def test_session_ending_on_the_hour_leaves_nothing_in_the_next_cell(spark: SparkSession) -> None:
    # GIVEN a session Monday 01:00-02:00 KST
    sessions = [Session("S1", "01", _kst(7, 1), _kst(7, 2))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, [Charger("S1", "01", OLD)], sessions)

    # THEN 01:00 holds the full hour and 02:00 holds zero
    assert result.chargers[("S1", "01", MON, 1)]["occupied_seconds"] == 3600
    assert result.chargers[("S1", "01", MON, 2)]["occupied_seconds"] == 0


def test_multi_day_session_is_split_over_every_cell_it_covers(spark: SparkSession) -> None:
    # GIVEN a session Monday 22:30 -> Wednesday 01:15 KST, with Tuesday 10:00-12:00 unobserved
    intervals = [Interval(W_START, _kst(8, 10)), Interval(_kst(8, 12), W_END)]
    sessions = [Session("S1", "01", _kst(7, 22, 30), _kst(9, 1, 15))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, intervals, [Charger("S1", "01", OLD)], sessions)

    # THEN each covered cell gets its share and the total is the observed overlap
    rows = {k[2:]: r["occupied_seconds"] for k, r in result.chargers.items()}
    assert rows[(MON, 22)] == 1800
    assert rows[(MON, 23)] == 3600
    assert [rows[(2, h)] for h in range(24)] == [3600] * 10 + [0, 0] + [3600] * 12
    assert rows[(3, 0)] == 3600
    assert rows[(3, 1)] == 900
    total_overlap = (26 * 3600 + 45 * 60) - 2 * 3600
    assert sum(rows.values()) == total_overlap


def test_week_counts_only_when_a_cell_was_observed_at_least_week_min_seconds(
    spark: SparkSession,
) -> None:
    # GIVEN Monday 05:00 observed for 1799 s and Monday 06:00 for 1800 s
    intervals = [
        Interval(_kst(7, 5), _kst(7, 5, 29, 59)),
        Interval(_kst(7, 6), _kst(7, 6, 30)),
    ]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, intervals, [Charger("S1", "01", OLD)], [])

    # THEN 1799 s is not an observed week, 1800 s is
    five = result.chargers[("S1", "01", MON, 5)]
    six = result.chargers[("S1", "01", MON, 6)]
    assert (five["observable_seconds"], five["observable_weeks"]) == (1799, 0)
    assert (six["observable_seconds"], six["observable_weeks"]) == (1800, 1)


def test_station_observable_weeks_is_the_largest_charger_value(spark: SparkSession) -> None:
    # GIVEN a two-week window; A is old, B appears exactly at the start of week 1
    window = AggWindow(start_date=date(2026, 11, 30), end_date=date(2026, 12, 13), weeks=2)
    start = _utc(window.start)
    chargers = [Charger("S1", "A", OLD), Charger("S1", "B", start + 7 * DAY)]

    # WHEN rows are computed
    result = _compute(spark, window, [Interval(start, _utc(window.end))], chargers, [])

    # THEN A has 2 weeks, B has 1, and the station has 2 (not 1, not 3)
    assert result.chargers[("S1", "A", MON, 9)]["observable_weeks"] == 2
    assert result.chargers[("S1", "B", MON, 9)]["observable_weeks"] == 1
    assert {r["observable_weeks"] for r in result.stations.values()} == {2}


def test_station_average_is_over_all_closed_sessions_not_charger_averages(
    spark: SparkSession,
) -> None:
    # GIVEN A with one 1000 s session and B with three 100 s sessions, all starting Monday 10:xx
    sessions = [
        Session("S1", "A", _kst(7, 10), _kst(7, 10) + timedelta(seconds=1000)),
        Session("S1", "B", _kst(7, 10), _kst(7, 10) + timedelta(seconds=100)),
        Session("S1", "B", _kst(7, 10, 10), _kst(7, 10, 10) + timedelta(seconds=100)),
        Session("S1", "B", _kst(7, 10, 20), _kst(7, 10, 20) + timedelta(seconds=100)),
    ]
    chargers = [Charger("S1", "A", OLD), Charger("S1", "B", OLD)]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions)

    # THEN the station averages 1300 s over 4 sessions, not (1000 + 100) / 2
    assert result.chargers[("S1", "A", MON, 10)]["avg_session_seconds"] == 1000
    assert result.chargers[("S1", "B", MON, 10)]["avg_session_seconds"] == 100
    station = result.stations[("S1", MON, 10)]
    assert (station["session_count"], station["avg_session_seconds"]) == (4, 325)


def test_station_whose_chargers_are_all_deleted_has_no_rows(spark: SparkSession) -> None:
    # GIVEN S3 with two chargers marked deleted and S1 with one alive charger
    chargers = [
        Charger("S3", "01", OLD, "Y"),
        Charger("S3", "02", OLD, "Y"),
        Charger("S1", "01", OLD, "N"),
    ]
    sessions = [Session("S3", "01", _kst(7, 10), _kst(7, 11))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions)

    # THEN S3 is in the charger table but not the station table
    assert {k[0] for k in result.stations} == {"S1"}
    assert len([k for k in result.chargers if k[0] == "S3"]) == 336


def test_charger_appearing_exactly_on_the_hour_is_seen_from_that_hour(
    spark: SparkSession,
) -> None:
    # GIVEN a charger first seen at Monday 01:00:00 KST and a session 01:00-01:30
    chargers = [Charger("S1", "01", _kst(7, 1))]
    sessions = [Session("S1", "01", _kst(7, 1), _kst(7, 1, 30))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions)

    # THEN 00:00 is not observable and 01:00 is, with the session counted
    rows = result.chargers
    assert _measures(rows[("S1", "01", MON, 0)]) == (0, 0, 0, 0, None)
    assert _measures(rows[("S1", "01", MON, 1)]) == (1800, 3600, 1, 1, 1800)


def test_charger_appearing_one_microsecond_after_the_hour_is_seen_from_the_next_hour(
    spark: SparkSession,
) -> None:
    # GIVEN a charger first seen at Monday 01:00:00.000001 KST and a session 01:30-02:30
    chargers = [Charger("S1", "01", _kst(7, 1) + timedelta(microseconds=1))]
    sessions = [Session("S1", "01", _kst(7, 1, 30), _kst(7, 2, 30))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions)

    # THEN 01:00 is skipped (nothing observable, session not counted) and 02:00 is the first cell
    rows = result.chargers
    assert _measures(rows[("S1", "01", MON, 1)]) == (0, 0, 0, 0, None)
    assert _measures(rows[("S1", "01", MON, 2)]) == (1800, 3600, 1, 0, None)


@pytest.mark.parametrize("naive", ["start", "end"])
def test_naive_window_boundary_is_rejected(spark: SparkSession, naive: str) -> None:
    # GIVEN valid inputs and one boundary without a timezone
    cells = hour_cells(WHOLE_WEEK, window=ONE_WEEK)
    cells_df = spark.createDataFrame(
        [(c.start, c.dow, c.hour, c.week, c.observed_seconds) for c in cells], CELL_SCHEMA
    )
    intervals_df = spark.createDataFrame([(W_START, W_END)], INTERVAL_SCHEMA)
    chargers_df = spark.createDataFrame([("S1", "01", OLD, "N", 50)], CHARGER_SCHEMA)
    sessions_df = spark.createDataFrame([], SESSION_SCHEMA)
    bounds = {"start": ONE_WEEK.start, "end": ONE_WEEK.end}
    bounds[naive] = bounds[naive].replace(tzinfo=None)

    # WHEN / THEN occupancy raises
    with pytest.raises(ValueError):
        occupancy(
            chargers_df,
            sessions_df,
            cells_df,
            intervals_df,
            start=bounds["start"],
            end=bounds["end"],
            week_min_seconds=WEEK_MIN_SECONDS,
        )


# --- session starts on the edges of observed time ---


def _rows_of(result: Result, stat_id: str, charger_id: str) -> dict[tuple[int, int], Row]:
    """One charger's rows keyed by (dow, hour)."""
    return {(k[2], k[3]): r for k, r in result.chargers.items() if k[:2] == (stat_id, charger_id)}


def _total(result: Result, stat_id: str, charger_id: str, measure: str) -> int:
    return sum(r[measure] for r in _rows_of(result, stat_id, charger_id).values())


# The run at Monday 10:10 KST is missing: observed time stops at 10:00 and resumes at 10:10
GAP_INTERVALS = [Interval(W_START, _kst(7, 10)), Interval(_kst(7, 10, 10), W_END)]


@pytest.fixture(scope="module")
def gap(spark: SparkSession) -> Result:
    """One week observed throughout except Monday 10:00-10:10 KST, three old chargers.

    - S1/01: a session over exactly the missing ten minutes (starts where observed time stops)
    - S1/02: a session starting 1 us after observed time stops
    - S1/03: a session starting at the window end, where the last observed stretch also ends
    """
    chargers = [Charger("S1", "01", OLD), Charger("S1", "02", OLD), Charger("S1", "03", OLD)]
    sessions = [
        Session("S1", "01", _kst(7, 10), _kst(7, 10, 10)),
        Session("S1", "02", _kst(7, 10) + MICROSECOND, _kst(7, 10, 5)),
        Session("S1", "03", W_END, W_END + 30 * MINUTE),
    ]
    return _compute(spark, ONE_WEEK, GAP_INTERVALS, chargers, sessions)


def test_session_starting_where_observed_time_ends_is_counted_though_the_next_run_is_missing(
    gap: Result,
) -> None:
    # GIVEN S1/01, whose session starts at Monday 10:00 KST: the end of the stretch seen by the
    # 10:00 run, with the 10:10 run missing
    row = gap.chargers[("S1", "01", MON, 10)]

    # WHEN / THEN the session counts once, in the cell it started in
    assert row["session_count"] == 1
    assert _total(gap, "S1", "01", "session_count") == 1


def test_session_starting_where_observed_time_ends_occupies_nothing_but_still_counts(
    gap: Result,
) -> None:
    # GIVEN S1/01, whose session covers only the ten minutes the missing run would have seen
    row = gap.chargers[("S1", "01", MON, 10)]

    # WHEN / THEN no second of it is occupied; only the session count is 1
    assert (row["occupied_seconds"], row["session_count"]) == (0, 1)
    assert _total(gap, "S1", "01", "occupied_seconds") == 0


def test_session_starting_one_microsecond_after_observed_time_ends_is_not_counted(
    gap: Result,
) -> None:
    # GIVEN S1/02, whose session starts at Monday 10:00:00.000001 KST, inside the missing ten
    # minutes
    row = gap.chargers[("S1", "02", MON, 10)]

    # WHEN / THEN no cell counts it
    assert row["session_count"] == 0
    assert _total(gap, "S1", "02", "session_count") == 0


def test_session_starting_at_the_window_end_is_not_counted(gap: Result) -> None:
    # GIVEN S1/03, whose session starts at the window end (also the end of observed time)
    # WHEN / THEN no cell counts it
    assert _total(gap, "S1", "03", "session_count") == 0


def test_session_starting_where_two_touching_stretches_meet_is_counted_once(
    spark: SparkSession,
) -> None:
    # GIVEN two observed stretches touching at Tuesday 10:00 KST and a session starting there
    intervals = [Interval(W_START, _kst(8, 10)), Interval(_kst(8, 10), W_END)]
    sessions = [Session("S1", "01", _kst(8, 10), _kst(8, 10, 30))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, intervals, [Charger("S1", "01", OLD)], sessions)

    # THEN the session is counted once, in the Tuesday 10:00 cell
    assert result.chargers[("S1", "01", TUE, 10)]["session_count"] == 1
    assert _total(result, "S1", "01", "session_count") == 1


# --- empty inputs and late chargers ---


def test_without_observed_time_every_charger_gets_168_rows_of_zeros(spark: SparkSession) -> None:
    # GIVEN no observed time at all, an old charger and one first seen Thursday 00:30 KST, both
    # with sessions inside the window
    chargers = [Charger("S1", "01", OLD), Charger("S1", "02", _kst(10, 0, 30))]
    sessions = [
        Session("S1", "01", _kst(7, 10), _kst(7, 11)),
        Session("S1", "02", _kst(11, 9), None),
    ]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, [], chargers, sessions)

    # THEN each charger has 168 rows with nothing observable, occupied or counted
    # (no closed session is counted, so there is no average)
    old = _rows_of(result, "S1", "01")
    new = _rows_of(result, "S1", "02")
    assert len(old) == len(new) == 168
    assert {_measures(r) for r in (*old.values(), *new.values())} == {(0, 0, 0, 0, None)}


def test_without_sessions_every_charger_gets_168_rows_with_only_observable_time(
    spark: SparkSession,
) -> None:
    # GIVEN the week observed except Tuesday 10:00-11:00 KST, an old charger, one first seen
    # exactly at Thursday 00:00 KST, and no sessions
    intervals = [Interval(W_START, _kst(8, 10)), Interval(_kst(8, 11), W_END)]
    chargers = [Charger("S1", "01", OLD), Charger("S1", "02", _kst(10, 0))]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, intervals, chargers, [])

    # THEN each charger has 168 rows, nothing occupied or counted, and observable time as
    # observed: all but Tuesday 10:00 for the old charger, Thursday on for the new one
    old = _rows_of(result, "S1", "01")
    new = _rows_of(result, "S1", "02")
    assert len(old) == len(new) == 168
    rows = (*old.values(), *new.values())
    assert {
        (r["occupied_seconds"], r["session_count"], r["avg_session_seconds"]) for r in rows
    } == {(0, 0, None)}
    cells = [(d, h) for d in range(1, 8) for h in range(24)]
    assert {c: (r["observable_seconds"], r["observable_weeks"]) for c, r in old.items()} == {
        c: (0, 0) if c == (TUE, 10) else (3600, 1) for c in cells
    }
    assert {c: (r["observable_seconds"], r["observable_weeks"]) for c, r in new.items()} == {
        c: (3600, 1) if c[0] >= THU else (0, 0) for c in cells
    }


def test_charger_first_seen_after_the_window_gets_168_rows_of_zeros(spark: SparkSession) -> None:
    # GIVEN a fully observed week and a charger first seen 02:30 KST the day after the window,
    # with one session inside the window (reported before the master listed it) and one after
    late = W_END + 2 * HOUR + 30 * MINUTE
    chargers = [Charger("S1", "01", late)]
    sessions = [
        Session("S1", "01", _kst(12, 10), _kst(12, 11)),
        Session("S1", "01", late + HOUR, late + 2 * HOUR),
    ]

    # WHEN rows are computed
    result = _compute(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions)

    # THEN it has 168 rows and every value is zero (no closed session counted, so no average)
    rows = _rows_of(result, "S1", "01")
    assert len(rows) == 168
    assert {_measures(r) for r in rows.values()} == {(0, 0, 0, 0, None)}


# --- station_speed_rows ---

# One fully observed week, every charger in the dimension since long before it, fast from 40 kW
SPEED_CHARGERS = [
    # M: mixed. Fast F1 and F2, slow S1, and U1 with unknown output
    Charger("M", "F1", OLD, output_kw=50),
    Charger("M", "F2", OLD, output_kw=100),
    Charger("M", "S1", OLD, output_kw=7),
    Charger("M", "U1", OLD, output_kw=None),
    # F: fast chargers only
    Charger("F", "01", OLD, output_kw=50),
    Charger("F", "02", OLD, output_kw=200),
    # U: only chargers with unknown output
    Charger("U", "01", OLD, output_kw=None),
    Charger("U", "02", OLD, output_kw=None),
    # D: fast 01 alive; fast 02 and the only slow charger 03 marked deleted
    Charger("D", "01", OLD, "N", output_kw=50),
    Charger("D", "02", OLD, "Y", output_kw=50),
    Charger("D", "03", OLD, "Y", output_kw=7),
]
SPEED_SESSIONS = [
    # M, Monday 10:00 KST: F1 1200 s, F2 600 s, S1 3600 s, U1 3000 s
    Session("M", "F1", _kst(7, 10), _kst(7, 10, 20)),
    Session("M", "F2", _kst(7, 10, 30), _kst(7, 10, 40)),
    Session("M", "S1", _kst(7, 10), _kst(7, 11)),
    Session("M", "U1", _kst(7, 10), _kst(7, 10, 50)),
    # M, Monday 12:00 KST: one 1000 s session on F1, three 100 s sessions on F2
    Session("M", "F1", _kst(7, 12), _kst(7, 12) + timedelta(seconds=1000)),
    Session("M", "F2", _kst(7, 12), _kst(7, 12) + timedelta(seconds=100)),
    Session("M", "F2", _kst(7, 12, 10), _kst(7, 12, 10) + timedelta(seconds=100)),
    Session("M", "F2", _kst(7, 12, 20), _kst(7, 12, 20) + timedelta(seconds=100)),
    # F: Tuesday 08:00-09:30 and 08:15-08:45 KST, and one still open from Sunday 23:30
    Session("F", "01", _kst(8, 8), _kst(8, 9, 30)),
    Session("F", "02", _kst(8, 8, 15), _kst(8, 8, 45)),
    Session("F", "02", _kst(13, 23, 30), None),
    # U, Monday 10:00-10:30 KST
    Session("U", "01", _kst(7, 10), _kst(7, 10, 30)),
    # D, Thursday 15:00 KST: 01 600 s, 02 1800 s, 03 3600 s
    Session("D", "01", _kst(10, 15), _kst(10, 15, 10)),
    Session("D", "02", _kst(10, 15), _kst(10, 15, 30)),
    Session("D", "03", _kst(10, 15), _kst(10, 16)),
]


@pytest.fixture(scope="module")
def speeds(spark: SparkSession) -> SpeedResult:
    return _compute_speeds(spark, ONE_WEEK, WHOLE_WEEK, SPEED_CHARGERS, SPEED_SESSIONS)


def _speed_counts(result: SpeedResult, stat_id: str) -> Counter[str]:
    """Number of rows of each speed of one station."""
    return Counter(speed for sid, speed, _, _ in result.rows if sid == stat_id)


def _speed_rows_of(result: SpeedResult, stat_id: str, speed: str) -> dict[tuple[int, int], Row]:
    """One station's rows of one speed keyed by (dow, hour)."""
    return {(k[2], k[3]): r for k, r in result.rows.items() if k[:2] == (stat_id, speed)}


def _station_rows_of(result: SpeedResult, stat_id: str) -> dict[tuple[int, int], Row]:
    """One station's station_rows keyed by (dow, hour)."""
    return {(k[1], k[2]): r for k, r in result.stations.items() if k[0] == stat_id}


def test_station_with_fast_and_slow_chargers_has_168_rows_for_each_speed(
    speeds: SpeedResult,
) -> None:
    # GIVEN station M with fast chargers F1 and F2, slow charger S1, and U1 of unknown output
    # WHEN station speed rows are computed
    counts = _speed_counts(speeds, "M")

    # THEN there are 168 fast rows and 168 slow rows, and none without a speed
    assert counts == {"fast": 168, "slow": 168}


def test_station_with_one_speed_has_only_its_168_rows_equal_to_the_station_rows(
    speeds: SpeedResult,
) -> None:
    # GIVEN station F with two fast chargers of known output and three sessions
    station = _station_rows_of(speeds, "F")
    assert sum(r["session_count"] for r in station.values()) == 3

    # WHEN station speed rows are computed
    fast = _speed_rows_of(speeds, "F", "fast")

    # THEN it has only the 168 fast rows, each with the values of its station row
    assert _speed_counts(speeds, "F") == {"fast": 168}
    assert {c: _measures(r) for c, r in fast.items()} == {
        c: _measures(r) for c, r in station.items()
    }


@pytest.mark.parametrize(
    ("speed", "expected"),
    [
        # F1 1200 s + F2 600 s; two sessions averaging 900 s
        pytest.param("fast", (1800, 7200, 1, 2, 900), id="fast_F1_F2"),
        # S1 3600 s alone
        pytest.param("slow", (3600, 3600, 1, 1, 3600), id="slow_S1"),
    ],
)
def test_speed_row_of_a_mixed_station_sums_only_the_chargers_of_that_speed(
    speeds: SpeedResult, speed: str, expected: tuple[int, int, int, int, int | None]
) -> None:
    # GIVEN station M on Monday 10:00 KST: F1 1200 s, F2 600 s (fast), S1 3600 s (slow) and
    # U1 3000 s (unknown output), every session closed
    # WHEN station speed rows are computed
    row = speeds.rows[("M", speed, MON, 10)]

    # THEN the row adds up the seconds and sessions of the chargers of that speed only
    assert _measures(row) == expected


def test_charger_with_unknown_output_is_in_no_speed_row(speeds: SpeedResult) -> None:
    # GIVEN station M on Monday 10:00 KST, where U1 (unknown output) has 3000 s occupied of
    # 3600 s observable and one session
    station = speeds.stations[("M", MON, 10)]
    fast = speeds.rows[("M", "fast", MON, 10)]
    slow = speeds.rows[("M", "slow", MON, 10)]

    # WHEN fast and slow are added together
    both = tuple(
        fast[m] + slow[m] for m in ("occupied_seconds", "observable_seconds", "session_count")
    )

    # THEN they fall short of the station total by exactly U1's values
    assert (
        station["occupied_seconds"],
        station["observable_seconds"],
        station["session_count"],
    ) == (8400, 14400, 4)
    assert both == (8400 - 3000, 14400 - 3600, 4 - 1)


def test_station_whose_chargers_all_have_unknown_output_has_no_speed_rows(
    speeds: SpeedResult,
) -> None:
    # GIVEN station U, whose two chargers have unknown output; it has its 168 station rows
    assert len(_station_rows_of(speeds, "U")) == 168

    # WHEN station speed rows are computed
    # THEN U has none
    assert _speed_counts(speeds, "U") == {}


def test_charger_marked_deleted_is_left_out_of_its_speed_row(speeds: SpeedResult) -> None:
    # GIVEN station D on Thursday 15:00 KST: alive fast 01 with 600 s, fast 02 marked deleted with
    # 1800 s
    # WHEN station speed rows are computed
    row = speeds.rows[("D", "fast", THU, 15)]

    # THEN the fast row holds 01 alone
    assert _measures(row) == (600, 3600, 1, 1, 600)


def test_speed_whose_chargers_are_all_marked_deleted_has_no_rows(speeds: SpeedResult) -> None:
    # GIVEN station D, whose only slow charger 03 is marked deleted (and has a session)
    # WHEN station speed rows are computed
    # THEN D has its 168 fast rows and no slow row
    assert _speed_counts(speeds, "D") == {"fast": 168}


def test_speed_observable_weeks_is_the_largest_value_among_the_chargers_of_that_speed(
    spark: SparkSession,
) -> None:
    # GIVEN a two-week window; fast A is old (2 weeks), fast B and slow C appear exactly at the
    # start of week 1 (1 week each)
    window = AggWindow(start_date=date(2026, 11, 30), end_date=date(2026, 12, 13), weeks=2)
    start = _utc(window.start)
    chargers = [
        Charger("S1", "A", OLD, output_kw=50),
        Charger("S1", "B", start + 7 * DAY, output_kw=50),
        Charger("S1", "C", start + 7 * DAY, output_kw=7),
    ]

    # WHEN station speed rows are computed
    result = _compute_speeds(spark, window, [Interval(start, _utc(window.end))], chargers, [])

    # THEN fast has 2 (the larger of A and B, not their sum), and slow has C's 1, not the 2 of
    # the station as a whole
    weeks = {
        speed: {r["observable_weeks"] for r in _speed_rows_of(result, "S1", speed).values()}
        for speed in ("fast", "slow")
    }
    assert weeks == {"fast": {2}, "slow": {1}}


def test_speed_average_session_length_is_over_all_its_closed_sessions_not_charger_averages(
    speeds: SpeedResult,
) -> None:
    # GIVEN station M on Monday 12:00 KST: fast F1 with one 1000 s session, fast F2 with three
    # 100 s sessions
    # WHEN station speed rows are computed
    row = speeds.rows[("M", "fast", MON, 12)]

    # THEN the fast row averages 1300 s over 4 sessions, not (1000 + 100) / 2
    assert (row["session_count"], row["avg_session_seconds"]) == (4, 325)


def test_changing_the_threshold_moves_a_charger_to_the_other_speed(spark: SparkSession) -> None:
    # GIVEN one 50 kW charger with a session Monday 10:00-10:30 KST
    chargers = [Charger("S1", "01", OLD, output_kw=50)]
    sessions = [Session("S1", "01", _kst(7, 10), _kst(7, 10, 30))]

    # WHEN station speed rows are computed with the fast threshold at 40 kW and at 60 kW
    at_40 = _compute_speeds(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions, fast_min_kw=40)
    at_60 = _compute_speeds(spark, ONE_WEEK, WHOLE_WEEK, chargers, sessions, fast_min_kw=60)

    # THEN its rows are fast at 40 kW and slow at 60 kW, with the same values
    assert _speed_counts(at_40, "S1") == {"fast": 168}
    assert _speed_counts(at_60, "S1") == {"slow": 168}
    assert (
        _measures(at_40.rows[("S1", "fast", MON, 10)])
        == _measures(at_60.rows[("S1", "slow", MON, 10)])
        == (1800, 3600, 1, 1, 1800)
    )


def test_speed_result_columns_match_the_mart_column_list(speeds: SpeedResult) -> None:
    # GIVEN the speed scenario
    # WHEN station speed rows are computed
    # THEN the columns are exactly STATION_SPEED_HOURLY_COLUMNS, in order
    assert speeds.columns == list(STATION_SPEED_HOURLY_COLUMNS)


# --- known_chargers ---

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# valid_to of a current version
OPEN_END = datetime(9999, 12, 31, tzinfo=KST)
# collected_at of three daily master runs that made versions (valid_from), oldest first
V1 = datetime(2026, 11, 2, 3, 10, tzinfo=KST)
V2 = V1 + 3 * DAY
V3 = V2 + 4 * DAY

Item = Mapping[str, str]


def _info_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_info_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


INFO_ITEMS = _info_items()


def _info(stat_id: str, charger_id: str) -> Item:
    (item,) = [i for i in INFO_ITEMS if (i["statId"], i["chgerId"]) == (stat_id, charger_id)]
    return item


# Real chargers: ME178009 has chargers 01 and 02; ME174013 and ME174027 have one each
PAIR_01 = _info("ME178009", "01")
PAIR_02 = _info("ME178009", "02")
LONE = _info("ME174013", "01")
OTHER_LONE = _info("ME174027", "01")


def _key(item: Item) -> tuple[str, str]:
    return (item["statId"], item["chgerId"])


def _version(
    item: Item, valid_from: datetime, valid_to: datetime | None = None, **overrides: Any
) -> Row:
    """One core.dim_charger version of the item's charger: current when valid_to is None, else
    closed at valid_to. The key, del_yn and output_kw come from the item; the other attributes,
    row_hash and source_run_key are not read by known_chargers and get NULL or any value of the
    stored type."""
    current = valid_to is None
    row: Row = {c.name: None for c in DIM_CHARGER.columns}
    row.update(
        stat_id=item["statId"],
        charger_id=item["chgerId"],
        del_yn=item["delYn"],
        output_kw=int(item["output"]),
        valid_from=valid_from,
        valid_to=OPEN_END if current else valid_to,
        is_current=current,
        row_hash=f"hash of the version from {valid_from:%Y-%m-%d}",
        source_run_key="master run that made this version",
    )
    assert set(overrides) <= set(row), overrides
    row.update(overrides)
    return row


def _history(item: Item, *valid_froms: datetime) -> list[Row]:
    """The item's versions starting at valid_froms (oldest first): each closed when the next one
    starts, the last one current."""
    ends: list[datetime | None] = [*valid_froms[1:], None]
    return [_version(item, start, end) for start, end in zip(valid_froms, ends, strict=True)]


def _dim_chargers(spark: SparkSession, versions: Sequence[Row]) -> DataFrame:
    """Versions as core.dim_charger reads: its columns, with their types, in table order."""
    ddl = ", ".join(f"`{c.name}` {c.type}" for c in DIM_CHARGER.columns)
    data = [tuple(v[c.name] for c in DIM_CHARGER.columns) for v in versions]
    return spark.createDataFrame(data, ddl)


def _stations(spark: SparkSession, items: Sequence[Item]) -> DataFrame:
    """The items' stations as mart_stations gives them: STATION_COLUMNS, one row per station.
    Only stat_id and zcode are filled; known_chargers reads no other station column."""
    types = {c.name: c.type for c in DIM_STATION.columns}
    ddl = ", ".join(f"`{c}` {types[c]}" for c in STATION_COLUMNS)
    filled = {i["statId"]: {"stat_id": i["statId"], "zcode": i["zcode"]} for i in items}
    rows = [tuple(station.get(c) for c in STATION_COLUMNS) for station in filled.values()]
    return spark.createDataFrame(rows, ddl)


def _known(spark: SparkSession, stations_of: Sequence[Item], versions: Sequence[Row]) -> list[Row]:
    """known_chargers over the versions and the stations of `stations_of`, collected with
    first_seen_at as a UTC datetime (collect() alone gives naive local time), sorted by key."""
    out = known_chargers(_dim_chargers(spark, versions), _stations(spark, stations_of))
    as_micros = out.select(
        "stat_id",
        "charger_id",
        F.unix_micros("first_seen_at").alias("first_seen_us"),
        "del_yn",
        "output_kw",
    )
    rows = [
        {
            "stat_id": r["stat_id"],
            "charger_id": r["charger_id"],
            "first_seen_at": EPOCH + timedelta(microseconds=r["first_seen_us"]),
            "del_yn": r["del_yn"],
            "output_kw": r["output_kw"],
        }
        for r in as_micros.collect()
    ]
    return sorted(rows, key=_row_key)


def _row_key(row: Row) -> tuple[str, str]:
    return (row["stat_id"], row["charger_id"])


def test_known_chargers_are_the_current_chargers_of_the_given_stations_one_row_each(
    spark: SparkSession,
) -> None:
    # GIVEN stations ME178009 and ME174013; ME178009/01 with two closed versions and its current
    # one, ME178009/02 and ME174013/01 with a current version only
    versions = [*_history(PAIR_01, V1, V2, V3), *_history(PAIR_02, V2), *_history(LONE, V1)]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [PAIR_01, LONE], versions)

    # THEN each of the three chargers comes out exactly once
    assert [_row_key(r) for r in rows] == sorted([_key(PAIR_01), _key(PAIR_02), _key(LONE)])


def test_first_seen_at_of_a_charger_with_several_versions_is_its_earliest_valid_from(
    spark: SparkSession,
) -> None:
    # GIVEN station ME178009; charger 01 with versions from V1, V2 and V3 listed newest first, and
    # charger 02 with one version from V2
    versions = [*_history(PAIR_01, V1, V2, V3)[::-1], *_history(PAIR_02, V2)]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [PAIR_01], versions)

    # THEN 01 was first seen at V1, not at its current version's V3; 02 at its own V2, not at
    # the earliest valid_from of its station
    assert {_row_key(r): r["first_seen_at"] for r in rows} == {
        _key(PAIR_01): V1,
        _key(PAIR_02): V2,
    }


def test_charger_of_a_station_that_was_not_given_is_left_out(spark: SparkSession) -> None:
    # GIVEN the current versions of ME174013/01 and ME174027/01, and only station ME174013 given
    versions = [*_history(LONE, V1), *_history(OTHER_LONE, V1)]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [LONE], versions)

    # THEN only ME174013/01 comes out
    assert [_row_key(r) for r in rows] == [_key(LONE)]


def test_charger_without_a_current_version_is_left_out(spark: SparkSession) -> None:
    # GIVEN station ME178009; charger 01 with a closed and a current version, charger 02 with two
    # closed versions and no current one
    versions = [
        *_history(PAIR_01, V1, V2),
        _version(PAIR_02, V1, V2),
        _version(PAIR_02, V2, V3),
    ]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [PAIR_01], versions)

    # THEN only charger 01 comes out
    assert [_row_key(r) for r in rows] == [_key(PAIR_01)]


def test_charger_marked_deleted_is_kept_with_the_del_yn_of_its_current_version(
    spark: SparkSession,
) -> None:
    # GIVEN station ME178009; charger 01 marked deleted (Y) in its current version after an N
    # version, charger 02 marked deleted in its closed version and N in its current one
    versions = [
        _version(PAIR_01, V1, V2, del_yn="N"),
        _version(PAIR_01, V2, del_yn="Y"),
        _version(PAIR_02, V1, V2, del_yn="Y"),
        _version(PAIR_02, V2, del_yn="N"),
    ]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [PAIR_01], versions)

    # THEN both come out, each with the del_yn of its current version
    assert {_row_key(r): r["del_yn"] for r in rows} == {_key(PAIR_01): "Y", _key(PAIR_02): "N"}


def test_charger_comes_out_with_the_output_kw_of_its_current_version(spark: SparkSession) -> None:
    # GIVEN station ME178009; charger 01 at 7 kW in its closed version and 100 kW in its current
    # one, charger 02 at 100 kW in its closed version and 7 kW in its current one
    versions = [
        _version(PAIR_01, V1, V2, output_kw=7),
        _version(PAIR_01, V2, output_kw=100),
        _version(PAIR_02, V1, V2, output_kw=100),
        _version(PAIR_02, V2, output_kw=7),
    ]

    # WHEN the chargers to aggregate are picked
    rows = _known(spark, [PAIR_01], versions)

    # THEN each comes out with the output of its current version (not the earliest or largest)
    assert {_row_key(r): r["output_kw"] for r in rows} == {_key(PAIR_01): 100, _key(PAIR_02): 7}
