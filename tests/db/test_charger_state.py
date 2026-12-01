"""DB tests for eonje.storage.postgres.charger_state: apply_states (real Postgres).

The "only a later observation replaces a state" guard lives in SQL (ON CONFLICT ... DO UPDATE ...
WHERE row comparison) and the staging table is a session temp table, so these run against real
Postgres (rolled back per test). Every timestamp is passed explicitly.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from eonje.storage.postgres.charger_state import StateRow, apply_states
from eonje.storage.postgres.db import session_scope
from eonje.storage.postgres.models import ChargerState
from eonje.storage.postgres.watermark import Watermark, advance_watermark, read_watermark

pytestmark = pytest.mark.db

TASK = "derive_transitions"
T0 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=10)
NOW = datetime(2026, 12, 1, 1, 20, tzinfo=UTC)
LATER_NOW = NOW + timedelta(minutes=10)

# One stored charger_state row: stat_id, charger_id, status_code, observed_at, run_key, updated_at.
Stored = tuple[str, str, str | None, datetime, str, datetime]

# (earlier, later) observations of one charger as (observed_at, run_key): observed_at decides first.
LATER_OBSERVATIONS = [
    pytest.param((T0, "run-a"), (T1, "run-b"), id="later_observed_at"),
    pytest.param((T0, "run-z"), (T1, "run-a"), id="later_observed_at_wins_over_smaller_run_key"),
]

# (earlier, later) run keys at the same observed_at, in byte order (run_key has collation "C").
# Run keys are path-safe [0-9A-Za-z_.-]; the last two pairs are where a linguistic collation
# (the postgres image default, en_US.utf8) orders them the other way.
LATER_RUN_KEYS = [
    pytest.param("20261201T010000", "20261201T010001", id="later_run_key"),
    pytest.param("run-B", "run-a", id="uppercase_run_key_sorts_first"),
    pytest.param("run-b", "run_a", id="hyphen_run_key_sorts_before_underscore"),
]


def _state(**overrides: object) -> StateRow:
    # stat_id, charger_id and status_code as in tests/fixtures/evcharger/real_status_page.json
    base = StateRow(
        stat_id="ME174013", charger_id="01", status_code="2", observed_at=T0, run_key="run-a"
    )
    return base._replace(**overrides)


def _stored(state: StateRow, updated_at: datetime) -> Stored:
    return (*state, updated_at)


def _apply(factory: sessionmaker[Session], rows: Iterable[StateRow], *, now: datetime) -> int:
    with session_scope(factory) as session:
        return apply_states(session, rows, now=now)


def _rows(factory: sessionmaker[Session]) -> list[Stored]:
    with factory() as session:
        result = session.execute(
            select(
                ChargerState.stat_id,
                ChargerState.charger_id,
                ChargerState.status_code,
                ChargerState.observed_at,
                ChargerState.run_key,
                ChargerState.updated_at,
            ).order_by(ChargerState.stat_id, ChargerState.charger_id)
        )
        return [
            (r.stat_id, r.charger_id, r.status_code, r.observed_at, r.run_key, r.updated_at)
            for r in result
        ]


def _watermark(factory: sessionmaker[Session]) -> Watermark | None:
    with factory() as session:
        return read_watermark(session, TASK)


# --- chargers not in charger_state -------------------------------------------


def test_new_chargers_are_inserted_and_the_inserted_count_is_returned(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN an empty charger_state and the states of three chargers never seen before
    states = [
        _state(stat_id="ME174013", charger_id="01", status_code="2"),
        _state(stat_id="ME174039", charger_id="01", status_code="5"),
        _state(stat_id="ME174050", charger_id="02", status_code="2"),
    ]

    # WHEN they are applied
    n = _apply(session_factory, states, now=NOW)

    # THEN all three are counted and stored as given, stamped with now
    assert n == 3
    assert _rows(session_factory) == [_stored(s, NOW) for s in states]


def test_state_with_null_status_code_is_inserted(session_factory: sessionmaker[Session]) -> None:
    # GIVEN a new charger whose observation carried no status code
    state = _state(status_code=None)

    # WHEN it is applied
    n = _apply(session_factory, [state], now=NOW)

    # THEN it is counted and stored with status_code NULL
    assert n == 1
    assert _rows(session_factory) == [_stored(state, NOW)]


def test_empty_input_returns_zero(session_factory: sessionmaker[Session]) -> None:
    # GIVEN an empty charger_state
    # WHEN no states are applied
    n = _apply(session_factory, [], now=NOW)

    # THEN nothing is counted and nothing is stored
    assert n == 0
    assert _rows(session_factory) == []


# --- chargers already in charger_state: observed_at decides -------------------


@pytest.mark.parametrize(("earlier", "later"), LATER_OBSERVATIONS)
def test_later_observation_replaces_every_column_of_the_stored_state(
    session_factory: sessionmaker[Session],
    earlier: tuple[datetime, str],
    later: tuple[datetime, str],
) -> None:
    # GIVEN a charger stored at the earlier observation
    assert earlier < later
    _apply(
        session_factory,
        [_state(status_code="2", observed_at=earlier[0], run_key=earlier[1])],
        now=NOW,
    )

    # WHEN the later observation of the same charger is applied at a later now
    newer = _state(status_code="3", observed_at=later[0], run_key=later[1])
    n = _apply(session_factory, [newer], now=LATER_NOW)

    # THEN it is counted, and status_code, observed_at, run_key and updated_at all take new values
    assert n == 1
    assert _rows(session_factory) == [_stored(newer, LATER_NOW)]


@pytest.mark.parametrize(("earlier", "later"), LATER_OBSERVATIONS)
def test_earlier_observation_is_ignored_and_not_counted(
    session_factory: sessionmaker[Session],
    earlier: tuple[datetime, str],
    later: tuple[datetime, str],
) -> None:
    # GIVEN a charger stored at the later observation
    assert earlier < later
    current = _state(status_code="2", observed_at=later[0], run_key=later[1])
    _apply(session_factory, [current], now=NOW)

    # WHEN a batch with that charger's earlier observation and one new charger is applied
    stale = _state(status_code="3", observed_at=earlier[0], run_key=earlier[1])
    new = _state(stat_id="ME174027", observed_at=earlier[0], run_key=earlier[1])
    n = _apply(session_factory, [stale, new], now=LATER_NOW)

    # THEN only the new charger is counted, and the stored state keeps the later observation
    assert n == 1
    assert _rows(session_factory) == [_stored(current, NOW), _stored(new, LATER_NOW)]


# --- same observed_at: run_key decides ----------------------------------------


@pytest.mark.parametrize(("earlier_key", "later_key"), LATER_RUN_KEYS)
def test_same_observed_at_with_a_later_run_key_replaces_the_stored_state(
    session_factory: sessionmaker[Session], earlier_key: str, later_key: str
) -> None:
    # GIVEN a charger stored with the earlier run key
    assert earlier_key < later_key
    _apply(session_factory, [_state(status_code="2", run_key=earlier_key)], now=NOW)

    # WHEN an observation at the same observed_at with the later run key is applied
    newer = _state(status_code="3", run_key=later_key)
    n = _apply(session_factory, [newer], now=LATER_NOW)

    # THEN it is counted and replaces the stored state
    assert n == 1
    assert _rows(session_factory) == [_stored(newer, LATER_NOW)]


@pytest.mark.parametrize(("earlier_key", "later_key"), LATER_RUN_KEYS)
def test_same_observed_at_with_an_earlier_run_key_is_ignored(
    session_factory: sessionmaker[Session], earlier_key: str, later_key: str
) -> None:
    # GIVEN a charger stored with the later run key
    assert earlier_key < later_key
    current = _state(status_code="2", run_key=later_key)
    _apply(session_factory, [current], now=NOW)

    # WHEN an observation at the same observed_at with the earlier run key is applied
    n = _apply(session_factory, [_state(status_code="3", run_key=earlier_key)], now=LATER_NOW)

    # THEN it is not counted and the stored state is untouched
    assert n == 0
    assert _rows(session_factory) == [_stored(current, NOW)]


# --- reruns -------------------------------------------------------------------


def test_reapplying_identical_states_returns_zero_and_keeps_updated_at(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN states applied once
    states = [_state(), _state(stat_id="ME174027", status_code=None)]
    _apply(session_factory, states, now=NOW)
    first = _rows(session_factory)

    # WHEN the identical states are applied again later (a rerun of the same run)
    n = _apply(session_factory, states, now=LATER_NOW)

    # THEN nothing is counted and the stored rows, updated_at included, are as after the first call
    assert n == 0
    assert _rows(session_factory) == first


def test_second_call_in_one_transaction_does_not_reapply_the_first_calls_states(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN one transaction that applied one charger's state, then cleared charger_state
    # (a stale staged row is only visible once its charger is gone from charger_state)
    first = _state(stat_id="ME174013")
    second = _state(stat_id="ME174027")
    with session_scope(session_factory) as session:
        apply_states(session, [first], now=NOW)
        session.execute(delete(ChargerState))

        # WHEN another charger's state is applied in the same transaction
        n = apply_states(session, [second], now=NOW)

    # THEN only the second call's state is counted and stored
    assert n == 1
    assert _rows(session_factory) == [_stored(second, NOW)]


# --- naive datetimes ----------------------------------------------------------


@pytest.mark.parametrize("field", ["now", "observed_at"])
def test_naive_time_is_rejected_and_nothing_is_written(
    session_factory: sessionmaker[Session], field: str
) -> None:
    # GIVEN a new charger's state and a call where one time has no timezone
    naive = datetime(2026, 12, 1, 10, 0)
    state = _state(observed_at=naive) if field == "observed_at" else _state()
    now = naive if field == "now" else NOW

    # WHEN it is applied THEN ValueError names the naive field
    with pytest.raises(ValueError, match=f"^{field} must be timezone-aware"):
        _apply(session_factory, [state], now=now)

    # AND nothing was stored
    assert _rows(session_factory) == []


# --- one transaction with the watermark ---------------------------------------


def test_rollback_reverts_states_and_watermark_written_in_the_same_session(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN a committed state for one charger and a committed watermark
    committed = _state(observed_at=T0, run_key="run-a")
    _apply(session_factory, [committed], now=NOW)
    with session_scope(session_factory) as session:
        advance_watermark(session, TASK, Watermark(T0, "run-a"), now=NOW)

    # WHEN one session updates that charger, adds another, advances the watermark, then fails
    updates = [
        _state(status_code="3", observed_at=T1, run_key="run-b"),
        _state(stat_id="ME174027", observed_at=T1, run_key="run-b"),
    ]
    with (
        pytest.raises(RuntimeError, match="task failed"),
        session_scope(session_factory) as session,
    ):
        applied = apply_states(session, updates, now=LATER_NOW)
        advance_watermark(session, TASK, Watermark(T1, "run-b"), now=LATER_NOW)
        raise RuntimeError("task failed")

    # THEN the failed session had applied both states before it was rolled back
    assert applied == 2

    # AND charger_state and the watermark are both back to their committed values
    assert _rows(session_factory) == [_stored(committed, NOW)]
    assert _watermark(session_factory) == Watermark(T0, "run-a")
