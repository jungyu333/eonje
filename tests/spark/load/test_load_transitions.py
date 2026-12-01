"""Spark tests for eonje.load.transitions.derive_transitions: the stg.obs_status rows inside the
ranges are compared with charger_state one KST date at a time, oldest first. A changed status goes
into core.evt_transition (reconciled when a master run found it), a charger's first observation
only sets its state, and each date's transitions are merged before commit gets that date's new
state with the last run of each source seen that date; the next date is compared with the state
that commit applied. A failed commit propagates and leaves the merged transitions, and running the
same input again adds no transition rows.

Observation rows are stg.obs_status rows (schema taken from OBS_STATUS) of real chargers of the
getChargerStatus page in tests/fixtures/evcharger, with the status overridden where a test needs a
change. core.evt_transition is created empty with create_table_sql in the throwaway `lake` catalog
of tests/spark/conftest.py and dropped when the test ends. read_state and commit are a fake
charger_state (ChargerState): read_state returns the rows it holds as a DataFrame, and commit
applies the new state as apply_states does, records the rows and marks of every call, and returns
how many rows it inserted or replaced.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql.types import DateType, StringType, StructField, StructType, TimestampType

from eonje.load.transitions import DayResult, derive_transitions
from eonje.storage.lake.iceberg import EVT_TRANSITION, OBS_STATUS, create_table_sql
from eonje.storage.lake.spark import CATALOG
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.charger_state import StateRow
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import partition_date, run_key_from_run_id
from eonje.timeutil import KST

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"

Item = Mapping[str, str]
Row = dict[str, Any]
Commit = Callable[[Iterator[StateRow], Mapping[str, Watermark]], int]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}
# Rows of stg.obs_status, as derive_transitions reads them
OBS_SCHEMA = StructType(
    [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in OBS_STATUS.columns]
)
# ops.charger_state as read_state returns it, restated here on purpose
STATE_SCHEMA = StructType(
    [
        StructField("stat_id", StringType(), nullable=False),
        StructField("charger_id", StringType(), nullable=False),
        StructField("status_code", StringType()),
        StructField("observed_at", TimestampType(), nullable=False),
        StructField("run_key", StringType(), nullable=False),
    ]
)
# The core.evt_transition columns that tell which change of which charger, found in which run
CHANGE_COLUMNS = ("stat_id", "charger_id", "run_key", "from_status", "to_status")


@dataclass(frozen=True)
class Run:
    run_key: str
    source: str
    collected_at: datetime


def _scheduled(day: int, hour: int, minute: int, source: str) -> Run:
    """The scheduled run collected at hour:minute KST on 2026-10-`day`; its run_id carries the UTC
    time, as Airflow's does."""
    at = datetime(2026, 10, day, hour, minute, tzinfo=KST).astimezone(UTC)
    return Run(run_key_from_run_id(f"scheduled__{at.isoformat()}"), source, at)


def _delta(day: int, hour: int, minute: int) -> Run:
    return _scheduled(day, hour, minute, "delta")


def _master(day: int) -> Run:
    """The daily master run (getChargerInfo) at 03:11 KST."""
    return _scheduled(day, 3, 11, "full")


def _mark(run: Run) -> Watermark:
    return Watermark(run.collected_at, run.run_key)


DAY_1, DAY_2, DAY_3 = date(2026, 10, 25), date(2026, 10, 26), date(2026, 10, 27)
# DAY_1: the master run, and delta runs in the evening (the fixture's statUpdDt is around 18:04)
MASTER_1 = _master(25)
D1_1800 = _delta(25, 18, 0)
D1_1810 = _delta(25, 18, 10)
D1_1820 = _delta(25, 18, 20)
D1_2350 = _delta(25, 23, 50)
# DAY_2: delta runs from just after KST midnight (the same UTC date as D1_2350), with the master
# run between the 03:00 and 03:20 delta runs
D2_0010 = _delta(26, 0, 10)
D2_0300 = _delta(26, 3, 0)
MASTER_2 = _master(26)
D2_0320 = _delta(26, 3, 20)
# DAY_3: one delta run
D3_0010 = _delta(27, 0, 10)


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01, stat "2", statUpdDt 2026-10-25 18:04:10 KST
OTHER = STATUS_ITEMS[1]  # ME174027 / 01, stat "2", statUpdDt 2026-10-25 18:04:22 KST


def _api_time(text: str) -> datetime | None:
    """An API time (yyyyMMddHHmmss, KST) as stg.obs_status holds it; blank is NULL."""
    if not text.strip():
        return None
    return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=KST)


def _obs(run: Run, item: Item = CHARGER, **overrides: Any) -> Row:
    """The stg.obs_status row of the real charger `item` observed in `run`, columns overridden."""
    row: Row = {
        "stat_id": item["statId"],
        "charger_id": item["chgerId"],
        "run_key": run.run_key,
        "observed_at": run.collected_at,
        "observed_date": partition_date(run.collected_at),
        "source": run.source,
        "status_code": item["stat"] or None,
        "stat_upd_dt": _api_time(item["statUpdDt"]),
        "last_ts": _api_time(item["lastTsdt"]),
        "last_te": _api_time(item["lastTedt"]),
        "now_ts": _api_time(item["nowTsdt"]),
    }
    unknown = set(overrides) - set(row)
    if unknown:
        raise KeyError(f"not a stg.obs_status column: {sorted(unknown)}")
    row.update(overrides)
    return row


def _seen(runs: Sequence[Run], items: Sequence[Item] = (CHARGER, OTHER)) -> list[Row]:
    """The observations of every item in every run, with their real status."""
    return [_obs(run, item) for run in runs for item in items]


def _known(run: Run, status_code: str | None, item: Item = CHARGER) -> StateRow:
    """The charger_state row of `item`, last seen with `status_code` in `run`."""
    return StateRow(item["statId"], item["chgerId"], status_code, run.collected_at, run.run_key)


def _change(run: Run, from_status: str, to_status: str, item: Item = CHARGER) -> tuple[str, ...]:
    """The CHANGE_COLUMNS of the transition of `item` from `from_status` to `to_status` found in
    `run`."""
    return (item["statId"], item["chgerId"], run.run_key, from_status, to_status)


def _upto(*runs: Run) -> list[ObsRange]:
    """One range per given run: its source, no after mark, up to and including the run."""
    return [ObsRange(run.source, after=None, upto=_mark(run)) for run in runs]


@dataclass(frozen=True)
class CommitCall:
    """What one commit call was given."""

    rows: list[StateRow]
    marks: dict[str, Watermark]


class ChargerState:
    """ops.charger_state in memory, with the read_state (read) and commit (commit) that
    derive_transitions takes.

    read returns the rows held at the time of the call. commit applies the new state as
    apply_states does: a charger not held yet is inserted, a held one is replaced only by a later
    (observed_at, run_key). It records what it was given in `calls` and returns how many rows it
    inserted or replaced.
    """

    def __init__(self, spark: SparkSession, rows: Iterable[StateRow] = ()) -> None:
        self._spark = spark
        self._rows = {(r.stat_id, r.charger_id): r for r in rows}
        self.calls: list[CommitCall] = []

    def read(self) -> DataFrame:
        return self._spark.createDataFrame([tuple(r) for r in self._rows.values()], STATE_SCHEMA)

    def commit(self, rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
        received = list(rows)
        self.calls.append(CommitCall(received, dict(marks)))
        applied = 0
        for row in received:
            key = (row.stat_id, row.charger_id)
            held = self._rows.get(key)
            if held is None or (held.observed_at, held.run_key) < (row.observed_at, row.run_key):
                self._rows[key] = row
                applied += 1
        return applied

    def held(self) -> list[StateRow]:
        """The rows held now, sorted by charger."""
        return sorted(self._rows.values(), key=lambda r: (r.stat_id, r.charger_id))


class CommitFailed(Exception):
    """The Postgres transaction of a commit failed."""


def _failing(error: Exception) -> Commit:
    """A commit that takes the new state and then fails with `error`, applying nothing."""

    def commit(rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
        list(rows)
        raise error

    return commit


@pytest.fixture(autouse=True)
def _transition_table(spark: SparkSession) -> Iterator[None]:
    """core.evt_transition, created empty with create_table_sql and dropped when the test ends."""
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{EVT_TRANSITION.namespace}")
    spark.sql(create_table_sql(EVT_TRANSITION))
    yield
    spark.sql(f"DROP TABLE IF EXISTS {EVT_TRANSITION.full_name}")


def _obs_df(spark: SparkSession, rows: Sequence[Row]) -> DataFrame:
    return spark.createDataFrame(
        [tuple(r[c] for c in OBS_SCHEMA.fieldNames()) for r in rows], OBS_SCHEMA
    )


def _derive(
    spark: SparkSession,
    obs: Sequence[Row],
    ranges: Sequence[ObsRange],
    state: ChargerState,
    commit: Commit | None = None,
) -> list[DayResult]:
    """derive_transitions over `obs`, reading `state` and committing to it unless another commit
    is given."""
    return derive_transitions(
        spark,
        _obs_df(spark, obs),
        ranges,
        read_state=state.read,
        commit=state.commit if commit is None else commit,
    )


def _stored(spark: SparkSession, columns: Sequence[str] = CHANGE_COLUMNS) -> list[tuple[Any, ...]]:
    """The given columns of every row in core.evt_transition, sorted."""
    rows = spark.table(EVT_TRANSITION.full_name).select(*columns).collect()
    return sorted(tuple(r) for r in rows)


def _stored_count(spark: SparkSession) -> int:
    return spark.table(EVT_TRANSITION.full_name).count()


# --- transitions and state --------------------------------------------------


def test_observations_whose_status_changed_are_inserted_into_evt_transition(
    spark: SparkSession,
) -> None:
    # GIVEN two chargers known as "2" at 18:00 KST: one observed as "3" at 18:10 and "2" again at
    # 18:20, the other observed as "2" in both runs with its real statUpdDt (a heartbeat)
    state = ChargerState(spark, [_known(D1_1800, "2"), _known(D1_1800, "2", OTHER)])
    obs = [
        _obs(D1_1810, status_code="3"),
        _obs(D1_1820, status_code="2"),
        _obs(D1_1810, OTHER, status_code="2"),
        _obs(D1_1820, OTHER, status_code="2"),
    ]

    # WHEN transitions are derived up to the 18:20 run
    _derive(spark, obs, _upto(D1_1820), state)

    # THEN core.evt_transition holds the two changes, and nothing for the heartbeat
    assert _stored(spark) == sorted([_change(D1_1810, "2", "3"), _change(D1_1820, "3", "2")])


def test_first_observation_of_a_charger_sets_its_state_without_a_transition(
    spark: SparkSession,
) -> None:
    # GIVEN a charger not in charger_state, observed once as "2" at 18:10 KST
    state = ChargerState(spark)
    obs = [_obs(D1_1810, status_code="2")]

    # WHEN transitions are derived up to that run
    _derive(spark, obs, _upto(D1_1810), state)

    # THEN no transition is stored, and charger_state holds the charger as "2" seen at 18:10
    assert _stored(spark) == []
    assert state.held() == [_known(D1_1810, "2")]


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        pytest.param(MASTER_2, "reconciled", id="full"),
        pytest.param(D2_0300, "observed", id="delta"),
    ],
)
def test_transition_found_by_a_master_observation_is_reconciled_and_otherwise_observed(
    spark: SparkSession, run: Run, expected: str
) -> None:
    # GIVEN a charger known as "2" at 00:10 KST, and a change to "3" observed in the 03:11 master
    # run or in the 03:00 delta run
    state = ChargerState(spark, [_known(D2_0010, "2")])
    obs = [_obs(run, status_code="3")]

    # WHEN transitions are derived up to that run
    _derive(spark, obs, _upto(run), state)

    # THEN the stored transition is reconciled when the master run found it, observed otherwise
    assert _stored(spark, ("run_key", "source")) == [(run.run_key, expected)]


def test_observations_outside_the_ranges_make_neither_transitions_nor_state(
    spark: SparkSession,
) -> None:
    # GIVEN a delta range after the 18:00 run up to the 18:10 run, and no full range; a charger
    # not in charger_state observed as "5" at 18:00 (at the after mark), "2" at 18:10 and "3" at
    # 18:20 (past the upto mark); another charger observed only in the 03:11 master run and at
    # 18:20
    state = ChargerState(spark)
    ranges = [ObsRange("delta", after=_mark(D1_1800), upto=_mark(D1_1810))]
    obs = [
        _obs(D1_1800, status_code="5"),
        _obs(D1_1810, status_code="2"),
        _obs(D1_1820, status_code="3"),
        _obs(MASTER_1, OTHER, status_code="2"),
        _obs(D1_1820, OTHER, status_code="5"),
    ]

    # WHEN transitions are derived
    _derive(spark, obs, ranges, state)

    # THEN no transition is stored, and charger_state holds only the first charger, as the 18:10
    # observation set it
    assert _stored(spark) == []
    assert state.held() == [_known(D1_1810, "2")]


# --- date batches -----------------------------------------------------------


def test_there_is_one_day_result_per_kst_date_oldest_first(spark: SparkSession) -> None:
    # GIVEN two chargers observed in runs on three KST dates (DAY_1 23:50 and DAY_2 00:10 share a
    # UTC date), listed newest first
    state = ChargerState(spark)
    obs = _seen([D1_1800, D1_1810, D1_2350, D2_0010, D2_0300, D3_0010])[::-1]

    # WHEN transitions are derived up to the last run
    results = _derive(spark, obs, _upto(D3_0010), state)

    # THEN there is one result per KST date, oldest first
    assert [r.day for r in results] == [DAY_1, DAY_2, DAY_3]


def test_commit_is_called_once_per_kst_date_in_date_order(spark: SparkSession) -> None:
    # GIVEN two chargers observed in runs on three KST dates (DAY_1 23:50 and DAY_2 00:10 share a
    # UTC date), listed newest first
    state = ChargerState(spark)
    obs = _seen([D1_1800, D1_1810, D1_2350, D2_0010, D2_0300, D3_0010])[::-1]

    # WHEN transitions are derived up to the last run
    _derive(spark, obs, _upto(D3_0010), state)

    # THEN commit is called three times, each with the new state of one date, oldest date first
    dates = [{partition_date(r.observed_at) for r in call.rows} for call in state.calls]
    assert dates == [{DAY_1}, {DAY_2}, {DAY_3}]


def test_commit_marks_are_the_last_run_of_each_source_observed_on_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN delta runs only on DAY_1 (18:00 to 23:50 KST), and on DAY_2 delta runs from 00:10 to
    # 03:20 KST with the 03:11 master run between them
    state = ChargerState(spark)
    obs = _seen([D1_1800, D1_1810, D1_2350, D2_0010, D2_0300, MASTER_2, D2_0320])

    # WHEN transitions are derived up to the last delta run and the master run
    _derive(spark, obs, _upto(D2_0320, MASTER_2), state)

    # THEN DAY_1's commit gets only a delta mark, at its last delta run; DAY_2's gets its last
    # delta run and the master run (which is not the date's last run)
    assert [call.marks for call in state.calls] == [
        {"delta": _mark(D1_2350)},
        {"delta": _mark(D2_0320), "full": _mark(MASTER_2)},
    ]


def test_second_date_is_compared_with_the_state_the_first_dates_commit_applied(
    spark: SparkSession,
) -> None:
    # GIVEN a charger not in charger_state, observed as "2" at 23:50 KST on DAY_1 and as "3" at
    # 00:10 KST on DAY_2
    state = ChargerState(spark)
    obs = [_obs(D1_2350, status_code="2"), _obs(D2_0010, status_code="3")]

    # WHEN transitions are derived up to the 00:10 run
    _derive(spark, obs, _upto(D2_0010), state)

    # THEN the change across KST midnight is a transition from the state DAY_1 committed
    assert _stored(spark) == [_change(D2_0010, "2", "3")]


def test_commit_is_called_after_its_dates_transitions_are_in_the_table(
    spark: SparkSession,
) -> None:
    # GIVEN a charger known as "2" at 18:00 KST on DAY_1, observed as "3" at 18:10 on DAY_1 and
    # as "5" at 00:10 on DAY_2, and a commit that reads core.evt_transition when it is called
    state = ChargerState(spark, [_known(D1_1800, "2")])
    obs = [_obs(D1_1810, status_code="3"), _obs(D2_0010, status_code="5")]
    seen: list[list[tuple[Any, ...]]] = []

    def commit(rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
        seen.append(_stored(spark))
        return state.commit(rows, marks)

    # WHEN transitions are derived up to the 00:10 run
    _derive(spark, obs, _upto(D2_0010), state, commit=commit)

    # THEN each commit already saw its own date's transition in the table
    assert seen == [
        [_change(D1_1810, "2", "3")],
        sorted([_change(D1_1810, "2", "3"), _change(D2_0010, "3", "5")]),
    ]


# --- failure and rerun ------------------------------------------------------


def test_failed_commit_propagates_and_leaves_the_dates_transitions_in_the_table(
    spark: SparkSession,
) -> None:
    # GIVEN a charger known as "2" at 18:00 KST, observed as "3" at 18:10, and a commit that fails
    state = ChargerState(spark, [_known(D1_1800, "2")])
    obs = [_obs(D1_1810, status_code="3")]
    failure = CommitFailed("charger_state transaction failed")

    # WHEN transitions are derived, the commit error propagates
    with pytest.raises(CommitFailed) as caught:
        _derive(spark, obs, _upto(D1_1810), state, commit=_failing(failure))

    # THEN it is the commit's own error, and the date's transition is in the table
    assert caught.value is failure
    assert _stored(spark) == [_change(D1_1810, "2", "3")]


def test_rerunning_the_same_input_after_a_failed_commit_keeps_the_transition_row_count(
    spark: SparkSession,
) -> None:
    # GIVEN a charger known as "2" at 18:00 KST, observed as "3" at 18:10 and "5" at 18:20, whose
    # two transitions were merged by a run whose commit failed, so charger_state is unchanged
    state = ChargerState(spark, [_known(D1_1800, "2")])
    obs = [_obs(D1_1810, status_code="3"), _obs(D1_1820, status_code="5")]
    ranges = _upto(D1_1820)
    with pytest.raises(CommitFailed):
        _derive(spark, obs, ranges, state, commit=_failing(CommitFailed()))
    before = _stored_count(spark)

    # WHEN the same input is derived again with a commit that succeeds
    _derive(spark, obs, ranges, state)

    # THEN the table has as many transition rows as before
    assert _stored_count(spark) == before


# --- nothing to do ----------------------------------------------------------

NOTHING_PENDING = [
    pytest.param([], _upto(D1_1810), id="no_observations"),
    pytest.param(_seen([D1_1800, D1_1810]), [], id="no_ranges"),
    pytest.param(
        _seen([D1_1800, D1_1810]),
        [ObsRange("delta", after=_mark(D1_1810), upto=_mark(D1_1810))],
        id="all_at_or_before_the_after_mark",
    ),
]


@pytest.mark.parametrize(("obs", "ranges"), NOTHING_PENDING)
def test_nothing_to_process_gives_an_empty_list_and_never_calls_commit(
    spark: SparkSession, obs: list[Row], ranges: list[ObsRange]
) -> None:
    # GIVEN a charger in charger_state, and no observation inside the ranges
    state = ChargerState(spark, [_known(D1_1800, "2")])

    # WHEN transitions are derived
    results = _derive(spark, obs, ranges, state)

    # THEN there are no results, and commit is never called
    assert results == []
    assert state.calls == []


# --- day results ------------------------------------------------------------


@pytest.mark.parametrize(
    "already_merged",
    [
        pytest.param(False, id="into_an_empty_table"),
        pytest.param(True, id="already_in_the_table"),
    ],
)
def test_day_result_transitions_is_the_number_of_transition_rows_passed_for_that_date(
    spark: SparkSession, already_merged: bool
) -> None:
    # GIVEN two chargers known as "2" at 18:00 KST: on DAY_1 one changes twice and the other
    # once, on DAY_2 the first changes once; the table is empty, or already holds those
    # transitions, merged by an earlier run from the same charger_state
    initial = [_known(D1_1800, "2"), _known(D1_1800, "2", OTHER)]
    obs = [
        _obs(D1_1810, status_code="3"),
        _obs(D1_1820, status_code="2"),
        _obs(D1_1810, OTHER, status_code="5"),
        _obs(D2_0010, status_code="3"),
    ]
    ranges = _upto(D2_0010)
    if already_merged:
        _derive(spark, obs, ranges, ChargerState(spark, initial))

    # WHEN transitions are derived from that charger_state
    results = _derive(spark, obs, ranges, ChargerState(spark, initial))

    # THEN DAY_1 counts its three transitions and DAY_2 its one, whether inserted or ignored
    assert [(r.day, r.transitions) for r in results] == [(DAY_1, 3), (DAY_2, 1)]


def test_day_result_states_is_the_value_commit_returned_for_that_date(
    spark: SparkSession,
) -> None:
    # GIVEN two chargers observed on DAY_1 and on DAY_2, and a commit that applies the state but
    # returns 7 for the first call and 11 for the second
    state = ChargerState(spark)
    obs = _seen([D1_1810, D2_0010])
    returned = iter([7, 11])

    def commit(rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
        state.commit(rows, marks)
        return next(returned)

    # WHEN transitions are derived up to the DAY_2 run
    results = _derive(spark, obs, _upto(D2_0010), state, commit=commit)

    # THEN each date's states is what commit returned for it
    assert [(r.day, r.states) for r in results] == [(DAY_1, 7), (DAY_2, 11)]
