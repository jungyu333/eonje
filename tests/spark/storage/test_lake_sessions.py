"""Spark tests for eonje.storage.lake.sessions: select_new keeps the core.evt_transition rows inside
the range of their source (after its after mark, up to and including its upto mark, in
(detected_at, run_key) order) and adds detected_date, the KST date of detected_at; new_day_marks
splits those rows into one batch per detected_date with the last (detected_at, run_key) of each
source in that batch; read_open_sessions reads the core.fact_session rows still open (ended_at
NULL); merge_sessions inserts new sessions and closes open ones, leaving closed sessions as they
are.

Transition rows are core.evt_transition rows (schema taken from EVT_TRANSITION) of real chargers of
the getChargerStatus page in tests/fixtures/evcharger. A delta run finds observed transitions and
the daily master run finds reconciled ones. A transition's at lies, by default, as far before its
run's collection (detected_at) as the first charger's real statUpdDt (18:04:10 KST) lies before
the 18:10 KST collection, so at and detected_at differ as they do in production.

Session rows are core.fact_session rows (schema taken from FACT_SESSION). core.fact_session is
created empty with create_table_sql in the throwaway `lake` catalog of tests/spark/conftest.py and
dropped when the test ends. Rows already in it are put there with a plain append, so the setup does
not go through the function under test.

read_transitions only names the table and is not tested here.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import EVT_TRANSITION, FACT_SESSION, IcebergTable, create_table_sql
from eonje.storage.lake.sessions import (
    merge_sessions,
    new_day_marks,
    read_open_sessions,
    select_new,
)
from eonje.storage.lake.spark import CATALOG
from eonje.storage.lake.transitions import DayMarks, ObsRange
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import run_key_from_run_id

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Key of core.fact_session, restated from design.md
SESSION_KEY = ("stat_id", "charger_id", "started_at")

Item = Mapping[str, str]
Row = dict[str, Any]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}


def _schema(table: IcebergTable) -> StructType:
    return StructType(
        [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in table.columns]
    )


# Rows of core.evt_transition and core.fact_session, as the session load reads them
TRANSITION_SCHEMA = _schema(EVT_TRANSITION)
SESSION_SCHEMA = _schema(FACT_SESSION)
# Rows as select_new hands them to new_day_marks: the transition columns plus detected_date
NEW_SCHEMA = StructType([*TRANSITION_SCHEMA.fields, StructField("detected_date", DateType())])


@dataclass(frozen=True)
class Run:
    """A collection run, with the source of the transitions found in it."""

    run_key: str
    collected_at: datetime
    source: str  # observed (delta run) | reconciled (master run)


def _kst(day: int, hour: int, minute: int) -> datetime:
    """A KST time on 2026-10-`day`."""
    return datetime(2026, 10, day, hour, minute, tzinfo=KST)


def _run(kind: str, kst: datetime, source: str) -> Run:
    """The run of Airflow run type `kind` collected at `kst`; its run_id carries the UTC time, as
    Airflow's does."""
    at = kst.astimezone(UTC)
    return Run(run_key_from_run_id(f"{kind}__{at.isoformat()}"), at, source)


def _delta(kst: datetime) -> Run:
    return _run("scheduled", kst, "observed")


def _master(kst: datetime) -> Run:
    return _run("scheduled", kst, "reconciled")


def _mark(run: Run) -> Watermark:
    return Watermark(run.collected_at, run.run_key)


# Delta runs in the evening of 10-25. Two of them are collected at the same 18:20 (the scheduled
# run and a manual run); the run_key decides their order: TIE_FIRST sorts before TIE_SECOND.
D_1800 = _delta(_kst(25, 18, 0))
D_1810 = _delta(_kst(25, 18, 10))
D_1830 = _delta(_kst(25, 18, 30))
TIE_FIRST, TIE_SECOND = sorted(
    (_run("scheduled", _kst(25, 18, 20), "observed"), _run("manual", _kst(25, 18, 20), "observed")),
    key=lambda run: run.run_key,
)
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
MASTER_25 = _master(_kst(25, 3, 11))
MASTER_26 = _master(_kst(26, 3, 11))
D_0300 = _delta(_kst(26, 3, 0))
D_0320 = _delta(_kst(26, 3, 20))
# A delta run on the next KST date, 10-27
D_27_0010 = _delta(_kst(27, 0, 10))


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


# 10 real chargers, all distinct keys
STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01, statUpdDt 20261025180410
OTHER = STATUS_ITEMS[1]  # ME174027 / 01
THIRD = STATUS_ITEMS[2]  # ME174039 / 01

# How far CHARGER's real statUpdDt (18:04:10 KST) lies before D_1810's collection (18:10 KST)
REPORT_LAG = D_1810.collected_at - datetime.strptime(CHARGER["statUpdDt"], "%Y%m%d%H%M%S").replace(
    tzinfo=KST
)


def _trans(
    run: Run,
    from_status: str | None,
    to_status: str | None,
    item: Item = CHARGER,
    at: datetime | None = None,
) -> Row:
    """The core.evt_transition row of `item` going from `from_status` to `to_status`, found in
    `run`. at defaults to REPORT_LAG before the run's collection."""
    when = run.collected_at - REPORT_LAG if at is None else at
    return {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "at": when,
        "at_date": when.astimezone(KST).date(),
        "run_key": run.run_key,
        "from_status": from_status,
        "to_status": to_status,
        "detected_at": run.collected_at,
        "source": run.source,
    }


def _found_in(
    runs: Sequence[Run], items: Sequence[Item] = (CHARGER, OTHER), at: datetime | None = None
) -> list[Row]:
    """A transition of every item, 3 to its real status, found in every run. The statuses do not
    matter for selecting or batching."""
    return [_trans(run, "3", item["stat"], item, at) for run in runs for item in items]


def _opened(start: Row) -> Row:
    """The core.fact_session row of the session the transition `start` opens, still open."""
    return {
        "stat_id": start["stat_id"],
        "charger_id": start["charger_id"],
        "started_at": start["at"],
        "started_date": start["at"].astimezone(KST).date(),
        "ended_at": None,
        "start_from_status": start["from_status"],
        "end_to_status": None,
        "start_source": start["source"],
        "end_source": None,
        "start_run_key": start["run_key"],
        "end_run_key": None,
    }


def _closed(session: Row, end: Row) -> Row:
    """The core.fact_session row `session` closed by the transition `end`."""
    return {
        **session,
        "ended_at": end["at"],
        "end_to_status": end["to_status"],
        "end_source": end["source"],
        "end_run_key": end["run_key"],
    }


def _frame(spark: SparkSession, schema: StructType, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame([tuple(r[c] for c in schema.fieldNames()) for r in rows], schema)


def _keys(rows: Iterable[Any]) -> list[tuple[str, str, str]]:
    """(run_key, stat_id, charger_id) of each transition row, sorted."""
    return sorted((r["run_key"], r["stat_id"], r["charger_id"]) for r in rows)


def _select(
    spark: SparkSession, trans: Sequence[Row], ranges: Sequence[ObsRange]
) -> list[tuple[str, str, str]]:
    return _keys(select_new(_frame(spark, TRANSITION_SCHEMA, trans), ranges).collect())


def _marks(spark: SparkSession, trans: Sequence[Row]) -> list[DayMarks]:
    """new_day_marks of the transitions, each with detected_date as select_new adds it."""
    new = [{**t, "detected_date": t["detected_at"].astimezone(KST).date()} for t in trans]
    return new_day_marks(_frame(spark, NEW_SCHEMA, new))


def _sorted(rows: Iterable[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: tuple(r[k] for k in SESSION_KEY))


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows with timestamps as UTC datetimes (collect() alone gives naive local time),
    sorted by the session key so comparisons ignore Spark's output order."""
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
    return _sorted(rows)


def _table_rows(spark: SparkSession) -> list[Row]:
    return _rows(spark.table(FACT_SESSION.full_name))


def _seed(spark: SparkSession, rows: Sequence[Row]) -> None:
    """Put session rows into core.fact_session with a plain append, not through merge_sessions."""
    _frame(spark, SESSION_SCHEMA, rows).writeTo(FACT_SESSION.full_name).append()


def _merge(spark: SparkSession, rows: Sequence[Row]) -> int:
    return merge_sessions(spark, _frame(spark, SESSION_SCHEMA, rows), SESSION_KEY)


@pytest.fixture
def session_table(spark: SparkSession) -> Iterator[None]:
    """core.fact_session, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{FACT_SESSION.namespace}")
    spark.sql(create_table_sql(FACT_SESSION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {FACT_SESSION.full_name}")


# --- select_new -------------------------------------------------------------


def test_without_an_after_mark_every_transition_up_to_the_upto_mark_is_kept(
    spark: SparkSession,
) -> None:
    # GIVEN observed transitions of two chargers found in every delta run from 23:30 KST to
    # 00:20 KST, and an observed range with no after mark up to the 00:00 run
    trans = _found_in(NIGHT)
    ranges = [ObsRange("observed", after=None, upto=_mark(D_0000))]

    # WHEN the new transitions are selected
    kept = _select(spark, trans, ranges)

    # THEN every transition found from 23:30 up to and including 00:00 remains
    assert kept == _keys(_found_in([D_2330, D_2340, D_2350, D_0000]))


def test_transitions_found_after_the_after_mark_up_to_and_including_the_upto_mark_are_kept(
    spark: SparkSession,
) -> None:
    # GIVEN observed transitions of two chargers found in every delta run from 23:30 KST to
    # 00:20 KST, those found at 23:50 reported at 23:39 (before the after mark) and those found at
    # 00:20 reported at 00:09 (before the upto mark), and an observed range after the 23:40 run up
    # to the 00:10 run
    trans = [
        *_found_in([D_2330, D_2340]),
        *_found_in([D_2350], at=_kst(25, 23, 39)),
        *_found_in([D_0000, D_0010]),
        *_found_in([D_0020], at=_kst(26, 0, 9)),
    ]
    ranges = [ObsRange("observed", after=_mark(D_2340), upto=_mark(D_0010))]

    # WHEN the new transitions are selected
    kept = _select(spark, trans, ranges)

    # THEN the transitions found at 23:50, 00:00 and 00:10 remain, by when they were found and
    # not when they were reported: those of the upto run are kept, those of the after run are not
    assert kept == _keys(_found_in([D_2350, D_0000, D_0010]))


def test_transition_found_at_the_upto_time_by_a_run_with_a_greater_run_key_is_not_kept(
    spark: SparkSession,
) -> None:
    # GIVEN observed transitions found by the 18:10 run and by two runs collected at the same
    # 18:20, and an observed range with no after mark up to the one with the smaller run_key
    trans = _found_in([D_1810, TIE_FIRST, TIE_SECOND])
    ranges = [ObsRange("observed", after=None, upto=_mark(TIE_FIRST))]

    # WHEN the new transitions are selected
    kept = _select(spark, trans, ranges)

    # THEN the transitions of the 18:20 run with the greater run_key are past the upto mark and do
    # not remain
    assert kept == _keys(_found_in([D_1810, TIE_FIRST]))


def test_transition_found_at_the_after_time_by_a_run_with_a_greater_run_key_is_kept(
    spark: SparkSession,
) -> None:
    # GIVEN observed transitions found by two runs collected at the same 18:20 and by the 18:30
    # run, and an observed range after the 18:20 run with the smaller run_key up to the 18:30 run
    trans = _found_in([TIE_FIRST, TIE_SECOND, D_1830])
    ranges = [ObsRange("observed", after=_mark(TIE_FIRST), upto=_mark(D_1830))]

    # WHEN the new transitions are selected
    kept = _select(spark, trans, ranges)

    # THEN the transitions of the 18:20 run with the greater run_key are past the after mark and
    # remain
    assert kept == _keys(_found_in([TIE_SECOND, D_1830]))


def test_each_source_is_selected_by_its_own_range(spark: SparkSession) -> None:
    # GIVEN observed transitions found by the delta runs at 03:00 and 03:20 KST on 10-26, and
    # reconciled transitions found by the master runs at 03:11 KST on 10-25 and 10-26; an observed
    # range after the 03:00 run up to the 03:20 run, and a reconciled range after the 10-25 master
    # run up to the 10-26 one, so the 03:00 delta run lies inside the reconciled range's times and
    # the 10-26 master run inside the observed range's times
    trans = _found_in([D_0300, D_0320, MASTER_25, MASTER_26])
    ranges = [
        ObsRange("observed", after=_mark(D_0300), upto=_mark(D_0320)),
        ObsRange("reconciled", after=_mark(MASTER_25), upto=_mark(MASTER_26)),
    ]

    # WHEN the new transitions are selected
    kept = _select(spark, trans, ranges)

    # THEN each source keeps only what its own range holds: the observed transitions of the 03:20
    # run and the reconciled transitions of the 10-26 master run
    assert kept == _keys(_found_in([D_0320, MASTER_26]))


@pytest.mark.parametrize(
    "ranges",
    [
        pytest.param([], id="no_ranges"),
        pytest.param(
            [ObsRange("observed", after=_mark(D_0000), upto=_mark(D_0000))],
            id="range_after_equals_upto",
        ),
    ],
)
def test_empty_range_gives_no_rows_with_the_transition_columns_and_detected_date(
    spark: SparkSession, ranges: list[ObsRange]
) -> None:
    # GIVEN observed transitions found in every delta run from 23:30 KST to 00:20 KST, and no
    # range or a range with nothing in it
    trans = _frame(spark, TRANSITION_SCHEMA, _found_in(NIGHT))

    # WHEN the new transitions are selected
    new = select_new(trans, ranges)

    # THEN no row remains, and the columns are those of core.evt_transition followed by
    # detected_date
    assert (new.count(), new.columns) == (
        0,
        [c.name for c in EVT_TRANSITION.columns] + ["detected_date"],
    )


def test_detected_date_is_the_kst_date_of_detected_at(spark: SparkSession) -> None:
    # GIVEN an observed transition found by the run at 00:10 KST on 10-26 (15:10 UTC on 10-25) and
    # reported at 23:58 KST on 10-25, so its at_date is 10-25
    trans = [_trans(D_0010, "3", "2", at=_kst(25, 23, 58))]
    ranges = [ObsRange("observed", after=None, upto=_mark(D_0010))]

    # WHEN the new transitions are selected
    new = select_new(_frame(spark, TRANSITION_SCHEMA, trans), ranges)

    # THEN its detected_date is the KST date of detected_at, 10-26
    assert [r["detected_date"] for r in new.collect()] == [date(2026, 10, 26)]


# --- new_day_marks ----------------------------------------------------------


def test_one_batch_per_detected_date_comes_out_in_ascending_date_order(
    spark: SparkSession,
) -> None:
    # GIVEN transitions found on three KST dates (23:30-23:50 on 10-25, 00:00-00:20 on 10-26,
    # 00:10 on 10-27), listed newest first
    trans = _found_in([*NIGHT, D_27_0010])[::-1]

    # WHEN they are split into batches
    batches = _marks(spark, trans)

    # THEN there is one batch per date, oldest date first
    assert [b.day for b in batches] == [date(2026, 10, 25), date(2026, 10, 26), date(2026, 10, 27)]


def test_marks_of_a_batch_are_the_last_detected_at_and_run_key_of_each_source_on_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN on 10-25 a reconciled transition found by the master run, and observed transitions
    # found at 23:40 and at 23:50, the one found at 23:50 reported earlier (23:31) than the other;
    # on 10-26 an observed transition found at 00:10 but reported at 23:58 on 10-25, observed
    # transitions found at 03:00 and 03:20 and a reconciled one found by the 03:11 master run; on
    # 10-27 one observed transition
    trans = [
        _trans(MASTER_25, "3", "2"),
        _trans(D_2340, "2", "3"),
        _trans(D_2350, "2", "3", OTHER, at=_kst(25, 23, 31)),
        _trans(D_0010, "3", "2", at=_kst(25, 23, 58)),
        _trans(D_0300, "3", "2", OTHER),
        _trans(MASTER_26, "2", "3"),
        _trans(D_0320, "3", "2"),
        _trans(D_27_0010, "2", "3", OTHER),
    ]

    # WHEN they are split into batches
    batches = _marks(spark, trans)

    # THEN each date's marks hold, for each source found that date, the (detected_at, run_key) of
    # that source's last transition by detected_at (not by at, and not grouped by at_date)
    assert {b.day: b.marks for b in batches} == {
        date(2026, 10, 25): {"observed": _mark(D_2350), "reconciled": _mark(MASTER_25)},
        date(2026, 10, 26): {"observed": _mark(D_0320), "reconciled": _mark(MASTER_26)},
        date(2026, 10, 27): {"observed": _mark(D_27_0010)},
    }


def test_transitions_found_at_the_same_last_time_are_marked_with_the_greater_run_key(
    spark: SparkSession,
) -> None:
    # GIVEN transitions found by the 18:10 run and by two runs collected at the same 18:20, the
    # one with the greater run_key listed first
    trans = _found_in([TIE_SECOND, TIE_FIRST, D_1810])

    # WHEN they are split into batches
    batches = _marks(spark, trans)

    # THEN the date's observed mark is the 18:20 run with the greater run_key
    assert [b.marks for b in batches] == [{"observed": _mark(TIE_SECOND)}]


def test_mark_time_carries_the_utc_time_zone_and_is_the_detection_instant(
    spark: SparkSession,
) -> None:
    # GIVEN transitions found by the run at 00:10 KST on 10-26 (15:10 UTC on 10-25)
    trans = _found_in([D_0010])

    # WHEN they are split into batches
    (batch,) = _marks(spark, trans)
    at = batch.marks["observed"].collected_at

    # THEN the mark's time carries the UTC time zone and is the run's collection instant
    assert (at.utcoffset(), at) == (timedelta(0), D_0010.collected_at)


# --- read_open_sessions -----------------------------------------------------


@pytest.mark.usefixtures("session_table")
def test_only_sessions_with_a_null_ended_at_are_read_as_open(spark: SparkSession) -> None:
    # GIVEN a table holding, for CHARGER, a session closed at 18:10 and one opened at 18:30, for
    # OTHER a session still open, and for THIRD a closed session
    charger_closed = _closed(_opened(_trans(D_1800, "2", "3")), _trans(D_1810, "3", "2"))
    charger_open = _opened(_trans(D_1830, "2", "3"))
    other_open = _opened(_trans(D_1810, "2", "3", OTHER))
    third_closed = _closed(
        _opened(_trans(D_1800, "5", "3", THIRD)), _trans(D_1830, "3", "5", THIRD)
    )
    _seed(spark, [charger_closed, charger_open, other_open, third_closed])

    # WHEN the open sessions are read
    got = _rows(read_open_sessions(spark))

    # THEN only the two sessions with a NULL ended_at come out, every column as stored
    assert got == _sorted([charger_open, other_open])


# --- merge_sessions ---------------------------------------------------------


@pytest.mark.usefixtures("session_table")
def test_new_open_and_closed_sessions_are_inserted(spark: SparkSession) -> None:
    # GIVEN the empty table, a session of CHARGER still open, and a session of OTHER already closed
    still_open = _opened(_trans(D_1810, "2", "3"))
    closed = _closed(_opened(_trans(D_1800, "2", "3", OTHER)), _trans(D_1830, "3", "2", OTHER))

    # WHEN they are merged
    _merge(spark, [still_open, closed])

    # THEN the table holds exactly those two sessions, the open one with its end columns NULL
    assert _table_rows(spark) == _sorted([still_open, closed])


@pytest.mark.usefixtures("session_table")
def test_open_session_is_closed_and_keeps_its_start_columns(spark: SparkSession) -> None:
    # GIVEN a table holding a session of CHARGER opened 2 -> 3 at 18:00 and still open, and a row
    # with the same key closing it 3 -> 2 at 18:30 but carrying other start values
    stored = _opened(_trans(D_1800, "2", "3"))
    _seed(spark, [stored])
    end = _trans(D_1830, "3", "2")
    closing = {
        **_closed(stored, end),
        "start_from_status": "9",
        "start_source": "reconciled",
        "start_run_key": MASTER_25.run_key,
    }

    # WHEN the row is merged
    _merge(spark, [closing])

    # THEN the session is closed with the row's end values, and its start columns are as stored
    assert _table_rows(spark) == [_closed(stored, end)]


@pytest.mark.usefixtures("session_table")
def test_closed_session_is_left_as_it_was_when_a_row_brings_other_end_values(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding a session of CHARGER opened at 18:00 and closed 3 -> 2 at 18:10, and a
    # row with the same key closing it 3 -> 9 at 18:30 instead
    start = _trans(D_1800, "2", "3")
    stored = _closed(_opened(start), _trans(D_1810, "3", "2"))
    _seed(spark, [stored])
    other_end = _closed(_opened(start), _trans(D_1830, "3", "9"))

    # WHEN the row is merged
    _merge(spark, [other_end])

    # THEN the session keeps every column as stored
    assert _table_rows(spark) == [stored]


@pytest.mark.usefixtures("session_table")
def test_closed_session_is_not_reopened_by_an_open_row(spark: SparkSession) -> None:
    # GIVEN a table holding a session of CHARGER opened at 18:00 and closed at 18:10, and a row
    # with the same key that is still open (ended_at NULL)
    start = _trans(D_1800, "2", "3")
    stored = _closed(_opened(start), _trans(D_1810, "3", "2"))
    _seed(spark, [stored])

    # WHEN the open row is merged
    _merge(spark, [_opened(start)])

    # THEN the session stays closed, every column as stored
    assert _table_rows(spark) == [stored]


@pytest.mark.usefixtures("session_table")
def test_merging_the_same_rows_twice_leaves_the_table_as_after_the_first_merge(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding an open session of CHARGER, and rows that close it, open a session of
    # OTHER and add a closed session of THIRD, merged once
    charger_start = _trans(D_1800, "2", "3")
    _seed(spark, [_opened(charger_start)])
    rows = [
        _closed(_opened(charger_start), _trans(D_1830, "3", "2")),
        _opened(_trans(D_1810, "2", "3", OTHER)),
        _closed(_opened(_trans(D_1800, "5", "3", THIRD)), _trans(D_1810, "3", "5", THIRD)),
    ]
    _merge(spark, rows)
    after_first = _table_rows(spark)

    # WHEN the same rows are merged again
    _merge(spark, rows)

    # THEN the table has the same rows as after the first merge
    assert _table_rows(spark) == after_first
