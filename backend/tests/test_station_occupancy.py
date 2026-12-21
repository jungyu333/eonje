import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest

from stations.occupancy import (
    Cell,
    SessionSummary,
    Slot,
    current_slot,
    day_strip,
    grid,
    is_out_of_service,
    level,
    levels,
    profile,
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
        level=None if insufficient else 3,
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


# --- level, levels ---


@pytest.mark.parametrize("rate", [0.0, 0.0999], ids=["zero", "just-under-0.1"])
def test_rate_below_ten_percent_is_level_1(rate: float) -> None:
    # GIVEN a rate below 0.1
    # WHEN its level is taken
    result = level(rate)

    # THEN it is level 1
    assert result == 1


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (0.1, 2),
        (0.2999, 2),
        (0.3, 3),
        (0.5999, 3),
        (0.6, 4),
        (0.7999, 4),
        (0.8, 5),
        (1.0, 5),
    ],
    ids=[
        "0.1-is-2",
        "0.2999-is-2",
        "0.3-is-3",
        "0.5999-is-3",
        "0.6-is-4",
        "0.7999-is-4",
        "0.8-is-5",
        "1.0-is-5",
    ],
)
def test_rate_on_a_bound_is_the_upper_level_and_just_under_it_the_lower(
    rate: float, expected: int
) -> None:
    # GIVEN a rate on a bound (0.1, 0.3, 0.6, 0.8), just under the next one, or 1.0
    # WHEN its level is taken
    result = level(rate)

    # THEN a bound belongs to the level above it
    assert result == expected


def test_rate_above_one_is_level_5() -> None:
    # GIVEN a rate above 1
    # WHEN its level is taken
    result = level(1.5)

    # THEN it is still the top level
    assert result == 5


def test_level_of_none_is_none() -> None:
    # GIVEN no rate
    # WHEN its level is taken
    result = level(None)

    # THEN there is no level
    assert result is None


def test_levels_keep_the_count_the_order_and_the_places_of_none() -> None:
    # GIVEN rates of five bands mixed with None
    rates = [0.9, None, 0.05, 0.45, None, 0.2, 0.65]

    # WHEN their levels are taken
    result = levels(rates)

    # THEN there is one level per rate, in the same order, with None where the rate was None
    assert result == [5, None, 1, 3, None, 2, 4]


def test_levels_of_no_rates_are_empty() -> None:
    # GIVEN no rates
    # WHEN their levels are taken
    result = levels([])

    # THEN there are no levels
    assert result == []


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


def test_sufficient_cell_has_the_level_of_its_rate() -> None:
    # GIVEN a row occupied 2,700 of 3,600 observable seconds over enough weeks (rate 0.75)
    row = Row(occupied_seconds=2_700, observable_seconds=3_600, observable_weeks=4)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN its level is 4, the band from 0.6 to under 0.8
    assert cell.rate == 0.75
    assert cell.level == 4


@pytest.mark.parametrize(
    "row",
    [
        Row(occupied_seconds=2_700, observable_seconds=3_600, observable_weeks=MIN_WEEKS - 1),
        Row(occupied_seconds=0, observable_seconds=0, observable_weeks=4),
    ],
    ids=["too-few-weeks", "no-observable-seconds"],
)
def test_insufficient_cell_has_no_level(row: Row) -> None:
    # GIVEN a row that is insufficient
    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN it has no level
    assert cell.insufficient is True
    assert cell.level is None


def test_rate_rounded_up_to_a_bound_is_in_the_upper_level() -> None:
    # GIVEN a row occupied 9,996 of 100,000 seconds: 0.09996, which rounds to 0.1
    row = Row(occupied_seconds=9_996, observable_seconds=100_000, observable_weeks=4)

    # WHEN it becomes a cell
    cell = to_cell(row, min_observable_weeks=MIN_WEEKS)

    # THEN the level follows the rounded rate 0.1: level 2, not 1
    assert cell.rate == 0.1
    assert cell.level == 2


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
            level=None,
            insufficient=True,
            observable_weeks=0,
            session_count=0,
            avg_session_seconds=None,
        )
    ]


def test_slot_without_a_row_has_no_level_while_slots_with_rows_have_one() -> None:
    # GIVEN rows (rate 6,000 / 14,400 = 0.4167) for every slot except Friday 17h
    rows = [Row(dow=dow, hour=hour) for dow, hour in WEEK_ORDER if (dow, hour) != (5, 17)]

    # WHEN the grid is built
    cells = grid(rows, min_observable_weeks=MIN_WEEKS)

    # THEN Friday 17h has no level and every other cell is level 3
    by_slot = {(cell.dow, cell.hour): cell.level for cell in cells}
    assert by_slot.pop((5, 17)) is None
    assert set(by_slot.values()) == {3}


def test_grid_without_rows_is_insufficient_in_all_168_cells() -> None:
    # GIVEN no rows at all
    # WHEN the grid is built
    cells = grid([], min_observable_weeks=MIN_WEEKS)

    # THEN all 168 cells are insufficient and none has a rate
    assert len(cells) == 168
    assert all(cell.insufficient for cell in cells)
    assert all(cell.rate is None for cell in cells)


# --- day_strip ---

HOURS_OF_DAY = list(range(24))


def _rows_on(dow: int, hours: list[int]) -> list[Row]:
    """One row per hour of one day, occupied hour + 1 of 100 seconds: a value shows its hour."""
    return [
        Row(dow=dow, hour=hour, occupied_seconds=hour + 1, observable_seconds=100) for hour in hours
    ]


@pytest.mark.parametrize(
    "hours",
    [[], [12], HOURS_OF_DAY],
    ids=["no-rows", "one-row", "all-24-rows"],
)
def test_day_strip_has_24_values_for_any_number_of_rows(hours: list[int]) -> None:
    # GIVEN rows for none, one or all hours of Wednesday
    rows = _rows_on(3, hours)

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN it has 24 values
    assert len(strip) == 24


def test_day_strip_is_ordered_from_hour_0_to_23() -> None:
    # GIVEN rows for every hour of Wednesday, each with a rate that shows its hour
    rows = _rows_on(3, HOURS_OF_DAY)

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN value i is the rate of hour i: (i + 1) / 100
    assert strip == [(hour + 1) / 100 for hour in HOURS_OF_DAY]


def test_day_strip_of_shuffled_rows_is_the_same_as_of_ordered_rows() -> None:
    # GIVEN the rows of every hour of Wednesday, in order and shuffled
    ordered = _rows_on(3, HOURS_OF_DAY)
    shuffled = list(ordered)
    random.Random(20261217).shuffle(shuffled)
    assert [row.hour for row in shuffled] != HOURS_OF_DAY

    # WHEN the strip is built from each
    from_ordered = day_strip(ordered, dow=3, min_observable_weeks=MIN_WEEKS)
    from_shuffled = day_strip(shuffled, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN both strips are the same
    assert from_shuffled == from_ordered


def test_day_strip_value_is_occupied_over_observable_rounded_to_four_places() -> None:
    # GIVEN Wednesday 9h occupied for one third of its observable time
    rows = [
        Row(dow=3, hour=9, occupied_seconds=1_200, observable_seconds=3_600, observable_weeks=4)
    ]

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h is 1/3 rounded to four decimal places
    assert strip[9] == 0.3333


def test_day_strip_hour_with_observable_weeks_equal_to_the_minimum_has_a_value() -> None:
    # GIVEN Wednesday 9h observed for exactly the minimum number of weeks
    rows = [
        Row(
            dow=3,
            hour=9,
            occupied_seconds=1_800,
            observable_seconds=3_600,
            observable_weeks=MIN_WEEKS,
        )
    ]

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h has its rate
    assert strip[9] == 0.5


def test_day_strip_hour_with_one_week_fewer_than_the_minimum_is_none() -> None:
    # GIVEN Wednesday 9h observed for one week fewer than the minimum
    rows = [
        Row(
            dow=3,
            hour=9,
            occupied_seconds=1_800,
            observable_seconds=3_600,
            observable_weeks=MIN_WEEKS - 1,
        )
    ]

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h has no value
    assert strip[9] is None


def test_day_strip_hour_without_observable_seconds_is_none_even_with_enough_weeks() -> None:
    # GIVEN Wednesday 9h with enough weeks but zero observable seconds
    rows = [Row(dow=3, hour=9, occupied_seconds=0, observable_seconds=0, observable_weeks=4)]

    # WHEN the strip of Wednesday is built (no division by zero)
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h has no value
    assert strip[9] is None


def test_day_strip_hour_without_occupied_seconds_is_zero_not_none() -> None:
    # GIVEN Wednesday 9h observed long enough and never occupied
    rows = [Row(dow=3, hour=9, occupied_seconds=0, observable_seconds=3_600, observable_weeks=4)]

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h is 0.0, a value, not a missing one
    assert strip[9] is not None
    assert strip[9] == 0.0


def test_day_strip_hour_without_a_row_is_none() -> None:
    # GIVEN rows for every hour of Wednesday except 9h
    rows = _rows_on(3, [hour for hour in HOURS_OF_DAY if hour != 9])

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN 9h has no value while its neighbours have one
    assert strip[9] is None
    assert strip[8] is not None
    assert strip[10] is not None


def test_day_strip_without_rows_is_none_in_all_24_hours() -> None:
    # GIVEN no rows at all
    # WHEN the strip of Wednesday is built
    strip = day_strip([], dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN all 24 hours have no value
    assert strip == [None] * 24


def test_day_strip_ignores_rows_of_another_day() -> None:
    # GIVEN only a Thursday 9h row with a valid rate
    rows = [
        Row(dow=4, hour=9, occupied_seconds=1_800, observable_seconds=3_600, observable_weeks=4)
    ]

    # WHEN the strip of Wednesday is built
    strip = day_strip(rows, dow=3, min_observable_weeks=MIN_WEEKS)

    # THEN Wednesday 9h has no value
    assert strip[9] is None


def test_day_strip_matches_the_rates_of_that_day_in_the_grid() -> None:
    # GIVEN a week of rows mixing valid, zero, insufficient, unobservable and missing hours
    rows = [
        Row(
            dow=dow,
            hour=hour,
            occupied_seconds=0 if hour == 0 else dow * 100 + hour * 13,
            observable_seconds=0 if hour == 5 else 3_600,
            observable_weeks=MIN_WEEKS - 1 if hour in (2, 17) else MIN_WEEKS + hour % 3,
        )
        for dow, hour in WEEK_ORDER
        if hour not in (11, 23)
    ]
    cells = grid(rows, min_observable_weeks=MIN_WEEKS)

    for dow in range(1, 8):
        # WHEN the strip of that day is built from the same rows
        strip = day_strip(rows, dow=dow, min_observable_weeks=MIN_WEEKS)

        # THEN each hour's value equals the rate of that day's cell in the grid
        assert strip == [cell.rate for cell in cells if cell.dow == dow]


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


# --- is_out_of_service ---


def test_all_chargers_abnormal_and_zero_occupied_seconds_is_out_of_service() -> None:
    # GIVEN 3 chargers, all 3 abnormal, and no occupied time in the period
    # WHEN the station is judged
    result = is_out_of_service(charger_count=3, abnormal_count=3, occupied_seconds=0)

    # THEN it is out of service
    assert result is True


def test_all_chargers_abnormal_but_one_occupied_second_is_not_out_of_service() -> None:
    # GIVEN 3 chargers, all 3 abnormal, and 1 s of occupied time in the period
    # WHEN the station is judged
    result = is_out_of_service(charger_count=3, abnormal_count=3, occupied_seconds=1)

    # THEN it is still in service
    assert result is False


def test_one_charger_short_of_all_abnormal_is_not_out_of_service() -> None:
    # GIVEN 3 chargers of which 2 are abnormal, and no occupied time
    # WHEN the station is judged
    result = is_out_of_service(charger_count=3, abnormal_count=2, occupied_seconds=0)

    # THEN it is in service
    assert result is False


def test_station_without_chargers_is_not_out_of_service() -> None:
    # GIVEN no chargers, so no abnormal one, and no occupied time
    # WHEN the station is judged
    result = is_out_of_service(charger_count=0, abnormal_count=0, occupied_seconds=0)

    # THEN it is not out of service: there is nothing to show, not a dead station
    assert result is False


# --- profile ---

# The hourly values of a group of weekdays that the conclusion sentence reads (web-design.md
# section 7 "결론 문장", rule 3): per hour, the occupied seconds summed over the group's sufficient
# cells divided by their observable seconds summed. Not the mean of the cells' rates.

WEEKDAYS = {1, 2, 3, 4, 5}


def test_profile_has_24_values_ordered_from_hour_0_to_23_whatever_the_row_order() -> None:
    # GIVEN Monday rows for every hour, each occupied hour + 1 of 100 seconds, shuffled
    rows = _rows_on(1, HOURS_OF_DAY)
    random.Random(20261222).shuffle(rows)
    assert [row.hour for row in rows] != HOURS_OF_DAY

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN value i is the value of hour i: (i + 1) / 100
    assert values == [(hour + 1) / 100 for hour in HOURS_OF_DAY]


def test_profile_value_is_summed_occupied_over_summed_observable_not_the_mean_of_rates() -> None:
    # GIVEN 5h on Monday full for 1,000 of 1,000 s (rate 1.0) and on Tuesday empty for
    # 3,000 s (rate 0.0)
    rows = [
        Row(dow=1, hour=5, occupied_seconds=1_000, observable_seconds=1_000),
        Row(dow=2, hour=5, occupied_seconds=0, observable_seconds=3_000),
    ]

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN 5h is 1,000 / 4,000 = 0.25, not the mean of the rates (0.5)
    assert values[5] == 0.25


def test_profile_leaves_out_a_cell_observed_for_fewer_weeks_than_the_minimum() -> None:
    # GIVEN 5h on Monday at 1,000 of 4,000 s for 4 weeks, and on Tuesday full for 3,000 s but
    # observed for 1 week only
    rows = [
        Row(dow=1, hour=5, occupied_seconds=1_000, observable_seconds=4_000, observable_weeks=4),
        Row(dow=2, hour=5, occupied_seconds=3_000, observable_seconds=3_000, observable_weeks=1),
    ]

    # WHEN the weekday profile is built with a minimum of 2 weeks
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN only Monday counts: 0.25, not 4,000 / 7,000
    assert values[5] == 0.25


def test_profile_leaves_out_a_cell_without_observable_seconds() -> None:
    # GIVEN 5h on Monday at 1,000 of 4,000 s, and on Tuesday 500 occupied but 0 observable seconds
    rows = [
        Row(dow=1, hour=5, occupied_seconds=1_000, observable_seconds=4_000),
        Row(dow=2, hour=5, occupied_seconds=500, observable_seconds=0),
    ]

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN Tuesday's occupied seconds are not added: 0.25, not 1,500 / 4,000
    assert values[5] == 0.25


def test_profile_hour_without_a_cell_to_add_is_none() -> None:
    # GIVEN a sufficient Monday row at 3h and an insufficient one at 4h, nothing else
    rows = [
        Row(dow=1, hour=3, occupied_seconds=1_800, observable_seconds=3_600),
        Row(dow=1, hour=4, observable_weeks=1),
    ]

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN 3h has a value and every other hour, the insufficient 4h included, is None
    assert values[3] == 0.5
    assert [hour for hour, value in enumerate(values) if value is not None] == [3]


def test_profile_without_rows_is_none_in_all_24_hours() -> None:
    # GIVEN no rows
    # WHEN the weekday profile is built
    values = profile([], days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN it has 24 hours, all None
    assert values == [None] * 24


def test_profile_does_not_use_rows_of_days_outside_the_group() -> None:
    # GIVEN 5h at 1,000 of 4,000 s on Monday and full on Saturday, and 6h full on Sunday only
    rows = [
        Row(dow=1, hour=5, occupied_seconds=1_000, observable_seconds=4_000),
        Row(dow=6, hour=5, occupied_seconds=4_000, observable_seconds=4_000),
        Row(dow=7, hour=6, occupied_seconds=4_000, observable_seconds=4_000),
    ]

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN 5h is Monday's alone and 6h, which only the weekend has, is None
    assert values[5] == 0.25
    assert values[6] is None


def test_profile_of_a_single_day_uses_that_day_only() -> None:
    # GIVEN 5h at 1,000 of 4,000 s on Monday and full on Tuesday
    rows = [
        Row(dow=1, hour=5, occupied_seconds=1_000, observable_seconds=4_000),
        Row(dow=2, hour=5, occupied_seconds=4_000, observable_seconds=4_000),
    ]

    # WHEN the profile of Tuesday alone is built
    values = profile(rows, days=[2], min_observable_weeks=MIN_WEEKS)

    # THEN 5h is Tuesday's value
    assert values[5] == 1.0


@pytest.mark.parametrize(
    ("occupied", "expected"),
    [(1_200, 0.3333), (2_400, 0.6667)],
    ids=["one-third", "two-thirds"],
)
def test_profile_value_is_rounded_to_four_places(occupied: int, expected: float) -> None:
    # GIVEN 9h on Monday occupied for one or two thirds of 3,600 s
    rows = [Row(dow=1, hour=9, occupied_seconds=occupied, observable_seconds=3_600)]

    # WHEN the weekday profile is built
    values = profile(rows, days=WEEKDAYS, min_observable_weeks=MIN_WEEKS)

    # THEN the value is rounded to four places
    assert values[9] == expected
