"""Spark tests for eonje.transform.text.clean_station_name: a station name as the dimension
stores it -> the name mart.station shows.

Expected values follow docs/design.md section 6 ("충전소 이름의 정리"): leading underscores, then
one leading mark of a known shape, are removed; the other underscores become spaces; runs of
spaces become one. Most names are examples from that section or have the same shape; the ones
made up for an edge of the rule say so.
"""

from __future__ import annotations

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from eonje.transform.text import clean_station_name


def _clean(spark: SparkSession, name: str | None) -> str | None:
    """The cleaned name of a one-row table with this name."""
    df = spark.createDataFrame([(name,)], "name STRING")
    [row] = df.select(clean_station_name(F.col("name")).alias("cleaned")).collect()
    cleaned: str | None = row["cleaned"]
    return cleaned


MARKED_NAMES = [
    pytest.param("_94빌딩", "94빌딩", id="underscore"),
    pytest.param("__이름", "이름", id="two_underscores_made_up"),
    pytest.param("(23년) 금천구청", "금천구청", id="year_and_space"),
    pytest.param("(출입제한)대한항공 P1주차장", "대한항공 P1주차장", id="restricted"),
    pytest.param("(임시중단 8/9까지) 강남차병원", "강남차병원", id="suspended_until_a_date"),
    pytest.param("(임시중단) 이름", "이름", id="suspended_without_a_date_made_up"),
]


@pytest.mark.parametrize(("name", "expected"), MARKED_NAMES)
def test_leading_mark_of_the_operator_is_removed(
    spark: SparkSession, name: str, expected: str
) -> None:
    # GIVEN a name that starts with a mark the operator keeps for itself
    # WHEN it is cleaned
    # THEN it starts with the name of the place
    assert _clean(spark, name) == expected


COMPANY_MARKS = [
    pytest.param("(주)우리은행 홍제동지점", id="stock_company"),
    pytest.param("㈜문화방송방송센터", id="stock_company_as_one_character"),
    pytest.param("(사) 경찰공제회 마포", id="association_and_space"),
    pytest.param("(학) 경향학원(SPB)", id="school_foundation"),
]


@pytest.mark.parametrize("name", COMPANY_MARKS)
def test_leading_company_mark_stays(spark: SparkSession, name: str) -> None:
    # GIVEN a name that starts with the legal form of its owner
    # WHEN it is cleaned
    # THEN nothing is removed: without the mark it would be the name of another place
    assert _clean(spark, name) == name


LATER_PARENTHESES = [
    pytest.param(
        "(22년) 은평공영차고지(버스전용)", "은평공영차고지(버스전용)", id="after_a_removed_mark"
    ),
    pytest.param("농협생명빌딩(동관)", "농협생명빌딩(동관)", id="at_the_end"),
    pytest.param("대한항공(출입제한)", "대한항공(출입제한)", id="text_of_a_mark_made_up"),
]


@pytest.mark.parametrize(("name", "expected"), LATER_PARENTHESES)
def test_parentheses_after_the_name_stay(spark: SparkSession, name: str, expected: str) -> None:
    # GIVEN a name with parentheses that are not at its start
    # WHEN it is cleaned
    # THEN they stay, even when a mark with the same text is removed at the start
    assert _clean(spark, name) == expected


LOOKALIKES = [
    pytest.param("(2023년) 이름", id="year_of_four_digits"),
    pytest.param("(출입제한구역) 이름", id="longer_word"),
    # Cut at the first closing parenthesis, half of the mark would be left in the name
    pytest.param("(임시중단 8/9(월)까지) 이름", id="parentheses_inside_the_mark"),
]


@pytest.mark.parametrize("name", LOOKALIKES)
def test_leading_parentheses_that_only_contain_a_mark_stay(spark: SparkSession, name: str) -> None:
    # GIVEN a made-up name whose first parentheses hold more than the text of a mark
    # WHEN it is cleaned
    # THEN nothing is removed: only the known shapes are marks
    assert _clean(spark, name) == name


def test_only_one_leading_mark_is_removed(spark: SparkSession) -> None:
    # GIVEN a made-up name with two marks in a row
    # WHEN it is cleaned
    # THEN the second one is left
    assert _clean(spark, "(23년)(출입제한)이름") == "(출입제한)이름"


INNER_UNDERSCORES = [
    pytest.param("강남구_대치4동주민센터", "강남구 대치4동주민센터", id="inner_only"),
    pytest.param("_광화문 D타워_급속충전소", "광화문 D타워 급속충전소", id="leading_and_inner"),
    pytest.param(
        "(23년) 홍제교통_백련사(버스전용)", "홍제교통 백련사(버스전용)", id="after_a_removed_mark"
    ),
]


@pytest.mark.parametrize(("name", "expected"), INNER_UNDERSCORES)
def test_inner_underscore_becomes_a_space(spark: SparkSession, name: str, expected: str) -> None:
    # GIVEN a name whose parts are joined by an underscore
    # WHEN it is cleaned
    # THEN the parts are kept apart by a space
    assert _clean(spark, name) == expected


RUNS_OF_SPACES = [
    pytest.param("태창네스트힐  아파트", "태창네스트힐 아파트", id="two_spaces"),
    pytest.param("가\u3000나", "가 나", id="full_width_space_made_up"),
]


@pytest.mark.parametrize(("name", "expected"), RUNS_OF_SPACES)
def test_run_of_spaces_becomes_one_space(spark: SparkSession, name: str, expected: str) -> None:
    # GIVEN a name with more, or wider, space between its parts than one plain space
    # WHEN it is cleaned
    # THEN one plain space is left
    assert _clean(spark, name) == expected


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("서울시청", id="one_word"),
        pytest.param("KT&G 남대문타워", id="ampersand_and_space"),
        pytest.param("T타워-중구", id="hyphen"),
    ],
)
def test_name_with_nothing_to_clean_is_unchanged(spark: SparkSession, name: str) -> None:
    # GIVEN a name without a mark, an underscore or a run of spaces
    # WHEN it is cleaned
    # THEN it comes back as it was
    assert _clean(spark, name) == name


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("_", id="underscore"),
        pytest.param("(23년)", id="year"),
        pytest.param("_ _", id="underscores_and_space"),
    ],
)
def test_name_that_is_only_marks_comes_back_as_it_was(spark: SparkSession, name: str) -> None:
    # GIVEN a made-up name with nothing in it but what is removed
    # WHEN it is cleaned
    # THEN the original comes back: a station is never left with an empty name
    assert _clean(spark, name) == name


def test_null_name_stays_null(spark: SparkSession) -> None:
    # GIVEN a station whose name is not known
    # WHEN it is cleaned
    # THEN it is still not known, and not an empty text
    assert _clean(spark, None) is None
