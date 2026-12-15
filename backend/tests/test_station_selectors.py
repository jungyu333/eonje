from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import connection
from pytest_django import DjangoAssertNumQueries

from mart.models import AggPeriod, AggStationHourly, Charger, Station
from pipeline.models import ChargerState
from stations.codes import StatusGroup
from stations.occupancy import SessionSummary, Slot
from stations.selectors import ChargerCount, OutputRange, _assemble, station_detail

STAT_ID = "ME000001"
OTHER_STAT_ID = "ME000002"
OBSERVED_AT = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
# 2026-12-15 is a Tuesday. 11:30 UTC is 20:30 KST on the same day
NOW = datetime(2026, 12, 15, 11, 30, tzinfo=UTC)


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


# --- _assemble (no DB, unsaved model objects) ---


def test_chargers_keep_the_order_they_were_passed_in() -> None:
    # GIVEN chargers passed in a non-sorted order
    chargers = [_charger("03"), _charger("01"), _charger("02")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], now=NOW)

    # THEN the chargers come out in that same order
    assert [c.charger.charger_id for c in detail.chargers] == ["03", "01", "02"]


def test_charger_with_a_state_row_has_code_label_group_and_observed_at() -> None:
    # GIVEN a charger whose state row says status 3 (charging)
    chargers = [_charger("01")]
    states = [_state("01", "3")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], now=NOW)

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
    detail = _assemble(_station(), chargers, [], None, [], now=NOW)

    # THEN its status is None
    assert detail.chargers[0].status is None


def test_state_row_of_a_charger_missing_from_the_mart_is_ignored() -> None:
    # GIVEN one mart charger and state rows for it and for a charger the mart does not have
    chargers = [_charger("01")]
    states = [_state("01", "2"), _state("99", "3")]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, states, None, [], now=NOW)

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
    detail = _assemble(_station(), chargers, states, None, [], now=NOW)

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
    detail = _assemble(_station(), chargers, states, None, [], now=NOW)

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
    detail = _assemble(_station(), chargers, [], None, [], now=NOW)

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
    detail = _assemble(_station(), chargers, [], None, [], now=NOW)

    # THEN the range spans the known outputs and skips the missing one
    assert detail.output_kw == OutputRange(lowest=7, highest=100)


def test_output_range_is_empty_when_no_charger_has_a_known_output() -> None:
    # GIVEN chargers that all lack an output
    chargers = [_charger("01", output_kw=None), _charger("02", output_kw=None)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), chargers, [], None, [], now=NOW)

    # THEN both ends of the range are None
    assert detail.output_kw == OutputRange(lowest=None, highest=None)


def test_station_without_chargers_has_zero_total_and_an_empty_range() -> None:
    # GIVEN a station with no chargers
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, [], now=NOW)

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
    detail = _assemble(station, [], [], None, [], now=NOW)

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
    detail = _assemble(station, [], [], None, [], now=NOW)

    # THEN both are translated: Y true, N false, anything else unknown
    assert detail.free_parking is expected
    assert detail.restricted is expected


def test_now_is_the_kst_slot_of_the_given_time() -> None:
    # GIVEN Tuesday 11:30 UTC, which is Tuesday 20:30 KST
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, [], now=NOW)

    # THEN the current slot is Tuesday (dow 2), hour 20
    assert detail.now == Slot(dow=2, hour=20)


def test_missing_period_gives_no_occupancy_but_keeps_now() -> None:
    # GIVEN no aggregation period, even though rows were passed
    rows = [_row(1, 0)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], None, rows, now=NOW)

    # THEN there is no occupancy, and the current slot is still there
    assert detail.occupancy is None
    assert detail.now == Slot(dow=2, hour=20)


def test_period_without_rows_gives_no_occupancy() -> None:
    # GIVEN an aggregation period but no rows for this station
    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), [], now=NOW)

    # THEN there is no occupancy
    assert detail.occupancy is None


def test_single_row_still_gives_all_168_cells() -> None:
    # GIVEN a period and a single aggregate row
    rows = [_row(3, 14)]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, now=NOW)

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
    detail = _assemble(_station(), [], [], period, rows, now=NOW)

    # THEN the Monday 0h cell is insufficient only when the threshold is above one week
    assert detail.occupancy is not None
    cell = detail.occupancy.cells[0]
    assert (cell.dow, cell.hour) == (1, 0)
    assert cell.insufficient is insufficient


def test_sessions_sum_the_cells() -> None:
    # GIVEN 2 sessions of 600 s at Monday 0h and 3 sessions of 1200 s at Monday 1h
    rows = [
        _row(1, 0, session_count=2, avg_session_seconds=600),
        _row(1, 1, session_count=3, avg_session_seconds=1200),
    ]

    # WHEN the detail is assembled
    detail = _assemble(_station(), [], [], _period(), rows, now=NOW)

    # THEN there are 5 sessions averaging (2*600 + 3*1200) / 5 = 960 s
    assert detail.occupancy is not None
    assert detail.occupancy.sessions == SessionSummary(session_count=5, avg_session_seconds=960)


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


@pytest.mark.django_db
def test_station_with_everything_is_read_in_five_queries(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a charger, its state, a period and an aggregate row
    _save_station()
    _save_charger("01")
    _insert_state(STAT_ID, "01", "2")
    _period().save()
    _save_row(1, 0)

    # WHEN its detail is read
    with django_assert_num_queries(5):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN it is complete
    assert detail is not None
    assert detail.occupancy is not None


@pytest.mark.django_db
def test_station_without_a_period_is_read_in_four_queries_with_no_occupancy(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    # GIVEN a station with a charger and an aggregate row, but an empty agg_period
    _save_station()
    _save_charger("01")
    _insert_state(STAT_ID, "01", "2")
    _save_row(1, 0)

    # WHEN its detail is read
    with django_assert_num_queries(4):
        detail = station_detail(STAT_ID, now=NOW)

    # THEN there is a result without occupancy
    assert detail is not None
    assert detail.occupancy is None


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
