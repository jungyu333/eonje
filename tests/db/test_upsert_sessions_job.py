"""DB tests for eonje.cli.jobs.upsert_sessions: pending_ranges and advance_day (real Postgres).

pending_ranges bounds each kind of transition by two watermarks: derive_transitions:<dataset> (what
transition derivation finished, the upper bound) and upsert_sessions:<dataset> (what this job
finished, the lower bound). advance_day writes the upsert_sessions watermarks in the caller's
transaction. Both run against real Postgres, rolled back per test.

Task names are written out as literals, so a renamed watermark fails here. advance_day stamps
updated_at with the wall clock, so no test asserts an updated_at value advance_day wrote; updated_at
is only compared before and after to show that a row was left untouched.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from eonje.cli.jobs.upsert_sessions import advance_day, pending_ranges
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.db import session_scope
from eonje.storage.postgres.models import TransformWatermark
from eonje.storage.postgres.watermark import Watermark, advance_watermark, read_watermark

pytestmark = pytest.mark.db

DERIVE_STATUS = "derive_transitions:charger_status"
DERIVE_INFO = "derive_transitions:charger_info"
UPSERT_STATUS = "upsert_sessions:charger_status"
UPSERT_INFO = "upsert_sessions:charger_info"

T0 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=10)
T2 = T0 + timedelta(minutes=20)
NOW = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)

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


def _set_watermark(factory: sessionmaker[Session], task: str, to: Watermark) -> None:
    with session_scope(factory) as session:
        advance_watermark(session, task, to, now=NOW)


def _pending(factory: sessionmaker[Session]) -> list[ObsRange]:
    """pending_ranges' result ordered by source: the function does not promise an order."""
    with factory() as session:
        return sorted(pending_ranges(session), key=lambda r: r.source)


def _advance(factory: sessionmaker[Session], marks: Mapping[str, Watermark]) -> None:
    with session_scope(factory) as session:
        advance_day(session, marks)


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


# --- pending_ranges ------------------------------------------------------------


def test_no_watermark_at_all_gives_no_ranges(session_factory: sessionmaker[Session]) -> None:
    # GIVEN an empty transform_watermark: neither transition derivation nor this job has run
    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN there is nothing to build sessions from
    assert ranges == []


def test_kind_with_only_a_transition_watermark_is_pending_from_the_start(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN transition derivation advanced over the status dataset, and this job never ran
    derived = Watermark(T1, "run-b")
    _set_watermark(session_factory, DERIVE_STATUS, derived)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN observed transitions are pending from the start up to transition derivation's watermark
    assert ranges == [ObsRange("observed", after=None, upto=derived)]


@pytest.mark.parametrize(("upserted", "derived"), BEHIND_AHEAD)
def test_kind_behind_transition_derivation_is_pending_after_its_own_watermark(
    session_factory: sessionmaker[Session], upserted: Watermark, derived: Watermark
) -> None:
    # GIVEN this job's status watermark ordered before transition derivation's
    assert upserted < derived
    _set_watermark(session_factory, DERIVE_STATUS, derived)
    _set_watermark(session_factory, UPSERT_STATUS, upserted)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN observed transitions after this job's watermark, up to derivation's, are pending
    assert ranges == [ObsRange("observed", after=upserted, upto=derived)]


def test_kind_whose_two_watermarks_are_equal_is_left_out(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN transitions derived for both datasets, and this job caught up on the status dataset only
    status_derived = Watermark(T1, "run-b")
    info_derived = Watermark(T0, "run-a")
    _set_watermark(session_factory, DERIVE_STATUS, status_derived)
    _set_watermark(session_factory, DERIVE_INFO, info_derived)
    _set_watermark(session_factory, UPSERT_STATUS, status_derived)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN observed has nothing left and is left out, while reconciled is still pending
    assert ranges == [ObsRange("reconciled", after=None, upto=info_derived)]


def test_status_dataset_comes_out_as_observed_and_master_dataset_as_reconciled(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN all four watermarks set, each to a different run
    status_upserted = Watermark(T1, "run-b")
    status_derived = Watermark(T2, "run-c")
    info_upserted = Watermark(T0, "run-full-a")
    info_derived = Watermark(T1, "run-full-b")
    _set_watermark(session_factory, DERIVE_STATUS, status_derived)
    _set_watermark(session_factory, UPSERT_STATUS, status_upserted)
    _set_watermark(session_factory, DERIVE_INFO, info_derived)
    _set_watermark(session_factory, UPSERT_INFO, info_upserted)

    # WHEN the pending ranges are read
    ranges = _pending(session_factory)

    # THEN the status dataset's bounds come out as observed and the master dataset's as reconciled
    assert ranges == [
        ObsRange("observed", after=status_upserted, upto=status_derived),
        ObsRange("reconciled", after=info_upserted, upto=info_derived),
    ]


# --- advance_day ---------------------------------------------------------------


def test_advance_day_advances_the_upsert_sessions_watermark_of_each_given_kind(
    session_factory: sessionmaker[Session],
) -> None:
    # GIVEN this job never ran, and a day whose last run differs per kind
    status_mark = Watermark(T1, "run-b")
    info_mark = Watermark(T0, "run-full-a")

    # WHEN the day's watermarks are advanced with a mark for each kind
    _advance(session_factory, {"observed": status_mark, "reconciled": info_mark})

    # THEN observed's mark is stored for the status dataset and reconciled's for the master dataset
    assert _watermark(session_factory, UPSERT_STATUS) == status_mark
    assert _watermark(session_factory, UPSERT_INFO) == info_mark


@pytest.mark.parametrize(
    ("source", "advanced", "untouched"),
    [
        pytest.param("observed", UPSERT_STATUS, UPSERT_INFO, id="observed_only"),
        pytest.param("reconciled", UPSERT_INFO, UPSERT_STATUS, id="reconciled_only"),
    ],
)
def test_advance_day_with_one_kinds_mark_leaves_the_other_kinds_watermark_as_it_was(
    session_factory: sessionmaker[Session], source: str, advanced: str, untouched: str
) -> None:
    # GIVEN this job's watermarks for both kinds at T0
    start = Watermark(T0, "run-a")
    _set_watermark(session_factory, UPSERT_STATUS, start)
    _set_watermark(session_factory, UPSERT_INFO, start)
    before = _watermark_row(session_factory, untouched)

    # WHEN a day's watermarks are advanced with a later mark for one kind only
    mark = Watermark(T1, "run-b")
    _advance(session_factory, {source: mark})

    # THEN that kind's watermark moves to the mark, and the other kind's row is untouched
    assert _watermark(session_factory, advanced) == mark
    assert _watermark_row(session_factory, untouched) == before
