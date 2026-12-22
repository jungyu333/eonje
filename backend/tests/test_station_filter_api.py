from dataclasses import dataclass
from typing import Any

import pytest
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from mart.models import Charger, Station

# GET /v1/districts and GET /v1/facilities answer the same way over two columns: every case runs on
# both addresses through the `endpoint` fixture.


@dataclass(frozen=True)
class Endpoint:
    url: str
    # The station column the rows are grouped by
    column: str
    # The /v1/stations parameter that filters by that column
    filter_param: str
    # Three known codes with their labels, in label (가나다) order, which is not code order
    named: tuple[tuple[str, str], ...]
    # A code missing from the label table
    unknown: str
    # A code suffix for the 404 case
    suffix: str


DISTRICTS = Endpoint(
    url="/v1/districts",
    column="zscode",
    filter_param="sigungu_code",
    named=(("11680", "강남구"), ("11110", "종로구"), ("11140", "중구")),
    unknown="99999",
    suffix="11680",
)
FACILITIES = Endpoint(
    url="/v1/facilities",
    column="kind",
    filter_param="facility",
    named=(("A0", "공공"), ("H0", "공동주택"), ("B0", "주차")),
    unknown="Z9",
    suffix="H0",
)

ROW_KEYS = {"code", "label", "station_count"}
COLUMN_NAMES = {"zscode", "kind", "stations"}

pytestmark = pytest.mark.django_db


@pytest.fixture(params=[DISTRICTS, FACILITIES], ids=["districts", "facilities"])
def endpoint(request: pytest.FixtureRequest) -> Endpoint:
    value: Endpoint = request.param
    return value


def _save_station(
    endpoint: Endpoint, stat_id: str, code: str | None, *, chargers: tuple[str | None, ...] = ("N",)
) -> None:
    # One charger per del_yn value given; an empty tuple saves a station without chargers
    Station(stat_id=stat_id, stat_nm=f"name-{stat_id}", **{endpoint.column: code}).save()
    for number, del_yn in enumerate(chargers, start=1):
        Charger(station_id=stat_id, charger_id=f"{number:02d}", del_yn=del_yn).save()


def _get(client: Client, url: str) -> dict[str, Any]:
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


def _save_mixed(endpoint: Endpoint) -> None:
    # Codes in code order, so that the stored order is not the expected one:
    # the unknown code first, then each named code with one more station than the previous
    _save_station(endpoint, "ME000090", endpoint.unknown)
    stat_number = 1
    for count, (code, _label) in enumerate(sorted(endpoint.named), start=1):
        for _ in range(count):
            _save_station(endpoint, f"ME{stat_number:06d}", code)
            stat_number += 1


# --- shape and names ---


def test_answer_is_in_the_envelope_with_code_200_and_message_ok(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN stations with chargers
    _save_mixed(endpoint)

    # WHEN the list of codes is requested
    response = client.get(endpoint.url)

    # THEN the top level holds code, message and data only
    body = response.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == response.status_code == 200
    assert body["message"] == "OK"


def test_answer_is_200_with_results_as_the_only_key_of_data(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN stations with chargers
    _save_mixed(endpoint)

    # WHEN the list of codes is requested
    response = client.get(endpoint.url)

    # THEN the answer is 200 and data holds results only
    assert response.status_code == 200
    assert set(response.json()["data"]) == {"results"}


def test_row_keys_are_code_label_and_station_count_without_column_names(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN stations with known and unknown codes
    _save_mixed(endpoint)

    # WHEN the list of codes is requested
    body = _get(client, endpoint.url)

    # THEN every row has exactly the three fields and no column name appears at any depth
    assert body["results"]
    assert all(set(row) == ROW_KEYS for row in body["results"])
    assert _all_keys(body) & COLUMN_NAMES == set()


# --- values ---


def test_code_is_the_station_column_and_label_is_its_name(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN two stations with the first named code
    code, label = endpoint.named[0]
    _save_station(endpoint, "ME000001", code)
    _save_station(endpoint, "ME000002", code)

    # WHEN the list of codes is requested
    body = _get(client, endpoint.url)

    # THEN one row gives the column value as code, its name as label, and two stations
    assert body["results"] == [{"code": code, "label": label, "station_count": 2}]


def test_unknown_code_has_a_null_label_and_comes_after_named_rows(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN a station with a code missing from the label table, saved before a named one
    _save_station(endpoint, "ME000001", endpoint.unknown)
    code, label = endpoint.named[-1]
    _save_station(endpoint, "ME000002", code)

    # WHEN the list of codes is requested
    body = _get(client, endpoint.url)

    # THEN the unknown code is given as received with a null label, after the named row
    assert body["results"] == [
        {"code": code, "label": label, "station_count": 1},
        {"code": endpoint.unknown, "label": None, "station_count": 1},
    ]


def test_rows_are_in_label_order(client: Client, endpoint: Endpoint) -> None:
    # GIVEN stations with three named codes whose code order differs from their label order
    _save_mixed(endpoint)

    # WHEN the list of codes is requested
    body = _get(client, endpoint.url)

    # THEN named rows are in 가나다 order of their labels, then the unknown code
    labels = [row["label"] for row in body["results"]]
    assert labels == [label for _code, label in endpoint.named] + [None]


def test_code_held_only_by_stations_without_chargers_is_left_out(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN one code on a station with a charger and another only on a station without chargers
    listed, _ = endpoint.named[0]
    hidden, _ = endpoint.named[1]
    _save_station(endpoint, "ME000001", listed)
    _save_station(endpoint, "ME000002", hidden, chargers=())

    # WHEN the list of codes is requested
    body = _get(client, endpoint.url)

    # THEN only the code of the station with a charger is given
    assert [row["code"] for row in body["results"]] == [listed]


def test_no_stations_answers_200_with_empty_results(client: Client, endpoint: Endpoint) -> None:
    # GIVEN no stations
    # WHEN the list of codes is requested
    response = client.get(endpoint.url)

    # THEN the answer is 200 with an empty results list
    assert response.status_code == 200
    assert response.json()["data"] == {"results": []}


def test_unknown_parameters_give_the_same_answer(client: Client, endpoint: Endpoint) -> None:
    # GIVEN stations with known and unknown codes
    _save_mixed(endpoint)

    # WHEN the list of codes is requested with and without parameters it does not read
    plain = _get(client, endpoint.url)
    with_params = _get(client, f"{endpoint.url}?x=1&page=9")

    # THEN both answers are the same
    assert with_params == plain


# --- query count ---


def test_request_sends_one_query(
    client: Client, endpoint: Endpoint, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    # GIVEN stations with several codes and several chargers each
    _save_mixed(endpoint)
    _save_station(endpoint, "ME000080", endpoint.named[0][0], chargers=("N", None, "Y"))

    # WHEN the list of codes is requested
    with django_assert_num_queries(1):
        response = client.get(endpoint.url)

    # THEN the rows were built from one query
    assert response.status_code == 200
    assert len(response.json()["data"]["results"]) == 4


# --- methods and addresses ---


@pytest.mark.parametrize("method", ["post", "put", "delete", "options"])
def test_methods_other_than_get_and_head_answer_405(
    client: Client, endpoint: Endpoint, method: str
) -> None:
    # GIVEN a station
    _save_station(endpoint, "ME000001", endpoint.named[0][0])

    # WHEN the address is called with another method
    response = getattr(client, method)(endpoint.url)

    # THEN the answer is 405 method_not_allowed, allowing GET and HEAD
    assert response.status_code == 405
    assert response.json()["data"]["reason"] == "method_not_allowed"
    assert response["Allow"] == "GET, HEAD"


def test_head_answers_200_without_a_body(client: Client, endpoint: Endpoint) -> None:
    # GIVEN a station
    _save_station(endpoint, "ME000001", endpoint.named[0][0])

    # WHEN the address is requested with HEAD
    response = client.head(endpoint.url)

    # THEN the answer is 200 with an empty body
    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.parametrize("tail", ["/", "/code"], ids=["trailing-slash", "code"])
def test_trailing_slash_or_code_suffix_answers_404_not_found(
    client: Client, endpoint: Endpoint, tail: str
) -> None:
    # GIVEN a station
    _save_station(endpoint, "ME000001", endpoint.named[0][0])
    url = endpoint.url + ("/" if tail == "/" else f"/{endpoint.suffix}")

    # WHEN the address is requested with a slash or a code after it
    response = client.get(url)

    # THEN the address is unknown: 404 not_found
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "not_found"


# --- agreement with the station list ---


def test_each_row_station_count_equals_the_station_list_count_for_its_code(
    client: Client, endpoint: Endpoint
) -> None:
    # GIVEN stations with named and unknown codes, plus stations the list leaves out:
    # one without chargers and one whose only charger is marked deleted
    _save_mixed(endpoint)
    code = endpoint.named[0][0]
    _save_station(endpoint, "ME000070", code, chargers=())
    _save_station(endpoint, "ME000071", code, chargers=("Y",))
    _save_station(endpoint, "ME000072", code, chargers=("Y", "N"))

    # WHEN the list of codes is requested
    rows = _get(client, endpoint.url)["results"]

    # THEN filtering the station list by each code counts the same stations as its row
    assert rows
    for row in rows:
        listed = _get(client, f"/v1/stations?{endpoint.filter_param}={row['code']}")
        assert listed["count"] == row["station_count"], row["code"]
