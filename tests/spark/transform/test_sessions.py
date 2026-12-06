"""Spark tests for eonje.transform.sessions: open core.fact_session rows plus new
core.evt_transition rows -> the session rows to insert or close (sessions).

Transitions are core.evt_transition rows (schema taken from EVT_TRANSITION) and open sessions are
core.fact_session rows (schema taken from FACT_SESSION), for real chargers of the getChargerStatus
page in tests/fixtures/evcharger. A transition's at lies, by default, as far before its run's
collection as the first charger's real statUpdDt (18:04:10 KST) lies before the 18:10 KST
collection, so at and detected_at differ as they do in production.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.storage.lake.iceberg import EVT_TRANSITION, FACT_SESSION, IcebergTable
from eonje.storage.raw.paths import run_key_from_run_id
from eonje.transform.sessions import SESSION_COLUMNS, SESSION_KEY, sessions

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Order of result rows in _rows
ROW_ORDER = ("stat_id", "charger_id", "started_at")

Item = Mapping[str, str]
Row = dict[str, Any]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}


def _schema(table: IcebergTable) -> StructType:
    return StructType(
        [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in table.columns]
    )


# Rows of core.evt_transition and core.fact_session, as upsert_sessions reads them
TRANSITION_SCHEMA = _schema(EVT_TRANSITION)
SESSION_SCHEMA = _schema(FACT_SESSION)


@dataclass(frozen=True)
class Run:
    run_key: str
    source: str
    collected_at: datetime


def _run(run_id: str, source: str, collected_at: datetime) -> Run:
    return Run(run_key_from_run_id(run_id), source, collected_at)


def _delta_at(collected_at: datetime) -> Run:
    return _run(f"scheduled__{collected_at.isoformat()}", "delta", collected_at)


T0 = datetime(2026, 10, 25, 9, 0, tzinfo=UTC)  # 18:00 KST
T2 = T0 + timedelta(minutes=20)
RUN_0 = _delta_at(T0)
RUN_1 = _delta_at(T0 + timedelta(minutes=10))
RUN_2 = _delta_at(T2)
RUN_3 = _delta_at(T0 + timedelta(minutes=30))
RUN_4 = _delta_at(T0 + timedelta(minutes=40))
# Two runs collected at the same instant T2 (a delta run and a full run of the same logical time).
# The run_key decides their order: TIE_FIRST sorts before TIE_SECOND.
TIE_FIRST, TIE_SECOND = sorted(
    (RUN_2, _run(f"scheduled__full_{T2.isoformat()}", "full", T2)),
    key=lambda run: run.run_key,
)
# The daily master run (getChargerInfo), 03:11 KST on 10-26
MASTER = _run(
    "scheduled__2026-10-25T18:11:00+00:00", "full", datetime(2026, 10, 25, 18, 11, tzinfo=UTC)
)
# Around KST midnight: 23:50 KST on 10-25 and 00:40 KST on 10-26
LATE_EVENING = _delta_at(datetime(2026, 10, 25, 14, 50, tzinfo=UTC))
AFTER_MIDNIGHT = _delta_at(datetime(2026, 10, 25, 15, 40, tzinfo=UTC))


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01, statUpdDt 20261025180410
OTHER = STATUS_ITEMS[1]  # ME174027 / 01

# How far CHARGER's real statUpdDt (18:04:10 KST) lies before RUN_1's collection (18:10 KST)
REPORT_LAG = RUN_1.collected_at - datetime.strptime(CHARGER["statUpdDt"], "%Y%m%d%H%M%S").replace(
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
        "source": "reconciled" if run.source == "full" else "observed",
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


def _frame(spark: SparkSession, schema: StructType, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame([tuple(r[c] for c in schema.fieldNames()) for r in rows], schema)


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows with timestamps as UTC datetimes (collect() alone gives naive local time),
    sorted by charger and start so comparisons ignore Spark's output order."""
    times = {f.name for f in df.schema.fields if isinstance(f.dataType, TimestampType)}
    as_micros = df.select(
        *[F.unix_micros(c).alias(c) if c in times else F.col(c) for c in df.columns]
    ).orderBy(*ROW_ORDER)
    rows = []
    for collected in as_micros.collect():
        row = collected.asDict()
        for c in times:
            if row[c] is not None:
                row[c] = EPOCH + timedelta(microseconds=row[c])
        rows.append(row)
    return rows


def _pick(rows: Sequence[Row], *columns: str) -> list[tuple[Any, ...]]:
    return [tuple(r[c] for c in columns) for r in rows]


def _sessions(spark: SparkSession, opens: Sequence[Row], trans: Sequence[Row]) -> list[Row]:
    return _rows(
        sessions(_frame(spark, SESSION_SCHEMA, opens), _frame(spark, TRANSITION_SCHEMA, trans))
    )


INPUT_ORDERS = [
    pytest.param(False, id="as_listed"),
    pytest.param(True, id="reversed"),
]


# --- opening and closing ----------------------------------------------------


def test_transition_into_3_and_the_next_transition_make_one_closed_session(
    spark: SparkSession,
) -> None:
    # GIVEN no open session, and a charger going 2 -> 3 at RUN_1 and 3 -> 2 at RUN_2
    start = _trans(RUN_1, "2", "3")
    end = _trans(RUN_2, "3", "2")

    # WHEN sessions are built
    rows = _sessions(spark, [], [start, end])

    # THEN there is one closed session, from the first transition's at to the second's
    assert rows == [_closed(_opened(start), end)]


def test_transition_into_3_alone_makes_a_session_with_ended_at_and_end_columns_null(
    spark: SparkSession,
) -> None:
    # GIVEN no open session, and a charger going 2 -> 3 with no transition after it
    start = _trans(RUN_1, "2", "3")

    # WHEN sessions are built
    rows = _sessions(spark, [], [start])

    # THEN there is one open session: ended_at, end_to_status, end_source and end_run_key are NULL
    assert rows == [_opened(start)]


def test_transition_out_of_3_without_an_open_session_makes_no_session(
    spark: SparkSession,
) -> None:
    # GIVEN no open session, and a charger going 3 -> 2 (first seen while charging)
    trans = [_trans(RUN_1, "3", "2")]

    # WHEN sessions are built
    rows = _sessions(spark, [], trans)

    # THEN there is no session (its start is unknown)
    assert rows == []


def test_transitions_not_touching_3_make_no_session(spark: SparkSession) -> None:
    # GIVEN no open session, and a charger going 2 -> 9 and 9 -> 2
    trans = [_trans(RUN_1, "2", "9"), _trans(RUN_2, "9", "2")]

    # WHEN sessions are built
    rows = _sessions(spark, [], trans)

    # THEN there is no session
    assert rows == []


@pytest.mark.parametrize(
    "opens",
    [
        pytest.param([], id="no_open_session"),
        pytest.param([_opened(_trans(RUN_0, "2", "3"))], id="with_an_open_session"),
    ],
)
def test_no_transitions_give_no_sessions(spark: SparkSession, opens: list[Row]) -> None:
    # GIVEN no new transition, with or without an open session
    # WHEN sessions are built
    rows = _sessions(spark, opens, [])

    # THEN there is no session
    assert rows == []


# --- open sessions ----------------------------------------------------------


def test_open_session_closed_by_a_new_transition_keeps_its_start_values(
    spark: SparkSession,
) -> None:
    # GIVEN an open session that started 9 -> 3 at 23:44 KST on 10-25 (an earlier batch), and a
    # new transition 3 -> 2 found by the master run at 03:05 KST on 10-26
    stored = _opened(_trans(LATE_EVENING, "9", "3"))
    end = _trans(MASTER, "3", "2")

    # WHEN sessions are built
    rows = _sessions(spark, [stored], [end])

    # THEN the session is closed by the transition, and started_at, started_date,
    # start_from_status, start_source and start_run_key are as stored
    assert rows == [_closed(stored, end)]


def test_open_session_of_a_charger_without_new_transitions_is_not_in_the_result(
    spark: SparkSession,
) -> None:
    # GIVEN open sessions of CHARGER and OTHER, and a new transition 3 -> 2 of CHARGER only
    charger_open = _opened(_trans(RUN_0, "2", "3"))
    other_open = _opened(_trans(RUN_0, "2", "3", OTHER))
    end = _trans(RUN_1, "3", "2")

    # WHEN sessions are built
    rows = _sessions(spark, [charger_open, other_open], [end])

    # THEN only CHARGER's session, now closed, is in the result
    assert rows == [_closed(charger_open, end)]


@pytest.mark.parametrize(
    "closed",
    [
        pytest.param(False, id="still_open"),
        pytest.param(True, id="with_its_closing_transition"),
    ],
)
def test_open_session_whose_opening_transition_is_in_trans_again_comes_out_once(
    spark: SparkSession, closed: bool
) -> None:
    # GIVEN an open session, and new transitions holding the transition that opened it again
    # (a rerun of the batch), with or without the transition 3 -> 2 after it
    start = _trans(RUN_1, "2", "3")
    end = _trans(RUN_2, "3", "2")
    trans = [start, end] if closed else [start]

    # WHEN sessions are built
    rows = _sessions(spark, [_opened(start)], trans)

    # THEN the session comes out once: closed by the 3 -> 2 transition if there is one,
    # otherwise still open
    assert rows == [_closed(_opened(start), end) if closed else _opened(start)]


# --- ordering ---------------------------------------------------------------


def test_3_9_3_2_makes_two_sessions_split_at_9(spark: SparkSession) -> None:
    # GIVEN no open session, and a charger going 2 -> 3 -> 9 -> 3 -> 2
    trans = [
        _trans(RUN_1, "2", "3"),
        _trans(RUN_2, "3", "9"),
        _trans(RUN_3, "9", "3"),
        _trans(RUN_4, "3", "2"),
    ]

    # WHEN sessions are built
    rows = _sessions(spark, [], trans)

    # THEN there are two sessions: the first ends going to 9, the second starts from 9 and ends
    # going to 2
    at = [t["at"] for t in trans]
    assert _pick(rows, "started_at", "ended_at", "start_from_status", "end_to_status") == [
        (at[0], at[1], "2", "9"),
        (at[2], at[3], "9", "2"),
    ]


@pytest.mark.parametrize("reverse", INPUT_ORDERS)
def test_two_transitions_at_the_same_at_are_ordered_by_run_key(
    spark: SparkSession, reverse: bool
) -> None:
    # GIVEN no open session, and two transitions with the same at: 2 -> 3 found by the run whose
    # run_key sorts first, and 3 -> 2 found by the run whose run_key sorts second
    start = _trans(TIE_FIRST, "2", "3")
    end = _trans(TIE_SECOND, "3", "2")
    assert start["at"] == end["at"]

    # WHEN sessions are built, in either input order
    rows = _sessions(spark, [], [end, start] if reverse else [start, end])

    # THEN the smaller run_key comes first: its transition opens the session that the other closes
    assert _pick(rows, "start_run_key", "end_run_key") == [(TIE_FIRST.run_key, TIE_SECOND.run_key)]


def test_sessions_of_different_chargers_do_not_mix(spark: SparkSession) -> None:
    # GIVEN OTHER with an open session closed by 3 -> 5 at RUN_2, and CHARGER going 2 -> 3 at
    # RUN_1 and 3 -> 2 at RUN_3, so the two chargers' transitions interleave in time
    other_open = _opened(_trans(RUN_0, "2", "3", OTHER))
    other_end = _trans(RUN_2, "3", "5", OTHER)
    charger_start = _trans(RUN_1, "2", "3")
    charger_end = _trans(RUN_3, "3", "2")

    # WHEN sessions are built
    rows = _sessions(spark, [other_open], [charger_start, other_end, charger_end])

    # THEN each charger's session is bounded by its own transitions only
    assert rows == [
        _closed(_opened(charger_start), charger_end),
        _closed(other_open, other_end),
    ]


# --- values -----------------------------------------------------------------


def test_session_opened_from_a_null_status_has_a_null_start_from_status(
    spark: SparkSession,
) -> None:
    # GIVEN no open session, and a charger going from a blank (NULL) status to 3
    start = _trans(RUN_1, None, "3")

    # WHEN sessions are built
    rows = _sessions(spark, [], [start])

    # THEN the session's start_from_status is NULL
    assert _pick(rows, "started_at", "start_from_status") == [(start["at"], None)]


def test_reconciled_closing_transition_gives_a_reconciled_end_source_only(
    spark: SparkSession,
) -> None:
    # GIVEN no open session, a charger going 2 -> 3 in a delta run (observed), and 3 -> 2 found
    # by the master run (reconciled)
    start = _trans(RUN_1, "2", "3")
    end = _trans(MASTER, "3", "2")

    # WHEN sessions are built
    rows = _sessions(spark, [], [start, end])

    # THEN end_source is reconciled, and start_source is the opening transition's observed
    assert _pick(rows, "start_source", "end_source") == [("observed", "reconciled")]


def test_started_date_is_the_kst_date_of_started_at(spark: SparkSession) -> None:
    # GIVEN no open session, and a charger going 2 -> 3 at 00:30 KST on 10-26 (15:30 UTC on 10-25)
    start = _trans(AFTER_MIDNIGHT, "2", "3", at=datetime(2026, 10, 25, 15, 30, tzinfo=UTC))

    # WHEN sessions are built
    rows = _sessions(spark, [], [start])

    # THEN started_date is the KST date of started_at, 10-26
    assert _pick(rows, "started_date") == [(date(2026, 10, 26),)]


# --- whole ------------------------------------------------------------------


def test_result_columns_are_session_columns_in_the_fact_session_table_order(
    spark: SparkSession,
) -> None:
    # GIVEN an open session and a transition 3 -> 2 closing it
    opens = _frame(spark, SESSION_SCHEMA, [_opened(_trans(RUN_0, "2", "3"))])
    trans = _frame(spark, TRANSITION_SCHEMA, [_trans(RUN_1, "3", "2")])

    # WHEN sessions are built
    out = sessions(opens, trans)

    # THEN the columns are SESSION_COLUMNS, which match core.fact_session in name and order
    assert out.columns == list(SESSION_COLUMNS)
    assert list(SESSION_COLUMNS) == [c.name for c in FACT_SESSION.columns]


def test_result_has_no_duplicate_session_key(spark: SparkSession) -> None:
    # GIVEN a rerun: CHARGER's open session whose opening transition is in trans again, followed
    # by 3 -> 9 -> 3 -> 2, and OTHER's open session closed by a new transition
    charger_start = _trans(RUN_0, "2", "3")
    other_start = _trans(RUN_0, "2", "3", OTHER)
    opens = _frame(spark, SESSION_SCHEMA, [_opened(charger_start), _opened(other_start)])
    trans = _frame(
        spark,
        TRANSITION_SCHEMA,
        [
            charger_start,
            _trans(RUN_1, "3", "9"),
            _trans(RUN_2, "9", "3"),
            _trans(RUN_3, "3", "2"),
            _trans(RUN_1, "3", "2", OTHER),
        ],
    )

    # WHEN sessions are built
    out = sessions(opens, trans)

    # THEN the three sessions (two of CHARGER, one of OTHER) have three distinct keys
    assert (out.count(), out.select(*SESSION_KEY).distinct().count()) == (3, 3)
