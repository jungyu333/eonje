import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest

from stations.occupancy import (
    Cell,
    SessionSummary,
    Slot,
    current_slot,
    grid,
    summarize_sessions,
    to_cell,
)

MIN_WEEKS = 2

# Every (dow, hour) of a week in the order the API serves: Monday 0h ... Sunday 23h (KST)
WEEK_ORDER = [(dow, hour) for dow in range(1, 8) for hour in range(24)]


@dataclass(frozen=True)
class Row:
    """One mart aggregate row: the fields stations.occupancy reads from it."""

    dow: int = 1
    hour: int = 0
    occupied_seconds: int = 6_000
    observable_seconds: int = 14_400
    observable_weeks: int = 4
    session_count: int = 3
    avg_session_seconds: int | None = 5_400


def _rows_at(slots: list[tuple[int, int]]) -> list[Row]:
    """One row per slot. session_count is dow * 100 + hour: a cell shows which row it came from."""
    return [Row(dow=dow, hour=hour, session_count=dow * 100 + hour) for dow, hour in slots]


def _cell(
    hour: int, session_count: int, avg_session_seconds: int | None, *, insufficient: bool = False
) -> Cell:
    return Cell(
        dow=1,
        hour=hour,
        rate=None if insufficient else 0.5,
        insufficient=insufficient,
        observable_weeks=1 if insufficient else 4,
        session_count=session_count,
        avg_session_seconds=avg_session_seconds,
    )


# --- current_slot ---


def test_utc_1530_on_tuesday_is_wednesday_midnight_in_kst() -> None:
    # GIVEN 2026-12-15 (Tue) 15:30 UTC, which is 2026-12-16 (Wed) 00:30 KST
    now = datetime(2026, 12, 15, 15, 30, tzinfo=UTC)

    # WHEN its slot is taken
    slot = current_slot(now)

    # THEN it is Wednesday (dow 3), hour 0
    assert slot == Slot(dow=3, hour=0)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 12, 20, 14, 59, tzinfo=UTC), Slot(dow=7, hour=23)),
        (datetime(2026, 12, 20, 15, 0, tzinfo=UTC), Slot(dow=1, hour=0)),
    ],
    ids=["sunday-1459-utc", "one-minute-later"],
)
def test_week_turns_from_sunday_23_to_monday_0_at_1500_utc_on_sunday(
    now: datetime, expected: Slot
) -> None:
    # GIVEN Sunday 2026-12-20 at 14:59 UTC (23:59 KST) or one minute later (Monday 00:00 KST)
    # WHEN its slot is taken
    slot = current_slot(now)

    # THEN 14:59 is still Sunday 23h and 15:00 is already Monday 0h
    assert slot == expected


def test_same_instant_given_with_a_plus_nine_offset_is_the_same_slot() -> None:
    # GIVEN one instant written in UTC and with a +09:00 offset
    in_utc = datetime(2026, 12, 15, 15, 30, tzinfo=UTC)
    in_plus_nine = datetime(2026, 12, 16, 0, 30, tzinfo=timezone(timedelta(hours=9)))

    # WHEN the slot of each is taken
    from_utc = current_slot(in_utc)
    from_plus_nine = current_slot(in_plus_nine)

    # THEN both are the same slot
    assert from_plus_nine == from_utc


def test_naive_datetime_is_rejected() -> None:
    # GIVEN a datetime without a timezone
    now = datetime(2026, 12, 15, 15, 30)

    # WHEN its slot is taken
    # THEN it is rejected
    with pytest.raises(ValueError):
        current_slot(now)


# --- to_cell ---


def test_rate_is_occupied_over_observable_seconds_rounded_to_four_places() -> None:
    # GIVEN 6,000 occupied seconds out of 14,400 observable seconds over enough weeks
    row = Row(occupied_seconds=6_000, observable_seconds=14_400, observable_weeks=4)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN the rate is 0.41666... rounded to four decimal places
    assert cell.rate == 0.4167


def test_cell_with_observable_weeks_equal_to_the_minimum_is_not_insufficient() -> None:
    # GIVEN a row observed for exactly the minimum number of weeks
    row = Row(occupied_seconds=6_000, observable_seconds=14_400, observable_weeks=MIN_WEEKS)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN it is not insufficient and carries its rate
    assert cell.insufficient is False
    assert cell.rate == 0.4167


def test_cell_with_one_week_fewer_than_the_minimum_is_insufficient_without_rate() -> None:
    # GIVEN a row observed for one week fewer than the minimum
    row = Row(occupied_seconds=6_000, observable_seconds=14_400, observable_weeks=MIN_WEEKS - 1)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN it is insufficient and has no rate
    assert cell.insufficient is True
    assert cell.rate is None


def test_cell_without_observable_seconds_is_insufficient_even_with_enough_weeks() -> None:
    # GIVEN a row with enough weeks but zero observable seconds
    row = Row(occupied_seconds=0, observable_seconds=0, observable_weeks=4)

    # WHEN it becomes a cell (no division by zero)
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN it is insufficient and has no rate
    assert cell.insufficient is True
    assert cell.rate is None


def test_cell_without_occupied_seconds_has_rate_zero_not_none() -> None:
    # GIVEN a row observed long enough and never occupied
    row = Row(occupied_seconds=0, observable_seconds=14_400, observable_weeks=4)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN its rate is 0.0, a value, not a missing one
    assert cell.rate is not None
    assert cell.rate == 0.0


def test_cell_without_sessions_has_no_average_length_even_if_the_row_has_one() -> None:
    # GIVEN a row with no sessions but an average session length filled in
    row = Row(session_count=0, avg_session_seconds=1_200)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN the cell has no average session length
    assert cell.avg_session_seconds is None


def test_insufficient_cell_still_gives_observable_weeks_and_session_count() -> None:
    # GIVEN a row observed for too few weeks that still saw five sessions
    row = Row(observable_weeks=1, session_count=5, avg_session_seconds=600)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN it is insufficient but keeps its observable weeks and session count
    assert cell.insufficient is True
    assert cell.observable_weeks == 1
    assert cell.session_count == 5


# --- grid ---


@pytest.mark.parametrize(
    "slots",
    [[], [(3, 12)], [(7, 23), (1, 0), (4, 5)], WEEK_ORDER],
    ids=["no-rows", "one-row", "three-rows", "all-rows"],
)
def test_grid_has_168_cells_in_dow_then_hour_order_for_any_number_of_rows(
    slots: list[tuple[int, int]],
) -> None:
    # GIVEN rows for some, none or all slots of the week
    rows = _rows_at(slots)

    # WHEN the grid is built
    cells = grid(rows, min_observable_weeks=MIN_WEEKS)

    # THEN it has 168 cells ordered (1, 0), (1, 1), ... (7, 23)
    assert len(cells) == 168
    assert [(cell.dow, cell.hour) for cell in cells] == WEEK_ORDER


def test_grid_of_shuffled_rows_is_in_the_same_order() -> None:
    # GIVEN rows for every slot, in a shuffled order
    rows = _rows_at(WEEK_ORDER)
    random.Random(20261215).shuffle(rows)
    assert [(row.dow, row.hour) for row in rows] != WEEK_ORDER

    # WHEN the grid is built
    cells = grid(rows, min_observable_weeks=MIN_WEEKS)

    # THEN the cells are in dow, hour order
    assert [(cell.dow, cell.hour) for cell in cells] == WEEK_ORDER
    # AND each cell carries the values of its own slot's row
    assert [cell.session_count for cell in cells] == [dow * 100 + hour for dow, hour in WEEK_ORDER]


def test_slot_without_a_row_is_an_insufficient_empty_cell() -> None:
    # GIVEN rows for every slot except Tuesday 8h
    rows = _rows_at([slot for slot in WEEK_ORDER if slot != (2, 8)])

    # WHEN the grid is built
    cells = grid(rows, min_observable_weeks=MIN_WEEKS)

    # THEN Tuesday 8h is insufficient with no weeks, no sessions and no average
    missing = [cell for cell in cells if (cell.dow, cell.hour) == (2, 8)]
    assert missing == [
        Cell(
            dow=2,
            hour=8,
            rate=None,
            insufficient=True,
            observable_weeks=0,
            session_count=0,
            avg_session_seconds=None,
        )
    ]


def test_grid_without_rows_is_insufficient_in_all_168_cells() -> None:
    # GIVEN no rows at all
    # WHEN the grid is built
    cells = grid([], min_observable_weeks=MIN_WEEKS)

    # THEN all 168 cells are insufficient and none has a rate
    assert len(cells) == 168
    assert all(cell.insufficient for cell in cells)
    assert all(cell.rate is None for cell in cells)


# --- summarize_sessions ---


def test_summary_adds_session_counts_and_weights_averages_by_count() -> None:
    # GIVEN a cell with 3 sessions averaging 5,400 s and one with 1 session of 100 s
    cells = [_cell(0, 3, 5_400), _cell(1, 1, 100)]

    # WHEN the sessions are summarized
    summary = summarize_sessions(cells)

    # THEN there are 4 sessions averaging (3 * 5,400 + 100) / 4 = 4,075 s
    assert summary == SessionSummary(session_count=4, avg_session_seconds=4_075)


@pytest.mark.parametrize(
    "cells",
    [[], [_cell(0, 0, None), _cell(1, 0, None)]],
    ids=["no-cells", "cells-without-sessions"],
)
def test_summary_without_sessions_has_count_zero_and_no_average(cells: list[Cell]) -> None:
    # GIVEN no session in any cell
    # WHEN the sessions are summarized
    summary = summarize_sessions(cells)

    # THEN the count is 0 and there is no average
    assert summary == SessionSummary(session_count=0, avg_session_seconds=None)


def test_summary_counts_sessions_of_insufficient_cells() -> None:
    # GIVEN an insufficient cell with 2 sessions of 300 s and a sufficient one with 2 of 900 s
    cells = [_cell(0, 2, 300, insufficient=True), _cell(1, 2, 900)]

    # WHEN the sessions are summarized
    summary = summarize_sessions(cells)

    # THEN the insufficient cell's sessions count: 4 sessions averaging 600 s
    assert summary == SessionSummary(session_count=4, avg_session_seconds=600)
