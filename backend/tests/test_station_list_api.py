from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

import pytest
from django.db import connection
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from mart.models import AggPeriod, AggStationHourly, AggStationSpeedHourly, Charger, Station

# The selector's filtering and arithmetic are covered by test_station_selectors.py and the query
# parameters by test_station_list_query.py. These tests call GET /v1/stations over HTTP and look at
# the shape of the response, the filters end to end, the query count and the error answers.

URL = "/v1/stations"
# 2026-12-15 16:30 UTC is Wednesday 2026-12-16 01:30 KST: the KST day and hour differ from UTC
NOW = datetime(2026, 12, 15, 16, 30, tzinfo=UTC)
NOW_DOW = 3
NOW_HOUR = 1
COMPUTED_AT = datetime(2026, 12, 14, 18, 30, 12, 654321, tzinfo=UTC)
OBSERVED_AT = datetime(2026, 12, 15, 16, 9, 57, tzinfo=UTC)

DATA_KEYS = {"count", "page", "page_size", "now", "period", "results"}
ROW_KEYS = {
    "id",
    "name",
    "address",
    "lat",
    "lng",
    "sigungu_code",
    "facility",
    "restricted",
    "charger_count",
    "abnormal_count",
    "out_of_service",
    "summary",
    "occupancy",
}
PERIOD_KEYS = {"start", "end", "weeks", "min_observable_weeks", "computed_at"}
# "kind" is not here: the API's `kind` is the kind of a sentence (summary.kind), not a column. The
# facility code goes out as facility.code, which the exact key set tests pin down.
COLUMN_NAMES = {"stat_id", "stat_nm", "addr", "zscode", "limit_yn", "stations", "zscodes"}

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _frozen_now(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    yield


def _save_station(stat_id: str, **values: Any) -> None:
    Station(stat_id=stat_id, **values).save()


def _save_charger(stat_id: str, charger_id: str, **values: Any) -> None:
    Charger(station_id=stat_id, charger_id=charger_id, **values).save()


def _save_full_station(
    stat_id: str = "ME000001", *, charger: bool = True, **overrides: Any
) -> None:
    values: dict[str, Any] = {
        "stat_nm": "name-v",
        "addr": "addr-v",
        "lat": 37.5665,
        "lng": 126.978,
        "zcode": "11",
        "zscode": "11680",
        "kind": "H0",
        "kind_detail": "H001",
    }
    values.update(overrides)
    _save_station(stat_id, **values)
    # Only stations with a charger not marked deleted are listed, so a fast charger 01 is saved
    # with the station unless the test saves its own (charger=False)
    if charger:
        _save_charger(stat_id, "01", speed=Charger.Speed.FAST, del_yn="N")


# The pipeline (eonje) writes charger_state and the backend only reads it, so its rows are written
# with plain SQL, not through the model (as in test_station_detail_api.py).


def _insert_state(stat_id: str, charger_id: str, status_code: str | None) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO charger_state (stat_id, charger_id, status_code, observed_at)"
            " VALUES (%s, %s, %s, %s)",
            [stat_id, charger_id, status_code, OBSERVED_AT],
        )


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


def _save_row(stat_id: str, dow: int, hour: int, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "station_id": stat_id,
        "dow": dow,
        "hour": hour,
        "occupied_seconds": 1800,
        "observable_seconds": 3600,
        "observable_weeks": 4,
        "session_count": 2,
        "avg_session_seconds": 900,
    }
    values.update(overrides)
    AggStationHourly(**values).save()


def _save_everything(stat_id: str = "ME000001") -> None:
    # The station comes with its fast charger 01
    _save_full_station(stat_id)
    _save_period()
    _save_row(stat_id, NOW_DOW, NOW_HOUR)


def _get(client: Client, url: str = URL) -> dict[str, Any]:
    # The answer is what the envelope holds in data. The envelope itself has its own test below.
    response = client.get(url)
    assert response.status_code == 200
    data: dict[str, Any] = response.json()["data"]
    return data


def _ids(body: dict[str, Any]) -> list[str]:
    return [row["id"] for row in body["results"]]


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


# --- shape and names ---


def test_list_with_stations_answers_200_with_json(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested
    response = client.get(URL)

    # THEN the answer is 200 and JSON
    assert response.status_code == 200
    assert response["Content-Type"] == "application/json"


def test_answer_is_in_the_envelope_with_code_200_and_message_ok(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested
    response = client.get(URL)

    # THEN the top level holds code, message and data only, and data is the page
    body = response.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == response.status_code == 200
    assert body["message"] == "OK"
    assert body["data"]["count"] == 1


def test_data_keys_are_exactly_the_six_response_fields(client: Client) -> None:
    # GIVEN a station with everything
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN data has exactly the six fields
    assert set(body) == DATA_KEYS


def test_row_keys_are_exactly_the_thirteen_response_fields(client: Client) -> None:
    # GIVEN a station with everything
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN its row has exactly the thirteen fields
    assert len(body["results"]) == 1
    assert set(body["results"][0]) == ROW_KEYS


def test_row_facility_has_code_and_label_but_no_detail_code(client: Client) -> None:
    # GIVEN a station with a facility detail code
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN the row's facility has code and label only
    assert set(body["results"][0]["facility"]) == {"code", "label"}


def test_nested_objects_have_exactly_their_response_fields(client: Client) -> None:
    # GIVEN a station with a charger, a period and an aggregate row
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN every nested object has exactly its fields
    row = body["results"][0]
    assert set(row["charger_count"]) == {"total", "fast", "slow"}
    assert set(row["summary"]) == {"kind", "text"}
    assert set(row["occupancy"]) == {"today", "today_levels"}
    assert set(body["now"]) == {"dow", "hour"}
    assert set(body["period"]) == PERIOD_KEYS


def test_no_column_name_appears_as_a_key_anywhere_in_the_response(client: Client) -> None:
    # GIVEN a station with everything, so every nested object is present
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN no key at any depth is a column or selector name
    assert _all_keys(body) & COLUMN_NAMES == set()


def test_row_id_is_the_stat_id(client: Client) -> None:
    # GIVEN a station with stat_id ME000042
    _save_full_station("ME000042")

    # WHEN the list is requested
    body = _get(client)

    # THEN its row id is that stat_id and no other id key is given
    assert body["results"][0]["id"] == "ME000042"
    assert "pk" not in _all_keys(body)


# --- values ---


def test_station_columns_are_moved_to_their_response_fields(client: Client) -> None:
    # GIVEN a station whose columns all hold different values
    _save_full_station(
        "ME000001",
        stat_nm="name-v",
        addr="addr-v",
        lat=37.5665,
        lng=126.978,
        zscode="11680",
        kind="H0",
    )

    # WHEN the list is requested
    body = _get(client)

    # THEN each value is in its response field
    row = body["results"][0]
    assert row["name"] == "name-v"
    assert row["address"] == "addr-v"
    assert row["lat"] == 37.5665
    assert row["lng"] == 126.978
    assert row["sigungu_code"] == "11680"
    assert row["facility"] == {"code": "H0", "label": "공동주택"}


def test_empty_columns_are_null_and_keep_their_keys(client: Client) -> None:
    # GIVEN a station with only stat_id, and a bare charger so that it is listed
    _save_station("ME000001")
    _save_charger("ME000001", "01")

    # WHEN the list is requested
    body = _get(client)

    # THEN no key is dropped and every missing value is null
    row = body["results"][0]
    assert set(row) == ROW_KEYS
    for field in ("name", "address", "lat", "lng", "sigungu_code", "restricted", "occupancy"):
        assert row[field] is None, field
    assert row["facility"] == {"code": None, "label": None}
    assert row["abnormal_count"] == 0
    assert row["out_of_service"] is False
    assert row["summary"] == {"kind": "no_data", "text": "아직 기록이 충분하지 않아요"}


def test_row_gives_abnormal_count_as_an_integer_and_out_of_service_as_a_boolean(
    client: Client,
) -> None:
    # GIVEN a station with everything whose chargers are in status 4 and 2
    _save_everything()
    _save_charger("ME000001", "02", speed=Charger.Speed.SLOW, del_yn="N")
    _insert_state("ME000001", "01", "4")
    _insert_state("ME000001", "02", "2")

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN one charger is abnormal and the station is in service, as JSON number and boolean
    assert type(row["abnormal_count"]) is int
    assert row["abnormal_count"] == 1
    assert row["out_of_service"] is False


def test_station_without_aggregate_rows_still_gives_both_abnormal_fields(
    client: Client,
) -> None:
    # GIVEN a period and a station with no aggregate rows whose only charger is in status 9
    _save_full_station()
    _insert_state("ME000001", "01", "9")
    _save_period()

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN occupancy is null but the two fields are not: the station is out of service
    assert row["occupancy"] is None
    assert row["abnormal_count"] == 1
    assert row["out_of_service"] is True


def test_row_summary_has_exactly_kind_and_text_and_no_highlight(client: Client) -> None:
    # GIVEN a station with everything: one charger, its current hour at 50%
    _save_everything()

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN the summary is the free-seat sentence of the current hour, without a highlight key
    assert row["summary"] == {"kind": "free", "text": "절반쯤 비어 있어요"}


def test_station_without_aggregate_rows_has_a_no_data_summary_not_null(client: Client) -> None:
    # GIVEN a period and a station in service with no aggregate rows
    _save_full_station()
    _save_period()

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN occupancy is null but the summary is an object saying there is not enough record
    assert row["occupancy"] is None
    assert row["summary"] == {"kind": "no_data", "text": "아직 기록이 충분하지 않아요"}


def test_out_of_service_station_has_an_out_of_service_summary(client: Client) -> None:
    # GIVEN a period and a station with no aggregate rows whose only charger is in status 9
    _save_full_station()
    _insert_state("ME000001", "01", "9")
    _save_period()

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN the summary says every charger is broken
    assert row["summary"] == {
        "kind": "out_of_service",
        "text": "지금은 충전기가 모두 고장 상태예요",
    }


def test_unknown_facility_code_is_given_as_received_with_a_null_label(client: Client) -> None:
    # GIVEN a station with a facility code missing from the code table
    _save_full_station(kind="Z9")

    # WHEN the list is requested
    body = _get(client)

    # THEN the code is as received and the label is null
    assert body["results"][0]["facility"] == {"code": "Z9", "label": None}


@pytest.mark.parametrize(
    ("limit_yn", "expected"),
    [("Y", True), ("N", False), (None, None)],
    ids=["Y", "N", "null"],
)
def test_row_restricted_is_the_same_value_as_in_the_detail(
    client: Client, limit_yn: str | None, expected: bool | None
) -> None:
    # GIVEN a station whose limit_yn holds the value
    _save_full_station("ME000001", limit_yn=limit_yn)

    # WHEN the list and the station's detail are requested
    row = _get(client)["results"][0]
    detail = _get(client, f"{URL}/ME000001")

    # THEN both give the same translated value: Y true, N false, NULL null
    assert row["restricted"] is expected
    assert detail["restricted"] is expected


def test_row_of_a_restricted_station_has_no_restriction_sentence(client: Client) -> None:
    # GIVEN a restricted station whose operator says why
    _save_full_station("ME000001", limit_yn="Y", limit_detail="거주자외 출입제한")

    # WHEN the list is requested
    row = _get(client)["results"][0]

    # THEN the row only says that it is restricted: the sentence is in the detail
    assert row["restricted"] is True
    assert set(row) == ROW_KEYS


def test_today_has_24_values_rounded_to_four_digits(client: Client) -> None:
    # GIVEN a period and a row today at 5h with 1500 s occupied of 3600 s observable
    _save_full_station()
    _save_period()
    _save_row("ME000001", NOW_DOW, 5, occupied_seconds=1500, observable_seconds=3600)

    # WHEN the list is requested
    body = _get(client)

    # THEN today has 24 values and that hour is 0.4167
    today = body["results"][0]["occupancy"]["today"]
    assert len(today) == 24
    assert today[5] == 0.4167


def test_hour_with_too_few_observable_weeks_is_null_in_today(client: Client) -> None:
    # GIVEN a period needing 2 weeks, a row today at 4h observable for 1 week, and one at 5h for 4
    _save_full_station()
    _save_period(min_observable_weeks=2)
    _save_row("ME000001", NOW_DOW, 4, observable_weeks=1)
    _save_row("ME000001", NOW_DOW, 5, observable_weeks=4)

    # WHEN the list is requested
    body = _get(client)

    # THEN 4h is null and 5h has its rate
    today = body["results"][0]["occupancy"]["today"]
    assert today[4] is None
    assert today[5] == 0.5


def test_hour_with_too_few_observable_weeks_is_null_in_today_levels(client: Client) -> None:
    # GIVEN a period needing 2 weeks, a row today at 4h observable for 1 week, and one at 5h for 4
    _save_full_station()
    _save_period(min_observable_weeks=2)
    _save_row("ME000001", NOW_DOW, 4, observable_weeks=1)
    _save_row("ME000001", NOW_DOW, 5, observable_weeks=4)

    # WHEN the list is requested
    body = _get(client)

    # THEN today_levels has 24 values: 4h is null and 5h is the level of 0.5, which is 3
    today_levels = body["results"][0]["occupancy"]["today_levels"]
    assert len(today_levels) == 24
    assert today_levels[4] is None
    assert today_levels[5] == 3


def test_station_without_aggregate_rows_has_null_occupancy_not_an_object_of_nulls(
    client: Client,
) -> None:
    # GIVEN a period and a station with no aggregate rows
    _save_full_station()
    _save_period()

    # WHEN the list is requested
    body = _get(client)

    # THEN its occupancy is null itself, not an object holding null today and today_levels
    assert body["results"][0]["occupancy"] is None


def test_station_without_aggregate_rows_has_null_occupancy_and_stays_listed(
    client: Client,
) -> None:
    # GIVEN a period, a station with a row today and a station with none
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")
    _save_period()
    _save_row("ME000001", NOW_DOW, NOW_HOUR)

    # WHEN the list is requested
    body = _get(client)

    # THEN both are listed and only the second one's occupancy is null
    assert _ids(body) == ["ME000001", "ME000002"]
    assert body["results"][0]["occupancy"] is not None
    assert body["results"][1]["occupancy"] is None


def test_missing_period_gives_null_period_and_null_occupancy_on_every_row(
    client: Client,
) -> None:
    # GIVEN two stations with rows today but no aggregation period
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")
    _save_row("ME000001", NOW_DOW, NOW_HOUR)
    _save_row("ME000002", NOW_DOW, NOW_HOUR)

    # WHEN the list is requested
    body = _get(client)

    # THEN period is null and every row's occupancy is null
    assert body["period"] is None
    assert len(body["results"]) == 2
    assert all(row["occupancy"] is None for row in body["results"])


def test_period_computed_at_is_given_to_the_second_ending_in_z(client: Client) -> None:
    # GIVEN a period computed at a time with microseconds
    _save_everything()

    # WHEN the list is requested
    body = _get(client)

    # THEN computed_at is cut to the second and ends in Z
    assert body["period"]["computed_at"] == "2026-12-14T18:30:12Z"


def test_now_is_the_kst_day_and_hour_of_the_frozen_time(client: Client) -> None:
    # GIVEN a station, and now frozen at Tuesday 16:30 UTC (Wednesday 01:30 KST)
    _save_full_station()

    # WHEN the list is requested
    body = _get(client)

    # THEN now is Wednesday 1h
    assert body["now"] == {"dow": NOW_DOW, "hour": NOW_HOUR}


def test_today_is_built_from_the_rows_of_the_kst_day(client: Client) -> None:
    # GIVEN rows at 1h on the UTC day (Tuesday) and on the KST day (Wednesday) with different rates
    _save_full_station()
    _save_period()
    _save_row("ME000001", 2, NOW_HOUR, occupied_seconds=3600, observable_seconds=3600)
    _save_row("ME000001", NOW_DOW, NOW_HOUR, occupied_seconds=0, observable_seconds=3600)

    # WHEN the list is requested
    body = _get(client)

    # THEN today holds Wednesday's rate, not Tuesday's
    assert body["results"][0]["occupancy"]["today"][NOW_HOUR] == 0.0


def test_today_at_now_hour_is_the_rate_of_that_hour(client: Client) -> None:
    # GIVEN rows today at the current hour (900 s of 3600 s) and the next hour (2700 s of 3600 s)
    _save_full_station()
    _save_period()
    _save_row("ME000001", NOW_DOW, NOW_HOUR, occupied_seconds=900, observable_seconds=3600)
    _save_row("ME000001", NOW_DOW, NOW_HOUR + 1, occupied_seconds=2700, observable_seconds=3600)

    # WHEN the list is requested
    body = _get(client)

    # THEN today[now.hour] is the current hour's rate
    today = body["results"][0]["occupancy"]["today"]
    assert today[body["now"]["hour"]] == 0.25


# --- filters and pages ---


def test_two_sigungu_codes_give_the_stations_of_both(client: Client) -> None:
    # GIVEN stations in three districts
    _save_full_station("ME000001", stat_nm="a", zscode="11680")
    _save_full_station("ME000002", stat_nm="b", zscode="11110")
    _save_full_station("ME000003", stat_nm="c", zscode="41135")

    # WHEN two of the districts are asked for
    body = _get(client, f"{URL}?sigungu_code=11680,11110")

    # THEN the stations of those two are given
    assert _ids(body) == ["ME000001", "ME000002"]
    assert body["count"] == 2


def test_facility_gives_only_stations_of_that_facility(client: Client) -> None:
    # GIVEN an apartment station and a public one
    _save_full_station("ME000001", stat_nm="a", kind="H0")
    _save_full_station("ME000002", stat_nm="b", kind="A0")

    # WHEN H0 is asked for
    body = _get(client, f"{URL}?facility=H0")

    # THEN only the apartment station is given
    assert _ids(body) == ["ME000001"]


def test_speed_fast_gives_stations_with_a_fast_charger_counting_all_their_chargers(
    client: Client,
) -> None:
    # GIVEN a station with one fast and two slow chargers, and a station with slow ones only
    _save_full_station("ME000001", stat_nm="a", charger=False)
    _save_charger("ME000001", "01", speed=Charger.Speed.FAST, del_yn="N")
    _save_charger("ME000001", "02", speed=Charger.Speed.SLOW, del_yn="N")
    _save_charger("ME000001", "03", speed=Charger.Speed.SLOW, del_yn="N")
    _save_full_station("ME000002", stat_nm="b", charger=False)
    _save_charger("ME000002", "01", speed=Charger.Speed.SLOW, del_yn="N")

    # WHEN speed=fast is asked for
    body = _get(client, f"{URL}?speed=fast")

    # THEN only the first station is given, and its count includes the slow chargers
    assert _ids(body) == ["ME000001"]
    assert body["results"][0]["charger_count"] == {"total": 3, "fast": 1, "slow": 2}


def test_speed_fast_gives_today_from_the_fast_rows(client: Client) -> None:
    # GIVEN a period and a station with a fast and a slow charger whose current hour is at 50%
    # overall, 25% for fast and 75% for slow
    _save_full_station("ME000001", charger=False)
    _save_charger("ME000001", "01", speed=Charger.Speed.FAST, del_yn="N")
    _save_charger("ME000001", "02", speed=Charger.Speed.SLOW, del_yn="N")
    _save_period()
    _save_row("ME000001", NOW_DOW, NOW_HOUR, occupied_seconds=1800, observable_seconds=3600)
    for speed, occupied in ((Charger.Speed.FAST, 900), (Charger.Speed.SLOW, 2700)):
        AggStationSpeedHourly(
            station_id="ME000001",
            speed=speed,
            dow=NOW_DOW,
            hour=NOW_HOUR,
            occupied_seconds=occupied,
            observable_seconds=3600,
            observable_weeks=4,
            session_count=2,
            avg_session_seconds=900,
        ).save()

    # WHEN speed=fast is asked for
    body = _get(client, f"{URL}?speed=fast")

    # THEN today at the current hour is the fast rate
    assert body["results"][0]["occupancy"]["today"][NOW_HOUR] == 0.25


def _save_limit_n_null_and_y() -> None:
    # Stations a, b and c whose limit_yn is N, NULL and Y, each with a charger
    _save_full_station("ME000001", stat_nm="a", limit_yn="N")
    _save_full_station("ME000002", stat_nm="b", limit_yn=None)
    _save_full_station("ME000003", stat_nm="c", limit_yn="Y")


@pytest.mark.parametrize(
    ("value", "expected_ids"),
    [("false", ["ME000001", "ME000002"]), ("true", ["ME000003"])],
)
def test_restricted_parameter_filters_the_stations(
    client: Client, value: str, expected_ids: list[str]
) -> None:
    # GIVEN stations whose limit_yn is N, NULL and Y
    _save_limit_n_null_and_y()

    # WHEN restricted=false or restricted=true is asked for
    body = _get(client, f"{URL}?restricted={value}")

    # THEN false gives the N and NULL stations, true gives the Y one, and count follows
    assert _ids(body) == expected_ids
    assert body["count"] == len(expected_ids)


def test_empty_restricted_answers_the_same_as_no_restricted(client: Client) -> None:
    # GIVEN stations whose limit_yn is N, NULL and Y
    _save_limit_n_null_and_y()

    # WHEN the list is requested with an empty restricted, and without it
    with_empty = _get(client, f"{URL}?restricted=")
    without = _get(client)

    # THEN both answers are the same and give all three stations
    assert with_empty == without
    assert _ids(with_empty) == ["ME000001", "ME000002", "ME000003"]


def test_q_percent_encoded_in_korean_gives_the_stations_holding_every_word(
    client: Client,
) -> None:
    # GIVEN 이마트 역삼점 in 강남구, 이마트 성수점 in 성동구 and 강남역 in 서초구
    _save_full_station("ME000001", stat_nm="이마트 역삼점", addr="서울특별시 강남구 테헤란로 152")
    _save_full_station("ME000002", stat_nm="이마트 성수점", addr="서울특별시 성동구 왕십리로 50")
    _save_full_station("ME000003", stat_nm="강남역", addr="서울특별시 서초구 서초대로 398")

    # WHEN q=강남 이마트 is asked for, percent-encoded in the address
    body = _get(client, f"{URL}?q={quote('강남 이마트')}")

    # THEN only the station holding both words is given, and count follows
    assert _ids(body) == ["ME000001"]
    assert body["count"] == 1


def test_empty_q_answers_the_same_as_no_q(client: Client) -> None:
    # GIVEN three stations
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")
    _save_full_station("ME000003", stat_nm="c")

    # WHEN the list is requested with an empty q, and without it
    with_empty = _get(client, f"{URL}?q=")
    without = _get(client)

    # THEN both answers are the same and give all three stations
    assert with_empty == without
    assert _ids(with_empty) == ["ME000001", "ME000002", "ME000003"]


def test_second_page_of_size_one_gives_the_second_row_and_the_full_count(
    client: Client,
) -> None:
    # GIVEN three stations
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")
    _save_full_station("ME000003", stat_nm="c")

    # WHEN page 2 of size 1 is requested
    body = _get(client, f"{URL}?page=2&page_size=1")

    # THEN the second row is given and count is the total
    assert _ids(body) == ["ME000002"]
    assert body["count"] == 3
    assert body["page"] == 2
    assert body["page_size"] == 1


def test_page_past_the_end_answers_200_with_empty_results_and_the_count(
    client: Client,
) -> None:
    # GIVEN two stations
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")

    # WHEN a page past the end is requested
    response = client.get(f"{URL}?page=5&page_size=1")

    # THEN the answer is 200 with no rows and the full count
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["results"] == []
    assert data["count"] == 2


def test_rows_are_ordered_by_name_then_id(client: Client) -> None:
    # GIVEN stations saved out of order, two of them with the same name
    _save_full_station("ME000004", stat_nm="beta")
    _save_full_station("ME000003", stat_nm="alpha")
    _save_full_station("ME000002", stat_nm="beta")
    _save_full_station("ME000001", stat_nm="gamma")

    # WHEN the list is requested
    body = _get(client)

    # THEN they are ordered by name, then by id within a name
    assert _ids(body) == ["ME000003", "ME000002", "ME000004", "ME000001"]


def test_unknown_parameter_is_ignored(client: Client) -> None:
    # GIVEN two stations
    _save_full_station("ME000001", stat_nm="a")
    _save_full_station("ME000002", stat_nm="b")

    # WHEN the list is requested with a parameter the API does not know
    body = _get(client, f"{URL}?bbox=1,2")

    # THEN it is answered as if the parameter were absent
    assert _ids(body) == ["ME000001", "ME000002"]
    assert body["count"] == 2


def test_no_stations_answers_200_with_count_zero_and_empty_results(client: Client) -> None:
    # GIVEN no station at all
    # WHEN the list is requested
    response = client.get(URL)

    # THEN the answer is 200 with count 0 and no rows
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["count"] == 0
    assert data["results"] == []


# --- query count ---


def test_request_with_rows_sends_six_queries(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN two stations with chargers, a period and aggregate rows today
    for stat_id, name in (("ME000001", "a"), ("ME000002", "b")):
        _save_full_station(stat_id, stat_nm=name, charger=False)
        _save_charger(stat_id, "01", speed=Charger.Speed.FAST, del_yn="N")
        _save_charger(stat_id, "02", speed=Charger.Speed.SLOW, del_yn="N")
        _save_row(stat_id, NOW_DOW, 0)
        _save_row(stat_id, NOW_DOW, 1)
    _save_period()

    # WHEN the list is requested
    with django_assert_num_queries(6):
        response = client.get(URL)

    # THEN the full response was built from six queries, not one per station
    assert response.status_code == 200
    assert len(response.json()["data"]["results"]) == 2


def test_invalid_input_sends_no_query(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested with an invalid page
    with django_assert_num_queries(0):
        response = client.get(f"{URL}?page=abc")

    # THEN the answer is 400 without touching the database
    assert response.status_code == 400


# --- errors ---


def test_non_numeric_page_answers_400_invalid_with_the_page_field(client: Client) -> None:
    # GIVEN a page that is not a number
    # WHEN the list is requested
    response = client.get(f"{URL}?page=abc")

    # THEN the answer is 400 with the invalid body naming page
    assert response.status_code == 400
    body = response.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == 400
    assert isinstance(body["message"], str)
    data = body["data"]
    assert set(data) == {"reason", "fields"}
    assert data["reason"] == "invalid"
    assert set(data["fields"]) == {"page"}
    messages = data["fields"]["page"]
    assert isinstance(messages, list)
    assert messages
    assert all(isinstance(message, str) for message in messages)


def test_three_invalid_parameters_give_three_fields_named_as_the_parameters(
    client: Client,
) -> None:
    # GIVEN three invalid parameters
    # WHEN the list is requested with them
    response = client.get(f"{URL}?page=abc&speed=zz&sigungu_code=11%0080")

    # THEN fields has one key per parameter, by its parameter name
    assert response.status_code == 400
    assert set(response.json()["data"]["fields"]) == {"page", "speed", "sigungu_code"}


def test_page_size_over_100_answers_400(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN a page size of 101 is requested
    response = client.get(f"{URL}?page_size=101")

    # THEN the answer is 400, not a page cut to 100
    assert response.status_code == 400
    assert set(response.json()["data"]["fields"]) == {"page_size"}


def test_sigungu_code_with_a_nul_character_answers_400_not_500(client: Client) -> None:
    # GIVEN a district code holding a NUL character, which Postgres cannot take as text
    # WHEN the list is requested
    response = client.get(f"{URL}?sigungu_code=11%0080")

    # THEN the answer is 400 invalid naming sigungu_code
    assert response.status_code == 400
    data = response.json()["data"]
    assert data["reason"] == "invalid"
    assert set(data["fields"]) == {"sigungu_code"}


def test_invalid_speed_message_does_not_echo_the_value(client: Client) -> None:
    # GIVEN a speed that is not a choice
    # WHEN the list is requested
    response = client.get(f"{URL}?speed=zz")

    # THEN the answer is 400 and the value appears nowhere in the body
    assert response.status_code == 400
    assert "zz" not in response.content.decode()


@pytest.mark.parametrize("value", ["1", "yes", "TRUE"])
def test_restricted_other_than_true_or_false_answers_400_invalid_with_a_message(
    client: Client, value: str
) -> None:
    # GIVEN a restricted value DRF's BooleanField would take but the API does not
    # WHEN the list is requested with it
    response = client.get(f"{URL}?restricted={value}")

    # THEN the answer is 400 invalid, and fields.restricted holds a message
    assert response.status_code == 400
    data = response.json()["data"]
    assert data["reason"] == "invalid"
    assert set(data["fields"]) == {"restricted"}
    messages = data["fields"]["restricted"]
    assert isinstance(messages, list)
    assert messages
    assert all(isinstance(message, str) and message for message in messages)


def test_q_of_51_characters_answers_400_invalid_with_a_message_in_fields_q(
    client: Client,
) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested with a q of 51 characters
    response = client.get(f"{URL}?q={'a' * 51}")

    # THEN the answer is 400 invalid, and fields.q holds a message
    assert response.status_code == 400
    data = response.json()["data"]
    assert data["reason"] == "invalid"
    assert set(data["fields"]) == {"q"}
    messages = data["fields"]["q"]
    assert isinstance(messages, list)
    assert messages
    assert all(isinstance(message, str) and message for message in messages)


@pytest.mark.parametrize("method", ["post", "put", "delete", "options"])
def test_methods_other_than_get_and_head_answer_405(client: Client, method: str) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is called with another method
    response = getattr(client, method)(URL)

    # THEN the answer is 405 method_not_allowed, allowing GET and HEAD
    assert response.status_code == 405
    assert response.json()["data"]["reason"] == "method_not_allowed"
    assert response["Allow"] == "GET, HEAD"


def test_head_answers_200(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested with HEAD
    response = client.head(URL)

    # THEN the answer is 200
    assert response.status_code == 200


def test_trailing_slash_answers_404_not_found(client: Client) -> None:
    # GIVEN a station
    _save_full_station()

    # WHEN the list is requested with a trailing slash
    response = client.get(f"{URL}/")

    # THEN the address is unknown: 404 not_found
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "not_found"


def test_detail_address_still_answers_with_the_station_detail(client: Client) -> None:
    # GIVEN a station
    _save_full_station("ME000001")

    # WHEN its detail address is requested
    body = _get(client, f"{URL}/ME000001")

    # THEN the detail of that station is given, not the list
    assert body["id"] == "ME000001"
    assert "chargers" in body
    assert "results" not in body


def test_station_without_chargers_is_not_listed_but_its_detail_answers_200(
    client: Client,
) -> None:
    # GIVEN a station with no chargers
    _save_full_station("ME000001", charger=False)

    # WHEN the list and the station's detail are requested
    listed = _get(client)
    response = client.get(f"{URL}/ME000001")

    # THEN the list leaves it out, and its detail still answers 200
    assert listed["results"] == []
    assert response.status_code == 200
    assert response.json()["data"]["id"] == "ME000001"
