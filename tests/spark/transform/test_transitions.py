"""Spark tests for eonje.transform.transitions: stg.obs_status rows plus charger_state -> the
observations newer than the state with their previous state (steps), the transition rows
(transitions), and the next state per charger (next_state).

Observation rows are stg.obs_status rows (schema taken from OBS_STATUS) for real chargers of the
getChargerStatus page in tests/fixtures/evcharger, with their real status and time fields. Their
statUpdDt values are around 2026-10-25 18:04 KST, so the runs below are placed at 18:00 KST,
18:10 KST, ... to put the real statUpdDt between the state and the next collection.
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

from eonje.storage.lake.iceberg import EVT_TRANSITION, OBS_STATUS, IcebergTable
from eonje.storage.raw.paths import run_key_from_run_id
from eonje.transform.transitions import (
    STATE_COLUMNS,
    TRANSITION_COLUMNS,
    next_state,
    steps,
    transitions,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Order of result rows in _rows; each output has some of these columns
ROW_ORDER = ("stat_id", "charger_id", "observed_at", "detected_at", "run_key")

Item = Mapping[str, str]
Row = dict[str, Any]

_SPARK_TYPES = {"STRING": StringType(), "TIMESTAMP": TimestampType(), "DATE": DateType()}


def _schema(table: IcebergTable) -> StructType:
    return StructType(
        [StructField(c.name, _SPARK_TYPES[c.type], c.nullable) for c in table.columns]
    )


# Rows of stg.obs_status, as derive_transitions reads them
OBS_SCHEMA = _schema(OBS_STATUS)
# ops.charger_state as derive_transitions reads it, restated here on purpose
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


def _delta_at(collected_at: datetime) -> Run:
    return _run(f"scheduled__{collected_at.isoformat()}", "delta", collected_at)


T0 = datetime(2026, 10, 25, 9, 0, tzinfo=UTC)  # 18:00 KST
T1 = T0 + timedelta(minutes=10)
T2 = T0 + timedelta(minutes=20)
T3 = T0 + timedelta(minutes=30)
T4 = T0 + timedelta(minutes=40)
RUN_0 = _delta_at(T0)
RUN_1 = _delta_at(T1)
RUN_2 = _delta_at(T2)
RUN_3 = _delta_at(T3)
RUN_4 = _delta_at(T4)
# Two runs collected at the same instant T2 (a delta run and a full run of the same logical time).
# The run_key decides their order: TIE_FIRST sorts before TIE_SECOND.
TIE_FIRST, TIE_SECOND = sorted(
    (RUN_2, _run(f"scheduled__full_{T2.isoformat()}", "full", T2)),
    key=lambda run: run.run_key,
)
# The daily master run (getChargerInfo), 03:11 KST the next day
MASTER = _run(
    "scheduled__2026-10-25T18:11:00+00:00", "full", datetime(2026, 10, 25, 18, 11, tzinfo=UTC)
)
# Around KST midnight: 23:50 KST on 10-25 and 00:10 KST on 10-26
LATE_EVENING = _delta_at(datetime(2026, 10, 25, 14, 50, tzinfo=UTC))
AFTER_MIDNIGHT = _delta_at(datetime(2026, 10, 25, 15, 10, tzinfo=UTC))


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_status_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


STATUS_ITEMS = _load_items()
CHARGER = STATUS_ITEMS[0]  # ME174013 / 01, stat "2", statUpdDt 20261025180410
OTHER = STATUS_ITEMS[1]  # ME174027 / 01
THIRD = STATUS_ITEMS[2]  # ME174039 / 01


def _api_time(text: str) -> datetime | None:
    """An API time (yyyyMMddHHmmss, KST) as stg.obs_status holds it; blank is NULL."""
    if not text.strip():
        return None
    return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=KST)


REAL_STAT_UPD_DT = _api_time(CHARGER["statUpdDt"])  # 2026-10-25 18:04:10 KST, between T0 and T1


def _obs(run: Run, item: Item = CHARGER, **overrides: Any) -> Row:
    """The stg.obs_status row of the real charger `item` observed in `run`, columns overridden."""
    row: Row = {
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
    unknown = set(overrides) - set(row)
    if unknown:
        raise KeyError(f"not a stg.obs_status column: {sorted(unknown)}")
    row.update(overrides)
    return row


def _known(run: Run, status_code: str | None, item: Item = CHARGER) -> Row:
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


def _obs_df(spark: SparkSession, *rows: Row) -> DataFrame:
    return _frame(spark, OBS_SCHEMA, rows)


def _state_df(spark: SparkSession, *rows: Row) -> DataFrame:
    return _frame(spark, STATE_SCHEMA, rows)


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows with timestamps as UTC datetimes (collect() alone gives naive local time),
    sorted by charger and time so comparisons ignore Spark's output order."""
    times = {f.name for f in df.schema.fields if isinstance(f.dataType, TimestampType)}
    as_micros = df.select(
        *[F.unix_micros(c).alias(c) if c in times else F.col(c) for c in df.columns]
    ).orderBy(*[c for c in ROW_ORDER if c in df.columns])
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


def _steps(spark: SparkSession, state: Sequence[Row], obs: Sequence[Row]) -> list[Row]:
    return _rows(steps(_obs_df(spark, *obs), _state_df(spark, *state)))


def _derive(spark: SparkSession, state: Sequence[Row], obs: Sequence[Row]) -> list[Row]:
    return _rows(transitions(steps(_obs_df(spark, *obs), _state_df(spark, *state))))


def _next(spark: SparkSession, state: Sequence[Row], obs: Sequence[Row]) -> list[Row]:
    return _rows(next_state(steps(_obs_df(spark, *obs), _state_df(spark, *state))))


INPUT_ORDERS = [
    pytest.param(False, id="as_listed"),
    pytest.param(True, id="reversed"),
]


# --- steps ------------------------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [
        pytest.param([], id="empty_state"),
        pytest.param([_known(RUN_2, "5", OTHER)], id="state_of_another_charger_only"),
    ],
)
def test_charger_without_state_keeps_every_observation_and_only_the_first_has_no_prev(
    spark: SparkSession, state: list[Row]
) -> None:
    # GIVEN a charger with no state, observed in three runs
    obs = [
        _obs(RUN_1, status_code="2"),
        _obs(RUN_2, status_code="3"),
        _obs(RUN_3, status_code="3"),
    ]

    # WHEN the observations are stepped against the state
    rows = _steps(spark, state, obs)

    # THEN all three are kept, and only the first has no previous state
    assert _pick(rows, "run_key", "has_prev") == [
        (RUN_1.run_key, False),
        (RUN_2.run_key, True),
        (RUN_3.run_key, True),
    ]


def test_observation_collected_before_the_state_is_dropped(spark: SparkSession) -> None:
    # GIVEN a state set at RUN_2, and observations from RUN_1 (earlier) and RUN_3 (later)
    state = [_known(RUN_2, "2")]
    obs = [_obs(RUN_1, status_code="3"), _obs(RUN_3, status_code="5")]

    # WHEN the observations are stepped against the state
    rows = _steps(spark, state, obs)

    # THEN only the later observation remains
    assert _pick(rows, "run_key") == [(RUN_3.run_key,)]


SAME_TIME_AS_STATE = [
    pytest.param(TIE_FIRST, TIE_SECOND, [TIE_SECOND.run_key], id="larger_run_key_is_kept"),
    pytest.param(TIE_SECOND, TIE_FIRST, [], id="smaller_run_key_is_dropped"),
    pytest.param(TIE_FIRST, TIE_FIRST, [], id="same_observation_is_dropped"),
]


@pytest.mark.parametrize(("state_run", "obs_run", "expected"), SAME_TIME_AS_STATE)
def test_observation_at_the_state_time_is_kept_only_with_a_larger_run_key(
    spark: SparkSession, state_run: Run, obs_run: Run, expected: list[str]
) -> None:
    # GIVEN a state and an observation with the same collected_at (T2)
    state = [_known(state_run, "2")]
    obs = [_obs(obs_run, status_code="2")]

    # WHEN the observation is stepped against the state
    rows = _steps(spark, state, obs)

    # THEN it is kept only when its run_key sorts after the state's run_key
    assert [r["run_key"] for r in rows] == expected


@pytest.mark.parametrize("reverse", INPUT_ORDERS)
def test_first_prev_comes_from_the_state_and_the_rest_from_the_observation_before(
    spark: SparkSession, reverse: bool
) -> None:
    # GIVEN a state "2" set at RUN_0, and observations 3, 5, 2 at RUN_1, RUN_2, RUN_3
    state = [_known(RUN_0, "2")]
    obs = [
        _obs(RUN_1, status_code="3"),
        _obs(RUN_2, status_code="5"),
        _obs(RUN_3, status_code="2"),
    ]

    # WHEN the observations are stepped against the state, in either input order
    rows = _steps(spark, state, obs[::-1] if reverse else obs)

    # THEN the first one's previous state is the state, and each later one's is the observation
    # just before it
    assert _pick(rows, "run_key", "has_prev", "prev_status", "prev_at") == [
        (RUN_1.run_key, True, "2", T0),
        (RUN_2.run_key, True, "3", T1),
        (RUN_3.run_key, True, "5", T2),
    ]


@pytest.mark.parametrize("reverse", INPUT_ORDERS)
def test_two_observations_at_the_same_collected_at_are_ordered_by_run_key(
    spark: SparkSession, reverse: bool
) -> None:
    # GIVEN a state "2" set at RUN_1, and two observations collected at the same T2
    state = [_known(RUN_1, "2")]
    obs = [_obs(TIE_FIRST, status_code="3"), _obs(TIE_SECOND, status_code="5")]

    # WHEN the observations are stepped against the state, in either input order
    rows = _steps(spark, state, obs[::-1] if reverse else obs)

    # THEN the smaller run_key comes first: it follows the state, and the larger follows it
    assert _pick(rows, "run_key", "prev_status", "prev_at") == [
        (TIE_FIRST.run_key, "2", T1),
        (TIE_SECOND.run_key, "3", T2),
    ]


# --- transitions ------------------------------------------------------------


def test_only_observations_whose_status_differs_from_the_previous_become_transitions(
    spark: SparkSession,
) -> None:
    # GIVEN a state "2", then observations 2, 3, 3, 2
    state = [_known(RUN_0, "2")]
    obs = [
        _obs(RUN_1, status_code="2"),
        _obs(RUN_2, status_code="3"),
        _obs(RUN_3, status_code="3"),
        _obs(RUN_4, status_code="2"),
    ]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN only the two changes are transitions
    assert _pick(rows, "run_key", "from_status", "to_status") == [
        (RUN_2.run_key, "2", "3"),
        (RUN_4.run_key, "3", "2"),
    ]


@pytest.mark.parametrize("status", [pytest.param("2", id="code"), pytest.param(None, id="null")])
def test_same_status_as_before_is_no_transition_even_with_a_newer_stat_upd_dt(
    spark: SparkSession, status: str | None
) -> None:
    # GIVEN a state, and a heartbeat: the same status with a stat_upd_dt after the state
    state = [_known(RUN_0, status)]
    obs = [_obs(RUN_1, status_code=status, stat_upd_dt=T0 + timedelta(minutes=5))]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN there is no transition
    assert rows == []


def test_first_observation_of_a_charger_without_state_is_no_transition(
    spark: SparkSession,
) -> None:
    # GIVEN a charger with no state, observed once with status "3"
    obs = [_obs(RUN_1, status_code="3")]

    # WHEN transitions are derived
    rows = _derive(spark, [], obs)

    # THEN there is no transition (there is nothing to compare with)
    assert rows == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(None, "2", id="null_to_value"),
        pytest.param("2", None, id="value_to_null"),
    ],
)
def test_change_between_null_and_a_value_is_a_transition(
    spark: SparkSession, before: str | None, after: str | None
) -> None:
    # GIVEN a state and an observation, one of them with a NULL status
    state = [_known(RUN_0, before)]
    obs = [_obs(RUN_1, status_code=after)]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN the change is a transition
    assert _pick(rows, "from_status", "to_status") == [(before, after)]


@pytest.mark.parametrize("code", ["7", "99"])
def test_unknown_status_code_is_a_transition_like_any_other(spark: SparkSession, code: str) -> None:
    # GIVEN a state "2" and an observation with a code the code tables do not know
    state = [_known(RUN_0, "2")]
    obs = [_obs(RUN_1, status_code=code)]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN it is a transition to that code, kept as is
    assert _pick(rows, "from_status", "to_status") == [("2", code)]


REPORTED_TIMES = [
    pytest.param(REAL_STAT_UPD_DT, id="between_the_state_and_collection"),
    pytest.param(T1, id="equal_to_collection"),
]


@pytest.mark.parametrize("stat_upd_dt", REPORTED_TIMES)
def test_at_is_stat_upd_dt_when_after_the_previous_observation_and_not_after_collection(
    spark: SparkSession, stat_upd_dt: datetime
) -> None:
    # GIVEN a state "2" seen at T0 (18:00 KST), and a change to "3" collected at T1 (18:10 KST)
    # whose stat_upd_dt is after T0 and not after T1
    state = [_known(RUN_0, "2")]
    obs = [_obs(RUN_1, status_code="3", stat_upd_dt=stat_upd_dt)]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN at is the stat_upd_dt
    assert _pick(rows, "at") == [(stat_upd_dt,)]


UNUSABLE_STAT_UPD_DT = [
    pytest.param(T0 - timedelta(minutes=5), id="before_the_previous_observation"),
    pytest.param(T0, id="equal_to_the_previous_observation"),
    pytest.param(T1 + timedelta(seconds=1), id="after_collection"),
    pytest.param(None, id="null"),
]


@pytest.mark.parametrize("stat_upd_dt", UNUSABLE_STAT_UPD_DT)
def test_at_is_the_collection_time_when_stat_upd_dt_is_not_between_previous_and_collection(
    spark: SparkSession, stat_upd_dt: datetime | None
) -> None:
    # GIVEN a state "2" seen at T0, and a change to "3" collected at T1 whose stat_upd_dt is not
    # after T0, after T1, or NULL
    state = [_known(RUN_0, "2")]
    obs = [_obs(RUN_1, status_code="3", stat_upd_dt=stat_upd_dt)]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN at is the collection time
    assert _pick(rows, "at") == [(T1,)]


AFTER_AN_UNCHANGED_OBSERVATION = [
    pytest.param(
        T1 + timedelta(minutes=3),
        T1 + timedelta(minutes=3),
        id="after_the_previous_observation",
    ),
    pytest.param(
        T0 + timedelta(minutes=3),
        T2,
        id="after_the_state_but_before_the_previous_observation",
    ),
]


@pytest.mark.parametrize(("stat_upd_dt", "expected"), AFTER_AN_UNCHANGED_OBSERVATION)
def test_at_compares_stat_upd_dt_with_the_observation_just_before_not_the_state(
    spark: SparkSession, stat_upd_dt: datetime, expected: datetime
) -> None:
    # GIVEN a state "2" seen at T0, the same "2" observed at T1, and a change to "3" at T2
    state = [_known(RUN_0, "2")]
    obs = [
        _obs(RUN_1, status_code="2"),
        _obs(RUN_2, status_code="3", stat_upd_dt=stat_upd_dt),
    ]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN stat_upd_dt is used only when it is after T1, the observation just before the change
    assert _pick(rows, "at") == [(expected,)]


AT_DATES = [
    pytest.param(
        datetime(2026, 10, 25, 14, 59, 59, tzinfo=UTC), date(2026, 10, 25), id="kst_23_59_59"
    ),
    pytest.param(datetime(2026, 10, 25, 15, 0, tzinfo=UTC), date(2026, 10, 26), id="kst_00_00"),
    pytest.param(None, date(2026, 10, 26), id="collection_time_kst_00_10"),
]


@pytest.mark.parametrize(("stat_upd_dt", "expected"), AT_DATES)
def test_at_date_is_the_kst_date_of_at(
    spark: SparkSession, stat_upd_dt: datetime | None, expected: date
) -> None:
    # GIVEN a state seen at 23:50 KST on 10-25, and a change collected at 00:10 KST on 10-26
    # whose stat_upd_dt is just before or at KST midnight, or NULL
    state = [_known(LATE_EVENING, "2")]
    obs = [_obs(AFTER_MIDNIGHT, status_code="3", stat_upd_dt=stat_upd_dt)]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN at_date is the KST calendar date of at (UTC 15:00 onward is the next day)
    assert _pick(rows, "at_date") == [(expected,)]


def test_detected_at_is_the_collection_time(spark: SparkSession) -> None:
    # GIVEN a change collected at T1 (18:10 KST) whose real stat_upd_dt is 18:04:10 KST
    state = [_known(RUN_0, "2")]
    obs = [_obs(RUN_1, status_code="3")]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN at is the stat_upd_dt, but detected_at is the collection time
    assert _pick(rows, "at", "detected_at") == [(REAL_STAT_UPD_DT, T1)]


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        pytest.param(RUN_1, "observed", id="delta"),
        pytest.param(MASTER, "reconciled", id="full"),
    ],
)
def test_transition_from_a_full_observation_is_reconciled_and_otherwise_observed(
    spark: SparkSession, run: Run, expected: str
) -> None:
    # GIVEN a state "2", and a change to "3" observed in a delta run or a full (master) run
    state = [_known(RUN_0, "2")]
    obs = [_obs(run, status_code="3")]

    # WHEN transitions are derived
    rows = _derive(spark, state, obs)

    # THEN the transition's source is reconciled for the full run and observed for the delta run
    assert _pick(rows, "source") == [(expected,)]


def test_transition_columns_are_transition_columns_in_the_evt_transition_table_order(
    spark: SparkSession,
) -> None:
    # GIVEN a state "2" and a change to "3"
    state = _state_df(spark, _known(RUN_0, "2"))
    obs = _obs_df(spark, _obs(RUN_1, status_code="3"))

    # WHEN transitions are derived
    out = transitions(steps(obs, state))

    # THEN the columns are TRANSITION_COLUMNS, which match core.evt_transition in name and order
    assert out.columns == list(TRANSITION_COLUMNS)
    assert list(TRANSITION_COLUMNS) == [c.name for c in EVT_TRANSITION.columns]


# --- next_state -------------------------------------------------------------


def test_next_state_is_the_latest_observation_of_each_charger(spark: SparkSession) -> None:
    # GIVEN a charger with a state, observed at T1 and twice at T2 (two runs), and a charger
    # without a state, observed at T1 and T3
    state = [_known(RUN_0, "2")]
    obs = [
        _obs(RUN_1, status_code="3"),
        _obs(TIE_SECOND, status_code="2"),
        _obs(TIE_FIRST, status_code="5"),
        _obs(RUN_1, OTHER, status_code="5"),
        _obs(RUN_3, OTHER, status_code="2"),
    ]

    # WHEN the next state is picked
    rows = _next(spark, state, obs)

    # THEN each charger has one row: its latest observation, the larger run_key on a tie
    assert rows == [_known(TIE_SECOND, "2"), _known(RUN_3, "2", OTHER)]


def test_unchanged_status_still_moves_the_state_to_the_latest_observation(
    spark: SparkSession,
) -> None:
    # GIVEN a state "2" seen at T0, and the same "2" observed at T1
    state = [_known(RUN_0, "2")]
    obs = [_obs(RUN_1, status_code="2")]

    # WHEN the next state is picked
    rows = _next(spark, state, obs)

    # THEN the state keeps "2" but is now the T1 observation
    assert rows == [_known(RUN_1, "2")]


def test_charger_with_no_remaining_observation_is_not_in_the_next_state(
    spark: SparkSession,
) -> None:
    # GIVEN three chargers with a state: one observed after its state, one observed only before
    # its state, and one not observed at all
    state = [
        _known(RUN_0, "2"),
        _known(RUN_3, "2", OTHER),
        _known(RUN_3, "5", THIRD),
    ]
    obs = [
        _obs(RUN_1, status_code="3"),
        _obs(RUN_1, OTHER, status_code="3"),
    ]

    # WHEN the next state is picked
    rows = _next(spark, state, obs)

    # THEN only the charger with a newer observation is in it
    assert rows == [_known(RUN_1, "3")]


def test_next_state_columns_are_state_columns(spark: SparkSession) -> None:
    # GIVEN a state "2" and a newer observation
    state = _state_df(spark, _known(RUN_0, "2"))
    obs = _obs_df(spark, _obs(RUN_1, status_code="3"))

    # WHEN the next state is picked
    out = next_state(steps(obs, state))

    # THEN the columns are STATE_COLUMNS
    assert out.columns == list(STATE_COLUMNS)


# --- whole ------------------------------------------------------------------


def test_no_observations_give_no_steps_no_transitions_and_no_state(spark: SparkSession) -> None:
    # GIVEN a state and no observations
    state = _state_df(spark, _known(RUN_0, "2"))
    obs = _obs_df(spark)

    # WHEN the empty observations are stepped, and transitions and the next state are derived
    stepped = steps(obs, state)
    counts = (stepped.count(), transitions(stepped).count(), next_state(stepped).count())

    # THEN every result is empty
    assert counts == (0, 0, 0)


def _upsert(state: DataFrame, new: DataFrame) -> DataFrame:
    """charger_state after the update: new rows replace their charger's row, the rest stay.

    Checkpointed so the next run reads it without the lineage of the observations, as it reads
    charger_state back from Postgres.
    """
    keys = ["stat_id", "charger_id"]
    return state.join(new, keys, "left_anti").unionByName(new).localCheckpoint()


def test_applying_the_same_observations_to_the_new_state_gives_nothing(
    spark: SparkSession,
) -> None:
    # GIVEN observations of a charger with a state (two of them at the same time), a charger
    # without a state, and a charger observed only before its state, applied once: the
    # transitions are derived and charger_state is updated with the next state
    state = _state_df(
        spark,
        _known(RUN_0, "2"),
        _known(RUN_3, "2", THIRD),
    )
    obs = _obs_df(
        spark,
        _obs(RUN_1, status_code="3"),
        _obs(TIE_FIRST, status_code="2"),
        _obs(TIE_SECOND, status_code="5"),
        _obs(RUN_1, OTHER, status_code="5"),
        _obs(RUN_3, OTHER, status_code="2"),
        _obs(RUN_1, THIRD, status_code="3"),
    )
    stepped = steps(obs, state)
    assert transitions(stepped).count() > 0  # the first application does find transitions
    new_state = _upsert(state, next_state(stepped))

    # WHEN the same observations are applied to the new state
    again = steps(obs, new_state)
    counts = (again.count(), transitions(again).count())

    # THEN no observation remains and there is no transition
    assert counts == (0, 0)
