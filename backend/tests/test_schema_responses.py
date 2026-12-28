import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from mart.models import AggPeriod, AggStationHourly, AggStationSpeedHourly, Charger, Station
from stations import selectors

# The values and the shape of each answer are covered by the API tests. These tests hold real
# answers against the schema the API publishes: a field that can be null but is not declared so, or
# a value missing from a declared list, fails here.

STAT_ID = "ME000001"
STATIONS = "/v1/stations"
STATION = "/v1/stations/{stat_id}"
DISTRICTS = "/v1/districts"
FACILITIES = "/v1/facilities"
STATION_URL = f"/v1/stations/{STAT_ID}"

# 2026-12-15 is a Tuesday. 11:30 UTC is 20:30 KST on the same day
NOW = datetime(2026, 12, 15, 11, 30, tzinfo=UTC)
NOW_DOW = 2
OBSERVED_AT = datetime(2026, 12, 15, 11, 9, 57, 185035, tzinfo=UTC)
COMPUTED_AT = datetime(2026, 12, 14, 18, 30, 12, 654321, tzinfo=UTC)

# The path in the schema and an address it answers at
ADDRESSES = [
    pytest.param(STATIONS, STATIONS, id="stations"),
    pytest.param(STATION, STATION_URL, id="station"),
    pytest.param(DISTRICTS, DISTRICTS, id="districts"),
    pytest.param(FACILITIES, FACILITIES, id="facilities"),
]

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _frozen_now(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    yield


# --- The schema ---


def _forbid_undeclared_fields(node: Any) -> None:
    """Close every object that lists its fields. JSON Schema lets unlisted fields pass otherwise."""
    if isinstance(node, dict):
        if "properties" in node:
            node["additionalProperties"] = False
        for child in node.values():
            _forbid_undeclared_fields(child)
    elif isinstance(node, list):
        for child in node:
            _forbid_undeclared_fields(child)


@pytest.fixture
def spec(client: Client) -> dict[str, Any]:
    """The published document, made to refuse fields it does not list."""
    response = client.get("/schema", headers={"accept": "application/json"})
    assert response.status_code == 200
    document: dict[str, Any] = json.loads(response.content)
    _forbid_undeclared_fields(document)
    return document


def _assert_fits(spec: dict[str, Any], path: str, response: Any) -> None:
    """The body fits the schema declared for GET on the path, the status and the content type."""
    declared = spec["paths"][path]["get"]["responses"]
    status = str(response.status_code)
    # An exact status wins over its range (200 before 2XX), as OpenAPI says
    answer = declared[status] if status in declared else declared[f"{status[0]}XX"]
    schema = answer["content"][response["Content-Type"]]["schema"]
    # An OpenAPI 3.1 schema is JSON Schema 2020-12. The document stays around it so that
    # #/components/... resolves. The checker knows `date` but skips `date-time`
    validator = Draft202012Validator(
        {**spec, **schema}, format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    error = best_match(validator.iter_errors(response.json()))
    assert error is None, f"{error.json_path}: {error.message}"


def _null_fields(value: Any, path: str = "") -> set[str]:
    """The fields that are null or hold a null, as dotted paths. List positions are left out."""
    if value is None:
        return {path}
    if isinstance(value, dict):
        return {
            found
            for key, item in value.items()
            for found in _null_fields(item, f"{path}.{key}" if path else key)
        }
    if isinstance(value, list):
        return {found for item in value for found in _null_fields(item, path)}
    return set()


# --- Rows ---

# A rate of 0.7 is 2,520 of 3,600 s and 0.2 is 720 of 3,600 s. Weekdays are busy at night and
# weekends are quiet at midday, so every sentence names hours and has a highlight.
WEEKDAYS = range(1, 6)
WEEKDAY_HIGH_HOURS = [22, 23, 0, 1, 2, 3, 4, 5, 6, 7]
WEEKEND_HIGH_HOURS = [21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]


def _save_full_station(limit_yn: str = "Y") -> None:
    Station(
        stat_id=STAT_ID,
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
        limit_yn=limit_yn,
        limit_detail="거주자외 출입제한",
        note="note-v",
    ).save()


def _save_full_charger(charger_id: str, speed: Charger.Speed) -> None:
    Charger(
        station_id=STAT_ID,
        charger_id=charger_id,
        chger_type="06",
        output_kw=100,
        method="method-v",
        floor_type="B",
        floor_num="2",
        del_yn="N",
        speed=speed,
    ).save()


# The pipeline (eonje) writes charger_state and the backend only reads it, so its rows are written
# with plain SQL, not through the model (as in test_pipeline_models.py).


def _insert_state(charger_id: str, status_code: str | None) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO charger_state (stat_id, charger_id, status_code, observed_at)"
            " VALUES (%s, %s, %s, %s)",
            [STAT_ID, charger_id, status_code, OBSERVED_AT],
        )


def _save_period() -> None:
    AggPeriod(
        period_start=date(2026, 11, 17),
        period_end=date(2026, 12, 14),
        weeks=4,
        computed_at=COMPUTED_AT,
        min_observable_weeks=2,
    ).save()


def _measures(dow: int, hour: int, **overrides: Any) -> dict[str, Any]:
    high_hours = WEEKDAY_HIGH_HOURS if dow in WEEKDAYS else WEEKEND_HIGH_HOURS
    values: dict[str, Any] = {
        "station_id": STAT_ID,
        "dow": dow,
        "hour": hour,
        "occupied_seconds": 2_520 if hour in high_hours else 720,
        "observable_seconds": 3_600,
        "observable_weeks": 4,
        "session_count": 2,
        "avg_session_seconds": 900,
    }
    values.update(overrides)
    return values


def _save_everything() -> None:
    """A station with no empty column, a charger of each speed and an aggregate of every hour."""
    _save_full_station()
    _save_full_charger("01", Charger.Speed.FAST)
    _save_full_charger("02", Charger.Speed.SLOW)
    _insert_state("01", "3")
    _insert_state("02", "2")
    _save_period()
    week = [_measures(dow, hour) for dow in range(1, 8) for hour in range(24)]
    AggStationHourly.objects.bulk_create(AggStationHourly(**values) for values in week)
    AggStationSpeedHourly.objects.bulk_create(
        AggStationSpeedHourly(speed=speed, **values) for speed in Charger.Speed for values in week
    )


def _save_bare_station() -> None:
    """A station and two chargers with nothing but their keys, and no aggregate at all."""
    Station(stat_id=STAT_ID).save()
    Charger(station_id=STAT_ID, charger_id="01").save()
    Charger(station_id=STAT_ID, charger_id="02").save()
    # Charger 01 was observed without a status code. Charger 02 was never observed
    _insert_state("01", None)


# --- GET /v1/stations/{stat_id} ---


def test_station_detail_with_every_value_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station that has everything
    _save_everything()

    # WHEN it is requested
    response = client.get(STATION_URL)

    # THEN the answer fits the schema. Only two kinds of field are null: conclusion.all, because
    # weekday and weekend are given, and the connector label, which has no table yet
    assert response.status_code == 200
    assert _null_fields(response.json()["data"]) == {
        "conclusion.all",
        "by_speed.fast.conclusion.all",
        "by_speed.slow.conclusion.all",
        "chargers.connector.label",
    }
    _assert_fits(spec, STATION, response)


def test_station_detail_of_an_unrestricted_station_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station without a restriction that has a text about one
    _save_full_station(limit_yn="N")

    # WHEN it is requested
    response = client.get(STATION_URL)

    # THEN the answer fits the schema with a null restriction next to the text
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["restriction"] is None
    assert data["restriction_detail"] == "거주자외 출입제한"
    _assert_fits(spec, STATION, response)


def test_station_detail_with_every_column_empty_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station and chargers with empty columns, and no aggregate
    _save_bare_station()

    # WHEN it is requested
    response = client.get(STATION_URL)

    # THEN the answer fits the schema
    assert response.status_code == 200
    _assert_fits(spec, STATION, response)


def test_station_detail_with_insufficient_cells_and_no_sessions_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station whose only aggregate row, overall and by speed, has too few weeks and no
    # sessions
    _save_full_station()
    _save_full_charger("01", Charger.Speed.FAST)
    _save_period()
    values = _measures(1, 0, observable_weeks=1, session_count=0, avg_session_seconds=None)
    AggStationHourly(**values).save()
    AggStationSpeedHourly(speed=Charger.Speed.FAST, **values).save()

    # WHEN it is requested
    response = client.get(STATION_URL)

    # THEN the answer fits the schema with every nullable field of the pattern null
    assert response.status_code == 200
    data = response.json()["data"]
    nullable = {
        "avg_session_seconds",
        "cells.rate",
        "cells.level",
        "cells.free_text",
        "cells.avg_session_seconds",
    }
    assert _null_fields(data["occupancy"]) == nullable
    assert _null_fields(data["by_speed"]["fast"]["occupancy"]) == nullable
    _assert_fits(spec, STATION, response)


# --- GET /v1/stations ---


def test_station_list_with_every_value_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station that has everything
    _save_everything()

    # WHEN the list is requested
    response = client.get(STATIONS)

    # THEN the answer fits the schema and nothing in it is null
    assert response.status_code == 200
    assert response.json()["data"]["count"] == 1
    assert _null_fields(response.json()["data"]) == set()
    _assert_fits(spec, STATIONS, response)


def test_station_list_with_every_column_empty_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station with empty columns, and no aggregate
    _save_bare_station()

    # WHEN the list is requested
    response = client.get(STATIONS)

    # THEN the answer fits the schema
    assert response.status_code == 200
    assert response.json()["data"]["count"] == 1
    _assert_fits(spec, STATIONS, response)


def test_station_list_with_unknown_hours_today_fits_the_schema(
    client: Client, spec: dict[str, Any]
) -> None:
    # GIVEN a station with an aggregate row for one hour of today only
    _save_full_station()
    _save_full_charger("01", Charger.Speed.FAST)
    _save_period()
    AggStationHourly(**_measures(NOW_DOW, 0)).save()

    # WHEN the list is requested
    response = client.get(STATIONS)

    # THEN the answer fits the schema with nulls inside both lists of the day
    assert response.status_code == 200
    row = response.json()["data"]["results"][0]
    assert _null_fields(row["occupancy"]) == {"today", "today_levels"}
    _assert_fits(spec, STATIONS, response)


# --- GET /v1/districts and /v1/facilities ---


@pytest.mark.parametrize("path", [DISTRICTS, FACILITIES])
def test_filter_options_with_labels_fit_the_schema(
    client: Client, spec: dict[str, Any], path: str
) -> None:
    # GIVEN a listed station whose district and facility codes have labels
    _save_full_station()
    _save_full_charger("01", Charger.Speed.FAST)

    # WHEN the options are requested
    response = client.get(path)

    # THEN the answer fits the schema and its one row has a label
    assert response.status_code == 200
    assert [row["label"] is None for row in response.json()["data"]["results"]] == [False]
    _assert_fits(spec, path, response)


@pytest.mark.parametrize("path", [DISTRICTS, FACILITIES])
def test_filter_options_without_a_label_fit_the_schema(
    client: Client, spec: dict[str, Any], path: str
) -> None:
    # GIVEN a listed station whose district and facility codes are in no label table
    Station(stat_id=STAT_ID, zscode="99999", kind="Z9").save()
    _save_full_charger("01", Charger.Speed.FAST)

    # WHEN the options are requested
    response = client.get(path)

    # THEN the answer fits the schema and its one row has a null label
    assert response.status_code == 200
    assert [row["label"] for row in response.json()["data"]["results"]] == [None]
    _assert_fits(spec, path, response)


# --- Errors ---


def test_missing_station_error_fits_the_schema(client: Client, spec: dict[str, Any]) -> None:
    # GIVEN no stations
    # WHEN one is requested
    response = client.get(STATION_URL)

    # THEN the 404 answer fits the schema
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "station_not_found"
    _assert_fits(spec, STATION, response)


def test_invalid_input_error_fits_the_schema(client: Client, spec: dict[str, Any]) -> None:
    # GIVEN query parameters that are all wrong
    query = {"page": "x", "page_size": "101", "speed": "x", "restricted": "x", "q": "가" * 51}

    # WHEN the list is requested with them
    response = client.get(STATIONS, query)

    # THEN the 400 answer, with its messages per field, fits the schema
    assert response.status_code == 400
    assert response.json()["data"]["reason"] == "invalid"
    assert set(response.json()["data"]["fields"]) == set(query)
    _assert_fits(spec, STATIONS, response)


@pytest.mark.parametrize(("path", "url"), ADDRESSES)
def test_disallowed_host_error_fits_the_schema(
    client: Client, spec: dict[str, Any], path: str, url: str
) -> None:
    # GIVEN a Host that is not in ALLOWED_HOSTS
    # WHEN an address is requested with that Host
    response = client.get(url, headers={"host": "evil.example"})

    # THEN the 400 answer, made outside DRF, fits the schema
    assert response.status_code == 400
    assert response.json()["data"]["reason"] == "bad_request"
    _assert_fits(spec, path, response)


@pytest.mark.parametrize(("path", "url"), ADDRESSES)
def test_method_not_allowed_error_fits_the_schema(
    client: Client, spec: dict[str, Any], path: str, url: str
) -> None:
    # GIVEN an address that is read-only
    # WHEN it is requested with POST
    response = client.post(url)

    # THEN the 405 answer fits the schema
    assert response.status_code == 405
    assert response.json()["data"]["reason"] == "method_not_allowed"
    _assert_fits(spec, path, response)


@pytest.mark.parametrize(("path", "url"), ADDRESSES)
def test_not_acceptable_error_fits_the_schema(
    client: Client, spec: dict[str, Any], path: str, url: str
) -> None:
    # GIVEN an address that answers in JSON only
    # WHEN it is requested by a client that accepts only HTML
    response = client.get(url, headers={"accept": "text/html"})

    # THEN the 406 answer fits the schema
    assert response.status_code == 406
    assert response.json()["data"]["reason"] == "not_acceptable"
    _assert_fits(spec, path, response)


@pytest.mark.parametrize(("path", "url"), ADDRESSES)
def test_server_error_fits_the_schema(
    spec: dict[str, Any], monkeypatch: pytest.MonkeyPatch, path: str, url: str
) -> None:
    # GIVEN selectors that fail with an exception nobody handles
    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    for name in ("station_list", "station_detail", "districts", "facilities"):
        monkeypatch.setattr(selectors, name, fail)

    # WHEN an address is requested by a client that takes the 500 instead of the exception
    response = Client(raise_request_exception=False).get(url)

    # THEN the 500 answer fits the schema
    assert response.status_code == 500
    assert response.json()["data"]["reason"] == "server_error"
    _assert_fits(spec, path, response)
