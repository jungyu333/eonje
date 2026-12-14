from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from eonje.load.observed import (
    AggWindow,
    HourCell,
    Interval,
    agg_window,
    hour_cells,
    observed_intervals,
)
from eonje.storage.raw.run import MANIFEST_VERSION, RunManifest
from eonje.timeutil import KST

PERIOD = timedelta(minutes=10)
# 2026-12-07 .. 2026-12-13 (KST): starts 2026-12-06T15:00Z, ends 2026-12-13T15:00Z.
WINDOW = AggWindow(start_date=date(2026, 12, 7), end_date=date(2026, 12, 13), weeks=1)


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(UTC)


def _iv(start: str, end: str) -> Interval:
    return Interval(_utc(start), _utc(end))


def _manifest(
    collected: datetime, *, pages: list[int] | None = None, expected_pages: int = 1
) -> RunManifest:
    """A charger_status run scheduled at `collected`. Complete unless pages < expected_pages."""
    collected_at = collected.astimezone(UTC).isoformat()
    return RunManifest(
        version=MANIFEST_VERSION,
        dataset="charger_status",
        operation="getChargerStatus",
        dt=collected.astimezone(KST).date().isoformat(),
        run_key=f"scheduled__{collected_at}",
        collected_at=collected_at,
        total_count=10,
        row_count=10,
        page_size=9999,
        expected_pages=expected_pages,
        pages=[1] if pages is None else pages,
    )


def _master(
    collected: datetime, *, pages: list[int] | None = None, expected_pages: int = 1
) -> RunManifest:
    """A charger_info (master) run at `collected`. Complete unless pages < expected_pages."""
    return replace(
        _manifest(collected, pages=pages, expected_pages=expected_pages),
        dataset="charger_info",
        operation="getChargerInfo",
    )


def _runs(*isos: str) -> list[RunManifest]:
    return [_manifest(_utc(iso)) for iso in isos]


# --- agg_window ---


def test_four_weeks_before_dec_14_kst_span_nov_16_to_dec_13() -> None:
    # GIVEN a run at 2026-12-14 04:00 KST
    run_after = datetime(2026, 12, 14, 4, 0, tzinfo=KST)

    # WHEN the 4-week window is taken
    window = agg_window(run_after, weeks=4)

    # THEN it covers Nov 16 .. Dec 13 and lasts exactly 28 days
    assert window.start_date == date(2026, 11, 16)
    assert window.end_date == date(2026, 12, 13)
    assert window.weeks == 4
    assert window.end - window.start == timedelta(days=28)


def test_window_first_day_falls_on_the_same_weekday_as_run_after() -> None:
    # GIVEN a run at 2026-12-14 04:00 KST (a Monday)
    run_after = datetime(2026, 12, 14, 4, 0, tzinfo=KST)

    # WHEN the window is taken
    window = agg_window(run_after, weeks=4)

    # THEN the first day is the same weekday as the run's KST date
    assert window.start_date.weekday() == run_after.astimezone(KST).date().weekday()


def test_utc_run_after_is_counted_by_its_kst_date() -> None:
    # GIVEN 2026-12-13 18:00 UTC, which is 2026-12-14 03:00 KST
    run_after = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)

    # WHEN the window is taken
    window = agg_window(run_after, weeks=4)

    # THEN it ends on Dec 13 (the day before the KST date), not Dec 12
    assert window.end_date == date(2026, 12, 13)
    assert window.start_date == date(2026, 11, 16)


def test_just_after_and_just_before_kst_midnight_end_one_day_apart() -> None:
    # GIVEN 00:05 KST and 23:55 KST on the same KST date
    after_midnight = datetime(2026, 12, 14, 0, 5, tzinfo=KST)
    before_midnight = datetime(2026, 12, 13, 23, 55, tzinfo=KST)

    # WHEN windows are taken for both
    after = agg_window(after_midnight, weeks=4)
    before = agg_window(before_midnight, weeks=4)

    # THEN the end dates differ by one day
    assert after.end_date == date(2026, 12, 13)
    assert before.end_date == date(2026, 12, 12)


def test_zero_weeks_is_rejected() -> None:
    # GIVEN an aware run_after
    run_after = datetime(2026, 12, 14, 4, 0, tzinfo=KST)

    # WHEN / THEN weeks=0 raises
    with pytest.raises(ValueError):
        agg_window(run_after, weeks=0)


def test_naive_run_after_is_rejected() -> None:
    # GIVEN a naive datetime
    run_after = datetime(2026, 12, 14, 4, 0)

    # WHEN / THEN it raises
    with pytest.raises(ValueError):
        agg_window(run_after, weeks=4)


# --- observed_intervals ---


def test_three_consecutive_runs_make_one_thirty_minute_interval() -> None:
    # GIVEN runs at 03:10, 03:20, 03:30 UTC
    runs = _runs(
        "2026-12-10T03:10:00+00:00", "2026-12-10T03:20:00+00:00", "2026-12-10T03:30:00+00:00"
    )

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN they form one interval [03:00, 03:30)
    assert intervals == [_iv("2026-12-10T03:00:00+00:00", "2026-12-10T03:30:00+00:00")]
    assert intervals[0].seconds == 1800


def test_missing_run_splits_the_interval_and_its_ten_minutes_are_not_observed() -> None:
    # GIVEN runs at 03:10, 03:20, 03:40, 03:50 (03:30 missing)
    runs = _runs(
        "2026-12-10T03:10:00+00:00",
        "2026-12-10T03:20:00+00:00",
        "2026-12-10T03:40:00+00:00",
        "2026-12-10T03:50:00+00:00",
    )

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN [03:20, 03:30) is in neither interval
    assert intervals == [
        _iv("2026-12-10T03:00:00+00:00", "2026-12-10T03:20:00+00:00"),
        _iv("2026-12-10T03:30:00+00:00", "2026-12-10T03:50:00+00:00"),
    ]


def test_truncated_run_is_not_counted() -> None:
    # GIVEN a complete run at 03:10 and a run at 03:20 that wrote 1 of 2 pages
    runs = [
        _manifest(_utc("2026-12-10T03:10:00+00:00")),
        _manifest(_utc("2026-12-10T03:20:00+00:00"), pages=[1], expected_pages=2),
    ]

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN only the complete run's ten minutes are observed
    assert intervals == [_iv("2026-12-10T03:00:00+00:00", "2026-12-10T03:10:00+00:00")]


def test_run_at_window_start_adds_nothing() -> None:
    # GIVEN a run scheduled exactly at the window start (it saw the ten minutes before it)
    runs = [_manifest(WINDOW.start)]

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN nothing is observed
    assert intervals == []


def test_run_at_window_end_adds_the_last_ten_minutes_and_later_runs_add_nothing() -> None:
    # GIVEN runs at the window end and ten minutes after it
    runs = [_manifest(WINDOW.end), _manifest(WINDOW.end + PERIOD)]

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN only the last ten minutes of the window are observed
    assert intervals == [_iv("2026-12-13T14:50:00+00:00", "2026-12-13T15:00:00+00:00")]


def test_two_runs_at_the_same_time_count_once() -> None:
    # GIVEN two runs scheduled at the same time
    runs = _runs("2026-12-10T03:10:00+00:00", "2026-12-10T03:10:00+00:00")

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN their ten minutes appear once
    assert intervals == [_iv("2026-12-10T03:00:00+00:00", "2026-12-10T03:10:00+00:00")]
    assert sum(i.seconds for i in intervals) == 600


def test_shuffled_runs_give_sorted_non_overlapping_intervals() -> None:
    # GIVEN runs out of order, with gaps
    runs = _runs(
        "2026-12-11T05:00:00+00:00",
        "2026-12-10T03:20:00+00:00",
        "2026-12-12T00:10:00+00:00",
        "2026-12-10T03:10:00+00:00",
        "2026-12-11T04:50:00+00:00",
    )

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN they come earliest first and never overlap
    assert intervals == [
        _iv("2026-12-10T03:00:00+00:00", "2026-12-10T03:20:00+00:00"),
        _iv("2026-12-11T04:40:00+00:00", "2026-12-11T05:00:00+00:00"),
        _iv("2026-12-12T00:00:00+00:00", "2026-12-12T00:10:00+00:00"),
    ]
    for earlier, later in zip(intervals, intervals[1:], strict=False):
        assert earlier.end < later.start


def test_five_minute_period_turns_ten_minute_runs_into_separate_five_minute_intervals() -> None:
    # GIVEN runs every ten minutes and a five-minute API period
    runs = _runs(
        "2026-12-10T03:10:00+00:00", "2026-12-10T03:20:00+00:00", "2026-12-10T03:30:00+00:00"
    )

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=timedelta(minutes=5))

    # THEN each run adds its own five-minute interval
    assert intervals == [
        _iv("2026-12-10T03:05:00+00:00", "2026-12-10T03:10:00+00:00"),
        _iv("2026-12-10T03:15:00+00:00", "2026-12-10T03:20:00+00:00"),
        _iv("2026-12-10T03:25:00+00:00", "2026-12-10T03:30:00+00:00"),
    ]
    assert [i.seconds for i in intervals] == [300, 300, 300]


def test_returned_times_are_utc_and_seconds_is_end_minus_start() -> None:
    # GIVEN runs clipped by both window edges and one in the middle
    runs = [
        _manifest(WINDOW.start + PERIOD),
        _manifest(WINDOW.start + timedelta(days=3)),
        _manifest(WINDOW.end),
    ]

    # WHEN observed intervals are computed
    intervals = observed_intervals(runs, window=WINDOW, period=PERIOD)

    # THEN every start and end is UTC and seconds matches the span
    assert len(intervals) == 3
    for interval in intervals:
        assert interval.start.utcoffset() == timedelta(0)
        assert interval.end.utcoffset() == timedelta(0)
        assert interval.start.tzinfo == UTC
        assert interval.end.tzinfo == UTC
        assert interval.seconds == int((interval.end - interval.start).total_seconds())
    assert intervals[0].start == _utc("2026-12-06T15:00:00+00:00")


def test_no_runs_give_an_empty_list() -> None:
    # GIVEN no runs
    # WHEN observed intervals are computed
    intervals = observed_intervals([], window=WINDOW, period=PERIOD)

    # THEN nothing is observed
    assert intervals == []


@pytest.mark.parametrize("period", [timedelta(0), timedelta(minutes=-10)])
def test_non_positive_period_is_rejected(period: timedelta) -> None:
    # GIVEN a run
    runs = _runs("2026-12-10T03:10:00+00:00")

    # WHEN / THEN a zero or negative period raises
    with pytest.raises(ValueError):
        observed_intervals(runs, window=WINDOW, period=period)


def test_master_manifest_mixed_into_status_runs_is_rejected() -> None:
    # GIVEN two complete status runs with one complete master (charger_info) run between them
    runs = [
        _manifest(_utc("2026-12-10T03:10:00+00:00")),
        _master(_utc("2026-12-10T03:15:00+00:00")),
        _manifest(_utc("2026-12-10T03:20:00+00:00")),
    ]

    # WHEN / THEN computing observed intervals raises
    with pytest.raises(ValueError):
        observed_intervals(runs, window=WINDOW, period=PERIOD)


def test_truncated_master_manifest_is_rejected_too() -> None:
    # GIVEN a complete status run and a master run that wrote 3 of its 8 pages
    runs = [
        _manifest(_utc("2026-12-10T03:10:00+00:00")),
        _master(_utc("2026-12-10T03:15:00+00:00"), pages=[1, 2, 3], expected_pages=8),
    ]
    assert runs[1].truncated

    # WHEN / THEN computing observed intervals raises, though a truncated run adds no time
    with pytest.raises(ValueError):
        observed_intervals(runs, window=WINDOW, period=PERIOD)


# --- hour_cells ---

# 2026-11-16 (Mon) .. 2026-12-13 (Sun), KST
FOUR_WEEKS = AggWindow(start_date=date(2026, 11, 16), end_date=date(2026, 12, 13), weeks=4)
HOUR = timedelta(hours=1)


def _seconds_by_start(cells: list[HourCell]) -> dict[datetime, int]:
    return {c.start: c.observed_seconds for c in cells}


def test_four_week_window_gives_672_cells_from_window_start_to_one_hour_before_end() -> None:
    # GIVEN a four-week window observed throughout
    intervals = [Interval(FOUR_WEEKS.start.astimezone(UTC), FOUR_WEEKS.end.astimezone(UTC))]

    # WHEN hour cells are built
    cells = hour_cells(intervals, window=FOUR_WEEKS)

    # THEN there are 4 x 7 x 24 cells, earliest first, one hour apart
    assert len(cells) == 672
    assert cells[0].start == FOUR_WEEKS.start
    assert cells[-1].start == FOUR_WEEKS.end - HOUR
    for earlier, later in zip(cells, cells[1:], strict=False):
        assert later.start - earlier.start == HOUR


def test_fully_observed_window_gives_3600_seconds_in_every_cell() -> None:
    # GIVEN one interval covering the whole window
    intervals = [Interval(FOUR_WEEKS.start.astimezone(UTC), FOUR_WEEKS.end.astimezone(UTC))]

    # WHEN hour cells are built
    cells = hour_cells(intervals, window=FOUR_WEEKS)

    # THEN every cell was observed for the full hour
    assert {c.observed_seconds for c in cells} == {3600}


def test_interval_inside_one_hour_fills_only_that_cell() -> None:
    # GIVEN an interval 02:10 .. 02:40 KST on 12-10
    intervals = [_iv("2026-12-10T02:10:00+09:00", "2026-12-10T02:40:00+09:00")]

    # WHEN hour cells are built
    cells = hour_cells(intervals, window=WINDOW)

    # THEN only the 02:00 cell has seconds, 1800 of them
    seconds = _seconds_by_start(cells)
    hit = _utc("2026-12-10T02:00:00+09:00")
    assert seconds[hit] == 1800
    assert all(s == 0 for start, s in seconds.items() if start != hit)


def test_two_intervals_in_one_hour_add_up() -> None:
    # GIVEN 00:00 .. 00:10 and 00:30 .. 00:50 KST on 12-10
    intervals = [
        _iv("2026-12-10T00:00:00+09:00", "2026-12-10T00:10:00+09:00"),
        _iv("2026-12-10T00:30:00+09:00", "2026-12-10T00:50:00+09:00"),
    ]

    # WHEN hour cells are built
    cells = hour_cells(intervals, window=WINDOW)

    # THEN the 00:00 cell has 600 + 1200 seconds
    assert _seconds_by_start(cells)[_utc("2026-12-10T00:00:00+09:00")] == 1800


def test_no_intervals_give_all_zero_cells_and_the_same_count() -> None:
    # GIVEN no observed time
    # WHEN hour cells are built
    cells = hour_cells([], window=FOUR_WEEKS)

    # THEN every cell is still there, with zero seconds
    assert len(cells) == 672
    assert {c.observed_seconds for c in cells} == {0}


def test_dow_and_hour_follow_kst_from_a_monday_start() -> None:
    # GIVEN a window starting on Monday 2026-11-16 KST (Sunday 15:00 UTC)
    # WHEN hour cells are built
    cells = hour_cells([], window=FOUR_WEEKS)

    # THEN the first 24 cells are Monday, the next 24 Tuesday, hours 0..23 in order
    assert [c.dow for c in cells[:24]] == [1] * 24
    assert [c.dow for c in cells[24:48]] == [2] * 24
    assert [c.hour for c in cells[:24]] == list(range(24))
    assert [c.hour for c in cells[24:48]] == list(range(24))
    assert [c.dow for c in cells[144:168]] == [7] * 24


def test_week_counts_seven_day_blocks_and_each_cell_appears_once_per_week() -> None:
    # GIVEN a four-week window
    # WHEN hour cells are built
    cells = hour_cells([], window=FOUR_WEEKS)

    # THEN the first 7 days are week 0, the next 7 week 1, and (dow, hour, week) is unique
    assert {c.week for c in cells[:168]} == {0}
    assert {c.week for c in cells[168:336]} == {1}
    assert [c.week for c in cells[::168]] == [0, 1, 2, 3]
    keys = [(c.dow, c.hour, c.week) for c in cells]
    assert len(set(keys)) == len(keys) == 672


def test_cell_starts_are_utc() -> None:
    # GIVEN a window and an interval given in KST
    intervals = [_iv("2026-12-10T02:10:00+09:00", "2026-12-10T02:40:00+09:00")]

    # WHEN hour cells are built
    cells = hour_cells(intervals, window=WINDOW)

    # THEN every start is UTC; the first is KST midnight of the first day
    assert all(c.start.tzinfo == UTC for c in cells)
    assert cells[0].start == datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
