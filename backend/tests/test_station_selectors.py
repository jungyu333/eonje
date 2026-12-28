from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import connection
from pytest_django import DjangoAssertNumQueries

from mart.models import AggPeriod, AggStationHourly, AggStationSpeedHourly, Charger, Station
from pipeline.models import ChargerState
from stations.codes import StatusGroup, district_label, facility_label
from stations.occupancy import SessionSummary, Slot
from stations.restrictions import Restriction, RestrictionKind
from stations.selectors import (
    BySpeed,
    ChargerCount,
    CodeCount,
    OutputRange,
    StationPage,
    _assemble,
    _code_counts,
    _station_row,
    districts,
    facilities,
    station_detail,
    station_list,
)
from stations.sentences import Conclusion, Kind, Sentence

STAT_ID = "ME000001"
OTHER_STAT_ID = "ME000002"
OBSERVED_AT = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
# 2026-12-15 is a Tuesday. 11:30 UTC is 20:30 KST on the same day
NOW = datetime(2026, 12, 15, 11, 30, tzinfo=UTC)
# The KST slot of NOW, passed to _station_row as the current slot
TUESDAY_20H = Slot(dow=2, hour=20)


def _station(**overrides: Any) -> Station:
    values: dict[str, Any] = {
        "stat_id": STAT_ID,
        "kind": "H0",
        "parking_free": "Y",
        "limit_yn": "N",
    }
    values.update(overrides)
    return Station(**values)


def _charger(charger_id: str, **overrides: Any) -> Charger:
    values: dict[str, Any] = {
        "station_id": STAT_ID,
        "charger_id": charger_id,
        "chger_type": "06",
        "output_kw": 50,
        "speed": Charger.Speed.FAST,
    }
    values.update(overrides)
    return Charger(**values)


def _state(charger_id: str, status_code: str | None = "2", stat_id: str = STAT_ID) -> ChargerState:
    return ChargerState(
        stat_id=stat_id, charger_id=charger_id, status_code=status_code, observed_at=OBSERVED_AT
    )


def _period(**overrides: Any) -> AggPeriod:
    values: dict[str, Any] = {
        "period_start": date(2026, 11, 16),
        "period_end": date(2026, 12, 13),
        "weeks": 4,
        "computed_at": datetime(2026, 12, 13, 18, 30, tzinfo=UTC),
        "min_observable_weeks": 2,
    }
    values.update(overrides)
    return AggPeriod(**values)


def _row(dow: int = 1, hour: int = 0, **overrides: Any) -> AggStationHourly:
    values: dict[str, Any] = {
        "station_id": STAT_ID,
        "dow": dow,
        "hour": hour,
        "occupied_seconds": 1800,
        "observable_seconds": 3600,
        "observable_weeks": 4,
        "session_count": 2,
        "avg_session_seconds": 900,
    }
    values.update(overrides)
    return AggStationHourly(**values)


def _speed_row(
    speed: Charger.Speed, dow: int = 1, hour: int = 0, **overrides: Any
) -> AggStationSpeedHourly:
    values: dict[str, Any] = {
        "station_id": STAT_ID,
        "speed": speed,
        "dow": dow,
        "hour": hour,
        "occupied_seconds": 1800,
        "observable_seconds": 3600,
        "observable_weeks": 4,
        "session_count": 2,
        "avg_session_seconds": 900,
    }
    values.update(overrides)
    return AggStationSpeedHourly(**values)


# --- _assemble (no DB, unsaved model objects) ---


def test_chargers_keep_the_order_they_were_passed_in() -> None:
    # GIVEN chargers passed in a non-sorted order
    chargers = [_charger("03"), _charger("01"), _charger("02")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], [], now=NOW)

    # THEN the chargers come out in that same order
    assert [c.charger.charger_id for c in detail.chargers] == ["03", "01", "02"]


def test_charger_with_a_state_row_has_code_label_group_and_observed_at() -> None:
    # GIVEN a charger whose state row says status 3 (charging)
    chargers = [_charger("01")]
    states = [_state("01", "3")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], [], now=NOW)

    # THEN its status carries the code, its name, its group and the observed time
    status = detail.chargers[0].status
    assert status is not None
    assert status.status_code == "3"
    assert status.label == "충전중"
    assert status.group is StatusGroup.OCCUPIED
    assert status.observed_at == OBSERVED_AT


def test_charger_without_a_state_row_has_no_status() -> None:
    # GIVEN a charger with no state row
    chargers = [_charger("01")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], [], now=NOW)

    # THEN its status is None
    assert detail.chargers[0].status is None


def test_state_row_of_a_charger_missing_from_the_mart_is_ignored() -> None:
    # GIVEN one mart charger and state rows for it and for a charger the mart does not have
    chargers = [_charger("01")]
    states = [_state("01", "2"), _state("99", "3")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], [], now=NOW)

    # THEN only the mart charger is listed, with its own state
    assert [c.charger.charger_id for c in detail.chargers] == ["01"]
    status = detail.chargers[0].status
    assert status is not None
    assert status.status_code == "2"


def test_unknown_status_code_has_no_label_is_unknown_and_keeps_its_code() -> None:
    # GIVEN a charger whose state row has a code missing from the code table
    chargers = [_charger("01")]
    states = [_state("01", "7")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], [], now=NOW)

    # THEN the code is kept as received, with no name and the unknown group
    status = detail.chargers[0].status
    assert status is not None
    assert status.status_code == "7"
    assert status.label is None
    assert status.group is StatusGroup.UNKNOWN


def test_state_row_with_null_status_code_still_gives_a_status_in_the_unknown_group() -> None:
    # GIVEN a charger whose state row has no status code
    chargers = [_charger("01")]
    states = [_state("01", None)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], [], now=NOW)

    # THEN it has a status (it was observed) whose group is unknown
    status = detail.chargers[0].status
    assert status is not None
    assert status.status_code is None
    assert status.group is StatusGroup.UNKNOWN
    assert status.observed_at == OBSERVED_AT


def test_two_fast_one_slow_and_one_unknown_speed_count_as_four_two_and_one() -> None:
    # GIVEN two fast chargers, one slow and one of unknown speed
    chargers = [
        _charger("01", speed=Charger.Speed.FAST),
        _charger("02", speed=Charger.Speed.FAST),
        _charger("03", speed=Charger.Speed.SLOW),
        _charger("04", speed=None),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], [], now=NOW)

    # THEN the unknown one counts only in the total
    assert detail.charger_count == ChargerCount(total=4, fast=2, slow=1)


def test_output_range_is_the_lowest_and_highest_known_output() -> None:
    # GIVEN chargers of 7, 100 and 50 kW and one with no output
    chargers = [
        _charger("01", output_kw=7),
        _charger("02", output_kw=100),
        _charger("03", output_kw=None),
        _charger("04", output_kw=50),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], [], now=NOW)

    # THEN the range spans the known outputs and skips the missing one
    assert detail.output_kw == OutputRange(lowest=7, highest=100)


def test_output_range_is_empty_when_no_charger_has_a_known_output() -> None:
    # GIVEN chargers that all lack an output
    chargers = [_charger("01", output_kw=None), _charger("02", output_kw=None)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], [], now=NOW)

    # THEN both ends of the range are None
    assert detail.output_kw == OutputRange(lowest=None, highest=None)


def test_station_without_chargers_has_zero_total_and_an_empty_range() -> None:
    # GIVEN a station with no chargers
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, [], [], now=NOW)

    # THEN nothing is counted and the output range is empty
    assert detail.chargers == []
    assert detail.charger_count == ChargerCount(total=0, fast=0, slow=0)
    assert detail.output_kw == OutputRange(lowest=None, highest=None)


@pytest.mark.parametrize(
    ("kind", "label"), [("H0", "공동주택"), ("Z9", None)], ids=["H0", "unknown"]
)
def test_facility_code_is_named_from_the_code_table(kind: str, label: str | None) -> None:
    # GIVEN a station with a known or an unknown facility code
    station = _station(kind=kind)

    # WHEN the detail is assembled
    detail = _assemble(station, [], [], None, [], [], now=NOW)

    # THEN the known code has its name and the unknown one has none
    assert detail.facility_label == label


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Y", True), ("N", False), ("y", None), ("", None), (None, None)],
    ids=["Y", "N", "lower-y", "empty", "none"],
)
def test_parking_free_and_limit_yn_are_read_as_yes_no(
    value: str | None, expected: bool | None
) -> None:
    # GIVEN a station whose parking_free and limit_yn both hold the value
    station = _station(parking_free=value, limit_yn=value)

    # WHEN the detail is assembled
    detail = _assemble(station, [], [], None, [], [], now=NOW)

    # THEN both are translated: Y true, N false, anything else unknown
    assert detail.free_parking is expected
    assert detail.restricted is expected


def test_restricted_station_has_the_restriction_of_its_text() -> None:
    # GIVEN a station with limit_yn Y and a text about outsiders
    station = _station(limit_yn="Y", limit_detail="외부인 사용불가")

    # WHEN the detail is assembled
    detail = _assemble(station, [], [], None, [], [], now=NOW)

    # THEN its restriction is of the kind of that text, with the sentence of the kind
    assert detail.restriction == Restriction(
        kind=RestrictionKind.OUTSIDERS, text="외부인은 이용할 수 없어요"
    )


@pytest.mark.parametrize("limit_yn", ["N", "y", None], ids=["N", "lower-y", "none"])
def test_station_not_known_to_be_restricted_has_no_restriction(limit_yn: str | None) -> None:
    # GIVEN a station with the same text, but not with limit_yn Y
    station = _station(limit_yn=limit_yn, limit_detail="외부인 사용불가")

    # WHEN the detail is assembled
    detail = _assemble(station, [], [], None, [], [], now=NOW)

    # THEN there is none
    assert detail.restriction is None


def test_now_is_the_kst_slot_of_the_given_time() -> None:
    # GIVEN Tuesday 11:30 UTC, which is Tuesday 20:30 KST
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, [], [], now=NOW)

    # THEN the current slot is Tuesday (dow 2), hour 20
    assert detail.now == Slot(dow=2, hour=20)


def test_missing_period_gives_no_occupancy_but_keeps_now() -> None:
    # GIVEN no aggregation period, even though rows were passed
    rows = [_row(1, 0)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, rows, [], now=NOW)

    # THEN there is no occupancy, and the current slot is still there
    assert detail.occupancy is None
    assert detail.now == Slot(dow=2, hour=20)


def test_period_without_rows_gives_no_occupancy() -> None:
    # GIVEN an aggregation period but no rows for this station
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), [], [], now=NOW)

    # THEN there is no occupancy
    assert detail.occupancy is None


def test_single_row_still_gives_all_168_cells() -> None:
    # GIVEN a period and a single aggregate row
    rows = [_row(3, 14)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, [], now=NOW)

    # THEN the occupancy has a cell for every hour of the week
    assert detail.occupancy is not None
    assert len(detail.occupancy.cells) == 7 * 24


@pytest.mark.parametrize(
    ("min_weeks", "insufficient"), [(2, True), (1, False)], ids=["min-2", "min-1"]
)
def test_insufficiency_uses_the_periods_min_observable_weeks(
    min_weeks: int, insufficient: bool
) -> None:
    # GIVEN a Monday 0h row observable for one week, and a period with the given threshold
    rows = [_row(1, 0, observable_weeks=1)]
    period = _period(min_observable_weeks=min_weeks)

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], period, rows, [], now=NOW)

    # THEN the Monday 0h cell is insufficient only when the threshold is above one week
    assert detail.occupancy is not None
    cell = detail.occupancy.cells[0].cell
    assert (cell.dow, cell.hour) == (1, 0)
    assert cell.insufficient is insufficient


def test_sessions_sum_the_cells() -> None:
    # GIVEN 2 sessions of 600 s at Monday 0h and 3 sessions of 1200 s at Monday 1h
    rows = [
        _row(1, 0, session_count=2, avg_session_seconds=600),
        _row(1, 1, session_count=3, avg_session_seconds=1200),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, [], now=NOW)

    # THEN there are 5 sessions averaging (2*600 + 3*1200) / 5 = 960 s
    assert detail.occupancy is not None
    assert detail.occupancy.sessions == SessionSummary(session_count=5, avg_session_seconds=960)


# --- _assemble: by_speed (no DB, unsaved model objects) ---


def test_with_fast_and_slow_rows_each_pattern_takes_its_cells_from_its_own_rows() -> None:
    # GIVEN Monday 0h at 50% overall, 25% for fast chargers and 75% for slow ones
    rows = [_row(1, 0, occupied_seconds=1800, observable_seconds=3600)]
    speed_rows = [
        _speed_row(Charger.Speed.FAST, 1, 0, occupied_seconds=900, observable_seconds=3600),
        _speed_row(Charger.Speed.SLOW, 1, 0, occupied_seconds=2700, observable_seconds=3600),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, speed_rows, now=NOW)

    # THEN both speeds have a pattern and neither mixes in the other's or the overall rate
    fast = detail.by_speed.fast
    slow = detail.by_speed.slow
    assert fast is not None
    assert slow is not None
    fast_cell = fast.occupancy.cells[0].cell
    slow_cell = slow.occupancy.cells[0].cell
    assert (fast_cell.dow, fast_cell.hour) == (1, 0)
    assert fast_cell.rate == 0.25
    assert (slow_cell.dow, slow_cell.hour) == (1, 0)
    assert slow_cell.rate == 0.75


def test_speed_pattern_has_168_cells_and_the_ones_without_a_row_are_insufficient() -> None:
    # GIVEN a single fast row, Wednesday 14h, observable for 4 weeks
    speed_rows = [_speed_row(Charger.Speed.FAST, 3, 14)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), [], speed_rows, now=NOW)

    # THEN the fast pattern has every hour of the week, and only Wednesday 14h is sufficient
    fast = detail.by_speed.fast
    assert fast is not None
    cells = [pattern_cell.cell for pattern_cell in fast.occupancy.cells]
    assert [(c.dow, c.hour) for c in cells] == [(d, h) for d in range(1, 8) for h in range(24)]
    assert [(c.dow, c.hour) for c in cells if not c.insufficient] == [(3, 14)]


def test_speed_charger_count_is_the_number_of_chargers_of_that_speed() -> None:
    # GIVEN two fast chargers, one slow and one of unknown speed, with rows of both speeds
    chargers = [
        _charger("01", speed=Charger.Speed.FAST),
        _charger("02", speed=Charger.Speed.FAST),
        _charger("03", speed=Charger.Speed.SLOW),
        _charger("04", speed=None),
    ]
    speed_rows = [_speed_row(Charger.Speed.FAST), _speed_row(Charger.Speed.SLOW)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], _period(), [], speed_rows, now=NOW)

    # THEN fast counts 2 and slow 1: the charger of unknown speed is in neither
    assert detail.by_speed.fast is not None
    assert detail.by_speed.slow is not None
    assert detail.by_speed.fast.charger_count == 2
    assert detail.by_speed.slow.charger_count == 1


def test_with_rows_of_one_speed_only_the_other_speed_is_none() -> None:
    # GIVEN a fast and a slow charger, but rows of the fast speed only
    chargers = [_charger("01", speed=Charger.Speed.FAST), _charger("02", speed=Charger.Speed.SLOW)]
    speed_rows = [_speed_row(Charger.Speed.FAST, 1, 0), _speed_row(Charger.Speed.FAST, 1, 1)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], _period(), [_row(1, 0)], speed_rows, now=NOW)

    # THEN fast has a pattern and slow has none
    assert detail.by_speed.fast is not None
    assert detail.by_speed.slow is None


def test_without_speed_rows_both_speeds_are_none_and_the_overall_occupancy_stays() -> None:
    # GIVEN a period and overall rows, but no rows by speed
    rows = [_row(1, 0), _row(1, 1)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [_charger("01")], [], _period(), rows, [], now=NOW)

    # THEN there is no pattern by speed, and the overall occupancy is still there
    assert detail.by_speed == BySpeed(fast=None, slow=None)
    assert detail.occupancy is not None
    assert len(detail.occupancy.cells) == 7 * 24


def test_speed_pattern_is_there_even_without_overall_rows() -> None:
    # GIVEN a period and slow rows, but no overall rows
    speed_rows = [_speed_row(Charger.Speed.SLOW, 1, 0)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), [], speed_rows, now=NOW)

    # THEN there is no overall occupancy but the slow pattern is there
    assert detail.occupancy is None
    assert detail.by_speed.slow is not None
    assert detail.by_speed.slow.occupancy.cells[0].cell.rate == 0.5


def test_without_a_period_both_speeds_are_none_even_with_speed_rows() -> None:
    # GIVEN rows of both speeds but no aggregation period
    speed_rows = [_speed_row(Charger.Speed.FAST), _speed_row(Charger.Speed.SLOW)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, [_row(1, 0)], speed_rows, now=NOW)

    # THEN neither speed has a pattern
    assert detail.by_speed == BySpeed(fast=None, slow=None)


def test_speed_sessions_are_summed_from_the_rows_of_that_speed() -> None:
    # GIVEN overall rows with 9 sessions, fast rows with 2 sessions of 600 s and 3 of 1200 s,
    # and a slow row with 1 session of 3000 s
    rows = [_row(1, 0, session_count=9, avg_session_seconds=100)]
    speed_rows = [
        _speed_row(Charger.Speed.FAST, 1, 0, session_count=2, avg_session_seconds=600),
        _speed_row(Charger.Speed.FAST, 1, 1, session_count=3, avg_session_seconds=1200),
        _speed_row(Charger.Speed.SLOW, 1, 0, session_count=1, avg_session_seconds=3000),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, speed_rows, now=NOW)

    # THEN fast has 5 sessions averaging (2*600 + 3*1200) / 5 = 960 s, and slow its own one
    assert detail.by_speed.fast is not None
    assert detail.by_speed.slow is not None
    assert detail.by_speed.fast.occupancy.sessions == SessionSummary(
        session_count=5, avg_session_seconds=960
    )
    assert detail.by_speed.slow.occupancy.sessions == SessionSummary(
        session_count=1, avg_session_seconds=3000
    )


# --- _assemble: free_text of the cells (no DB, unsaved model objects) ---


def test_sufficient_cell_says_its_free_seats_from_its_rate_and_the_station_charger_count() -> None:
    # GIVEN 9 chargers and a Monday 0h row at 1500 s of 3600 s, a rate of 0.4167
    chargers = [_charger(f"{n:02d}") for n in range(1, 10)]
    rows = [_row(1, 0, occupied_seconds=1500, observable_seconds=3600)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], _period(), rows, [], now=NOW)

    # THEN the cell holds 0.4167 and says 5 of 9 are free (3.75 occupied rounds to 4)
    assert detail.occupancy is not None
    first = detail.occupancy.cells[0]
    assert first.cell.rate == 0.4167
    assert first.free_text == "보통 9대 중 5대가 비어 있어요"


def test_insufficient_cells_have_no_free_text() -> None:
    # GIVEN 4 chargers, a period needing 2 weeks, a Monday 0h row observable for 1 week and a
    # Monday 1h row observable for 4 weeks
    chargers = [_charger(f"{n:02d}") for n in range(1, 5)]
    rows = [_row(1, 0, observable_weeks=1), _row(1, 1, observable_weeks=4)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], _period(min_observable_weeks=2), rows, [], now=NOW)

    # THEN only the 1h cell has a sentence: the short one and the cells without a row have none
    assert detail.occupancy is not None
    with_text = [
        (c.cell.dow, c.cell.hour) for c in detail.occupancy.cells if c.free_text is not None
    ]
    assert with_text == [(1, 1)]
    assert all(c.free_text is None for c in detail.occupancy.cells if c.cell.insufficient)


def test_speed_cells_say_their_free_seats_out_of_the_chargers_of_that_speed() -> None:
    # GIVEN 9 chargers, 2 fast and 7 slow, and Monday 0h at 50% overall, for fast and for slow
    chargers = [_charger("01"), _charger("02")] + [
        _charger(f"{n:02d}", speed=Charger.Speed.SLOW) for n in range(3, 10)
    ]
    rows = [_row(1, 0, occupied_seconds=1800, observable_seconds=3600)]
    speed_rows = [
        _speed_row(Charger.Speed.FAST, 1, 0, occupied_seconds=1800, observable_seconds=3600),
        _speed_row(Charger.Speed.SLOW, 1, 0, occupied_seconds=1800, observable_seconds=3600),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], _period(), rows, speed_rows, now=NOW)

    # THEN each pattern counts its own chargers: 9 overall (4.5 occupied rounds to 5, 4 free),
    # 2 fast (1 occupied, 1 free) and 7 slow (3.5 occupied rounds to 4, 3 free)
    assert detail.occupancy is not None
    assert detail.by_speed.fast is not None
    assert detail.by_speed.slow is not None
    assert detail.occupancy.cells[0].free_text == "보통 9대 중 4대가 비어 있어요"
    assert detail.by_speed.fast.occupancy.cells[0].free_text == "보통 2대 중 1대가 비어 있어요"
    assert detail.by_speed.slow.occupancy.cells[0].free_text == "보통 7대 중 3대가 비어 있어요"


# --- _assemble: conclusion and days (no DB, unsaved model objects) ---

# The sentence rules themselves are covered by test_station_sentences.py. These tests look at which
# rows each sentence is made from. A rate of 0.7 is 2,520 of 3,600 s and 0.2 is 720 of 3,600 s: a
# day at 0.7 from 22h to 8h and 0.2 otherwise is busy from 22h to 8h.

WEEK = range(1, 8)
NIGHT = [22, 23, 0, 1, 2, 3, 4, 5, 6, 7]
# High for 14 hours from 21h, so quiet from 11h to 21h
NOT_MIDDAY = [21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
NO_DATA_SENTENCE = Sentence(kind=Kind.NO_DATA, text="아직 기록이 충분하지 않아요", highlight=None)
OUT_OF_SERVICE_CONCLUSION = Conclusion(
    all=Sentence(
        kind=Kind.OUT_OF_SERVICE, text="지금은 충전기가 모두 고장 상태예요", highlight=None
    ),
    weekday=None,
    weekend=None,
)
BUSY_NIGHT = Sentence(
    kind=Kind.BUSY, text="밤 10시부터 아침 8시까지 붐벼요", highlight="밤 10시부터 아침 8시까지"
)
QUIET_MIDDAY = Sentence(
    kind=Kind.QUIET, text="낮 11시부터 밤 9시까지 한가해요", highlight="낮 11시부터 밤 9시까지"
)
MOSTLY_FREE = Sentence(kind=Kind.MOSTLY_FREE, text="거의 늘 여유 있어요", highlight=None)
MOSTLY_FULL = Sentence(kind=Kind.MOSTLY_FULL, text="거의 늘 차 있어요", highlight=None)


def _occupied(hour: int, high_hours: list[int], high: int, low: int) -> int:
    return high if hour in high_hours else low


def _day_rows(
    dows: Iterable[int], high_hours: list[int], *, high: int = 2_520, low: int = 720
) -> list[AggStationHourly]:
    """Every hour of the days, occupied `high` of 3,600 s in high_hours and `low` otherwise."""
    return [
        _row(dow, hour, occupied_seconds=_occupied(hour, high_hours, high, low))
        for dow in dows
        for hour in range(24)
    ]


def _speed_day_rows(
    speed: Charger.Speed,
    dows: Iterable[int],
    high_hours: list[int],
    *,
    high: int = 2_520,
    low: int = 720,
) -> list[AggStationSpeedHourly]:
    """_day_rows for one speed."""
    return [
        _speed_row(speed, dow, hour, occupied_seconds=_occupied(hour, high_hours, high, low))
        for dow in dows
        for hour in range(24)
    ]


@pytest.mark.parametrize(
    ("period", "rows"),
    [(None, []), (None, [_row(1, 0)]), (_period(), [])],
    ids=["no-period-no-rows", "no-period-with-rows", "period-no-rows"],
)
def test_without_an_aggregate_the_conclusion_is_no_data_and_days_are_none(
    period: AggPeriod | None, rows: list[AggStationHourly]
) -> None:
    # GIVEN a station in service with no period, no rows, or both missing
    # WHEN the detail is assembled
    detail = _assemble(_station(), [_charger("01")], [], period, rows, [], now=NOW)

    # THEN the conclusion is still there and says there is not enough record, and days is None
    assert detail.conclusion == Conclusion(all=NO_DATA_SENTENCE, weekday=None, weekend=None)
    assert detail.days is None


@pytest.mark.parametrize(
    ("period", "rows"),
    [(None, []), (_period(), _day_rows(WEEK, [], high=0, low=0))],
    ids=["no-aggregate", "never-occupied"],
)
def test_out_of_service_station_has_the_out_of_service_conclusion(
    period: AggPeriod | None, rows: list[AggStationHourly]
) -> None:
    # GIVEN chargers all in status 4 or 9, and no aggregate or rows that were never occupied
    chargers = [_charger("01"), _charger("02")]
    states = [_state("01", "4"), _state("02", "9")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, period, rows, [], now=NOW)

    # THEN the conclusion is the out_of_service one, not a pattern or no_data
    assert detail.out_of_service is True
    assert detail.conclusion == OUT_OF_SERVICE_CONCLUSION


def test_days_are_seven_in_dow_order_from_1_to_7_even_with_a_single_row() -> None:
    # GIVEN a period and one Wednesday row
    rows = [_row(3, 14)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, [], now=NOW)

    # THEN there is a sentence for each day from Monday (1) to Sunday (7)
    assert detail.days is not None
    assert [day.dow for day in detail.days] == [1, 2, 3, 4, 5, 6, 7]


def test_weekday_sentence_comes_from_monday_to_friday_and_weekend_from_saturday_and_sunday() -> (
    None
):
    # GIVEN Monday to Friday busy from 22h to 8h, and Saturday and Sunday quiet from 11h to 21h
    rows = _day_rows(range(1, 6), NIGHT) + _day_rows([6, 7], NOT_MIDDAY)

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, [], now=NOW)

    # THEN each group is said from its own days
    assert detail.conclusion == Conclusion(
        all=None,
        weekday=Sentence(
            kind=Kind.BUSY,
            text="평일은 밤 10시부터 아침 8시까지 붐벼요",
            highlight="밤 10시부터 아침 8시까지",
        ),
        weekend=Sentence(
            kind=Kind.QUIET,
            text="주말은 낮 11시부터 밤 9시까지 한가해요",
            highlight="낮 11시부터 밤 9시까지",
        ),
    )


def test_each_day_sentence_comes_from_that_days_rows_only() -> None:
    # GIVEN Monday busy from 22h to 8h, Wednesday quiet from 11h to 21h, and no other day
    rows = _day_rows([1], NIGHT) + _day_rows([3], NOT_MIDDAY)

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, [], now=NOW)

    # THEN Monday and Wednesday have their own sentence and the other days have no data
    assert detail.days is not None
    assert [(day.dow, day.sentence) for day in detail.days] == [
        (1, BUSY_NIGHT),
        (2, NO_DATA_SENTENCE),
        (3, QUIET_MIDDAY),
        (4, NO_DATA_SENTENCE),
        (5, NO_DATA_SENTENCE),
        (6, NO_DATA_SENTENCE),
        (7, NO_DATA_SENTENCE),
    ]


def test_speed_conclusion_and_days_come_from_the_rows_of_that_speed() -> None:
    # GIVEN every hour at 0.1 overall, fast busy from 22h to 8h and slow at 0.7, on every day
    rows = _day_rows(WEEK, [], low=360)
    speed_rows = _speed_day_rows(Charger.Speed.FAST, WEEK, NIGHT) + _speed_day_rows(
        Charger.Speed.SLOW, WEEK, [], low=2_520
    )

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, speed_rows, now=NOW)

    # THEN the station is mostly free, fast is busy at night and slow is mostly full
    fast = detail.by_speed.fast
    slow = detail.by_speed.slow
    assert fast is not None
    assert slow is not None
    assert detail.conclusion == Conclusion(all=MOSTLY_FREE, weekday=None, weekend=None)
    assert fast.conclusion == Conclusion(all=BUSY_NIGHT, weekday=None, weekend=None)
    assert slow.conclusion == Conclusion(all=MOSTLY_FULL, weekday=None, weekend=None)
    assert [(day.dow, day.sentence) for day in fast.days] == [(dow, BUSY_NIGHT) for dow in WEEK]
    assert [(day.dow, day.sentence) for day in slow.days] == [(dow, MOSTLY_FULL) for dow in WEEK]


def test_speed_conclusion_of_an_out_of_service_station_is_out_of_service() -> None:
    # GIVEN a fast charger in status 4, and overall and fast rows never occupied
    chargers = [_charger("01", speed=Charger.Speed.FAST)]
    states = [_state("01", "4")]
    rows = _day_rows(WEEK, [], high=0, low=0)
    speed_rows = _speed_day_rows(Charger.Speed.FAST, WEEK, [], high=0, low=0)

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, _period(), rows, speed_rows, now=NOW)

    # THEN the fast conclusion is the out_of_service one too
    assert detail.by_speed.fast is not None
    assert detail.by_speed.fast.conclusion == OUT_OF_SERVICE_CONCLUSION


# --- station_detail (DB) ---

# The pipeline (eonje) writes charger_state and the backend only reads it, so its rows are written
# with plain SQL, not through the model (as in test_pipeline_models.py).


def _insert_state(stat_id: str, charger_id: str, status_code: str | None) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO charger_state (stat_id, charger_id, status_code, observed_at)"
            " VALUES (%s, %s, %s, %s)",
            [stat_id, charger_id, status_code, OBSERVED_AT],
        )


def _save_station(stat_id: str = STAT_ID) -> None:
    _station(stat_id=stat_id).save()


def _save_charger(charger_id: str, stat_id: str = STAT_ID, **overrides: Any) -> None:
    _charger(charger_id, station_id=stat_id, **overrides).save()


def _save_row(dow: int, hour: int, stat_id: str = STAT_ID, **overrides: Any) -> None:
    _row(dow, hour, station_id=stat_id, **overrides).save()


def _save_speed_row(
    speed: Charger.Speed, dow: int, hour: int, stat_id: str = STAT_ID, **overrides: Any
) -> None:
    _speed_row(speed, dow, hour, station_id=stat_id, **overrides).save()


@pytest.mark.django_db
def test_station_with_everything_is_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a fast and a slow charger, their states, a period, an aggregate row
    # and an aggregate row of each speed
    _save_station()
    _save_charger("01", speed=Charger.Speed.FAST)
    _save_charger("02", speed=Charger.Speed.SLOW)
    _insert_state(STAT_ID, "01", "2")
    _insert_state(STAT_ID, "02", "2")
    _period().save()
    _save_row(1, 0)
    _save_speed_row(Charger.Speed.FAST, 1, 0)
    _save_speed_row(Charger.Speed.SLOW, 1, 0)

    # WHEN its detail is read
    with django_assert_num_queries(6):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN it is complete, with a pattern of each speed
    assert detail is not None
    assert detail.occupancy is not None
    assert detail.by_speed.fast is not None
    assert detail.by_speed.slow is not None


@pytest.mark.django_db
def test_station_with_a_whole_week_of_rows_is_still_read_in_six_queries_with_its_sentences(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a fast charger, a period, and overall and fast rows for all 168 hours,
    # busy from 22h to 8h
    _save_station()
    _save_charger("01", speed=Charger.Speed.FAST)
    _insert_state(STAT_ID, "01", "2")
    _period().save()
    AggStationHourly.objects.bulk_create(_day_rows(WEEK, NIGHT))
    AggStationSpeedHourly.objects.bulk_create(_speed_day_rows(Charger.Speed.FAST, WEEK, NIGHT))

    # WHEN its detail is read
    with django_assert_num_queries(6):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN the conclusion and the days are made without another query
    assert detail is not None
    assert detail.conclusion == Conclusion(all=BUSY_NIGHT, weekday=None, weekend=None)
    assert detail.days is not None
    assert len(detail.days) == 7
    assert detail.by_speed.fast is not None
    assert detail.by_speed.fast.conclusion == Conclusion(all=BUSY_NIGHT, weekday=None, weekend=None)


@pytest.mark.django_db
def test_station_without_a_period_is_read_in_four_queries_with_no_occupancy(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a charger, an aggregate row and a fast row, but an empty agg_period
    _save_station()
    _save_charger("01")
    _insert_state(STAT_ID, "01", "2")
    _save_row(1, 0)
    _save_speed_row(Charger.Speed.FAST, 1, 0)

    # WHEN its detail is read
    with django_assert_num_queries(4):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN there is a result without occupancy, overall or by speed
    assert detail is not None
    assert detail.occupancy is None
    assert detail.by_speed == BySpeed(fast=None, slow=None)


@pytest.mark.django_db
def test_missing_station_is_none_after_one_query(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN no station with the key
    # WHEN its detail is read
    with django_assert_num_queries(1):
        detail = station_detail("ME999999", now=NOW)

    # THEN there is none
    assert detail is None


@pytest.mark.django_db
def test_stat_id_with_a_nul_character_is_none_without_a_query(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a key holding a NUL character, which Postgres cannot take as text
    # WHEN its detail is read
    with django_assert_num_queries(0):
        detail = station_detail("ME\x00001", now=NOW)

    # THEN there is none
    assert detail is None


@pytest.mark.django_db
def test_charger_marked_deleted_is_left_out_of_the_list_and_counts() -> None:
    # GIVEN chargers with del_yn Y, N and NULL
    _save_station()
    _save_charger("01", del_yn="Y", output_kw=200)
    _save_charger("02", del_yn="N", output_kw=50)
    _save_charger("03", del_yn=None, output_kw=7, speed=Charger.Speed.SLOW)

    # WHEN the detail is read
    detail = station_detail(STAT_ID, now=NOW)

    # THEN only the Y charger is gone from the list, the counts and the output range
    assert detail is not None
    assert [c.charger.charger_id for c in detail.chargers] == ["02", "03"]
    assert detail.charger_count == ChargerCount(total=2, fast=1, slow=1)
    assert detail.output_kw == OutputRange(lowest=7, highest=50)


@pytest.mark.django_db
def test_station_whose_chargers_are_all_deleted_has_a_result_with_no_chargers() -> None:
    # GIVEN a station whose chargers are all marked deleted
    _save_station()
    _save_charger("01", del_yn="Y")
    _save_charger("02", del_yn="Y")

    # WHEN the detail is read
    detail = station_detail(STAT_ID, now=NOW)

    # THEN the station is there with an empty charger list
    assert detail is not None
    assert detail.station.stat_id == STAT_ID
    assert detail.chargers == []
    assert detail.charger_count == ChargerCount(total=0, fast=0, slow=0)


@pytest.mark.django_db
def test_chargers_are_in_charger_id_order_whatever_the_insert_order() -> None:
    # GIVEN chargers inserted as 03, 01, 02
    _save_station()
    for charger_id in ["03", "01", "02"]:
        _save_charger(charger_id)

    # WHEN the detail is read
    detail = station_detail(STAT_ID, now=NOW)

    # THEN they come out sorted by charger_id
    assert detail is not None
    assert [c.charger.charger_id for c in detail.chargers] == ["01", "02", "03"]


@pytest.mark.django_db
def test_chargers_states_and_rows_of_another_station_are_not_mixed_in() -> None:
    # GIVEN two stations, each with charger 01, a state and a Monday 0h row of its own
    _save_station(STAT_ID)
    _save_station(OTHER_STAT_ID)
    _save_charger("01", STAT_ID)
    _save_charger("01", OTHER_STAT_ID)
    _save_charger("02", OTHER_STAT_ID)
    _insert_state(STAT_ID, "01", "2")
    _insert_state(OTHER_STAT_ID, "01", "3")
    _period().save()
    _save_row(1, 0, STAT_ID, session_count=1, avg_session_seconds=600)
    _save_row(1, 0, OTHER_STAT_ID, session_count=9, avg_session_seconds=3000)

    # WHEN the first station's detail is read
    detail = station_detail(STAT_ID, now=NOW)

    # THEN it holds only its own charger, state and row
    assert detail is not None
    assert [c.charger.charger_id for c in detail.chargers] == ["01"]
    status = detail.chargers[0].status
    assert status is not None
    assert status.status_code == "2"
    assert detail.occupancy is not None
    assert detail.occupancy.sessions == SessionSummary(session_count=1, avg_session_seconds=600)


@pytest.mark.django_db
def test_speed_rows_of_another_station_are_not_mixed_in() -> None:
    # GIVEN two stations, each with a fast Monday 0h row of its own
    _save_station(STAT_ID)
    _save_station(OTHER_STAT_ID)
    _period().save()
    _save_speed_row(Charger.Speed.FAST, 1, 0, STAT_ID, session_count=1, avg_session_seconds=600)
    _save_speed_row(
        Charger.Speed.FAST, 1, 0, OTHER_STAT_ID, session_count=9, avg_session_seconds=3000
    )
    _save_speed_row(Charger.Speed.SLOW, 1, 0, OTHER_STAT_ID)

    # WHEN the first station's detail is read
    detail = station_detail(STAT_ID, now=NOW)

    # THEN its fast pattern holds only its own row, and the other station's slow row is not its
    assert detail is not None
    assert detail.by_speed.fast is not None
    assert detail.by_speed.fast.occupancy.sessions == SessionSummary(
        session_count=1, avg_session_seconds=600
    )
    assert detail.by_speed.slow is None


# --- _station_row (no DB, unsaved model objects) ---


def test_counts_by_speed_give_total_fast_and_slow() -> None:
    # GIVEN 2 fast, 3 slow and 1 charger of unknown speed
    chargers_by_speed: dict[str | None, int] = {
        Charger.Speed.FAST: 2,
        Charger.Speed.SLOW: 3,
        None: 1,
    }

    # WHEN the row is assembled
    row = _station_row(
        _station(),
        chargers_by_speed,
        [],
        None,
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN the unknown one counts only in the total
    assert row.charger_count == ChargerCount(total=6, fast=2, slow=3)


def test_empty_counts_give_all_zero() -> None:
    # GIVEN no charger counts
    # WHEN the row is assembled
    row = _station_row(
        _station(),
        {},
        [],
        _period(),
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN every count is zero
    assert row.charger_count == ChargerCount(total=0, fast=0, slow=0)


def test_row_without_a_period_has_no_today_even_with_rows() -> None:
    # GIVEN aggregate rows for today but no aggregation period
    rows = [_row(2, 0), _row(2, 1)]

    # WHEN the row is assembled
    row = _station_row(
        _station(),
        {},
        rows,
        None,
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN there is no day strip
    assert row.today is None


def test_row_without_aggregate_rows_has_no_today_even_with_a_period() -> None:
    # GIVEN an aggregation period but no rows for this station
    # WHEN the row is assembled
    row = _station_row(
        _station(),
        {},
        [],
        _period(),
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN there is no day strip
    assert row.today is None


def test_row_today_levels_are_24_levels_of_the_today_rates() -> None:
    # GIVEN Tuesday rows at 0h-4h in each band and a 5h row observable for too few weeks
    rows = [
        _row(2, 0, occupied_seconds=180, observable_seconds=3600),
        _row(2, 1, occupied_seconds=900, observable_seconds=3600),
        _row(2, 2, occupied_seconds=1800, observable_seconds=3600),
        _row(2, 3, occupied_seconds=2520, observable_seconds=3600),
        _row(2, 4, occupied_seconds=3240, observable_seconds=3600),
        _row(2, 5, occupied_seconds=1800, observable_seconds=3600, observable_weeks=1),
    ]

    # WHEN the row of Tuesday is assembled with a period needing 2 weeks
    row = _station_row(
        _station(),
        {},
        rows,
        _period(min_observable_weeks=2),
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN today holds the rates and today_levels their levels, hour by hour, 24 each
    assert row.today == [0.05, 0.25, 0.5, 0.7, 0.9] + [None] * 19
    assert row.today_levels == [1, 2, 3, 4, 5] + [None] * 19


def test_row_without_aggregate_rows_has_neither_today_nor_today_levels() -> None:
    # GIVEN an aggregation period but no rows for this station
    # WHEN the row is assembled
    row = _station_row(
        _station(),
        {},
        [],
        _period(),
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # THEN both the day strip and its levels are None
    assert row.today is None
    assert row.today_levels is None


@pytest.mark.parametrize(
    ("limit_yn", "expected"),
    [("Y", True), ("N", False), (None, None)],
    ids=["Y", "N", "null"],
)
def test_row_restricted_is_true_for_y_false_for_n_and_none_for_null(
    limit_yn: str | None, expected: bool | None
) -> None:
    # GIVEN a station whose limit_yn holds the value
    station = _station(limit_yn=limit_yn)

    # WHEN the row is assembled
    row = _station_row(
        station, {}, [], None, slot=TUESDAY_20H, speed=None, abnormal_count=0, occupied_seconds=0
    )

    # THEN restricted is the translated value
    assert row.restricted is expected


# --- station_list (DB) ---

ZSCODE = "11110"
OTHER_ZSCODE = "11140"
# 2026-12-15 is a Tuesday. 15:30 UTC is Wednesday 00:30 KST
NOW_WEDNESDAY_KST = datetime(2026, 12, 15, 15, 30, tzinfo=UTC)


def _sid(n: int) -> str:
    return f"ME{n:06d}"


def _save_listed(
    stat_id: str,
    name: str | None = "S",
    *,
    addr: str | None = None,
    zscode: str = ZSCODE,
    kind: str | None = "H0",
    limit_yn: str | None = "N",
    charger: bool = True,
) -> None:
    # Only stations with a charger not marked deleted are listed, so a fast charger 01 is saved
    # with the station unless the test saves its own (charger=False)
    _station(
        stat_id=stat_id, stat_nm=name, addr=addr, zscode=zscode, kind=kind, limit_yn=limit_yn
    ).save()
    if charger:
        _save_charger("01", stat_id)


def _ids(page: StationPage) -> list[str]:
    return [row.station.stat_id for row in page.stations]


@pytest.mark.django_db
def test_no_filter_lists_every_station_with_a_charger() -> None:
    # GIVEN three stations with a charger each, in different districts and facilities
    _save_listed(_sid(1), "A", zscode=ZSCODE, kind="H0")
    _save_listed(_sid(2), "B", zscode=OTHER_ZSCODE, kind="A0")
    _save_listed(_sid(3), "C", zscode="11170", kind=None)

    # WHEN the list is read without filters
    page = station_list(now=NOW)

    # THEN all of them are there
    assert page.count == 3
    assert _ids(page) == [_sid(1), _sid(2), _sid(3)]


@pytest.mark.django_db
def test_two_zscodes_list_stations_in_either_district() -> None:
    # GIVEN stations in three districts
    _save_listed(_sid(1), "A", zscode=ZSCODE)
    _save_listed(_sid(2), "B", zscode=OTHER_ZSCODE)
    _save_listed(_sid(3), "C", zscode="11170")

    # WHEN the list is filtered by two of the districts
    page = station_list(zscodes=[ZSCODE, OTHER_ZSCODE], now=NOW)

    # THEN the stations in either one are listed
    assert page.count == 2
    assert _ids(page) == [_sid(1), _sid(2)]


@pytest.mark.django_db
def test_two_kinds_list_stations_of_either_facility() -> None:
    # GIVEN stations of three facility kinds
    _save_listed(_sid(1), "A", kind="H0")
    _save_listed(_sid(2), "B", kind="A0")
    _save_listed(_sid(3), "C", kind="B0")

    # WHEN the list is filtered by two of the kinds
    page = station_list(kinds=["H0", "A0"], now=NOW)

    # THEN the stations of either kind are listed
    assert page.count == 2
    assert _ids(page) == [_sid(1), _sid(2)]


@pytest.mark.django_db
def test_zscodes_and_kinds_together_list_only_stations_matching_both() -> None:
    # GIVEN stations that match the district, the kind, or both
    _save_listed(_sid(1), "A", zscode=ZSCODE, kind="H0")
    _save_listed(_sid(2), "B", zscode=ZSCODE, kind="A0")
    _save_listed(_sid(3), "C", zscode=OTHER_ZSCODE, kind="H0")

    # WHEN the list is filtered by both
    page = station_list(zscodes=[ZSCODE], kinds=["H0"], now=NOW)

    # THEN only the station matching both is listed
    assert page.count == 1
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_unknown_zscode_is_not_an_error_but_an_empty_list() -> None:
    # GIVEN a station in a known district
    _save_listed(_sid(1), "A", zscode=ZSCODE)

    # WHEN the list is filtered by a district code no station has
    page = station_list(zscodes=["99999"], now=NOW)

    # THEN nothing is listed
    assert page.count == 0
    assert page.stations == []


@pytest.mark.django_db
def test_speed_fast_lists_only_stations_with_a_fast_charger() -> None:
    # GIVEN a station with a fast charger, one with only slow ones and one with none
    _save_listed(_sid(1), "A", charger=False)
    _save_listed(_sid(2), "B", charger=False)
    _save_listed(_sid(3), "C", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _save_charger("01", _sid(2), speed=Charger.Speed.SLOW)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN only the station with a fast charger is listed
    assert page.count == 1
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_station_whose_only_fast_charger_is_deleted_is_left_out_of_speed_fast() -> None:
    # GIVEN a station whose fast charger is marked deleted and whose slow one is not
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST, del_yn="Y")
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW, del_yn="N")

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the station is not listed
    assert page.count == 0
    assert page.stations == []


@pytest.mark.django_db
def test_fast_charger_with_null_del_yn_counts_for_speed_fast() -> None:
    # GIVEN a station whose only fast charger has no deletion mark at all
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST, del_yn=None)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the station is listed
    assert page.count == 1
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_station_with_many_fast_chargers_appears_once_under_speed() -> None:
    # GIVEN a station with three fast chargers and another with one
    _save_listed(_sid(1), "A", charger=False)
    _save_listed(_sid(2), "B", charger=False)
    for charger_id in ["01", "02", "03"]:
        _save_charger(charger_id, _sid(1), speed=Charger.Speed.FAST)
    _save_charger("01", _sid(2), speed=Charger.Speed.FAST)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN each station is counted and listed once
    assert page.count == 2
    assert _ids(page) == [_sid(1), _sid(2)]


@pytest.mark.django_db
def test_speed_and_zscodes_together_list_only_stations_matching_both() -> None:
    # GIVEN fast stations in two districts and a slow one in the chosen district
    _save_listed(_sid(1), "A", zscode=ZSCODE, charger=False)
    _save_listed(_sid(2), "B", zscode=OTHER_ZSCODE, charger=False)
    _save_listed(_sid(3), "C", zscode=ZSCODE, charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_charger("01", _sid(2), speed=Charger.Speed.FAST)
    _save_charger("01", _sid(3), speed=Charger.Speed.SLOW)

    # WHEN the list is filtered by fast and the district
    page = station_list(speed=Charger.Speed.FAST, zscodes=[ZSCODE], now=NOW)

    # THEN only the fast station in that district is listed
    assert page.count == 1
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_speed_slow_lists_only_stations_with_a_slow_charger_not_marked_deleted() -> None:
    # GIVEN a station with a fast charger only, one with a slow charger, one whose slow charger is
    # deleted next to a live fast one, and one with no chargers
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_listed(_sid(2), "B", charger=False)
    _save_charger("01", _sid(2), speed=Charger.Speed.SLOW)
    _save_listed(_sid(3), "C", charger=False)
    _save_charger("01", _sid(3), speed=Charger.Speed.SLOW, del_yn="Y")
    _save_charger("02", _sid(3), speed=Charger.Speed.FAST)
    _save_listed(_sid(4), "D", charger=False)

    # WHEN the list is filtered by slow
    page = station_list(speed=Charger.Speed.SLOW, now=NOW)

    # THEN only the station with a live slow charger is listed and counted
    assert _ids(page) == [_sid(2)]
    assert page.count == 1


# --- station_list: stations without chargers (design.md section 9, "찾기에 더한 것") ---


@pytest.mark.django_db
def test_station_without_chargers_is_left_out_of_the_list_and_the_count() -> None:
    # GIVEN a station with no chargers next to one with a charger
    _save_listed(_sid(1), "A", charger=False)
    _save_listed(_sid(2), "B")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN only the station with a charger is listed and counted
    assert _ids(page) == [_sid(2)]
    assert page.count == 1


@pytest.mark.django_db
def test_station_whose_chargers_are_all_deleted_is_left_out_of_the_list_and_the_count() -> None:
    # GIVEN a station whose two chargers are both marked deleted, next to one with a charger
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), del_yn="Y")
    _save_charger("02", _sid(1), del_yn="Y")
    _save_listed(_sid(2), "B")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN only the station with a live charger is listed and counted
    assert _ids(page) == [_sid(2)]
    assert page.count == 1


@pytest.mark.parametrize("del_yn", ["N", None], ids=["N", "null"])
@pytest.mark.django_db
def test_station_with_one_charger_not_marked_deleted_is_listed(del_yn: str | None) -> None:
    # GIVEN a station with a deleted charger and one whose deletion mark is N or missing
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), del_yn="Y")
    _save_charger("02", _sid(1), del_yn=del_yn)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the station is listed and counted
    assert _ids(page) == [_sid(1)]
    assert page.count == 1


# --- station_list: restricted ---


def _save_limit_n_null_and_y() -> None:
    # Stations A, B and C whose limit_yn is N, NULL and Y, each with a charger
    _save_listed(_sid(1), "A", limit_yn="N")
    _save_listed(_sid(2), "B", limit_yn=None)
    _save_listed(_sid(3), "C", limit_yn="Y")


@pytest.mark.django_db
def test_restricted_false_lists_stations_with_limit_n_or_null_and_leaves_out_y() -> None:
    # GIVEN stations whose limit_yn is N, NULL and Y
    _save_limit_n_null_and_y()

    # WHEN the list is filtered by restricted=False
    page = station_list(restricted=False, now=NOW)

    # THEN the N and NULL stations are listed and counted, the Y one is not
    assert _ids(page) == [_sid(1), _sid(2)]
    assert page.count == 2


@pytest.mark.django_db
def test_restricted_true_lists_only_stations_with_limit_y() -> None:
    # GIVEN stations whose limit_yn is N, NULL and Y
    _save_limit_n_null_and_y()

    # WHEN the list is filtered by restricted=True
    page = station_list(restricted=True, now=NOW)

    # THEN only the Y station is listed and counted
    assert _ids(page) == [_sid(3)]
    assert page.count == 1


@pytest.mark.django_db
def test_restricted_not_given_lists_stations_with_limit_n_null_and_y() -> None:
    # GIVEN stations whose limit_yn is N, NULL and Y
    _save_limit_n_null_and_y()

    # WHEN the list is read without restricted
    page = station_list(now=NOW)

    # THEN all three are listed and counted
    assert _ids(page) == [_sid(1), _sid(2), _sid(3)]
    assert page.count == 3


@pytest.mark.django_db
def test_order_is_by_name_then_stat_id() -> None:
    # GIVEN stations inserted out of order, two of them with the same name
    _save_listed(_sid(4), "B")
    _save_listed(_sid(3), "A")
    _save_listed(_sid(1), "C")
    _save_listed(_sid(2), "A")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN they are sorted by name, and the tie by stat_id
    assert _ids(page) == [_sid(2), _sid(3), _sid(4), _sid(1)]


@pytest.mark.django_db
def test_stations_without_a_name_come_last() -> None:
    # GIVEN a nameless station with the smallest stat_id and two named ones
    _save_listed(_sid(1), None)
    _save_listed(_sid(2), "B")
    _save_listed(_sid(3), "A")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the nameless one is last
    assert _ids(page) == [_sid(3), _sid(2), _sid(1)]


# Names are compared with the Korean ICU collation: symbols, digits, Korean, then Latin with both
# cases together (design.md section 9). The names are from the production station list. Each test
# saves them with stat_ids rising in an order other than the expected one, so neither stat_id nor
# insertion order can give the expected list.


def _save_named(*names: str | None) -> None:
    for n, name in enumerate(names, start=1):
        _save_listed(_sid(n), name)


def _names(page: StationPage) -> list[str | None]:
    return [row.station.stat_nm for row in page.stations]


@pytest.mark.django_db
def test_korean_names_are_in_dictionary_order_whatever_their_length() -> None:
    # GIVEN Korean names of two to six syllables, saved against dictionary order
    _save_named("협인", "주택", "경찰청", "가든타워빌딩")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN they are in dictionary order, not shortest first
    assert _names(page) == ["가든타워빌딩", "경찰청", "주택", "협인"]


@pytest.mark.django_db
def test_korean_names_come_before_latin_names() -> None:
    # GIVEN a Latin name saved before a Korean name that starts late in the Korean alphabet
    _save_named("AK타워", "힐탑오피스텔")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the Korean name comes first
    assert _names(page) == ["힐탑오피스텔", "AK타워"]


@pytest.mark.django_db
def test_names_starting_with_a_digit_come_before_korean_names() -> None:
    # GIVEN a Korean name saved before a name starting with a digit
    _save_named("가든타워빌딩", "1964빌딩")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the digit name comes first
    assert _names(page) == ["1964빌딩", "가든타워빌딩"]


@pytest.mark.django_db
def test_names_starting_with_a_symbol_come_before_names_starting_with_a_digit() -> None:
    # GIVEN a digit name saved before two names starting with a symbol
    _save_named("1964빌딩", "(22년) 개포운수", "_94빌딩")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN both symbol names come before the digit name, not sorted by the digits after the symbol
    assert _names(page) == ["_94빌딩", "(22년) 개포운수", "1964빌딩"]


@pytest.mark.django_db
def test_latin_names_of_mixed_case_stay_together() -> None:
    # GIVEN Latin names in both cases, which byte order would split as DMC, YTN, dmc
    _save_named("YTN 상암", "DMC타워", "dmc래미안")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN dmc and DMC are side by side (the Korean part after them decides) and YTN is last
    assert _names(page) == ["dmc래미안", "DMC타워", "YTN 상암"]


@pytest.mark.django_db
def test_digits_inside_a_name_do_not_change_the_order() -> None:
    # GIVEN Korean names with a number in the middle or at the end
    _save_named("서울대학교 (942동)", "가락2동주민센터", "우성캐릭터199")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN they are in dictionary order of their Korean start
    assert _names(page) == ["가락2동주민센터", "서울대학교 (942동)", "우성캐릭터199"]


@pytest.mark.django_db
def test_stations_with_the_same_korean_name_are_ordered_by_stat_id() -> None:
    # GIVEN two stations named 경찰청, the larger stat_id saved first, and a 협인 between them
    _save_listed(_sid(3), "경찰청")
    _save_listed(_sid(2), "협인")
    _save_listed(_sid(1), "경찰청")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the two 경찰청 come first, the smaller stat_id first
    assert _ids(page) == [_sid(1), _sid(3), _sid(2)]


@pytest.mark.django_db
def test_nameless_stations_come_after_symbol_digit_korean_and_latin_names() -> None:
    # GIVEN a nameless station with the smallest stat_id and names of every kind
    _save_named(None, "AK타워", "협인", "1964빌딩", "_94빌딩")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the order is symbol, digit, Korean, Latin, and the nameless one is last
    assert _names(page) == ["_94빌딩", "1964빌딩", "협인", "AK타워", None]


@pytest.mark.django_db
def test_zscode_filter_keeps_the_name_order() -> None:
    # GIVEN names of every kind and a nameless station in one district, and 경찰청 in another
    _save_named(None, "AK타워", "협인", "1964빌딩", "_94빌딩", "가든타워빌딩")
    _save_listed(_sid(7), "경찰청", zscode=OTHER_ZSCODE)

    # WHEN the list is filtered by the first district
    page = station_list(zscodes=[ZSCODE], now=NOW)

    # THEN its stations come in the same order as without a filter
    assert _names(page) == ["_94빌딩", "1964빌딩", "가든타워빌딩", "협인", "AK타워", None]


def _save_five_named_a_to_e() -> list[str]:
    for n, name in enumerate("ABCDE", start=1):
        _save_listed(_sid(n), name)
    return [_sid(n) for n in range(1, 6)]


@pytest.mark.django_db
def test_page_two_of_size_two_is_the_third_and_fourth_rows() -> None:
    # GIVEN five stations named A to E
    ordered = _save_five_named_a_to_e()

    # WHEN page 2 of size 2 is read
    page = station_list(page=2, page_size=2, now=NOW)

    # THEN it holds the third and fourth stations
    assert _ids(page) == ordered[2:4]


@pytest.mark.django_db
def test_consecutive_pages_neither_overlap_nor_skip_rows() -> None:
    # GIVEN five stations named A to E
    ordered = _save_five_named_a_to_e()

    # WHEN pages 1, 2 and 3 of size 2 are read
    pages = [station_list(page=n, page_size=2, now=NOW) for n in (1, 2, 3)]

    # THEN together they list every station once, in order
    assert [sid for page in pages for sid in _ids(page)] == ordered


@pytest.mark.django_db
def test_count_is_the_filtered_total_on_every_page() -> None:
    # GIVEN five H0 stations and one A0 station
    _save_five_named_a_to_e()
    _save_listed(_sid(6), "F", kind="A0")

    # WHEN each page of the H0 filter is read
    counts = [station_list(kinds=["H0"], page=n, page_size=2, now=NOW).count for n in (1, 2, 3)]

    # THEN every page reports the filtered total
    assert counts == [5, 5, 5]


@pytest.mark.django_db
def test_page_past_the_end_is_empty_and_keeps_the_count() -> None:
    # GIVEN five stations
    _save_five_named_a_to_e()

    # WHEN a page past the last one is read
    page = station_list(page=4, page_size=2, now=NOW)

    # THEN it is empty and the count is unchanged
    assert page.stations == []
    assert page.count == 5


@pytest.mark.django_db
def test_huge_page_number_is_an_empty_page_without_an_error() -> None:
    # GIVEN five stations
    _save_five_named_a_to_e()

    # WHEN a page far beyond any database integer is read
    page = station_list(page=10**30, page_size=100, now=NOW)

    # THEN it is empty, not an error
    assert page.stations == []
    assert page.count == 5


@pytest.mark.django_db
def test_page_and_page_size_are_returned_as_given() -> None:
    # GIVEN five stations
    _save_five_named_a_to_e()

    # WHEN page 3 of size 2 is read
    page = station_list(page=3, page_size=2, now=NOW)

    # THEN the result echoes both
    assert (page.page, page.page_size) == (3, 2)


@pytest.mark.django_db
def test_charger_count_leaves_out_deleted_chargers() -> None:
    # GIVEN chargers with del_yn Y, N and NULL
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), del_yn="Y", speed=Charger.Speed.FAST)
    _save_charger("02", _sid(1), del_yn="N", speed=Charger.Speed.FAST)
    _save_charger("03", _sid(1), del_yn=None, speed=Charger.Speed.SLOW)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the Y charger is not counted
    assert page.stations[0].charger_count == ChargerCount(total=2, fast=1, slow=1)


@pytest.mark.django_db
def test_charger_of_unknown_speed_counts_only_in_the_total() -> None:
    # GIVEN a fast charger and one of unknown speed
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_charger("02", _sid(1), speed=None)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the unknown one is in the total only
    assert page.stations[0].charger_count == ChargerCount(total=2, fast=1, slow=0)


@pytest.mark.django_db
def test_speed_filter_keeps_the_whole_station_charger_count() -> None:
    # GIVEN a station with one fast and two slow chargers
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _save_charger("03", _sid(1), speed=Charger.Speed.SLOW)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN its count still includes the slow chargers
    assert page.stations[0].charger_count == ChargerCount(total=3, fast=1, slow=2)


@pytest.mark.django_db
def test_today_is_the_24_hours_of_nows_kst_weekday() -> None:
    # GIVEN a period, a Tuesday 5h row at 50% and a Monday 5h row at 25% (NOW is Tuesday KST)
    _save_listed(_sid(1), "A")
    _period().save()
    _save_row(2, 5, _sid(1), occupied_seconds=1800, observable_seconds=3600)
    _save_row(1, 5, _sid(1), occupied_seconds=900, observable_seconds=3600)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN today has 24 hours from Tuesday: 5h is 0.5 and the hours without rows are None
    today = page.stations[0].today
    assert today is not None
    assert len(today) == 24
    assert today[5] == 0.5
    assert [rate for hour, rate in enumerate(today) if hour != 5] == [None] * 23


@pytest.mark.django_db
def test_station_with_rows_only_for_other_weekdays_has_no_today() -> None:
    # GIVEN a period and a station whose rows are all for Wednesday (NOW is Tuesday KST)
    _save_listed(_sid(1), "A")
    _period().save()
    _save_row(3, 0, _sid(1))
    _save_row(3, 1, _sid(1))

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN it has no day strip
    assert page.stations[0].today is None


@pytest.mark.django_db
def test_tuesday_1530_utc_uses_the_wednesday_rows() -> None:
    # GIVEN a Tuesday 0h row at 25% and a Wednesday 0h row at 50%
    _save_listed(_sid(1), "A")
    _period().save()
    _save_row(2, 0, _sid(1), occupied_seconds=900, observable_seconds=3600)
    _save_row(3, 0, _sid(1), occupied_seconds=1800, observable_seconds=3600)

    # WHEN the list is read at Tuesday 15:30 UTC, which is Wednesday 00:30 KST
    page = station_list(now=NOW_WEDNESDAY_KST)

    # THEN the strip comes from Wednesday
    today = page.stations[0].today
    assert today is not None
    assert today[0] == 0.5


@pytest.mark.django_db
def test_station_without_aggregate_rows_has_no_today_and_stays_listed() -> None:
    # GIVEN a period, one station with a row for today and one with no rows
    _save_listed(_sid(1), "A")
    _save_listed(_sid(2), "B")
    _period().save()
    _save_row(2, 0, _sid(2))

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the station without rows is listed with no day strip
    assert _ids(page) == [_sid(1), _sid(2)]
    assert page.stations[0].today is None
    assert page.stations[1].today is not None


@pytest.mark.django_db
def test_without_a_period_the_page_has_no_period_and_no_row_has_today() -> None:
    # GIVEN two stations with rows for today but an empty agg_period
    _save_listed(_sid(1), "A")
    _save_listed(_sid(2), "B")
    _save_row(2, 0, _sid(1))
    _save_row(2, 0, _sid(2))

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN there is no period and every day strip is None
    assert page.period is None
    assert [row.today for row in page.stations] == [None, None]


@pytest.mark.parametrize(("min_weeks", "rate"), [(2, None), (1, 0.5)], ids=["min-2", "min-1"])
@pytest.mark.django_db
def test_insufficiency_in_today_uses_the_periods_min_observable_weeks(
    min_weeks: int, rate: float | None
) -> None:
    # GIVEN a Tuesday 0h row at 50% observable for one week, and a period with the given threshold
    _save_listed(_sid(1), "A")
    _period(min_observable_weeks=min_weeks).save()
    _save_row(2, 0, _sid(1), occupied_seconds=1800, observable_seconds=3600, observable_weeks=1)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the hour is None only when the threshold is above one week
    today = page.stations[0].today
    assert today is not None
    assert today[0] == rate


@pytest.mark.django_db
def test_facility_label_names_known_codes_and_is_none_for_unknown_or_null() -> None:
    # GIVEN stations with a known, an unknown and a missing facility code
    _save_listed(_sid(1), "A", kind="H0")
    _save_listed(_sid(2), "B", kind="Z9")
    _save_listed(_sid(3), "C", kind=None)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN only the known code has a name
    assert [row.facility_label for row in page.stations] == ["공동주택", None, None]


@pytest.mark.django_db
def test_now_is_the_kst_slot_of_the_request_time() -> None:
    # GIVEN Tuesday 11:30 UTC, which is Tuesday 20:30 KST
    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the current slot is Tuesday (dow 2), hour 20
    assert page.now == Slot(dow=2, hour=20)


@pytest.mark.django_db
def test_page_with_rows_is_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a charger, a period and a row for today
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1))
    _period().save()
    _save_row(2, 0, _sid(1))

    # WHEN the list is read
    with django_assert_num_queries(6):
        page = station_list(now=NOW)

    # THEN the row is complete
    assert page.stations[0].today is not None


@pytest.mark.django_db
def test_page_of_100_rows_is_still_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN 100 stations, each with two chargers and a row for today, and a period
    ids = [_sid(n) for n in range(1, 101)]
    Station.objects.bulk_create(
        [_station(stat_id=sid, stat_nm=f"S{n:03d}") for n, sid in enumerate(ids)]
    )
    Charger.objects.bulk_create(
        [_charger(cid, station_id=sid) for sid in ids for cid in ("01", "02")]
    )
    AggStationHourly.objects.bulk_create([_row(2, 0, station_id=sid) for sid in ids])
    _period().save()

    # WHEN a page of 100 is read
    with django_assert_num_queries(6):
        page = station_list(page_size=100, now=NOW)

    # THEN all 100 rows are there with their counts
    assert len(page.stations) == 100
    assert all(row.charger_count.total == 2 for row in page.stations)


@pytest.mark.django_db
def test_page_without_a_period_is_read_in_five_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a charger and a row, but an empty agg_period
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1))
    _save_row(2, 0, _sid(1))

    # WHEN the list is read
    with django_assert_num_queries(5):
        page = station_list(now=NOW)

    # THEN the station is listed without a period
    assert page.period is None
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_page_past_the_end_is_read_in_two_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN one station and a period
    _save_listed(_sid(1), "A")
    _period().save()

    # WHEN page 2 is read
    with django_assert_num_queries(2):
        page = station_list(page=2, page_size=20, now=NOW)

    # THEN it is empty
    assert page.stations == []


@pytest.mark.django_db
def test_filter_without_matches_is_read_in_two_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN one H0 station and a period
    _save_listed(_sid(1), "A", kind="H0")
    _period().save()

    # WHEN the list is filtered by a facility no station has
    with django_assert_num_queries(2):
        page = station_list(kinds=["Z9"], now=NOW)

    # THEN nothing matches
    assert page.count == 0
    assert page.stations == []


@pytest.mark.django_db
def test_page_filtered_by_every_parameter_is_still_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN an unrestricted H0 station with a fast charger, a period, and a row and a fast row
    # for today
    _save_listed(_sid(1), "A", zscode=ZSCODE, kind="H0", limit_yn="N")
    _period().save()
    _save_row(2, 0, _sid(1))
    _save_speed_row(Charger.Speed.FAST, 2, 0, _sid(1))

    # WHEN the list is read with every filter set
    with django_assert_num_queries(6):
        page = station_list(
            zscodes=[ZSCODE], kinds=["H0"], speed=Charger.Speed.FAST, restricted=False, now=NOW
        )

    # THEN the station is listed with its day strip
    assert _ids(page) == [_sid(1)]
    assert page.stations[0].today is not None


@pytest.mark.django_db
def test_restricted_filter_without_matches_is_read_in_two_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN an unrestricted station with a charger and a period
    _save_listed(_sid(1), "A", limit_yn="N")
    _period().save()

    # WHEN the list is filtered by restricted=True
    with django_assert_num_queries(2):
        page = station_list(restricted=True, now=NOW)

    # THEN nothing matches
    assert page.count == 0
    assert page.stations == []


# --- station_list: search (design.md section 9, "찾기에 더한 것") ---

# None of these addresses holds 이마트, 역삼, tower, % or _, and only the first holds 강남
GANGNAM_ADDR = "서울특별시 강남구 테헤란로 152"
SEOCHO_ADDR = "서울특별시 서초구 서초대로 398"
SEONGDONG_ADDR = "서울특별시 성동구 왕십리로 50"


@pytest.mark.django_db
def test_term_in_the_name_or_only_in_the_address_matches_and_in_neither_does_not() -> None:
    # GIVEN 역삼 in one station's name, in another's address only, and in neither of a third
    _save_listed(_sid(1), "역삼역 공영주차장", addr=SEOCHO_ADDR)
    _save_listed(_sid(2), "가든타워", addr="서울특별시 강남구 역삼동 737")
    _save_listed(_sid(3), "협인", addr=SEONGDONG_ADDR)

    # WHEN the list is searched for 역삼
    page = station_list(terms=["역삼"], now=NOW)

    # THEN the name match and the address match are listed and counted, the third is not
    assert sorted(_ids(page)) == [_sid(1), _sid(2)]
    assert page.count == 2


@pytest.mark.django_db
def test_latin_term_matches_whatever_the_case() -> None:
    # GIVEN a station named TP TOWER and one without tower in its name or address
    _save_listed(_sid(1), "TP TOWER", addr=SEONGDONG_ADDR)
    _save_listed(_sid(2), "협인", addr=SEONGDONG_ADDR)

    # WHEN the list is searched for the lowercase tower
    page = station_list(terms=["tower"], now=NOW)

    # THEN TP TOWER is found
    assert _ids(page) == [_sid(1)]


@pytest.mark.django_db
def test_two_terms_list_only_stations_holding_both() -> None:
    # GIVEN stations holding 강남 and 이마트, only 이마트, and only 강남
    _save_listed(_sid(1), "이마트 강남점", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "이마트 성수점", addr=SEONGDONG_ADDR)
    _save_listed(_sid(3), "강남역", addr=SEOCHO_ADDR)

    # WHEN the list is searched for 강남 이마트
    page = station_list(terms=["강남", "이마트"], now=NOW)

    # THEN only the station holding both is listed and counted
    assert _ids(page) == [_sid(1)]
    assert page.count == 1


@pytest.mark.django_db
def test_one_term_in_the_name_and_the_other_in_the_address_is_a_match() -> None:
    # GIVEN 이마트 역삼점 in 강남구, and 이마트 성수점 in 성동구
    _save_listed(_sid(1), "이마트 역삼점", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "이마트 성수점", addr=SEONGDONG_ADDR)

    # WHEN the list is searched for 강남 이마트
    page = station_list(terms=["강남", "이마트"], now=NOW)

    # THEN 이마트 역삼점 is listed: each term may be in the name or the address
    assert _ids(page) == [_sid(1)]


@pytest.mark.parametrize("char", ["%", "_"], ids=["percent", "underscore"])
@pytest.mark.django_db
def test_percent_and_underscore_are_searched_as_themselves(char: str) -> None:
    # GIVEN a station with the character in its name and two without it anywhere
    _save_listed(_sid(1), f"가든{char}타워", addr=SEONGDONG_ADDR)
    _save_listed(_sid(2), "가든타워", addr=SEONGDONG_ADDR)
    _save_listed(_sid(3), "협인", addr=GANGNAM_ADDR)

    # WHEN the list is searched for that character alone
    page = station_list(terms=[char], now=NOW)

    # THEN only the station holding it is listed, not every station
    assert _ids(page) == [_sid(1)]
    assert page.count == 1


@pytest.mark.django_db
def test_name_match_comes_before_an_address_only_match_that_comes_first_by_name() -> None:
    # GIVEN 가든타워 in 강남구 (address match) and 강남역 in 서초구 (name match), which comes
    # after 가든타워 by name and by stat_id
    _save_listed(_sid(1), "가든타워", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "강남역", addr=SEOCHO_ADDR)

    # WHEN the list is searched for 강남
    page = station_list(terms=["강남"], now=NOW)

    # THEN the name match comes first
    assert _ids(page) == [_sid(2), _sid(1)]


@pytest.mark.django_db
def test_with_two_terms_both_in_the_name_comes_before_one_in_the_name() -> None:
    # GIVEN 이마트 가든점 in 강남구 (one term in the name) and 이마트 강남점 (both), the first
    # coming first by name and by stat_id
    _save_listed(_sid(1), "이마트 가든점", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "이마트 강남점", addr=GANGNAM_ADDR)

    # WHEN the list is searched for 강남 이마트
    page = station_list(terms=["강남", "이마트"], now=NOW)

    # THEN the station holding both terms in its name comes first
    assert _ids(page) == [_sid(2), _sid(1)]


@pytest.mark.django_db
def test_within_each_group_the_order_is_by_name_then_stat_id() -> None:
    # GIVEN three name matches for 강남 (two with the same name) and two address-only matches,
    # saved in an order that is neither the expected one nor stat_id order
    _save_listed(_sid(4), "강남역", addr=SEOCHO_ADDR)
    _save_listed(_sid(1), "협인", addr=GANGNAM_ADDR)
    _save_listed(_sid(5), "강남구청", addr=GANGNAM_ADDR)
    _save_listed(_sid(3), "가든타워", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "강남역", addr=SEOCHO_ADDR)

    # WHEN the list is searched for 강남
    page = station_list(terms=["강남"], now=NOW)

    # THEN name matches come first by name (the tie by stat_id), then address matches by name
    assert _ids(page) == [_sid(5), _sid(2), _sid(4), _sid(3), _sid(1)]


@pytest.mark.django_db
def test_nameless_station_is_listed_when_its_address_matches() -> None:
    # GIVEN a nameless station in 강남구 and a nameless one in 서초구
    _save_listed(_sid(1), None, addr=GANGNAM_ADDR)
    _save_listed(_sid(2), None, addr=SEOCHO_ADDR)

    # WHEN the list is searched for 강남
    page = station_list(terms=["강남"], now=NOW)

    # THEN the station in 강남구 is listed and counted
    assert _ids(page) == [_sid(1)]
    assert page.count == 1


@pytest.mark.django_db
def test_empty_terms_list_every_station_in_name_order() -> None:
    # GIVEN four stations, one of them nameless, saved against name order
    _save_listed(_sid(1), None, addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "협인", addr=GANGNAM_ADDR)
    _save_listed(_sid(3), "강남역", addr=SEOCHO_ADDR)
    _save_listed(_sid(4), "가든타워", addr=SEONGDONG_ADDR)

    # WHEN the list is read with an empty list of terms
    page = station_list(terms=[], now=NOW)

    # THEN every station is listed by name with the nameless one last, as without a search
    assert _ids(page) == [_sid(4), _sid(3), _sid(2), _sid(1)]
    assert page.count == 4


@pytest.mark.django_db
def test_terms_and_the_other_filters_list_only_stations_matching_all() -> None:
    # GIVEN a 강남 station matching every filter, and 강남 stations that each miss one: the
    # district, a fast charger, being unrestricted; and a station matching all but the term
    _save_listed(_sid(1), "강남역", addr=GANGNAM_ADDR)
    _save_listed(_sid(2), "강남구청", addr=GANGNAM_ADDR, zscode=OTHER_ZSCODE)
    _save_listed(_sid(3), "강남센터", addr=GANGNAM_ADDR, charger=False)
    _save_charger("01", _sid(3), speed=Charger.Speed.SLOW)
    _save_listed(_sid(4), "강남빌딩", addr=GANGNAM_ADDR, limit_yn="Y")
    _save_listed(_sid(5), "가든타워", addr=SEOCHO_ADDR)

    # WHEN the list is searched for 강남 with the district, fast and unrestricted filters
    page = station_list(
        terms=["강남"], zscodes=[ZSCODE], speed=Charger.Speed.FAST, restricted=False, now=NOW
    )

    # THEN only the station matching all of them is listed and counted
    assert _ids(page) == [_sid(1)]
    assert page.count == 1


@pytest.mark.django_db
def test_matching_station_without_chargers_is_left_out_of_the_search() -> None:
    # GIVEN two stations named after 강남, one of them without chargers
    _save_listed(_sid(1), "강남역", addr=SEOCHO_ADDR, charger=False)
    _save_listed(_sid(2), "강남구청", addr=GANGNAM_ADDR)

    # WHEN the list is searched for 강남
    page = station_list(terms=["강남"], now=NOW)

    # THEN only the station with a charger is listed and counted
    assert _ids(page) == [_sid(2)]
    assert page.count == 1


@pytest.mark.django_db
def test_count_is_the_number_of_stations_left_after_the_search() -> None:
    # GIVEN three stations matching 강남 and two that do not
    _save_listed(_sid(1), "강남역", addr=SEOCHO_ADDR)
    _save_listed(_sid(2), "가든타워", addr=GANGNAM_ADDR)
    _save_listed(_sid(3), "강남구청", addr=GANGNAM_ADDR)
    _save_listed(_sid(4), "협인", addr=SEONGDONG_ADDR)
    _save_listed(_sid(5), "경찰청", addr=SEOCHO_ADDR)

    # WHEN the first page of size one is searched for 강남
    page = station_list(terms=["강남"], page=1, page_size=1, now=NOW)

    # THEN the count is the three matches, not the five stations or the one row of the page
    assert page.count == 3
    assert len(page.stations) == 1


@pytest.mark.django_db
def test_search_with_two_terms_is_still_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN 이마트 역삼점 in 강남구, a period and a row for today
    _save_listed(_sid(1), "이마트 역삼점", addr=GANGNAM_ADDR)
    _period().save()
    _save_row(2, 0, _sid(1))

    # WHEN the list is searched for 강남 이마트
    with django_assert_num_queries(6):
        page = station_list(terms=["강남", "이마트"], now=NOW)

    # THEN the station is listed with its day strip
    assert _ids(page) == [_sid(1)]
    assert page.stations[0].today is not None


# --- _code_counts (no DB) ---


def test_each_pair_gets_its_name_from_the_code_table_and_keeps_its_count() -> None:
    # GIVEN pairs of facility codes and counts
    counted = [("A0", 7), ("H0", 3)]

    # WHEN the pairs are labelled
    result = _code_counts(counted, facility_label)

    # THEN each code carries its name from the table and the count as given
    assert result == [
        CodeCount(code="A0", label="공공", station_count=7),
        CodeCount(code="H0", label="공동주택", station_count=3),
    ]


def test_codes_come_out_in_dictionary_order_of_their_names() -> None:
    # GIVEN 종로구, 강남구 and 강동구, whose code order differs from their name order
    counted = [("11110", 1), ("11740", 2), ("11680", 3)]

    # WHEN the pairs are labelled
    result = _code_counts(counted, district_label)

    # THEN they are ordered by name: 강남구, 강동구, 종로구
    assert [item.label for item in result] == ["강남구", "강동구", "종로구"]
    assert [item.code for item in result] == ["11680", "11740", "11110"]


def test_code_missing_from_the_table_has_no_label_and_comes_after_named_codes() -> None:
    # GIVEN an unknown code whose code sorts before the named one, passed in first
    counted = [("00001", 4), ("11680", 2)]

    # WHEN the pairs are labelled
    result = _code_counts(counted, district_label)

    # THEN the named code comes first and the unknown one follows with no label
    assert result == [
        CodeCount(code="11680", label="강남구", station_count=2),
        CodeCount(code="00001", label=None, station_count=4),
    ]


def test_several_codes_without_a_name_are_in_code_order_among_themselves() -> None:
    # GIVEN three unknown codes in no particular order and one named code
    counted = [("99999", 1), ("11680", 1), ("00002", 1), ("50000", 1)]

    # WHEN the pairs are labelled
    result = _code_counts(counted, district_label)

    # THEN the unknown codes follow the named one, ordered by code
    assert [item.code for item in result] == ["11680", "00002", "50000", "99999"]


def test_no_pairs_give_an_empty_list() -> None:
    # GIVEN no pairs
    counted: list[tuple[str, int]] = []

    # WHEN the pairs are labelled
    result = _code_counts(counted, district_label)

    # THEN the result is empty
    assert result == []


# --- districts and facilities (DB) ---


@dataclass(frozen=True)
class _CodeCase:
    read: Callable[[], list[CodeCount]]
    column: str
    # code_a's name sorts before code_b's name
    code_a: str
    label_a: str
    code_b: str
    label_b: str
    unknown: str


_CODE_CASES = [
    pytest.param(
        _CodeCase(districts, "zscode", "11680", "강남구", "11110", "종로구", "99999"),
        id="districts",
    ),
    pytest.param(
        _CodeCase(facilities, "kind", "A0", "공공", "H0", "공동주택", "Z9"),
        id="facilities",
    ),
]


def _save_coded(stat_id: str, case: _CodeCase, code: str | None) -> None:
    _station(stat_id=stat_id, **{case.column: code}).save()


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_stations_with_chargers_are_counted_once_per_code(case: _CodeCase) -> None:
    # GIVEN two stations of code_a, one of them with three chargers, and one station of code_b
    _save_coded(_sid(1), case, case.code_a)
    for charger_id in ("01", "02", "03"):
        _save_charger(charger_id, _sid(1))
    _save_coded(_sid(2), case, case.code_a)
    _save_charger("01", _sid(2))
    _save_coded(_sid(3), case, case.code_b)
    _save_charger("01", _sid(3))

    # WHEN the codes are read
    result = case.read()

    # THEN each station counts once for its code
    assert result == [
        CodeCount(code=case.code_a, label=case.label_a, station_count=2),
        CodeCount(code=case.code_b, label=case.label_b, station_count=1),
    ]


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_stations_without_chargers_or_with_only_deleted_ones_are_not_counted(
    case: _CodeCase,
) -> None:
    # GIVEN code_a with a listed station, a station without chargers and one whose only
    # charger is marked deleted; and code_b with only the latter two kinds
    _save_coded(_sid(1), case, case.code_a)
    _save_charger("01", _sid(1))
    _save_coded(_sid(2), case, case.code_a)
    _save_coded(_sid(3), case, case.code_a)
    _save_charger("01", _sid(3), del_yn="Y")
    _save_coded(_sid(4), case, case.code_b)
    _save_coded(_sid(5), case, case.code_b)
    _save_charger("01", _sid(5), del_yn="Y")

    # WHEN the codes are read
    result = case.read()

    # THEN code_a counts only the listed station and code_b is not there
    assert result == [CodeCount(code=case.code_a, label=case.label_a, station_count=1)]


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_station_with_a_null_code_is_not_counted(case: _CodeCase) -> None:
    # GIVEN a station with a charger and no code, and one with a charger and code_a
    _save_coded(_sid(1), case, None)
    _save_charger("01", _sid(1))
    _save_coded(_sid(2), case, case.code_a)
    _save_charger("01", _sid(2))

    # WHEN the codes are read
    result = case.read()

    # THEN only code_a is there, counting its one station
    assert result == [CodeCount(code=case.code_a, label=case.label_a, station_count=1)]


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_code_missing_from_the_table_is_read_with_no_label(case: _CodeCase) -> None:
    # GIVEN a station of a code the table does not have and one of code_a, both with a charger
    _save_coded(_sid(1), case, case.unknown)
    _save_charger("01", _sid(1))
    _save_coded(_sid(2), case, case.code_a)
    _save_charger("01", _sid(2))

    # WHEN the codes are read
    result = case.read()

    # THEN the unknown code is there with no label, after the named one
    assert result == [
        CodeCount(code=case.code_a, label=case.label_a, station_count=1),
        CodeCount(code=case.unknown, label=None, station_count=1),
    ]


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_no_stations_give_an_empty_list(case: _CodeCase) -> None:
    # GIVEN no stations at all

    # WHEN the codes are read
    result = case.read()

    # THEN the result is empty
    assert result == []


@pytest.mark.parametrize("case", _CODE_CASES)
@pytest.mark.django_db
def test_codes_are_read_in_one_query(
    case: _CodeCase, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN stations of two codes and an unknown one, one with two chargers
    _save_coded(_sid(1), case, case.code_a)
    _save_charger("01", _sid(1))
    _save_charger("02", _sid(1))
    _save_coded(_sid(2), case, case.code_b)
    _save_charger("01", _sid(2))
    _save_coded(_sid(3), case, case.unknown)
    _save_charger("01", _sid(3))

    # WHEN the codes are read
    with django_assert_num_queries(1):
        result = case.read()

    # THEN all three codes are there
    assert len(result) == 3


@pytest.mark.django_db
def test_district_count_does_not_depend_on_the_facility() -> None:
    # GIVEN three stations in 강남구 with different facilities, one of them with none
    for n, kind in [(1, "A0"), (2, "H0"), (3, None)]:
        _station(stat_id=_sid(n), zscode="11680", kind=kind).save()
        _save_charger("01", _sid(n))

    # WHEN the districts are read
    result = districts()

    # THEN 강남구 counts all three
    assert result == [CodeCount(code="11680", label="강남구", station_count=3)]


@pytest.mark.django_db
def test_facility_count_does_not_depend_on_the_district() -> None:
    # GIVEN three 공공 stations in different districts, one of them with none
    for n, zscode in [(1, "11680"), (2, "11110"), (3, None)]:
        _station(stat_id=_sid(n), zscode=zscode, kind="A0").save()
        _save_charger("01", _sid(n))

    # WHEN the facilities are read
    result = facilities()

    # THEN 공공 counts all three
    assert result == [CodeCount(code="A0", label="공공", station_count=3)]


# --- abnormal_count and out_of_service (design.md section 9, "패턴에 더한 것") ---

# A charger is abnormal when the group of its last status is abnormal (codes 1, 4, 5 and 9). Only
# chargers in the mart and not marked deleted count, and a charger never observed is not abnormal.
# A station is out of service when it has chargers, all of them abnormal, and no occupied time in
# the period. The detail and the list must agree, so most cases run through both.


def _flags_from_detail(stat_id: str) -> tuple[int, bool]:
    detail = station_detail(stat_id, now=NOW)
    assert detail is not None
    return detail.abnormal_count, detail.out_of_service


def _flags_from_list(stat_id: str) -> tuple[int, bool]:
    page = station_list(now=NOW)
    rows = [row for row in page.stations if row.station.stat_id == stat_id]
    assert len(rows) == 1
    return rows[0].abnormal_count, rows[0].out_of_service


Reader = Callable[[str], tuple[int, bool]]

by_detail_and_list = pytest.mark.parametrize(
    "read", [_flags_from_detail, _flags_from_list], ids=["detail", "list"]
)


def _save_observed(charger_id: str, status_code: str | None, stat_id: str = STAT_ID) -> None:
    _save_charger(charger_id, stat_id)
    _insert_state(stat_id, charger_id, status_code)


@by_detail_and_list
@pytest.mark.django_db
def test_status_1_4_5_and_9_count_as_abnormal_and_2_3_and_6_do_not(read: Reader) -> None:
    # GIVEN seven chargers whose last status is 1, 4, 5, 9, 2, 3 and 6
    _save_station()
    for n, code in enumerate(["1", "4", "5", "9", "2", "3", "6"], start=1):
        _save_observed(f"{n:02d}", code)

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN the four abnormal ones are counted and the station is in service
    assert abnormal_count == 4
    assert out_of_service is False


@by_detail_and_list
@pytest.mark.django_db
def test_status_0_an_unknown_code_and_a_null_status_are_not_counted(read: Reader) -> None:
    # GIVEN one charger in status 4 and others in status 0, an unknown code 77, "" and NULL
    _save_station()
    _save_observed("01", "4")
    _save_observed("02", "0")
    _save_observed("03", "77")
    _save_observed("04", "")
    _save_observed("05", None)

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN only the status 4 charger is counted
    assert abnormal_count == 1
    assert out_of_service is False


@by_detail_and_list
@pytest.mark.django_db
def test_charger_never_observed_is_not_counted_and_keeps_the_station_in_service(
    read: Reader,
) -> None:
    # GIVEN a charger in status 4 and one without a charger_state row, and no period
    _save_station()
    _save_observed("01", "4")
    _save_charger("02")

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN only the observed one is counted, so not every charger is abnormal
    assert abnormal_count == 1
    assert out_of_service is False


@by_detail_and_list
@pytest.mark.django_db
def test_abnormal_state_of_a_charger_marked_deleted_is_not_counted(read: Reader) -> None:
    # GIVEN a charger marked deleted in status 4 and a kept one in status 2
    _save_station()
    _save_charger("01", del_yn="Y")
    _insert_state(STAT_ID, "01", "4")
    _save_observed("02", "2")

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN no charger is counted as abnormal
    assert abnormal_count == 0
    assert out_of_service is False


@by_detail_and_list
@pytest.mark.django_db
def test_state_row_of_a_charger_missing_from_the_mart_is_not_counted(read: Reader) -> None:
    # GIVEN a charger in status 2 and a status 4 state row of charger 99, which the mart lacks
    _save_station()
    _save_observed("01", "2")
    _insert_state(STAT_ID, "99", "4")

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN the row of charger 99 is not counted
    assert abnormal_count == 0
    assert out_of_service is False


@pytest.mark.django_db
def test_list_does_not_mix_in_the_state_of_the_same_charger_id_at_another_station() -> None:
    # GIVEN station 1 with chargers 01 (status 2) and 02 (never observed), and station 2 with
    # charger 01 in status 4 plus a status 4 state row of its charger 02, which its mart lacks
    _save_listed(_sid(1), "A", charger=False)
    _save_listed(_sid(2), "B", charger=False)
    _save_observed("01", "2", _sid(1))
    _save_charger("02", _sid(1))
    _save_observed("01", "4", _sid(2))
    _insert_state(_sid(2), "02", "4")

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN each station counts only its own chargers' states
    assert _ids(page) == [_sid(1), _sid(2)]
    assert [(row.abnormal_count, row.out_of_service) for row in page.stations] == [
        (0, False),
        (1, True),
    ]


@by_detail_and_list
@pytest.mark.django_db
def test_all_abnormal_without_aggregate_rows_is_out_of_service(read: Reader) -> None:
    # GIVEN a period, two chargers in status 4 and 9 and no aggregate rows for the station
    _save_station()
    _save_observed("01", "4")
    _save_observed("02", "9")
    _period().save()

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN it is out of service
    assert abnormal_count == 2
    assert out_of_service is True


@by_detail_and_list
@pytest.mark.django_db
def test_all_abnormal_with_zero_occupied_seconds_in_total_is_out_of_service(
    read: Reader,
) -> None:
    # GIVEN a period, a charger in status 5 and rows on Tuesday and Monday occupied for 0 s
    _save_station()
    _save_observed("01", "5")
    _period().save()
    _save_row(2, 0, occupied_seconds=0)
    _save_row(1, 3, occupied_seconds=0)

    # WHEN the station is read on Tuesday
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN it is out of service
    assert abnormal_count == 1
    assert out_of_service is True


@by_detail_and_list
@pytest.mark.django_db
def test_all_abnormal_but_occupied_on_another_weekday_is_not_out_of_service(
    read: Reader,
) -> None:
    # GIVEN a period, a charger in status 5, a Tuesday row occupied for 0 s and a Monday row
    # occupied for 60 s (NOW is Tuesday KST, so the list's day strip holds only the 0 s row)
    _save_station()
    _save_observed("01", "5")
    _period().save()
    _save_row(2, 0, occupied_seconds=0)
    _save_row(1, 3, occupied_seconds=60)

    # WHEN the station is read on Tuesday
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN the occupied time of the whole period keeps it in service
    assert abnormal_count == 1
    assert out_of_service is False


@by_detail_and_list
@pytest.mark.django_db
def test_all_abnormal_without_a_period_is_out_of_service_whatever_the_rows(
    read: Reader,
) -> None:
    # GIVEN an empty agg_period, a charger in status 1 and a leftover row occupied for 1800 s
    _save_station()
    _save_observed("01", "1")
    _save_row(2, 0, occupied_seconds=1800)

    # WHEN the station is read
    abnormal_count, out_of_service = read(STAT_ID)

    # THEN without a period there is no occupied time, so it is out of service
    assert abnormal_count == 1
    assert out_of_service is True


@pytest.mark.django_db
def test_detail_of_a_station_without_chargers_has_no_abnormal_charger_and_is_in_service() -> None:
    # GIVEN a station without chargers, a period and no aggregate rows
    _save_station()
    _period().save()

    # WHEN its detail is read
    abnormal_count, out_of_service = _flags_from_detail(STAT_ID)

    # THEN nothing is abnormal and it is not out of service
    assert abnormal_count == 0
    assert out_of_service is False


@pytest.mark.django_db
def test_list_and_detail_give_the_same_values_for_each_station() -> None:
    # GIVEN a period and three stations: mixed states, all abnormal without rows, and all
    # abnormal with occupied rows; plus a deleted charger and a never observed one
    _period().save()
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_observed("02", "2", _sid(1))
    _save_charger("03", _sid(1))
    _save_listed(_sid(2), "B", charger=False)
    _save_observed("01", "9", _sid(2))
    _save_charger("02", _sid(2), del_yn="Y")
    _insert_state(_sid(2), "02", "2")
    _save_listed(_sid(3), "C", charger=False)
    _save_observed("01", "1", _sid(3))
    _save_observed("02", "5", _sid(3))
    _save_row(4, 10, _sid(3), occupied_seconds=600)

    # WHEN the list and each detail are read
    page = station_list(now=NOW)
    from_list = [(row.abnormal_count, row.out_of_service) for row in page.stations]
    from_detail = [_flags_from_detail(_sid(n)) for n in (1, 2, 3)]

    # THEN they agree station by station
    assert _ids(page) == [_sid(1), _sid(2), _sid(3)]
    assert from_list == from_detail
    assert from_list == [(1, False), (1, True), (2, False)]


@pytest.mark.django_db
def test_speed_filter_keeps_the_whole_station_abnormal_count() -> None:
    # GIVEN a station with a fast charger in status 4 and slow chargers in status 4 and 2
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _insert_state(_sid(1), "02", "4")
    _save_charger("03", _sid(1), speed=Charger.Speed.SLOW)
    _insert_state(_sid(1), "03", "2")

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the slow abnormal charger is counted too
    assert page.stations[0].abnormal_count == 2
    assert page.stations[0].out_of_service is False


@pytest.mark.django_db
def test_page_with_states_but_no_station_all_abnormal_is_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a period and a station with chargers in status 4 and 2 and a row for today
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_observed("02", "2", _sid(1))
    _period().save()
    _save_row(2, 0, _sid(1))

    # WHEN the list is read
    with django_assert_num_queries(6):
        page = station_list(now=NOW)

    # THEN the station is not all abnormal
    assert page.stations[0].abnormal_count == 1


@pytest.mark.django_db
def test_page_with_a_station_all_abnormal_is_read_in_seven_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a period, a station all abnormal and one in service, each with a row for today
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_listed(_sid(2), "B", charger=False)
    _save_observed("01", "2", _sid(2))
    _period().save()
    _save_row(2, 0, _sid(1), occupied_seconds=0)
    _save_row(2, 0, _sid(2))

    # WHEN the list is read
    with django_assert_num_queries(7):
        page = station_list(now=NOW)

    # THEN the occupied time was read once more, for the all abnormal station
    assert [row.out_of_service for row in page.stations] == [True, False]


@pytest.mark.parametrize("all_abnormal", [False, True], ids=["in-service", "all-abnormal"])
@pytest.mark.django_db
def test_page_without_a_period_is_read_in_five_queries_whatever_the_states(
    all_abnormal: bool, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN an empty agg_period and a station whose only charger is in status 4 or 2
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4" if all_abnormal else "2", _sid(1))
    _save_row(2, 0, _sid(1))

    # WHEN the list is read
    with django_assert_num_queries(5):
        page = station_list(now=NOW)

    # THEN no occupied time was read and the flag follows the states alone
    assert page.stations[0].out_of_service is all_abnormal


@pytest.mark.django_db
def test_detail_of_a_station_all_abnormal_is_still_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a period, a station whose chargers are in status 4 and 9, and a row occupied for 0 s
    _save_station()
    _save_observed("01", "4")
    _save_observed("02", "9")
    _period().save()
    _save_row(1, 0, occupied_seconds=0)

    # WHEN its detail is read
    with django_assert_num_queries(6):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN it is out of service
    assert detail is not None
    assert detail.out_of_service is True


# --- station_list: today by speed (design.md section 9, "패턴에 더한 것") ---


def _save_mixed_station_with_rows_today(stat_id: str) -> None:
    # A station with a fast and a slow charger, and Tuesday 5h rows at 50% overall, 25% for
    # the fast charger and 75% for the slow one (NOW is Tuesday KST)
    _save_listed(stat_id, "A", charger=False)
    _save_charger("01", stat_id, speed=Charger.Speed.FAST)
    _save_charger("02", stat_id, speed=Charger.Speed.SLOW)
    _save_row(2, 5, stat_id, occupied_seconds=1800, observable_seconds=3600)
    _save_speed_row(Charger.Speed.FAST, 2, 5, stat_id, occupied_seconds=900)
    _save_speed_row(Charger.Speed.SLOW, 2, 5, stat_id, occupied_seconds=2700)


@pytest.mark.parametrize(
    ("speed", "rate", "level"),
    [(Charger.Speed.FAST, 0.25, 2), (Charger.Speed.SLOW, 0.75, 4)],
    ids=["fast", "slow"],
)
@pytest.mark.django_db
def test_speed_filter_takes_today_and_its_levels_from_the_rows_of_that_speed(
    speed: Charger.Speed, rate: float, level: int
) -> None:
    # GIVEN a period and a station with overall, fast and slow rows for today at 5h
    _period().save()
    _save_mixed_station_with_rows_today(_sid(1))

    # WHEN the list is filtered by the speed
    page = station_list(speed=speed, now=NOW)

    # THEN today and today_levels hold that speed's rate at 5h, not the overall 0.5
    row = page.stations[0]
    assert row.today is not None
    assert row.today_levels is not None
    assert row.today[5] == rate
    assert row.today_levels[5] == level


@pytest.mark.django_db
def test_without_a_speed_filter_today_comes_from_the_overall_rows() -> None:
    # GIVEN a period and a station with overall, fast and slow rows for today at 5h
    _period().save()
    _save_mixed_station_with_rows_today(_sid(1))

    # WHEN the list is read without a speed
    page = station_list(now=NOW)

    # THEN today holds the overall rate at 5h
    row = page.stations[0]
    assert row.today is not None
    assert row.today_levels is not None
    assert row.today[5] == 0.5
    assert row.today_levels[5] == 3


@pytest.mark.django_db
def test_without_a_speed_filter_speed_rows_alone_give_no_today() -> None:
    # GIVEN a period and a station with fast rows for today but no overall rows
    _save_listed(_sid(1), "A")
    _period().save()
    _save_speed_row(Charger.Speed.FAST, 2, 5, _sid(1))

    # WHEN the list is read without a speed
    page = station_list(now=NOW)

    # THEN the station has no day strip
    assert page.stations[0].today is None
    assert page.stations[0].today_levels is None


@pytest.mark.django_db
def test_speed_filter_without_rows_of_that_speed_today_has_no_today_despite_overall_rows() -> None:
    # GIVEN a period and a station with an overall row for today, a fast row for Wednesday
    # only and a slow row for today (NOW is Tuesday KST)
    _save_listed(_sid(1), "A", charger=False)
    _save_charger("01", _sid(1), speed=Charger.Speed.FAST)
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _period().save()
    _save_row(2, 5, _sid(1))
    _save_speed_row(Charger.Speed.FAST, 3, 5, _sid(1))
    _save_speed_row(Charger.Speed.SLOW, 2, 5, _sid(1))

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the station is listed with neither today nor today_levels
    assert _ids(page) == [_sid(1)]
    assert page.stations[0].today is None
    assert page.stations[0].today_levels is None


@pytest.mark.django_db
def test_speed_filter_keeps_the_whole_station_counts_and_out_of_service() -> None:
    # GIVEN a station whose fast and slow chargers are both in status 4, occupied 600 s on a
    # Thursday overall, while the fast row for today was never occupied
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _insert_state(_sid(1), "02", "4")
    _period().save()
    _save_row(4, 10, _sid(1), occupied_seconds=600)
    _save_speed_row(Charger.Speed.FAST, 2, 0, _sid(1), occupied_seconds=0)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the counts and the flag are those of the whole station: in service, as it was used
    row = page.stations[0]
    assert row.charger_count == ChargerCount(total=2, fast=1, slow=1)
    assert row.abnormal_count == 2
    assert row.out_of_service is False


@pytest.mark.django_db
def test_page_filtered_by_slow_is_read_in_six_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a period and two stations with overall, fast and slow rows for today
    _period().save()
    _save_mixed_station_with_rows_today(_sid(1))
    _save_mixed_station_with_rows_today(_sid(2))

    # WHEN the list is filtered by slow
    with django_assert_num_queries(6):
        page = station_list(speed=Charger.Speed.SLOW, now=NOW)

    # THEN both stations are listed with the slow day strip
    assert [row.today[5] if row.today else None for row in page.stations] == [0.75, 0.75]


# --- station_list: summary (design.md section 9, "패턴에 더한 것") ---

NO_DATA = Sentence(kind=Kind.NO_DATA, text="아직 기록이 충분하지 않아요", highlight=None)
OUT_OF_SERVICE = Sentence(
    kind=Kind.OUT_OF_SERVICE, text="지금은 충전기가 모두 고장 상태예요", highlight=None
)
# NOW is Tuesday 20:30 KST
NOW_DOW = 2
NOW_HOUR = 20


def _save_station_with_chargers(stat_id: str, fast: int, slow: int = 0) -> None:
    _save_listed(stat_id, "A", charger=False)
    for n in range(1, fast + 1):
        _save_charger(f"{n:02d}", stat_id, speed=Charger.Speed.FAST)
    for n in range(fast + 1, fast + slow + 1):
        _save_charger(f"{n:02d}", stat_id, speed=Charger.Speed.SLOW)


@pytest.mark.django_db
def test_summary_is_the_free_seat_sentence_of_the_current_hour() -> None:
    # GIVEN 4 chargers, today at 19h full, at 20h 25% occupied and at 21h empty (NOW is 20h)
    _save_station_with_chargers(_sid(1), fast=4)
    _period().save()
    _save_row(NOW_DOW, NOW_HOUR - 1, _sid(1), occupied_seconds=3600, observable_seconds=3600)
    _save_row(NOW_DOW, NOW_HOUR, _sid(1), occupied_seconds=900, observable_seconds=3600)
    _save_row(NOW_DOW, NOW_HOUR + 1, _sid(1), occupied_seconds=0, observable_seconds=3600)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the summary speaks of 20h: 1 of 4 occupied, 3 free
    assert page.stations[0].summary == Sentence(
        kind=Kind.FREE, text="보통 4대 중 3대가 비어 있어요", highlight=None
    )


@pytest.mark.django_db
def test_summary_of_a_station_without_aggregate_rows_is_no_data() -> None:
    # GIVEN a period and a station in service with no aggregate rows
    _save_station_with_chargers(_sid(1), fast=2)
    _period().save()

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN its summary says there is not enough record
    assert page.stations[0].summary == NO_DATA


@pytest.mark.django_db
def test_summary_without_a_period_is_no_data_even_with_rows() -> None:
    # GIVEN a station with a row for the current hour but an empty agg_period
    _save_station_with_chargers(_sid(1), fast=2)
    _save_row(NOW_DOW, NOW_HOUR, _sid(1))

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN its summary says there is not enough record
    assert page.stations[0].summary == NO_DATA


@pytest.mark.django_db
def test_summary_with_an_insufficient_current_hour_is_no_data_even_if_other_hours_have_rates() -> (
    None
):
    # GIVEN a period needing 2 weeks, the current hour observable for 1 week and the next one
    # for 4 weeks
    _save_station_with_chargers(_sid(1), fast=2)
    _period(min_observable_weeks=2).save()
    _save_row(NOW_DOW, NOW_HOUR, _sid(1), observable_weeks=1)
    _save_row(NOW_DOW, NOW_HOUR + 1, _sid(1), observable_weeks=4)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the day strip exists but the summary says there is not enough record
    assert page.stations[0].today is not None
    assert page.stations[0].summary == NO_DATA


@pytest.mark.django_db
def test_summary_of_a_station_out_of_service_is_out_of_service_even_with_a_rate() -> None:
    # GIVEN a period, a charger in status 4 and a row for the current hour never occupied
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _period().save()
    _save_row(NOW_DOW, NOW_HOUR, _sid(1), occupied_seconds=0, observable_seconds=3600)

    # WHEN the list is read
    page = station_list(now=NOW)

    # THEN the station is out of service and so is its summary, not "all free"
    assert page.stations[0].out_of_service is True
    assert page.stations[0].summary == OUT_OF_SERVICE


def _save_mixed_station_with_rows_now(stat_id: str) -> None:
    # Two fast chargers and one slow; the current hour at 50% overall, 25% for fast, 75% for slow
    _save_station_with_chargers(stat_id, fast=2, slow=1)
    _save_row(NOW_DOW, NOW_HOUR, stat_id, occupied_seconds=1800, observable_seconds=3600)
    _save_speed_row(Charger.Speed.FAST, NOW_DOW, NOW_HOUR, stat_id, occupied_seconds=900)
    _save_speed_row(Charger.Speed.SLOW, NOW_DOW, NOW_HOUR, stat_id, occupied_seconds=2700)


@pytest.mark.parametrize(
    ("speed", "text"),
    [
        # 2 fast at 0.25: 1.5 free, said as a range among few chargers
        (Charger.Speed.FAST, "보통 2대 중 1~2대가 비어 있어요"),
        # 1 slow at 0.75: the band from 0.625 to below 0.875
        (Charger.Speed.SLOW, "차 있을 때가 더 많아요"),
    ],
    ids=["fast", "slow"],
)
@pytest.mark.django_db
def test_speed_filter_makes_the_summary_from_that_speeds_rate_and_charger_count(
    speed: Charger.Speed, text: str
) -> None:
    # GIVEN a period and a station with overall, fast and slow rows for the current hour
    _period().save()
    _save_mixed_station_with_rows_now(_sid(1))

    # WHEN the list is filtered by the speed
    page = station_list(speed=speed, now=NOW)

    # THEN the summary uses that speed's rate and number of chargers, not the station's 3
    assert page.stations[0].summary == Sentence(kind=Kind.FREE, text=text, highlight=None)


@pytest.mark.django_db
def test_without_a_speed_filter_the_summary_uses_the_overall_rate_and_all_chargers() -> None:
    # GIVEN a period and a station with overall, fast and slow rows for the current hour
    _period().save()
    _save_mixed_station_with_rows_now(_sid(1))

    # WHEN the list is read without a speed
    page = station_list(now=NOW)

    # THEN 3 chargers at 0.5 leave 1.5 free, said as a range
    assert page.stations[0].summary == Sentence(
        kind=Kind.FREE, text="보통 3대 중 1~2대가 비어 있어요", highlight=None
    )


@pytest.mark.django_db
def test_speed_filter_keeps_the_out_of_service_summary() -> None:
    # GIVEN a station whose fast and slow chargers are both in status 4, never occupied, with a
    # fast row for the current hour at 0%
    _save_listed(_sid(1), "A", charger=False)
    _save_observed("01", "4", _sid(1))
    _save_charger("02", _sid(1), speed=Charger.Speed.SLOW)
    _insert_state(_sid(1), "02", "4")
    _period().save()
    _save_row(NOW_DOW, NOW_HOUR, _sid(1), occupied_seconds=0)
    _save_speed_row(Charger.Speed.FAST, NOW_DOW, NOW_HOUR, _sid(1), occupied_seconds=0)

    # WHEN the list is filtered by fast
    page = station_list(speed=Charger.Speed.FAST, now=NOW)

    # THEN the summary is out of service, not the fast free-seat sentence
    assert page.stations[0].out_of_service is True
    assert page.stations[0].summary == OUT_OF_SERVICE
