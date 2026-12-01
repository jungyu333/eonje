"""DB tests for eonje.cli.jobs.derive_transitions: pending_ranges and commit_day (real Postgres).

pending_ranges bounds each kind of observation by two watermarks: dedupe_load_obs:<dataset> (what
observation loading finished, the upper bound) and derive_transitions:<dataset> (what this job
finished, the lower bound). commit_day writes charger_state and the derive_transitions watermarks
in the caller's transaction. Both run against real Postgres, rolled back per test.

Task names are written out as literals, so a renamed watermark fails here. commit_day stamps
updated_at with the wall clock, so no test asserts an updated_at value commit_day wrote; updated_at
is only compared before and after to show that a row was left untouched.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from eonje.cli.jobs.derive_transitions import commit_day, pending_ranges
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.charger_state import StateRow
from eonje.storage.postgres.db import session_scope
from eonje.storage.postgres.models import ChargerState, TransformWatermark
from eonje.storage.postgres.watermark import Watermark, advance_watermark, read_watermark

pytestmark = pytest.mark.db

OBS_STATUS = "dedupe_load_obs:charger_status"
OBS_INFO = "dedupe_load_obs:charger_info"
DERIVE_STATUS = "derive_transitions:charger_status"
DERIVE_INFO = "derive_transitions:charger_info"

T0 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=10)
T2 = T0 + timedelta(minutes=20)
NOW = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)

# One stored charger_state row: stat_id, charger_id, status_code, observed_at, run_key, updated_at.
Stored = tuple[str, str, str | None, datetime, str, datetime]

# (behind, ahead) by Watermark's own ordering: collected_at first, then run_key.
BEHIND_AHEAD = [
    pytest.param(Watermark(T0, "run-a"), Watermark(T1, "run-b"), id="earlier_collected_at"),
    pytest.param(
        Watermark(T0, "run-z"),
        Watermark(T1, "run-a"),
        id="earlier_collected_at_with_a_larger_run_key",
    ),
    pytest.param(
        Watermark(T0, "run-a"),
        Watermark(T0, "run-b"),
        id="same_collected_at_with_an_earlier_run_key",
    ),
]


def _state(**overrides: object) -> StateRow:
    # stat_id, charger_id and status_code as in tests/fixtures/evcharger/real_status_page.json
    base = StateRow(
        stat_id="ME174013", charger_id="01", status_code="2", observed_at=T0, run_key="run-a"
    )
    return base._replace(**overrides)


def _set_watermark(factory: sessionmaker[Session], task: str, to: Watermark) -> None:
    with session_scope(factory) as session:
        advance_watermark(session, task, to, now=NOW)


def _store_states(factory: sessionmaker[Session], states: Iterable[StateRow]) -> None:
    """Seed charger_state with a plain INSERT, independent of the code under test."""
    with session_scope(factory) as session:
        session.execute(insert(ChargerState), [{**s._asdict(), "updated_at": NOW} for s in states])


def _pending(factory: sessionmaker[Session]) -> list[ObsRange]:
    """pending_ranges' result ordered by source: the function does not promise an order."""
    with factory() as session:
        return sorted(pending_ranges(session), key=lambda r: r.source)


def _commit(
    factory: sessionmaker[Session], rows: Iterable[StateRow], marks: Mapping[str, Watermark]
) -> int:
    with session_scope(factory) as session:
        return commit_day(session, iter(rows), marks)


def _watermark(factory: sessionmaker[Session], task: str) -> Watermark | None:
    with factory() as session:
        return read_watermark(session, task)


def _watermark_row(factory: sessionmaker[Session], task: str) -> tuple[datetime, str, datetime]:
    with factory() as session:
        row = session.execute(
            select(
                TransformWatermark.collected_at,
                TransformWatermark.run_key,
                TransformWatermark.updated_at,
            ).where(TransformWatermark.task == task)
        ).one()
    return row.collected_at, row.run_key, row.updated_at


def _stored(factory: sessionmaker[Session]) -> list[Stored]:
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


def _states(factory: sessionmaker[Session]) -> list[StateRow]:
    """Stored states without updated_at, which commit_day takes from the wall clock."""
    return [StateRow(*row[:5]) for row in _stored(factory)]


# --- pending_ranges ------------------------------------------------------------


def test_no_watermark_at_all_gives_no_ranges(session_factory: sessionmaker[Session]) -> None:
    # GIVEN an empty transform_watermark: neither observation loading nor this job has run
    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN there is nothing to derive
    assert ranges == []


def test_kind_with_only_an_observation_watermark_is_pending_from_the_start(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN observation loading advanced over the status dataset, and this job never ran
    loaded = Watermark(T1, "run-b")
    _set_watermark(session_factory, OBS_STATUS, loaded)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN delta observations are pending from the start up to observation loading's watermark
    assert ranges == [ObsRange("delta", after=None, upto=loaded)]


@pytest.mark.parametrize(("derived", "loaded"), BEHIND_AHEAD)
def test_kind_behind_observation_loading_is_pending_after_its_own_watermark(
    session_factory: sessionmaker[Session], derived: Watermark, loaded: Watermark
) -> None:
    # GIVEN this job's status watermark ordered before observation loading's
    assert derived < loaded
    _set_watermark(session_factory, OBS_STATUS, loaded)
    _set_watermark(session_factory, DERIVE_STATUS, derived)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN delta observations after this job's watermark, up to observation loading's, are pending
    assert ranges == [ObsRange("delta", after=derived, upto=loaded)]


def test_kind_whose_two_watermarks_are_equal_is_left_out(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN both datasets loaded as observations, and this job caught up on the status dataset only
    status_loaded = Watermark(T1, "run-b")
    info_loaded = Watermark(T0, "run-a")
    _set_watermark(session_factory, OBS_STATUS, status_loaded)
    _set_watermark(session_factory, OBS_INFO, info_loaded)
    _set_watermark(session_factory, DERIVE_STATUS, status_loaded)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN delta has nothing left and is left out, while full is still pending
    assert ranges == [ObsRange("full", after=None, upto=info_loaded)]


def test_status_dataset_comes_out_as_delta_and_master_dataset_as_full(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN all four watermarks set, each to a different run
    status_derived = Watermark(T1, "run-b")
    status_loaded = Watermark(T2, "run-c")
    info_derived = Watermark(T0, "run-full-a")
    info_loaded = Watermark(T1, "run-full-b")
    _set_watermark(session_factory, OBS_STATUS, status_loaded)
    _set_watermark(session_factory, DERIVE_STATUS, status_derived)
    _set_watermark(session_factory, OBS_INFO, info_loaded)
    _set_watermark(session_factory, DERIVE_INFO, info_derived)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN the status dataset's bounds come out as delta and the master dataset's as full
    assert ranges == [
        ObsRange("delta", after=status_derived, upto=status_loaded),
        ObsRange("full", after=info_derived, upto=info_loaded),
    ]


# --- commit_day ----------------------------------------------------------------


def test_commit_day_applies_the_states_and_returns_the_number_of_rows_it_changed(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN two chargers in charger_state, one stored at T0 and one at T1
    behind = _state(stat_id="ME174013", status_code="2", observed_at=T0, run_key="run-a")
    ahead = _state(stat_id="ME174039", status_code="2", observed_at=T1, run_key="run-b")
    _store_states(session_factory, [behind, ahead])

    # AND a day's states: a later one for the first, an earlier one for the second, a new charger
    updated = behind._replace(status_code="3", observed_at=T1, run_key="run-b")
    stale = ahead._replace(status_code="5", observed_at=T0, run_key="run-a")
    new = _state(stat_id="ME174050", charger_id="02", observed_at=T1, run_key="run-b")

    # WHEN the day is committed
    changed = _commit(session_factory, [updated, stale, new], {"delta": Watermark(T1, "run-b")})

    # THEN the later and the new states are stored, the stale one is not, and two rows are counted
    assert changed == 2
    assert _states(session_factory) == [updated, ahead, new]


def test_commit_day_advances_the_derive_transitions_watermark_of_each_given_kind(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN this job never ran, and a day whose last run differs per kind
    status_mark = Watermark(T1, "run-b")
    info_mark = Watermark(T0, "run-full-a")

    # WHEN the day is committed with a mark for each kind
    _commit(
        session_factory,
        [_state(observed_at=T1, run_key="run-b")],
        {"delta": status_mark, "full": info_mark},
    )

    # THEN delta's mark is stored for the status dataset and full's for the master dataset
    assert _watermark(session_factory, DERIVE_STATUS) == status_mark
    assert _watermark(session_factory, DERIVE_INFO) == info_mark


@pytest.mark.parametrize(
    ("source", "advanced", "untouched"),
    [
        pytest.param("delta", DERIVE_STATUS, DERIVE_INFO, id="delta_only"),
        pytest.param("full", DERIVE_INFO, DERIVE_STATUS, id="full_only"),
    ],
)
def test_commit_day_with_one_kinds_mark_leaves_the_other_kinds_watermark_as_it_was(
    session_factory: sessionmaker[Session], source: str, advanced: str, untouched: str
) -> None:
    # GIVEN this job's watermarks for both kinds at T0
    start = Watermark(T0, "run-a")
    _set_watermark(session_factory, DERIVE_STATUS, start)
    _set_watermark(session_factory, DERIVE_INFO, start)
    before = _watermark_row(session_factory, untouched)

    # WHEN a day is committed with a later mark for one kind only
    mark = Watermark(T1, "run-b")
    _commit(session_factory, [_state(observed_at=T1, run_key="run-b")], {source: mark})

    # THEN that kind's watermark moves to the mark, and the other kind's row is untouched
    assert _watermark(session_factory, advanced) == mark
    assert _watermark_row(session_factory, untouched) == before


def test_committing_the_same_day_twice_changes_nothing_the_second_time(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN a day committed once
    states = [_state(stat_id="ME174013"), _state(stat_id="ME174039")]
    marks = {"delta": Watermark(T0, "run-a"), "full": Watermark(T0, "run-full-a")}
    _commit(session_factory, states, marks)
    stored = _stored(session_factory)
    watermarks = [_watermark_row(session_factory, t) for t in (DERIVE_STATUS, DERIVE_INFO)]

    # WHEN the identical day is committed again (a rerun)
    changed = _commit(session_factory, states, marks)

    # THEN nothing is counted, and charger_state and both watermarks, updated_at included, are kept
    assert changed == 0
    assert _stored(session_factory) == stored
    assert [_watermark_row(session_factory, t) for t in (DERIVE_STATUS, DERIVE_INFO)] == watermarks
