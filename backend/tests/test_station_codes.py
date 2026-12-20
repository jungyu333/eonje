import pytest

from stations.codes import (
    DISTRICT_LABELS,
    StatusGroup,
    connector_label,
    district_label,
    facility_label,
    status_group,
    status_label,
    yes_no,
)

# design.md section 13. Code 2 is written there as "충전대기(사용가능)"; the parenthesis is read
# as a note on the code, not as part of its name.
STATUS_NAMES = [
    ("0", "알수없음"),
    ("1", "통신이상"),
    ("2", "충전대기"),
    ("3", "충전중"),
    ("4", "운영중지"),
    ("5", "점검중"),
    ("6", "예약중"),
    ("9", "상태미확인"),
]

FACILITY_NAMES = [
    ("A0", "공공"),
    ("B0", "주차"),
    ("C0", "휴게"),
    ("D0", "관광"),
    ("E0", "상업"),
    ("F0", "차량정비"),
    ("G0", "기타"),
    ("H0", "공동주택"),
    ("I0", "근린생활"),
    ("J0", "교육문화"),
]

UNKNOWN_STATUS_CODES = ["7", "", "abc"]


# --- Status ---


@pytest.mark.parametrize(("code", "name"), STATUS_NAMES)
def test_known_status_code_has_the_name_from_the_code_table(code: str, name: str) -> None:
    # GIVEN a status code listed in the code table
    # WHEN its label is looked up
    label = status_label(code)

    # THEN it is the table's name for that code
    assert label == name


@pytest.mark.parametrize(
    ("code", "group"),
    [
        ("2", StatusGroup.AVAILABLE),
        ("3", StatusGroup.OCCUPIED),
        ("6", StatusGroup.OCCUPIED),
        ("1", StatusGroup.ABNORMAL),
        ("4", StatusGroup.ABNORMAL),
        ("5", StatusGroup.ABNORMAL),
        ("9", StatusGroup.ABNORMAL),
        ("0", StatusGroup.UNKNOWN),
    ],
)
def test_known_status_code_falls_in_its_group(code: str, group: StatusGroup) -> None:
    # GIVEN a status code listed in the code table
    # WHEN its group is looked up
    result = status_group(code)

    # THEN it is the group the code table assigns to it
    assert result is group


@pytest.mark.parametrize("code", UNKNOWN_STATUS_CODES, ids=["7", "empty", "abc"])
def test_status_code_missing_from_the_table_has_no_label(code: str) -> None:
    # GIVEN a status code the table does not list
    # WHEN its label is looked up
    label = status_label(code)

    # THEN there is no label, and no error
    assert label is None


@pytest.mark.parametrize("code", UNKNOWN_STATUS_CODES, ids=["7", "empty", "abc"])
def test_status_code_missing_from_the_table_is_in_the_unknown_group(code: str) -> None:
    # GIVEN a status code the table does not list
    # WHEN its group is looked up
    result = status_group(code)

    # THEN it is unknown, and no error
    assert result is StatusGroup.UNKNOWN


def test_missing_status_code_has_no_label() -> None:
    # GIVEN a charger whose status code is None
    # WHEN its label is looked up
    label = status_label(None)

    # THEN there is no label
    assert label is None


def test_missing_status_code_is_in_the_unknown_group() -> None:
    # GIVEN a charger whose status code is None
    # WHEN its group is looked up
    result = status_group(None)

    # THEN it is unknown
    assert result is StatusGroup.UNKNOWN


def test_status_groups_are_the_four_strings_the_web_branches_on() -> None:
    # GIVEN the status groups the API serves
    # WHEN each group is compared with a plain string
    groups: dict[str, str] = {member.name: member for member in StatusGroup}

    # THEN there are exactly four, each equal to its served string
    assert groups == {
        "AVAILABLE": "available",
        "OCCUPIED": "occupied",
        "ABNORMAL": "abnormal",
        "UNKNOWN": "unknown",
    }


# --- Facility ---


@pytest.mark.parametrize(("code", "name"), FACILITY_NAMES)
def test_known_facility_code_has_the_name_from_the_code_table(code: str, name: str) -> None:
    # GIVEN a facility code listed in the code table
    # WHEN its label is looked up
    label = facility_label(code)

    # THEN it is the table's name for that code
    assert label == name


@pytest.mark.parametrize("code", ["Z0", "", "h0", "H003"], ids=["Z0", "empty", "h0", "H003"])
def test_facility_code_missing_from_the_table_has_no_label(code: str) -> None:
    # GIVEN a facility code the table does not list (a detail code such as H003 included)
    # WHEN its label is looked up
    label = facility_label(code)

    # THEN there is no label, and no error
    assert label is None


def test_missing_facility_code_has_no_label() -> None:
    # GIVEN a station whose facility code is None
    # WHEN its label is looked up
    label = facility_label(None)

    # THEN there is no label
    assert label is None


# --- District ---


@pytest.mark.parametrize(("code", "name"), [("11680", "강남구"), ("11140", "중구")])
def test_known_district_code_has_the_name_of_its_district(code: str, name: str) -> None:
    # GIVEN a district code listed in the table
    # WHEN its label is looked up
    label = district_label(code)

    # THEN it is the name of that district
    assert label == name


@pytest.mark.parametrize("code", ["41135", ""], ids=["outside-seoul", "empty"])
def test_district_code_missing_from_the_table_has_no_label(code: str) -> None:
    # GIVEN a district code the table does not list (outside Seoul, or empty)
    # WHEN its label is looked up
    label = district_label(code)

    # THEN there is no label, and no error
    assert label is None


def test_missing_district_code_has_no_label() -> None:
    # GIVEN a station whose district code is None
    # WHEN its label is looked up
    label = district_label(None)

    # THEN there is no label
    assert label is None


def test_district_table_holds_the_25_seoul_districts_with_distinct_names() -> None:
    # GIVEN the district table
    # WHEN its codes and names are counted
    names = list(DISTRICT_LABELS.values())

    # THEN there are 25 entries and no two share a name
    assert len(DISTRICT_LABELS) == 25
    assert len(set(names)) == len(names)


def test_every_district_code_is_five_digits_starting_with_seoul_prefix() -> None:
    # GIVEN the district table
    # WHEN its codes are checked against the Seoul sigungu code shape
    malformed = [
        code
        for code in DISTRICT_LABELS
        if not (len(code) == 5 and code.isascii() and code.isdigit() and code.startswith("11"))
    ]

    # THEN every code is a five-digit number starting with 11
    assert malformed == []


# --- Y/N ---


def test_upper_case_y_is_true() -> None:
    # GIVEN the value "Y"
    # WHEN it is translated
    result = yes_no("Y")

    # THEN it is True
    assert result is True


def test_upper_case_n_is_false() -> None:
    # GIVEN the value "N"
    # WHEN it is translated
    result = yes_no("N")

    # THEN it is False
    assert result is False


@pytest.mark.parametrize(
    "value", ["y", "", " Y", None], ids=["lower-y", "empty", "leading-space", "none"]
)
def test_any_value_other_than_y_or_n_is_none(value: str | None) -> None:
    # GIVEN a value that is neither exactly "Y" nor exactly "N"
    # WHEN it is translated
    result = yes_no(value)

    # THEN it is None (not known), not False
    assert result is None


# --- Connector ---


@pytest.mark.parametrize(
    "code", ["01", "06", "07", "99", "", None], ids=["01", "06", "07", "99", "empty", "none"]
)
def test_connector_code_has_no_label_for_any_code_or_none(code: str | None) -> None:
    # GIVEN a connector code (the connector table is not copied yet, design.md section 9)
    # WHEN its label is looked up
    label = connector_label(code)

    # THEN there is no label, and no error
    assert label is None
