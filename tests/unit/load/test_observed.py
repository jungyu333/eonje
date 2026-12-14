from datetime import UTC, date, datetime, timedelta

import pytest

from eonje.load.observed import AggWindow, Interval, agg_window, observed_intervals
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
