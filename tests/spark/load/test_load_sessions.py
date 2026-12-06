"""Spark tests for eonje.load.sessions.upsert_sessions: the core.evt_transition rows inside the
ranges become core.fact_session rows one detected date (the KST date of detected_at) at a time,
oldest first. A transition into 3 opens a session and the charger's next transition closes it,
also when that transition comes in a later date's batch. Each date's sessions are merged before
advance gets that date's marks (the last (detected_at, run_key) of each source found that date). A
failing advance propagates and leaves the merged sessions, and running the same input again leaves
the table as it was.

Transition rows are core.evt_transition rows (schema taken from EVT_TRANSITION) of real chargers of
the getChargerStatus page in tests/fixtures/evcharger. They are handed to upsert_sessions as a
DataFrame, so core.evt_transition itself is not created. A delta run finds observed transitions and
the daily master run finds reconciled ones. A transition's at lies, by default, as far before its
run's collection (detected_at) as the first charger's real statUpdDt (18:04:10 KST) lies before
the 18:10 KST collection, so at and detected_at differ as they do in production.

Session rows are core.fact_session rows (schema taken from FACT_SESSION). core.fact_session is
created empty with create_table_sql in the throwaway `lake` catalog of tests/spark/conftest.py and
dropped when the test ends. Rows already in it are put there with a plain append, so the setup does
not go through the function under test. advance is a fake (RecordingAdvance) that records the marks
of every call.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.load.sessions import DayResult, upsert_sessions
from eonje.storage.lake.iceberg import EVT_TRANSITION, FACT_SESSION, IcebergTable, create_table_sql
from eonje.storage.lake.spark import CATALOG
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import run_key_from_run_id
from eonje.timeutil import KST

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Key of core.fact_session, restated from design.md; orders rows in comparisons
SESSION_KEY = ("stat_id", "charger_id", "started_at")

Item = Mapping[str, str]
Row = dict[str, Any]
Advance = Callable[[Mapping[str, Watermark]], None]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}


def _schema(table: IcebergTable) -> StructType:
    return StructType(
        [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in table.columns]
    )


# Rows of core.evt_transition and core.fact_session, as the session load reads them
TRANSITION_SCHEMA = _schema(EVT_TRANSITION)
SESSION_SCHEMA = _schema(FACT_SESSION)


@dataclass(frozen=True)
class Run:
    """A collection run, with the source of the transitions found in it."""

    run_key: str
    collected_at: datetime
    source: str  # observed (delta run) | reconciled (master run)


def _kst(day: int, hour: int, minute: int) -> datetime:
    """A KST time on 2026-10-`day`."""
    return datetime(2026, 10, day, hour, minute, tzinfo=KST)


def _run(kst: datetime, source: str) -> Run:
    """The scheduled run collected at `kst`; its run_id carries the UTC time, as Airflow's does."""
    at = kst.astimezone(UTC)
    return Run(run_key_from_run_id(f"scheduled__{at.isoformat()}"), at, source)


def _delta(kst: datetime) -> Run:
    return _run(kst, "observed")


def _master(kst: datetime) -> Run:
    return _run(kst, "reconciled")


def _mark(run: Run) -> Watermark:
    return Watermark(run.collected_at, run.run_key)


DAY_25, DAY_26, DAY_27 = date(2026, 10, 25), date(2026, 10, 26), date(2026, 10, 27)
# Delta runs in the evening of 10-25
D_1800 = _delta(_kst(25, 18, 0))
D_1810 = _delta(_kst(25, 18, 10))
D_1820 = _delta(_kst(25, 18, 20))
D_1830 = _delta(_kst(25, 18, 30))
# Delta runs around KST midnight: 23:40 and 23:50 on 10-25 and 00:10 on 10-26 share a UTC date
D_2340 = _delta(_kst(25, 23, 40))
D_2350 = _delta(_kst(25, 23, 50))
D_0010 = _delta(_kst(26, 0, 10))
# Delta runs around the daily master run (getChargerInfo) at 03:11 KST on 10-26
D_0300 = _delta(_kst(26, 3, 0))
MASTER_26 = _master(_kst(26, 3, 11))
D_0320 = _delta(_kst(26, 3, 20))
D_0330 = _delta(_kst(26, 3, 30))
# A delta run on 10-27, whose UTC date is 10-26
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


def _upto(*runs: Run) -> list[ObsRange]:
    """One range per given run: its source, no after mark, up to and including the run."""
    return [ObsRange(run.source, after=None, upto=_mark(run)) for run in runs]


def _kst_date(mark: Watermark) -> date:
    """The KST date of a mark's time."""
    return mark.collected_at.astimezone(KST).date()


class RecordingAdvance:
    """The advance that upsert_sessions takes: records the marks of every call, in call order."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Watermark]] = []

    def __call__(self, marks: Mapping[str, Watermark]) -> None:
        self.calls.append(dict(marks))


class AdvanceFailed(Exception):
    """The watermark write of an advance failed."""


def _failing(error: Exception) -> Advance:
    """An advance that fails with `error`."""

    def advance(marks: Mapping[str, Watermark]) -> None:
        raise error

    return advance


@pytest.fixture(autouse=True)
def _session_table(spark: SparkSession) -> Iterator[None]:
    """core.fact_session, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{FACT_SESSION.namespace}")
    spark.sql(create_table_sql(FACT_SESSION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {FACT_SESSION.full_name}")


def _frame(spark: SparkSession, schema: StructType, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame([tuple(r[c] for c in schema.fieldNames()) for r in rows], schema)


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
    """Put session rows into core.fact_session with a plain append, not through upsert_sessions."""
    _frame(spark, SESSION_SCHEMA, rows).writeTo(FACT_SESSION.full_name).append()


def _upsert(
    spark: SparkSession, trans: Sequence[Row], ranges: Sequence[ObsRange], advance: Advance
) -> list[DayResult]:
    """upsert_sessions over the transitions `trans`."""
    return upsert_sessions(spark, _frame(spark, TRANSITION_SCHEMA, trans), ranges, advance=advance)


# CHARGER entering 3 at the 23:50 KST run on 10-25 and leaving it at the 00:10 run on 10-26 (the
# same UTC date), then entering 3 again, found by the 00:10 run on 10-27 but reported at 23:58 on
# 10-26 (so its at_date is 10-26); listed newest first
THREE_DATES = [
    _trans(D_27_0010, "2", "3", at=_kst(26, 23, 58)),
    _trans(D_0010, "3", "2"),
    _trans(D_2350, "2", "3"),
]

# One date, the evening of 10-25. CHARGER's session opened at the 18:00 KST run is already in the
# table; after that run CHARGER leaves 3 at 18:10 and enters it again at 18:20, and OTHER enters 3
# at 18:10 and leaves it at 18:30. The range is after the 18:00 run up to the 18:30 run.
CHARGER_IN_1800 = _trans(D_1800, "2", "3")
CHARGER_OUT_1810 = _trans(D_1810, "3", "2")
CHARGER_IN_1820 = _trans(D_1820, "2", "3")
OTHER_IN_1810 = _trans(D_1810, "2", "3", OTHER)
OTHER_OUT_1830 = _trans(D_1830, "3", "9", OTHER)
EVENING = [CHARGER_IN_1800, CHARGER_OUT_1810, CHARGER_IN_1820, OTHER_IN_1810, OTHER_OUT_1830]
EVENING_RANGES = [ObsRange("observed", after=_mark(D_1800), upto=_mark(D_1830))]


# --- sessions in the table --------------------------------------------------


def test_transitions_into_and_out_of_3_are_stored_as_a_closed_session(
    spark: SparkSession,
) -> None:
    # GIVEN a charger entering 3 from 2 at the 18:10 KST run and leaving it to 9 at the 18:30 run
    start = _trans(D_1810, "2", "3")
    end = _trans(D_1830, "3", "9")

    # WHEN sessions are upserted up to the 18:30 run
    _upsert(spark, [start, end], _upto(D_1830), RecordingAdvance())

    # THEN core.fact_session holds that one session, closed by the 18:30 transition
    assert _table_rows(spark) == [_closed(_opened(start), end)]


def test_transition_into_3_alone_is_stored_as_an_open_session(spark: SparkSession) -> None:
    # GIVEN a charger entering 3 from 2 at the 18:10 KST run, and no transition of it after that
    start = _trans(D_1810, "2", "3")

    # WHEN sessions are upserted up to the 18:30 run
    _upsert(spark, [start], _upto(D_1830), RecordingAdvance())

    # THEN core.fact_session holds that one session, open: ended_at and the other end columns NULL
    assert _table_rows(spark) == [_opened(start)]


def test_session_opened_by_the_first_dates_batch_is_closed_by_the_second_dates_transition(
    spark: SparkSession,
) -> None:
    # GIVEN a charger entering 3 at the 23:50 KST run on 10-25 and leaving it at the 00:10 run on
    # 10-26 (the same UTC date)
    start = _trans(D_2350, "2", "3")
    end = _trans(D_0010, "3", "2")

    # WHEN sessions are upserted up to the 00:10 run
    _upsert(spark, [start, end], _upto(D_0010), RecordingAdvance())

    # THEN the table holds one session, opened on 10-25 and closed by the 10-26 transition
    assert _table_rows(spark) == [_closed(_opened(start), end)]


def test_transitions_outside_the_ranges_make_no_session(spark: SparkSession) -> None:
    # GIVEN an observed range after the 03:00 KST run up to the 03:20 run on 10-26, and no
    # reconciled range; CHARGER entering 3 at 03:00 (at the after mark) and leaving it at 03:20,
    # OTHER entering 3 at 03:20 and leaving it at 03:30 (past the upto mark), and THIRD entering 3
    # in the 03:11 master run (inside the observed range's times)
    ranges = [ObsRange("observed", after=_mark(D_0300), upto=_mark(D_0320))]
    other_in = _trans(D_0320, "2", "3", OTHER)
    trans = [
        _trans(D_0300, "2", "3"),
        _trans(D_0320, "3", "2"),
        other_in,
        _trans(D_0330, "3", "2", OTHER),
        _trans(MASTER_26, "2", "3", THIRD),
    ]

    # WHEN sessions are upserted
    _upsert(spark, trans, ranges, RecordingAdvance())

    # THEN only OTHER's session is stored, still open: CHARGER's 03:00 entry and OTHER's 03:30
    # exit lie outside the range, and THIRD's reconciled entry has no range
    assert _table_rows(spark) == [_opened(other_in)]


def test_transition_out_of_3_without_an_open_session_leaves_the_table_as_it_was(
    spark: SparkSession,
) -> None:
    # GIVEN a table holding CHARGER's session from 18:00 to 18:10 KST and OTHER's session open
    # since 18:10, made from transitions up to the 18:10 run; and after that run only THIRD,
    # first observed while charging, leaving 3 at 18:30
    charger_in, charger_out = _trans(D_1800, "2", "3"), _trans(D_1810, "3", "2")
    other_in = _trans(D_1810, "2", "3", OTHER)
    stored = [_closed(_opened(charger_in), charger_out), _opened(other_in)]
    _seed(spark, stored)
    trans = [charger_in, charger_out, other_in, _trans(D_1830, "3", "2", THIRD)]
    ranges = [ObsRange("observed", after=_mark(D_1810), upto=_mark(D_1830))]

    # WHEN sessions are upserted
    _upsert(spark, trans, ranges, RecordingAdvance())

    # THEN the table holds the same rows as before
    assert _table_rows(spark) == _sorted(stored)


# --- date batches -----------------------------------------------------------


def test_there_is_one_day_result_per_detected_date_oldest_first(spark: SparkSession) -> None:
    # GIVEN transitions found on three KST dates, the last one reported the day before it was
    # found, listed newest first (THREE_DATES)
    trans = THREE_DATES

    # WHEN sessions are upserted up to the 10-27 run
    results = _upsert(spark, trans, _upto(D_27_0010), RecordingAdvance())

    # THEN there is one result per KST date the transitions were found on, oldest first
    assert [r.day for r in results] == [DAY_25, DAY_26, DAY_27]


def test_advance_is_called_once_per_detected_date_in_date_order(spark: SparkSession) -> None:
    # GIVEN transitions found on three KST dates, the last one reported the day before it was
    # found, listed newest first (THREE_DATES)
    advance = RecordingAdvance()

    # WHEN sessions are upserted up to the 10-27 run
    _upsert(spark, THREE_DATES, _upto(D_27_0010), advance)

    # THEN advance is called three times, each with the marks of one date, oldest date first
    assert [{_kst_date(w) for w in marks.values()} for marks in advance.calls] == [
        {DAY_25},
        {DAY_26},
        {DAY_27},
    ]


def test_advance_marks_are_the_last_transition_of_each_source_found_on_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN on 10-25 CHARGER entering 3 at the 23:40 KST run and OTHER entering 3 at the 23:50
    # run but reported earlier (23:31), and no reconciled transition; on 10-26 CHARGER leaving 3
    # at the 03:00 run, OTHER leaving it in the 03:11 master run, and CHARGER entering 3 again at
    # the 03:20 run
    trans = [
        _trans(D_2340, "2", "3"),
        _trans(D_2350, "2", "3", OTHER, at=_kst(25, 23, 31)),
        _trans(D_0300, "3", "2"),
        _trans(MASTER_26, "3", "2", OTHER),
        _trans(D_0320, "2", "3"),
    ]
    advance = RecordingAdvance()

    # WHEN sessions are upserted up to the 03:20 run and the master run
    _upsert(spark, trans, _upto(D_0320, MASTER_26), advance)

    # THEN 10-25's advance gets only an observed mark, the 23:50 run (last found, not last
    # reported); 10-26's gets the 03:20 run and the master run (which is not the date's last run)
    assert advance.calls == [
        {"observed": _mark(D_2350)},
        {"observed": _mark(D_0320), "reconciled": _mark(MASTER_26)},
    ]


def test_advance_is_called_after_its_dates_sessions_are_in_the_table(
    spark: SparkSession,
) -> None:
    # GIVEN CHARGER entering 3 at the 23:50 KST run on 10-25; at the 00:10 run on 10-26 CHARGER
    # leaving 3 and OTHER entering it; and an advance that reads core.fact_session when called
    charger_in = _trans(D_2350, "2", "3")
    charger_out = _trans(D_0010, "3", "2")
    other_in = _trans(D_0010, "2", "3", OTHER)
    seen: list[list[Row]] = []

    def advance(marks: Mapping[str, Watermark]) -> None:
        seen.append(_table_rows(spark))

    # WHEN sessions are upserted up to the 00:10 run
    _upsert(spark, [charger_in, charger_out, other_in], _upto(D_0010), advance)

    # THEN each advance already saw its own date's sessions: after 10-25 CHARGER's session open,
    # after 10-26 that session closed and OTHER's session open
    assert seen == [
        [_opened(charger_in)],
        _sorted([_closed(_opened(charger_in), charger_out), _opened(other_in)]),
    ]


# --- failure and rerun ------------------------------------------------------


def test_failed_advance_propagates_and_leaves_the_dates_sessions_in_the_table(
    spark: SparkSession,
) -> None:
    # GIVEN the table holding CHARGER's session opened at 18:00 KST, the EVENING transitions, and
    # an advance that fails
    _seed(spark, [_opened(CHARGER_IN_1800)])
    failure = AdvanceFailed("transform_watermark write failed")

    # WHEN sessions are upserted, the advance error propagates
    with pytest.raises(AdvanceFailed) as caught:
        _upsert(spark, EVENING, EVENING_RANGES, _failing(failure))

    # THEN it is the advance's own error, and the table holds the date's sessions: CHARGER's
    # 18:00 session closed at 18:10, CHARGER's session open since 18:20, and OTHER's session
    # from 18:10 to 18:30
    assert caught.value is failure
    assert _table_rows(spark) == _sorted(
        [
            _closed(_opened(CHARGER_IN_1800), CHARGER_OUT_1810),
            _opened(CHARGER_IN_1820),
            _closed(_opened(OTHER_IN_1810), OTHER_OUT_1830),
        ]
    )


def test_rerunning_the_same_input_after_a_failed_advance_leaves_the_table_as_it_was(
    spark: SparkSession,
) -> None:
    # GIVEN the table holding CHARGER's session opened at 18:00 KST, and the EVENING sessions
    # merged by a run whose advance failed
    _seed(spark, [_opened(CHARGER_IN_1800)])
    with pytest.raises(AdvanceFailed):
        _upsert(spark, EVENING, EVENING_RANGES, _failing(AdvanceFailed()))
    before = _table_rows(spark)

    # WHEN the same input is upserted again with an advance that succeeds
    _upsert(spark, EVENING, EVENING_RANGES, RecordingAdvance())

    # THEN the table holds the same rows as before, as many and with the same values
    assert _table_rows(spark) == before


# --- nothing to do ----------------------------------------------------------

NOTHING_NEW = [
    pytest.param([], _upto(D_1810), id="no_transitions"),
    pytest.param([CHARGER_IN_1800, CHARGER_OUT_1810], [], id="no_ranges"),
    pytest.param(
        [CHARGER_IN_1800, CHARGER_OUT_1810],
        [ObsRange("observed", after=_mark(D_1810), upto=_mark(D_1810))],
        id="all_at_or_before_the_after_mark",
    ),
]


@pytest.mark.parametrize(("trans", "ranges"), NOTHING_NEW)
def test_nothing_to_process_gives_an_empty_list_and_never_calls_advance(
    spark: SparkSession, trans: list[Row], ranges: list[ObsRange]
) -> None:
    # GIVEN no transition inside the ranges
    advance = RecordingAdvance()

    # WHEN sessions are upserted
    results = _upsert(spark, trans, ranges, advance)

    # THEN there are no results, and advance is never called
    assert results == []
    assert advance.calls == []


# --- day results ------------------------------------------------------------


def test_day_result_sessions_is_the_number_of_session_rows_passed_for_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN on 10-25 CHARGER entering and leaving 3, and OTHER and THIRD entering it; at the
    # 00:10 KST run on 10-26 OTHER leaving 3 and CHARGER entering it again, while THIRD stays in 3
    trans = [
        _trans(D_1800, "2", "3"),
        _trans(D_1810, "3", "2"),
        _trans(D_1810, "2", "3", OTHER),
        _trans(D_1820, "2", "3", THIRD),
        _trans(D_0010, "3", "2", OTHER),
        _trans(D_0010, "2", "3"),
    ]

    # WHEN sessions are upserted up to the 00:10 run
    results = _upsert(spark, trans, _upto(D_0010), RecordingAdvance())

    # THEN 10-25 counts its three sessions (one closed, two open), and 10-26 two: OTHER's session
    # closed (an update, not an insert) and CHARGER's new one, but not THIRD's, still open
    assert [(r.day, r.sessions) for r in results] == [(DAY_25, 3), (DAY_26, 2)]
