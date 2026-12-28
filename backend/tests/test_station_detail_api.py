from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from mart.models import AggPeriod, AggStationHourly, AggStationSpeedHourly, Charger, Station

# The query counts and the selector's arithmetic (counts, output range, current slot) are covered
# by test_station_selectors.py. These tests look at HTTP and the shape of the response.

STAT_ID = "ME000001"
URL = f"/v1/stations/{STAT_ID}"
# 2026-12-15 is a Tuesday. 11:30 UTC is 20:30 KST on the same day
NOW = datetime(2026, 12, 15, 11, 30, tzinfo=UTC)
OBSERVED_AT = datetime(2026, 12, 15, 11, 9, 57, 185035, tzinfo=UTC)
COMPUTED_AT = datetime(2026, 12, 14, 18, 30, 12, 654321, tzinfo=UTC)

DATA_KEYS = {
    "id",
    "name",
    "address",
    "address_detail",
    "location",
    "lat",
    "lng",
    "sido_code",
    "sigungu_code",
    "facility",
    "operator",
    "opening_hours",
    "free_parking",
    "restricted",
    "restriction",
    "restriction_detail",
    "note",
    "charger_count",
    "output_kw",
    "abnormal_count",
    "out_of_service",
    "chargers",
    "now",
    "conclusion",
    "days",
    "occupancy",
    "by_speed",
}
CHARGER_KEYS = {"id", "connector", "output_kw", "speed", "charging_method", "floor", "status"}
SENTENCE_KEYS = {"kind", "text", "highlight"}
DAY_KEYS = {"dow", "kind", "text", "highlight"}
CELL_KEYS = {
    "dow",
    "hour",
    "rate",
    "level",
    "free_text",
    "insufficient",
    "observable_weeks",
    "session_count",
    "avg_session_seconds",
}
# "kind" is not here: the API's `kind` is the kind of a sentence (conclusion.all.kind, days[].kind),
# not a column. The facility code goes out as facility.code, which the exact key set tests pin down.
COLUMN_NAMES = {
    "stat_id",
    "stat_nm",
    "addr",
    "addr_detail",
    "zcode",
    "zscode",
    "kind_detail",
    "busi_id",
    "busi_nm",
    "busi_call",
    "use_time",
    "parking_free",
    "limit_yn",
    "limit_detail",
    "charger_id",
    "chger_type",
    "method",
    "floor_type",
    "floor_num",
    "del_yn",
    "status_code",
    "period_start",
    "period_end",
    "occupied_seconds",
    "observable_seconds",
}

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _frozen_now(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    yield


# The pipeline (eonje) writes charger_state and the backend only reads it, so its rows are written
# with plain SQL, not through the model (as in test_pipeline_models.py).


def _insert_state(
    charger_id: str, status_code: str | None = "2", observed_at: datetime = OBSERVED_AT
) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO charger_state (stat_id, charger_id, status_code, observed_at)"
            " VALUES (%s, %s, %s, %s)",
            [STAT_ID, charger_id, status_code, observed_at],
        )


def _save_station(**values: Any) -> None:
    Station(stat_id=STAT_ID, **values).save()


def _save_full_station() -> None:
    _save_station(
        stat_nm="name-v",
        addr="addr-v",
        addr_detail="addr-detail-v",
        location="location-v",
        lat=37.5665,
        lng=126.978,
        zcode="11",
        zscode="11680",
        kind="H0",
        kind_detail="H001",
        busi_id="ME",
        busi_nm="busi-nm-v",
        busi_call="1661-9408",
        use_time="24시간 이용가능",
        parking_free="Y",
        limit_yn="N",
        limit_detail="limit-detail-v",
        note="note-v",
    )


def _save_charger(charger_id: str, **values: Any) -> None:
    Charger(station_id=STAT_ID, charger_id=charger_id, **values).save()


def _save_full_charger(charger_id: str = "01", **overrides: Any) -> None:
    values: dict[str, Any] = {
        "chger_type": "06",
        "output_kw": 100,
        "method": "method-v",
        "floor_type": "B",
        "floor_num": "2",
        "del_yn": "N",
        "speed": Charger.Speed.FAST,
    }
    values.update(overrides)
    _save_charger(charger_id, **values)


def _save_period(**overrides: Any) -> None:
    values: dict[str, Any] = {
        "period_start": date(2026, 11, 17),
        "period_end": date(2026, 12, 14),
        "weeks": 4,
        "computed_at": COMPUTED_AT,
        "min_observable_weeks": 2,
    }
    values.update(overrides)
    AggPeriod(**values).save()


def _row(dow: int, hour: int, **overrides: Any) -> AggStationHourly:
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


def _save_row(dow: int = 1, hour: int = 0, **overrides: Any) -> None:
    _row(dow, hour, **overrides).save()


def _save_speed_row(speed: Charger.Speed, dow: int = 1, hour: int = 0, **overrides: Any) -> None:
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
    AggStationSpeedHourly(**values).save()


def _save_everything() -> None:
    _save_full_station()
    _save_full_charger("01")
    _insert_state("01", "3")
    _save_period()
    _save_row(1, 0)
    _save_speed_row(Charger.Speed.FAST, 1, 0)


def _get(client: Client, url: str = URL) -> dict[str, Any]:
    # The answer is what the envelope holds in data. The envelope itself has its own test below.
    response = client.get(url)
    assert response.status_code == 200
    data: dict[str, Any] = response.json()["data"]
    return data


def _all_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        keys = set(value)
        for item in value.values():
            keys |= _all_keys(item)
        return keys
    if isinstance(value, list):
        keys = set()
        for item in value:
            keys |= _all_keys(item)
        return keys
    return set()


# --- shape ---


def test_existing_station_answers_200_with_json(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN it is requested
    response = client.get(URL)

    # THEN the answer is 200 and JSON
    assert response.status_code == 200
    assert response["Content-Type"] == "application/json"


def test_answer_is_in_the_envelope_with_code_200_and_message_ok(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN it is requested
    response = client.get(URL)

    # THEN the top level holds code, message and data only, and data is the station
    body = response.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == response.status_code == 200
    assert body["message"] == "OK"
    assert body["data"]["id"] == STAT_ID


def test_data_keys_are_exactly_the_27_response_fields(client: Client) -> None:
    # GIVEN a station with everything
    _save_everything()

    # WHEN it is requested
    body = _get(client)

    # THEN data has exactly the response fields
    assert set(body) == DATA_KEYS


def test_nested_objects_have_exactly_their_response_fields(client: Client) -> None:
    # GIVEN a station with a charger, its state, a period and an aggregate row
    _save_everything()

    # WHEN it is requested
    body = _get(client)

    # THEN every nested object has exactly its response fields
    assert set(body["facility"]) == {"code", "label", "detail_code"}
    assert set(body["operator"]) == {"id", "name", "phone"}
    assert set(body["charger_count"]) == {"total", "fast", "slow"}
    assert set(body["output_kw"]) == {"min", "max"}
    charger = body["chargers"][0]
    assert set(charger) == CHARGER_KEYS
    assert set(charger["connector"]) == {"code", "label"}
    assert set(charger["floor"]) == {"type", "number"}
    assert set(charger["status"]) == {"code", "label", "group", "observed_at"}
    assert set(body["now"]) == {"dow", "hour"}
    occupancy = body["occupancy"]
    assert set(occupancy) == {"period", "session_count", "avg_session_seconds", "cells"}
    assert set(occupancy["period"]) == {
        "start",
        "end",
        "weeks",
        "min_observable_weeks",
        "computed_at",
    }
    assert all(set(cell) == CELL_KEYS for cell in occupancy["cells"])


def test_no_column_name_appears_as_a_key_anywhere_in_the_response(client: Client) -> None:
    # GIVEN a station with everything, so every nested object is present
    _save_everything()

    # WHEN it is requested
    body = _get(client)

    # THEN no key at any depth is a column name
    assert _all_keys(body) & COLUMN_NAMES == set()


def test_ids_are_the_natural_keys_not_the_mart_ids(client: Client) -> None:
    # GIVEN a station and a charger whose charger_id differs from its numeric mart id
    _save_full_station()
    _save_full_charger("C7")
    mart_id = Charger.objects.get(charger_id="C7").pk

    # WHEN the station is requested
    body = _get(client)

    # THEN the station id is stat_id and the charger id is charger_id
    assert body["id"] == STAT_ID
    assert body["chargers"][0]["id"] == "C7"
    # AND the mart's numeric id is not given anywhere as an id
    assert body["chargers"][0]["id"] not in (mart_id, str(mart_id))
    assert "pk" not in _all_keys(body)


def test_station_columns_are_moved_to_their_response_fields(client: Client) -> None:
    # GIVEN a station whose columns all hold different values
    _save_full_station()

    # WHEN it is requested
    body = _get(client)

    # THEN each value is in its response field
    assert body["name"] == "name-v"
    assert body["address"] == "addr-v"
    assert body["address_detail"] == "addr-detail-v"
    assert body["location"] == "location-v"
    assert body["lat"] == 37.5665
    assert body["lng"] == 126.978
    assert body["note"] == "note-v"
    assert body["sido_code"] == "11"
    assert body["sigungu_code"] == "11680"
    assert body["facility"] == {"code": "H0", "label": "공동주택", "detail_code": "H001"}
    assert body["operator"] == {"id": "ME", "name": "busi-nm-v", "phone": "1661-9408"}
    assert body["opening_hours"] == "24시간 이용가능"
    assert body["restriction_detail"] == "limit-detail-v"
    assert body["free_parking"] is True
    assert body["restricted"] is False


def test_charger_columns_and_state_are_moved_to_their_response_fields(client: Client) -> None:
    # GIVEN a charger whose columns all hold different values, with state 3
    _save_full_station()
    _save_full_charger("01")
    _insert_state("01", "3")

    # WHEN the station is requested
    body = _get(client)

    # THEN each value is in its response field
    charger = body["chargers"][0]
    assert charger["id"] == "01"
    assert charger["connector"]["code"] == "06"
    assert charger["output_kw"] == 100
    assert charger["speed"] == "fast"
    assert charger["charging_method"] == "method-v"
    assert charger["floor"] == {"type": "B", "number": "2"}
    assert charger["status"]["code"] == "3"
    assert charger["status"]["label"] == "충전중"
    assert charger["status"]["group"] == "occupied"


def test_period_dates_are_moved_to_start_and_end(client: Client) -> None:
    # GIVEN a period from 2026-11-17 to 2026-12-14 and a row for the station
    _save_full_station()
    _save_period()
    _save_row()

    # WHEN the station is requested
    body = _get(client)

    # THEN the period's start and end are those dates, and its other values are kept
    period = body["occupancy"]["period"]
    assert period["start"] == "2026-11-17"
    assert period["end"] == "2026-12-14"
    assert period["weeks"] == 4
    assert period["min_observable_weeks"] == 2


def test_empty_columns_are_null_and_keep_their_keys(client: Client) -> None:
    # GIVEN a station with only stat_id and a charger with only charger_id
    _save_station()
    _save_charger("01")

    # WHEN the station is requested
    body = _get(client)

    # THEN no key is dropped and every missing value is null
    assert set(body) == DATA_KEYS
    for field in (
        "name",
        "address",
        "address_detail",
        "location",
        "lat",
        "lng",
        "sido_code",
        "sigungu_code",
        "opening_hours",
        "free_parking",
        "restricted",
        "restriction",
        "restriction_detail",
        "note",
        "occupancy",
    ):
        assert body[field] is None, field
    assert body["facility"] == {"code": None, "label": None, "detail_code": None}
    assert body["operator"] == {"id": None, "name": None, "phone": None}
    assert body["output_kw"] == {"min": None, "max": None}
    assert body["abnormal_count"] == 0
    assert body["out_of_service"] is False
    assert body["chargers"] == [
        {
            "id": "01",
            "connector": {"code": None, "label": None},
            "output_kw": None,
            "speed": None,
            "charging_method": None,
            "floor": {"type": None, "number": None},
            "status": None,
        }
    ]


@pytest.mark.parametrize("value", ["y", "1", ""], ids=["lower-y", "one", "empty"])
def test_free_parking_and_restricted_are_null_for_values_other_than_y_or_n(
    client: Client, value: str
) -> None:
    # GIVEN a station whose parking_free and limit_yn hold a value that is not Y or N
    _save_station(parking_free=value, limit_yn=value)

    # WHEN it is requested
    body = _get(client)

    # THEN both are null
    assert body["free_parking"] is None
    assert body["restricted"] is None


def test_connector_label_is_null_and_code_is_given_as_received(client: Client) -> None:
    # GIVEN a charger with a connector code
    _save_station()
    _save_charger("01", chger_type="07")

    # WHEN the station is requested
    body = _get(client)

    # THEN the code is as received and the label is null
    assert body["chargers"][0]["connector"] == {"code": "07", "label": None}


def test_unknown_status_code_is_kept_with_a_null_label_in_the_unknown_group(
    client: Client,
) -> None:
    # GIVEN a charger whose state has a code missing from the code table
    _save_station()
    _save_charger("01")
    _insert_state("01", "7")

    # WHEN the station is requested
    body = _get(client)

    # THEN the code is kept, with no label and the unknown group
    status = body["chargers"][0]["status"]
    assert status["code"] == "7"
    assert status["label"] is None
    assert status["group"] == "unknown"


# --- restriction ---

# Which text is of which kind is covered by test_station_restrictions.py. These tests look at when
# the detail has a sentence.


def test_restricted_station_has_the_kind_and_the_sentence_of_its_text(client: Client) -> None:
    # GIVEN a restricted station whose operator says why
    _save_station(limit_yn="Y", limit_detail="거주자외 출입제한")

    # WHEN it is requested
    body = _get(client)

    # THEN restriction holds the kind and our sentence for it, and nothing else
    assert body["restricted"] is True
    assert body["restriction"] == {"kind": "residents", "text": "거주자만 이용할 수 있어요"}


@pytest.mark.parametrize("limit_detail", [None, ""], ids=["null", "empty"])
def test_restricted_station_without_a_text_still_has_a_sentence(
    client: Client, limit_detail: str | None
) -> None:
    # GIVEN a restricted station whose operator wrote nothing
    _save_station(limit_yn="Y", limit_detail=limit_detail)

    # WHEN it is requested
    body = _get(client)

    # THEN the sentence only says that it is restricted
    assert body["restriction"] == {"kind": "other", "text": "이용이 제한된 곳이에요"}


@pytest.mark.parametrize(
    ("limit_yn", "restricted"),
    [("N", False), (None, None), ("", None), ("y", None), ("1", None)],
    ids=["N", "null", "empty", "lower-y", "one"],
)
def test_station_not_known_to_be_restricted_has_no_restriction_even_with_a_text(
    client: Client, limit_yn: str | None, restricted: bool | None
) -> None:
    # GIVEN a station with a text about a restriction that limit_yn does not say it has
    _save_station(limit_yn=limit_yn, limit_detail="거주자외 출입제한")

    # WHEN it is requested
    body = _get(client)

    # THEN no sentence is made of the text
    assert body["restricted"] is restricted
    assert body["restriction"] is None


@pytest.mark.parametrize("limit_yn", ["Y", "N", None], ids=["Y", "N", "null"])
def test_restriction_detail_is_the_stored_text_whatever_limit_yn_is(
    client: Client, limit_yn: str | None
) -> None:
    # GIVEN a station with a text of the operator, whose spaces the kinds do not look at
    _save_station(limit_yn=limit_yn, limit_detail="외부인  사용 불가 (긴급상황 이용가능)")

    # WHEN it is requested
    body = _get(client)

    # THEN the text is given as it is stored
    assert body["restriction_detail"] == "외부인  사용 불가 (긴급상황 이용가능)"


# --- time ---


def test_observed_at_and_computed_at_are_given_to_the_second_ending_in_z(
    client: Client,
) -> None:
    # GIVEN an observed_at and a computed_at that both have microseconds
    _save_everything()

    # WHEN the station is requested
    body = _get(client)

    # THEN both are cut to the second and end in Z
    assert body["chargers"][0]["status"]["observed_at"] == "2026-12-15T11:09:57Z"
    assert body["occupancy"]["period"]["computed_at"] == "2026-12-14T18:30:12Z"


# --- occupancy ---


def test_occupancy_has_168_cells_in_day_then_hour_order(client: Client) -> None:
    # GIVEN a period and all 168 rows of the station, saved from the last slot to the first
    _save_full_station()
    _save_period()
    AggStationHourly.objects.bulk_create(
        [_row(dow, hour) for dow in range(7, 0, -1) for hour in range(23, -1, -1)]
    )

    # WHEN it is requested
    body = _get(client)

    # THEN the cells are Monday 0h first, Sunday 23h last, in day then hour order
    cells = body["occupancy"]["cells"]
    assert len(cells) == 168
    assert [(c["dow"], c["hour"]) for c in cells] == [
        (dow, hour) for dow in range(1, 8) for hour in range(24)
    ]
    assert (cells[0]["dow"], cells[0]["hour"]) == (1, 0)
    assert (cells[-1]["dow"], cells[-1]["hour"]) == (7, 23)


def test_rate_is_occupied_over_observable_rounded_to_four_digits(client: Client) -> None:
    # GIVEN a Monday 0h row with 1500 s occupied of 3600 s observable
    _save_full_station()
    _save_period()
    _save_row(1, 0, occupied_seconds=1500, observable_seconds=3600)

    # WHEN the station is requested
    body = _get(client)

    # THEN its rate is 0.4167
    cell = body["occupancy"]["cells"][0]
    assert (cell["dow"], cell["hour"]) == (1, 0)
    assert cell["rate"] == 0.4167


def test_missing_period_gives_null_occupancy_but_still_gives_now(client: Client) -> None:
    # GIVEN a station with an aggregate row but no aggregation period
    _save_full_station()
    _save_row()

    # WHEN it is requested
    body = _get(client)

    # THEN occupancy is null and now is there
    assert body["occupancy"] is None
    assert body["now"] is not None


def test_period_without_rows_for_this_station_gives_null_occupancy(client: Client) -> None:
    # GIVEN a period, and an aggregate row of another station only
    _save_full_station()
    Station(stat_id="ME000002").save()
    _save_period()
    _save_row(station_id="ME000002")

    # WHEN the first station is requested
    body = _get(client)

    # THEN its occupancy is null
    assert body["occupancy"] is None


def test_cell_with_too_few_observable_weeks_is_insufficient_with_a_null_rate(
    client: Client,
) -> None:
    # GIVEN a period needing 2 weeks and a Monday 0h row observable for 1 week
    _save_full_station()
    _save_period(min_observable_weeks=2)
    _save_row(1, 0, observable_weeks=1)

    # WHEN the station is requested
    body = _get(client)

    # THEN that cell is insufficient and has no rate
    cell = body["occupancy"]["cells"][0]
    assert (cell["dow"], cell["hour"]) == (1, 0)
    assert cell["insufficient"] is True
    assert cell["rate"] is None
    assert cell["observable_weeks"] == 1


def test_every_cell_has_a_level_that_is_null_exactly_where_the_rate_is_null(
    client: Client,
) -> None:
    # GIVEN a period needing 2 weeks, a Monday 0h row at 0.5 over 4 weeks and 1h over 1 week
    _save_full_station()
    _save_period(min_observable_weeks=2)
    _save_row(1, 0, occupied_seconds=1800, observable_seconds=3600, observable_weeks=4)
    _save_row(1, 1, occupied_seconds=1800, observable_seconds=3600, observable_weeks=1)

    # WHEN the station is requested
    body = _get(client)

    # THEN 0h is level 3, 1h and the cells without rows have a null level, like their rate
    cells = body["occupancy"]["cells"]
    assert all("level" in cell for cell in cells)
    assert (cells[0]["rate"], cells[0]["level"]) == (0.5, 3)
    assert (cells[1]["rate"], cells[1]["level"]) == (None, None)
    assert all((cell["rate"] is None) == (cell["level"] is None) for cell in cells)


def test_sufficient_cell_has_a_free_text_and_an_insufficient_one_has_null(
    client: Client,
) -> None:
    # GIVEN 4 chargers, a period needing 2 weeks, a Monday 0h row at 25% over 4 weeks and a
    # Monday 1h row over 1 week
    _save_full_station()
    for charger_id in ("01", "02", "03", "04"):
        _save_full_charger(charger_id)
    _save_period(min_observable_weeks=2)
    _save_row(1, 0, occupied_seconds=900, observable_seconds=3600, observable_weeks=4)
    _save_row(1, 1, observable_weeks=1)

    # WHEN the station is requested
    body = _get(client)

    # THEN 0h says 3 of 4 are free, and 1h and the cells without rows have a null free_text
    cells = body["occupancy"]["cells"]
    assert cells[0]["free_text"] == "보통 4대 중 3대가 비어 있어요"
    assert cells[1]["insufficient"] is True
    assert cells[1]["free_text"] is None
    assert all(cell["free_text"] is None for cell in cells[1:])


def test_cell_with_no_sessions_has_a_null_average_session_length(client: Client) -> None:
    # GIVEN a Monday 0h row with no sessions
    _save_full_station()
    _save_period()
    _save_row(1, 0, session_count=0, avg_session_seconds=0)

    # WHEN the station is requested
    body = _get(client)

    # THEN that cell's average session length is null
    cell = body["occupancy"]["cells"][0]
    assert (cell["dow"], cell["hour"]) == (1, 0)
    assert cell["session_count"] == 0
    assert cell["avg_session_seconds"] is None


def test_now_is_a_day_from_1_to_7_and_an_hour_from_0_to_23(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN it is requested
    body = _get(client)

    # THEN now is a valid weekly slot
    assert 1 <= body["now"]["dow"] <= 7
    assert 0 <= body["now"]["hour"] <= 23


# --- chargers ---


def test_detail_gives_abnormal_count_as_an_integer_and_out_of_service_as_a_boolean(
    client: Client,
) -> None:
    # GIVEN a station with everything whose chargers are in status 5 and 3
    _save_everything()
    _save_full_charger("02")
    _insert_state("02", "5")

    # WHEN the station is requested
    body = _get(client)

    # THEN one charger is abnormal and the station is in service, as JSON number and boolean
    assert type(body["abnormal_count"]) is int
    assert body["abnormal_count"] == 1
    assert body["out_of_service"] is False


def test_station_without_aggregate_rows_still_gives_both_abnormal_fields(
    client: Client,
) -> None:
    # GIVEN a period and a station with no aggregate rows whose only charger is in status 1
    _save_full_station()
    _save_full_charger("01")
    _insert_state("01", "1")
    _save_period()

    # WHEN the station is requested
    body = _get(client)

    # THEN occupancy is null but the two fields are not: the station is out of service
    assert body["occupancy"] is None
    assert body["abnormal_count"] == 1
    assert body["out_of_service"] is True


def test_charger_never_observed_has_a_null_status(client: Client) -> None:
    # GIVEN a charger with no charger_state row
    _save_full_station()
    _save_full_charger("01")

    # WHEN the station is requested
    body = _get(client)

    # THEN its status is null
    assert body["chargers"][0]["status"] is None


def test_charger_marked_deleted_is_left_out_of_chargers_and_counts(client: Client) -> None:
    # GIVEN a fast charger marked deleted and a slow one that is not
    _save_full_station()
    _save_full_charger("01", del_yn="Y", speed=Charger.Speed.FAST)
    _save_full_charger("02", del_yn="N", speed=Charger.Speed.SLOW)

    # WHEN the station is requested
    body = _get(client)

    # THEN only the kept charger is listed and counted
    assert [c["id"] for c in body["chargers"]] == ["02"]
    assert body["charger_count"] == {"total": 1, "fast": 0, "slow": 1}


def test_station_whose_chargers_are_all_deleted_answers_200_with_no_chargers(
    client: Client,
) -> None:
    # GIVEN a station whose chargers are all marked deleted
    _save_full_station()
    _save_full_charger("01", del_yn="Y")
    _save_full_charger("02", del_yn="Y")

    # WHEN it is requested
    response = client.get(URL)

    # THEN it answers 200 with an empty charger list
    assert response.status_code == 200
    assert response.json()["data"]["chargers"] == []


def test_chargers_are_in_id_order(client: Client) -> None:
    # GIVEN chargers saved as 03, 01, 02
    _save_full_station()
    for charger_id in ["03", "01", "02"]:
        _save_full_charger(charger_id)

    # WHEN the station is requested
    body = _get(client)

    # THEN they are listed by id
    assert [c["id"] for c in body["chargers"]] == ["01", "02", "03"]


def test_one_request_sends_six_queries(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN a station with chargers, their states, a period and aggregate rows
    _save_full_station()
    _save_full_charger("01")
    _save_full_charger("02")
    _insert_state("01", "3")
    _insert_state("02", "2")
    _save_period()
    _save_row(1, 0)
    _save_row(1, 1)
    _save_speed_row(Charger.Speed.FAST, 1, 0)

    # WHEN it is requested
    with django_assert_num_queries(6):
        response = client.get(URL)

    # THEN the full response was built from the six selector queries alone
    assert response.status_code == 200
    assert len(response.json()["data"]["chargers"]) == 2


# --- conclusion and days ---

# A rate of 0.7 is 2,520 of 3,600 s and 0.2 is 720 of 3,600 s. The sentence rules are covered by
# test_station_sentences.py; these tests look at the shape of the response.

NIGHT = [22, 23, 0, 1, 2, 3, 4, 5, 6, 7]
NOT_MIDDAY = [21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]


def _save_days(dows: list[int], high_hours: list[int]) -> None:
    """Every hour of the days at 0.7 in high_hours and 0.2 otherwise."""
    AggStationHourly.objects.bulk_create(
        _row(dow, hour, occupied_seconds=2_520 if hour in high_hours else 720)
        for dow in dows
        for hour in range(24)
    )


def test_conclusion_has_all_weekday_and_weekend_and_a_sentence_has_kind_text_highlight(
    client: Client,
) -> None:
    # GIVEN a station busy from 22h to 8h on weekdays and quiet from 11h to 21h on weekends
    _save_full_station()
    _save_full_charger("01")
    _save_period()
    _save_days([1, 2, 3, 4, 5], NIGHT)
    _save_days([6, 7], NOT_MIDDAY)

    # WHEN it is requested
    body = _get(client)

    # THEN the conclusion has its three keys, all null and the two groups as sentence objects
    conclusion = body["conclusion"]
    assert set(conclusion) == {"all", "weekday", "weekend"}
    assert conclusion["all"] is None
    assert conclusion["weekday"] == {
        "kind": "busy",
        "text": "평일은 밤 10시부터 아침 8시까지 붐벼요",
        "highlight": "밤 10시부터 아침 8시까지",
    }
    assert conclusion["weekend"] == {
        "kind": "quiet",
        "text": "주말은 낮 11시부터 밤 9시까지 한가해요",
        "highlight": "낮 11시부터 밤 9시까지",
    }


def test_one_sentence_conclusion_has_all_with_null_highlight_and_null_groups(
    client: Client,
) -> None:
    # GIVEN a station at 0.2 in every hour of the week
    _save_full_station()
    _save_full_charger("01")
    _save_period()
    _save_days([1, 2, 3, 4, 5, 6, 7], [])

    # WHEN it is requested
    body = _get(client)

    # THEN all holds the sentence with its three keys and a null highlight, and the groups are null
    assert body["conclusion"] == {
        "all": {"kind": "mostly_free", "text": "거의 늘 여유 있어요", "highlight": None},
        "weekday": None,
        "weekend": None,
    }


def test_days_are_seven_rows_of_dow_kind_text_and_highlight(client: Client) -> None:
    # GIVEN a station busy from 22h to 8h on Monday only
    _save_full_station()
    _save_full_charger("01")
    _save_period()
    _save_days([1], NIGHT)

    # WHEN it is requested
    body = _get(client)

    # THEN days has a flat row for each day from 1 to 7, Monday's with its sentence
    days = body["days"]
    assert [day["dow"] for day in days] == [1, 2, 3, 4, 5, 6, 7]
    assert all(set(day) == DAY_KEYS for day in days)
    assert days[0] == {
        "dow": 1,
        "kind": "busy",
        "text": "밤 10시부터 아침 8시까지 붐벼요",
        "highlight": "밤 10시부터 아침 8시까지",
    }
    assert days[1] == {
        "dow": 2,
        "kind": "no_data",
        "text": "아직 기록이 충분하지 않아요",
        "highlight": None,
    }


def test_without_aggregate_rows_days_is_null_and_the_conclusion_is_no_data(
    client: Client,
) -> None:
    # GIVEN a station in service with a period but no aggregate rows
    _save_full_station()
    _save_full_charger("01")
    _insert_state("01", "2")
    _save_period()

    # WHEN it is requested
    body = _get(client)

    # THEN days is null and the conclusion says there is not enough record
    assert body["days"] is None
    assert body["conclusion"] == {
        "all": {"kind": "no_data", "text": "아직 기록이 충분하지 않아요", "highlight": None},
        "weekday": None,
        "weekend": None,
    }


# --- by_speed ---


def test_by_speed_has_exactly_the_keys_fast_and_slow(client: Client) -> None:
    # GIVEN a station with everything
    _save_everything()

    # WHEN it is requested
    body = _get(client)

    # THEN by_speed is an object with the two speeds as its keys
    assert set(body["by_speed"]) == {"fast", "slow"}


def test_speed_pattern_has_a_charger_count_and_sentences_and_occupancy_shaped_like_the_overall(
    client: Client,
) -> None:
    # GIVEN a station with two fast chargers, a period, an overall row and a fast row
    _save_full_station()
    _save_full_charger("01", speed=Charger.Speed.FAST)
    _save_full_charger("02", speed=Charger.Speed.FAST)
    _save_period()
    _save_row(1, 0)
    _save_speed_row(Charger.Speed.FAST, 1, 0)

    # WHEN it is requested
    body = _get(client)

    # THEN the fast pattern holds the fast charger count, a conclusion and days shaped like the
    # overall ones, and an occupancy with the same keys, period and cell fields as the overall one
    fast = body["by_speed"]["fast"]
    assert set(fast) == {"charger_count", "conclusion", "days", "occupancy"}
    assert fast["charger_count"] == 2
    assert set(fast["conclusion"]) == set(body["conclusion"])
    assert set(fast["conclusion"]["all"]) == SENTENCE_KEYS
    assert len(fast["days"]) == 7
    assert all(set(day) == DAY_KEYS for day in fast["days"])
    overall = body["occupancy"]
    assert set(fast["occupancy"]) == set(overall)
    assert set(fast["occupancy"]["period"]) == set(overall["period"])
    assert len(fast["occupancy"]["cells"]) == 168
    assert all(set(cell) == CELL_KEYS for cell in fast["occupancy"]["cells"])


def test_speed_without_aggregate_rows_is_null(client: Client) -> None:
    # GIVEN a station with a period and fast rows but no slow rows
    _save_full_station()
    _save_period()
    _save_speed_row(Charger.Speed.FAST, 1, 0)

    # WHEN it is requested
    body = _get(client)

    # THEN fast is an object and slow is null
    assert body["by_speed"]["fast"] is not None
    assert body["by_speed"]["slow"] is None


def test_without_any_speed_rows_by_speed_is_still_an_object_of_two_nulls(client: Client) -> None:
    # GIVEN a station with a period and an overall row, but no rows by speed
    _save_full_station()
    _save_period()
    _save_row(1, 0)

    # WHEN it is requested
    body = _get(client)

    # THEN by_speed is an object whose two speeds are null
    assert body["by_speed"] == {"fast": None, "slow": None}


# --- errors ---


def test_missing_station_answers_404_station_not_found(client: Client) -> None:
    # GIVEN no station with the key
    # WHEN it is requested
    response = client.get("/v1/stations/ME999999")

    # THEN the answer is 404 with exactly the station_not_found body
    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "Station not found.",
        "data": {"reason": "station_not_found"},
    }


def test_key_with_a_nul_character_answers_404_station_not_found(client: Client) -> None:
    # GIVEN a key holding a NUL character, which Postgres cannot take as text
    # WHEN it is requested
    response = client.get("/v1/stations/A%00B")

    # THEN the answer is 404 station_not_found, not 500
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "station_not_found"


def test_trailing_slash_answers_404_not_found_as_an_unknown_address(client: Client) -> None:
    # GIVEN an existing station
    _save_full_station()

    # WHEN its address is requested with a trailing slash
    response = client.get(f"{URL}/")

    # THEN the address itself is unknown: 404 not_found, not station_not_found
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "not_found"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "options"])
def test_methods_other_than_get_and_head_answer_405(client: Client, method: str) -> None:
    # GIVEN an existing station
    _save_full_station()

    # WHEN its address is called with another method
    response = getattr(client, method)(URL)

    # THEN the answer is 405 method_not_allowed, allowing GET and HEAD
    assert response.status_code == 405
    assert response.json()["data"]["reason"] == "method_not_allowed"
    assert response["Allow"] == "GET, HEAD"


def test_head_answers_200(client: Client) -> None:
    # GIVEN an existing station
    _save_full_station()

    # WHEN it is requested with HEAD
    response = client.head(URL)

    # THEN the answer is 200
    assert response.status_code == 200
