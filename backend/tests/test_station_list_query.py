import inspect
from typing import Any
from urllib.parse import urlencode

import pytest
from django.http import QueryDict
from rest_framework.exceptions import ValidationError

from mart.models import Charger
from stations.selectors import station_list
from stations.serializers import StationListQuerySerializer

DEFAULTS: dict[str, Any] = {
    "zscodes": [],
    "kinds": [],
    "speed": None,
    "restricted": None,
    "terms": [],
    "page": 1,
    "page_size": 20,
}


def _validated(query: str) -> dict[str, Any]:
    serializer = StationListQuerySerializer(data=QueryDict(query))
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def _errors(query: str) -> dict[str, Any]:
    serializer = StationListQuerySerializer(data=QueryDict(query))
    with pytest.raises(ValidationError) as excinfo:
        serializer.is_valid(raise_exception=True)
    detail = excinfo.value.detail
    assert isinstance(detail, dict)
    return {str(name): errors for name, errors in detail.items()}


# --- Defaults and names ---


def test_no_parameters_gives_the_defaults() -> None:
    # GIVEN an empty query string
    # WHEN it is validated
    data = _validated("")

    # THEN every value is its default
    assert data == DEFAULTS


def test_validated_keys_are_the_selector_argument_names() -> None:
    # GIVEN a query with every parameter set
    query = (
        "sigungu_code=11110&facility=H0&speed=fast&restricted=true&q=gangnam&page=2&page_size=50"
    )

    # WHEN it is validated
    data = _validated(query)

    # THEN the keys are station_list's argument names (all but now), not the parameter names
    assert set(data) == set(inspect.signature(station_list).parameters) - {"now"}
    assert "restricted" in data
    assert "terms" in data
    assert "sigungu_code" not in data
    assert "facility" not in data
    assert "q" not in data


def test_comma_separated_sigungu_codes_become_a_list() -> None:
    # GIVEN two district codes joined by a comma
    # WHEN the query is validated
    data = _validated("sigungu_code=11110,41135")

    # THEN zscodes holds both values in order
    assert data["zscodes"] == ["11110", "41135"]


def test_comma_separated_facility_codes_become_a_list() -> None:
    # GIVEN two facility codes joined by a comma
    # WHEN the query is validated
    data = _validated("facility=H0,A0")

    # THEN kinds holds both values in order
    assert data["kinds"] == ["H0", "A0"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("fast", Charger.Speed.FAST), ("slow", Charger.Speed.SLOW)],
)
def test_speed_is_read_as_the_charger_speed(value: str, expected: Charger.Speed) -> None:
    # GIVEN a lowercase speed value
    # WHEN the query is validated
    data = _validated(f"speed={value}")

    # THEN speed is the matching Charger.Speed
    assert data["speed"] == expected


def test_no_restricted_parameter_gives_none() -> None:
    # GIVEN a query without restricted
    # WHEN it is validated
    data = _validated("speed=fast")

    # THEN restricted is None, which does not filter
    assert data["restricted"] is None


@pytest.mark.parametrize(("value", "expected"), [("true", True), ("false", False)])
def test_restricted_true_and_false_are_read_as_booleans(value: str, expected: bool) -> None:
    # GIVEN restricted as the word true or false
    # WHEN the query is validated
    data = _validated(f"restricted={value}")

    # THEN restricted is the matching bool
    assert data["restricted"] is expected


def test_empty_restricted_gives_none() -> None:
    # GIVEN restricted present with an empty value
    # WHEN the query is validated
    data = _validated("restricted=")

    # THEN restricted is None, the same as not giving it
    assert data["restricted"] is None


def test_page_and_page_size_are_integers() -> None:
    # GIVEN page and page_size as digits
    # WHEN the query is validated
    data = _validated("page=2&page_size=50")

    # THEN both are integers
    assert data["page"] == 2
    assert data["page_size"] == 50
    assert isinstance(data["page"], int)
    assert isinstance(data["page_size"], int)


@pytest.mark.parametrize("page_size", [1, 100])
def test_page_size_at_either_bound_is_accepted(page_size: int) -> None:
    # GIVEN a page_size at the lower or upper bound
    # WHEN the query is validated
    data = _validated(f"page_size={page_size}")

    # THEN it is kept as given
    assert data["page_size"] == page_size


# --- Empty, repeated and unknown values ---


def test_all_parameters_empty_gives_the_defaults() -> None:
    # GIVEN every parameter present with an empty value
    query = "sigungu_code=&facility=&speed=&restricted=&q=&page=&page_size="

    # WHEN it is validated
    data = _validated(query)

    # THEN the result is the same as with no parameters
    assert data == DEFAULTS


def test_repeated_parameter_reads_only_the_last_value() -> None:
    # GIVEN sigungu_code given twice
    # WHEN the query is validated
    data = _validated("sigungu_code=11110&sigungu_code=41135")

    # THEN only the last value is read
    assert data["zscodes"] == ["41135"]


def test_surrounding_spaces_and_empty_pieces_are_dropped() -> None:
    # GIVEN values with spaces around them and empty pieces between commas
    query = urlencode({"sigungu_code": " a ,, b ,", "facility": "a,,b,"})

    # WHEN it is validated
    data = _validated(query)

    # THEN only the trimmed, non-empty values remain
    assert data["zscodes"] == ["a", "b"]
    assert data["kinds"] == ["a", "b"]


def test_only_a_comma_gives_an_empty_list() -> None:
    # GIVEN sigungu_code made of a single comma
    # WHEN the query is validated
    data = _validated("sigungu_code=,")

    # THEN zscodes is empty
    assert data["zscodes"] == []


def test_unknown_parameters_are_ignored() -> None:
    # GIVEN parameters the serializer does not define
    query = "bbox=126,37,127,38&sort=name"

    # WHEN it is validated
    data = _validated(query)

    # THEN no error is raised and they are not in the result
    assert data == DEFAULTS


def test_unknown_facility_code_is_kept() -> None:
    # GIVEN a facility code that is not in the code table
    # WHEN the query is validated
    data = _validated("facility=ZZ")

    # THEN it passes through unchanged
    assert data["kinds"] == ["ZZ"]


def test_fifty_values_are_accepted() -> None:
    # GIVEN fifty comma-separated values
    values = [f"{i:05d}" for i in range(50)]

    # WHEN the query is validated
    data = _validated(f"sigungu_code={','.join(values)}")

    # THEN all fifty are kept
    assert data["zscodes"] == values


# --- Search terms (q) ---


@pytest.mark.parametrize(
    "query",
    ["", "q=", urlencode({"q": "   "})],
    ids=["absent", "empty", "spaces-only"],
)
def test_absent_empty_or_blank_q_gives_no_terms(query: str) -> None:
    # GIVEN no q, an empty q, or a q made only of spaces
    # WHEN the query is validated
    data = _validated(query)

    # THEN terms is an empty list, which does not search
    assert data["terms"] == []


@pytest.mark.parametrize(
    "q",
    ["강남 이마트", "강남    이마트", "  강남 이마트  "],
    ids=["one-space", "many-spaces", "surrounding-spaces"],
)
def test_q_is_split_into_its_words(q: str) -> None:
    # GIVEN two words separated by one or more spaces, with or without spaces around them
    # WHEN the query is validated
    data = _validated(urlencode({"q": q}))

    # THEN terms holds the two words in order, without empty pieces
    assert data["terms"] == ["강남", "이마트"]


def test_q_of_fifty_characters_is_accepted() -> None:
    # GIVEN a q of fifty characters
    q = "가" * 50

    # WHEN the query is validated
    data = _validated(urlencode({"q": q}))

    # THEN it is kept as one word
    assert data["terms"] == [q]


def test_q_of_fifty_one_characters_is_an_error_of_q() -> None:
    # GIVEN a q of fifty-one characters
    # WHEN the query is validated
    errors = _errors(urlencode({"q": "가" * 51}))

    # THEN the error is keyed by q
    assert set(errors) == {"q"}


def test_q_length_is_measured_without_the_surrounding_spaces() -> None:
    # GIVEN fifty characters with spaces around them, fifty-four in all
    q = "  " + "가" * 50 + "  "

    # WHEN the query is validated
    data = _validated(urlencode({"q": q}))

    # THEN it is accepted, as the fifty characters without the spaces
    assert data["terms"] == ["가" * 50]


def test_q_with_a_nul_character_is_an_error_of_q() -> None:
    # GIVEN a q containing a NUL character
    query = urlencode({"q": "강남\x00이마트"})

    # WHEN the query is validated
    errors = _errors(query)

    # THEN the error is keyed by q
    assert set(errors) == {"q"}


# --- Invalid values ---


@pytest.mark.parametrize("page", ["0", "-1", "abc", "1.5"])
def test_invalid_page_is_an_error_of_page(page: str) -> None:
    # GIVEN a page that is not a positive integer
    # WHEN the query is validated
    errors = _errors(urlencode({"page": page}))

    # THEN the error is keyed by page
    assert set(errors) == {"page"}


@pytest.mark.parametrize("page_size", ["0", "101", "abc"])
def test_invalid_page_size_is_an_error_of_page_size(page_size: str) -> None:
    # GIVEN a page_size outside 1..100 or not an integer
    # WHEN the query is validated
    errors = _errors(urlencode({"page_size": page_size}))

    # THEN the error is keyed by page_size
    assert set(errors) == {"page_size"}


@pytest.mark.parametrize("speed", ["FAST", "fast,slow", "turbo"])
def test_invalid_speed_is_an_error_of_speed(speed: str) -> None:
    # GIVEN a speed that is not exactly fast or slow
    # WHEN the query is validated
    errors = _errors(urlencode({"speed": speed}))

    # THEN the error is keyed by speed
    assert set(errors) == {"speed"}


def test_speed_error_does_not_echo_the_received_value() -> None:
    # GIVEN an unknown speed value
    received = "turbo_xyz"

    # WHEN the query is validated
    errors = _errors(f"speed={received}")

    # THEN the error message does not contain the value
    messages = [str(message) for message in errors["speed"]]
    assert messages
    assert all(received not in message for message in messages)


@pytest.mark.parametrize("restricted", ["1", "yes", "TRUE"])
def test_restricted_other_than_true_or_false_is_an_error_with_a_fixed_message(
    restricted: str,
) -> None:
    # GIVEN a restricted value DRF's BooleanField would take but the API does not
    # WHEN the query is validated
    errors = _errors(urlencode({"restricted": restricted}))

    # THEN the error is keyed by restricted and says which values are allowed
    assert set(errors) == {"restricted"}
    assert [str(message) for message in errors["restricted"]] == ["Must be one of: true, false."]


@pytest.mark.parametrize("name", ["sigungu_code", "facility"])
def test_fifty_one_values_is_an_error_of_that_parameter(name: str) -> None:
    # GIVEN fifty-one comma-separated values
    values = ",".join(f"v{i}" for i in range(51))

    # WHEN the query is validated
    errors = _errors(f"{name}={values}")

    # THEN the error is keyed by that parameter
    assert set(errors) == {name}


@pytest.mark.parametrize("name", ["sigungu_code", "facility"])
def test_nul_character_is_an_error_of_that_parameter(name: str) -> None:
    # GIVEN a value containing a NUL character
    query = urlencode({name: "11\x00110"})

    # WHEN the query is validated
    errors = _errors(query)

    # THEN the error is keyed by that parameter
    assert set(errors) == {name}


def test_three_invalid_parameters_give_three_error_keys() -> None:
    # GIVEN three parameters with invalid values
    query = "page=0&page_size=101&speed=FAST"

    # WHEN it is validated
    errors = _errors(query)

    # THEN there is one error key per invalid parameter
    assert set(errors) == {"page", "page_size", "speed"}


def test_list_errors_are_keyed_by_parameter_names() -> None:
    # GIVEN invalid sigungu_code and facility values
    too_many = ",".join(f"v{i}" for i in range(51))
    query = urlencode({"sigungu_code": too_many, "facility": too_many})

    # WHEN it is validated
    errors = _errors(query)

    # THEN the keys are the parameter names, not the selector argument names
    assert set(errors) == {"sigungu_code", "facility"}
    assert "zscodes" not in errors
    assert "kinds" not in errors
