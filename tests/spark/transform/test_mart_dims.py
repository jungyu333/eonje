"""Spark tests for eonje.transform.mart_dims: the current versions of core.dim_station /
core.dim_charger -> the rows copy-dims writes to mart.station / mart.charger, and the fast/slow
split (charger_speed) that mart.charger and the per-speed station aggregate share.

Inputs are dimension rows built from the real getChargerInfo page in tests/fixtures/evcharger,
with the Iceberg columns of DIM_STATION / DIM_CHARGER: attributes as the dimension stores them
(blank -> NULL, numbers typed) plus the SCD2 columns. All ten real chargers are in Seoul
(zcode "11") with an output of 50 kW.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION, IcebergTable
from eonje.transform.mart_dims import (
    CHARGER_COLUMNS,
    STATION_COLUMNS,
    charger_speed,
    mart_chargers,
    mart_stations,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"

KST = timezone(timedelta(hours=9))
FIRST_LOAD = datetime(2026, 11, 9, 18, 11, tzinfo=UTC)
CHANGED_AT = FIRST_LOAD + timedelta(days=1)
OPEN_END = datetime(9999, 12, 31, tzinfo=KST)

SEOUL, BUSAN = "11", "26"
SERVED = [SEOUL]
FAST_MIN_KW = 40  # EONJE_FAST_CHARGER_MIN_KW default (design.md section 6, "copy-dims")

Item = Mapping[str, str]
Row = dict[str, Any]

# Attribute column of the dimension -> getChargerInfo field.
STATION_API = {
    "stat_id": "statId",
    "stat_nm": "statNm",
    "addr": "addr",
    "addr_detail": "addrDetail",
    "location": "location",
    "lat": "lat",
    "lng": "lng",
    "use_time": "useTime",
    "busi_id": "busiId",
    "bnm": "bnm",
    "busi_nm": "busiNm",
    "busi_call": "busiCall",
    "zcode": "zcode",
    "zscode": "zscode",
    "kind": "kind",
    "kind_detail": "kindDetail",
    "parking_free": "parkingFree",
    "note": "note",
    "limit_yn": "limitYn",
    "limit_detail": "limitDetail",
    "traffic_yn": "trafficYn",
}
CHARGER_API = {
    "stat_id": "statId",
    "charger_id": "chgerId",
    "chger_type": "chgerType",
    "output_kw": "output",
    "method": "method",
    "power_type": "powerType",
    "maker": "maker",
    "install_year": "year",
    "floor_type": "floorType",
    "floor_num": "floorNum",
    "del_yn": "delYn",
    "del_detail": "delDetail",
}

# Columns the dimensions have and the mart tables must not (design.md section 6).
SCD2 = ("valid_from", "valid_to", "is_current", "row_hash", "source_run_key")
STATION_DIM_ONLY = ("bnm", "traffic_yn", *SCD2)
CHARGER_DIM_ONLY = ("power_type", "maker", "install_year", "del_detail", *SCD2)


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_info_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


def _first_per_station(items: Sequence[Item]) -> list[Item]:
    first: dict[str, Item] = {}
    for item in items:
        first.setdefault(item["statId"], item)
    return list(first.values())


# 10 real chargers, 8 stations: ME178009 has chargers 01 and 02, ME181150 has 12 and 13.
INFO_ITEMS = _load_items()
STATION_ITEMS = _first_per_station(INFO_ITEMS)
# Real one-charger stations, so each item is one station and one charger.
A, B = INFO_ITEMS[0], INFO_ITEMS[1]


def _stored(value: str, column_type: str) -> Any:
    """A raw API string as the dimension stores it: blank -> NULL, numbers typed."""
    text = value.strip()
    if not text:
        return None
    if column_type == "INT":
        return int(text)
    if column_type == "DOUBLE":
        return float(text)
    return text


def _dim_row(
    table: IcebergTable,
    api: Mapping[str, str],
    item: Item,
    current: bool,
    overrides: Mapping[str, Any],
) -> Row:
    """One SCD2 version of the item in `table`. row_hash and source_run_key are not read by
    the functions under test; any value of the stored type does."""
    row: Row = {c.name: _stored(item[api[c.name]], c.type) for c in table.columns if c.name in api}
    row.update(
        valid_from=CHANGED_AT if current else FIRST_LOAD,
        valid_to=OPEN_END if current else CHANGED_AT,
        is_current=current,
        row_hash="hash of the current version" if current else "hash of a closed version",
        source_run_key="run that made this version",
    )
    assert set(overrides) <= set(row), overrides
    row.update(overrides)
    return row


def _station(item: Item, *, current: bool = True, **overrides: Any) -> Row:
    """The dim_station version of the item's station (the current one unless current=False)."""
    return _dim_row(DIM_STATION, STATION_API, item, current, overrides)


def _charger(item: Item, *, current: bool = True, **overrides: Any) -> Row:
    """The dim_charger version of the item's charger (the current one unless current=False)."""
    return _dim_row(DIM_CHARGER, CHARGER_API, item, current, overrides)


def _table(spark: SparkSession, table: IcebergTable, rows: Sequence[Row]) -> DataFrame:
    """Rows as the dim table reads: its Iceberg columns, with their types, in table order."""
    ddl = ", ".join(f"`{c.name}` {c.type}" for c in table.columns)
    data = [tuple(row[c.name] for c in table.columns) for row in rows]
    return spark.createDataFrame(data, ddl)


def _dim_stations(spark: SparkSession, *rows: Row) -> DataFrame:
    return _table(spark, DIM_STATION, rows)


def _dim_chargers(spark: SparkSession, *rows: Row) -> DataFrame:
    return _table(spark, DIM_CHARGER, rows)


def _copy_chargers(
    spark: SparkSession,
    stations: Sequence[Row],
    chargers: Sequence[Row],
    *,
    fast_min_kw: int = FAST_MIN_KW,
) -> DataFrame:
    """mart_chargers over the stations mart_stations keeps for Seoul, as copy-dims chains them."""
    served = mart_stations(_dim_stations(spark, *stations), zcodes=SERVED)
    return mart_chargers(_dim_chargers(spark, *chargers), served, fast_min_kw=fast_min_kw)


def _mart_station(version: Row) -> Row:
    """The mart.station row a dim_station version should give when its name has nothing to clean
    (the names of the real stations here do not): its columns copied unchanged."""
    return {c: version[c] for c in STATION_COLUMNS}


def _mart_charger(version: Row, speed: str | None) -> Row:
    """The mart.charger row a dim_charger version should give: its columns copied unchanged,
    plus speed."""
    return {**{c: version[c] for c in CHARGER_COLUMNS if c != "speed"}, "speed": speed}


def _order(row: Mapping[str, Any]) -> tuple[str, str]:
    return (row["stat_id"], row.get("charger_id") or "")


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows as dicts in a fixed order, so comparisons ignore Spark's output order."""
    return sorted((r.asDict() for r in df.collect()), key=_order)


def _only(df: DataFrame) -> Row:
    rows = _rows(df)
    assert len(rows) == 1, rows
    return rows[0]


def _stat_ids(df: DataFrame) -> list[str]:
    return [r["stat_id"] for r in _rows(df)]


def _charger_keys(df: DataFrame) -> list[tuple[str, str]]:
    return [(r["stat_id"], r["charger_id"]) for r in _rows(df)]


# --- mart_stations ----------------------------------------------------------


def test_current_station_in_a_served_region_is_copied_with_its_values_unchanged(
    spark: SparkSession,
) -> None:
    # GIVEN the current versions of the eight real stations, all in Seoul
    current = [_station(item) for item in STATION_ITEMS]
    assert {r["zcode"] for r in current} == {SEOUL}

    # WHEN they are turned into mart rows for Seoul
    out = mart_stations(_dim_stations(spark, *current), zcodes=[SEOUL])

    # THEN every station is kept, each with the dimension's values
    assert _rows(out) == sorted((_mart_station(r) for r in current), key=_order)


def test_station_name_is_cleaned(spark: SparkSession) -> None:
    # GIVEN the current version of a station whose operator puts an underscore before the name
    dim = _dim_stations(spark, _station(A, stat_nm="_더피나클강남"))

    # WHEN it is turned into a mart row
    row = _only(mart_stations(dim, zcodes=SERVED))

    # THEN the mart has the name without it (the other shapes are in test_text.py)
    assert row["stat_nm"] == "더피나클강남"


def test_only_the_name_of_a_station_is_cleaned(spark: SparkSession) -> None:
    # GIVEN a station with underscores in its name and, made up, in its address
    version = _station(A, stat_nm="_더피나클강남", addr="_서울특별시 강남구_1")

    # WHEN it is turned into a mart row
    row = _only(mart_stations(_dim_stations(spark, version), zcodes=SERVED))

    # THEN every column but the name has the dimension's value, the address included
    assert row == {**_mart_station(version), "stat_nm": "더피나클강남"}


def test_station_with_only_a_closed_version_is_not_copied(spark: SparkSession) -> None:
    # GIVEN station A's current version and station B's only version, which is closed
    dim = _dim_stations(spark, _station(A), _station(B, current=False))

    # WHEN they are turned into mart rows for Seoul
    out = mart_stations(dim, zcodes=SERVED)

    # THEN only A is copied
    assert _stat_ids(out) == [A["statId"]]


def test_station_with_a_closed_and_a_current_version_is_copied_once_from_the_current_one(
    spark: SparkSession,
) -> None:
    # GIVEN station A's closed version under an old name, and its current version
    closed = _station(A, current=False, stat_nm="old name")
    current = _station(A)

    # WHEN they are turned into mart rows for Seoul
    out = mart_stations(_dim_stations(spark, closed, current), zcodes=SERVED)

    # THEN there is one row for A, with the current version's values
    assert _rows(out) == [_mart_station(current)]


@pytest.mark.parametrize(
    "zcode", [pytest.param(BUSAN, id="other_region"), pytest.param(None, id="null_zcode")]
)
def test_station_outside_the_served_regions_or_without_a_zcode_is_not_copied(
    spark: SparkSession, zcode: str | None
) -> None:
    # GIVEN the current versions of station A in Seoul and station B in Busan or with no zcode
    dim = _dim_stations(spark, _station(A), _station(B, zcode=zcode))

    # WHEN they are turned into mart rows for Seoul only
    out = mart_stations(dim, zcodes=[SEOUL])

    # THEN only A is copied
    assert _stat_ids(out) == [A["statId"]]


def test_stations_of_every_served_region_are_copied(spark: SparkSession) -> None:
    # GIVEN the current versions of station A in Seoul and station B in Busan
    dim = _dim_stations(spark, _station(A), _station(B, zcode=BUSAN))

    # WHEN they are turned into mart rows for Seoul and Busan
    out = mart_stations(dim, zcodes=[SEOUL, BUSAN])

    # THEN both are copied
    assert _stat_ids(out) == sorted([A["statId"], B["statId"]])


def test_station_columns_are_the_mart_columns_in_order_without_dimension_only_columns(
    spark: SparkSession,
) -> None:
    # GIVEN the current versions of the real stations, with every dim_station column
    dim = _dim_stations(spark, *(_station(item) for item in STATION_ITEMS))
    assert set(STATION_DIM_ONLY) <= set(dim.columns)

    # WHEN they are turned into mart rows
    out = mart_stations(dim, zcodes=SERVED)

    # THEN the columns are STATION_COLUMNS in order, and none of the dimension-only columns
    assert out.columns == list(STATION_COLUMNS)
    assert not set(STATION_DIM_ONLY) & set(out.columns)


def test_empty_region_list_raises_instead_of_copying_every_station(spark: SparkSession) -> None:
    # GIVEN the current versions of the real stations
    dim = _dim_stations(spark, *(_station(item) for item in STATION_ITEMS))

    # WHEN mart rows are asked for with no region
    # THEN it fails (an empty list read as "the whole country" would copy every station)
    with pytest.raises(ValueError):
        mart_stations(dim, zcodes=[])


# --- mart_chargers ----------------------------------------------------------


def test_current_charger_of_a_copied_station_is_copied_with_its_values_unchanged(
    spark: SparkSession,
) -> None:
    # GIVEN the current versions of the eight real Seoul stations and their ten chargers, 50 kW each
    stations = [_station(item) for item in STATION_ITEMS]
    chargers = [_charger(item) for item in INFO_ITEMS]
    assert {r["output_kw"] for r in chargers} == {50}

    # WHEN the chargers are turned into mart rows over the stations copied for Seoul
    out = _copy_chargers(spark, stations, chargers)

    # THEN every charger is kept with the dimension's values, and is fast (50 kW >= 40 kW)
    assert _rows(out) == sorted((_mart_charger(r, "fast") for r in chargers), key=_order)


NOT_COPIED_STATIONS = [
    pytest.param({"zcode": BUSAN}, id="station_in_another_region"),
    pytest.param({"current": False}, id="closed_station"),
]


@pytest.mark.parametrize("station_b", NOT_COPIED_STATIONS)
def test_charger_whose_station_is_not_copied_is_not_copied(
    spark: SparkSession, station_b: dict[str, Any]
) -> None:
    # GIVEN the current chargers of stations A and B, where A is copied for Seoul and B is in
    # Busan or has only a closed version
    stations = [_station(A), _station(B, **station_b)]
    chargers = [_charger(A), _charger(B)]

    # WHEN the chargers are turned into mart rows
    out = _copy_chargers(spark, stations, chargers)

    # THEN only A's charger is copied
    assert _charger_keys(out) == [(A["statId"], A["chgerId"])]


def test_closed_charger_versions_are_not_copied(spark: SparkSession) -> None:
    # GIVEN copied stations A and B; charger A with a closed 7 kW version and its current version,
    # charger B with only a closed version
    current = _charger(A)
    chargers = [_charger(A, current=False, output_kw=7), current, _charger(B, current=False)]

    # WHEN the chargers are turned into mart rows
    out = _copy_chargers(spark, [_station(A), _station(B)], chargers)

    # THEN the only row is A's current version
    assert _rows(out) == [_mart_charger(current, "fast")]


SPEEDS_FROM_40_KW = [
    pytest.param(40, "fast", id="40kw_fast"),
    pytest.param(39, "slow", id="39kw_slow"),
    pytest.param(100, "fast", id="100kw_fast"),
    pytest.param(7, "slow", id="7kw_slow"),
]


@pytest.mark.parametrize(("output_kw", "speed"), SPEEDS_FROM_40_KW)
def test_speed_is_fast_from_40_kw_and_slow_below_it(
    spark: SparkSession, output_kw: int, speed: str
) -> None:
    # GIVEN copied station A and its current charger with the given output
    chargers = [_charger(A, output_kw=output_kw)]

    # WHEN the charger is turned into a mart row with the fast threshold at 40 kW
    row = _only(_copy_chargers(spark, [_station(A)], chargers, fast_min_kw=40))

    # THEN its speed follows the threshold
    assert row["speed"] == speed


def test_charger_with_unknown_output_is_copied_with_a_null_speed(spark: SparkSession) -> None:
    # GIVEN copied station A and its current charger with no output
    chargers = [_charger(A, output_kw=None)]

    # WHEN the charger is turned into a mart row
    row = _only(_copy_chargers(spark, [_station(A)], chargers))

    # THEN it is kept, with output and speed both null
    assert (row["output_kw"], row["speed"]) == (None, None)


def test_speed_threshold_is_fast_min_kw(spark: SparkSession) -> None:
    # GIVEN copied station A and its current 40 kW charger
    chargers = [_charger(A, output_kw=40)]

    # WHEN the charger is turned into a mart row with the fast threshold at 50 kW
    row = _only(_copy_chargers(spark, [_station(A)], chargers, fast_min_kw=50))

    # THEN it is slow
    assert row["speed"] == "slow"


def test_charger_marked_deleted_is_still_copied(spark: SparkSession) -> None:
    # GIVEN copied station A and its current charger marked deleted (del_yn Y)
    deleted = _charger(A, del_yn="Y")

    # WHEN the charger is turned into a mart row
    out = _copy_chargers(spark, [_station(A)], [deleted])

    # THEN it is copied as it is, del_yn included
    assert _rows(out) == [_mart_charger(deleted, "fast")]


def test_charger_columns_are_the_mart_columns_in_order_without_dimension_only_columns(
    spark: SparkSession,
) -> None:
    # GIVEN the current versions of the real stations and chargers, with every dim_charger column
    stations = _dim_stations(spark, *(_station(item) for item in STATION_ITEMS))
    chargers = _dim_chargers(spark, *(_charger(item) for item in INFO_ITEMS))
    assert set(CHARGER_DIM_ONLY) <= set(chargers.columns)

    # WHEN the chargers are turned into mart rows
    served = mart_stations(stations, zcodes=SERVED)
    out = mart_chargers(chargers, served, fast_min_kw=FAST_MIN_KW)

    # THEN the columns are CHARGER_COLUMNS in order, and none of the dimension-only columns
    assert out.columns == list(CHARGER_COLUMNS)
    assert not set(CHARGER_DIM_ONLY) & set(out.columns)


# --- charger_speed ----------------------------------------------------------

SPEEDS_AROUND_THE_THRESHOLD = [
    pytest.param(FAST_MIN_KW, "fast", id="at_threshold_fast"),
    pytest.param(FAST_MIN_KW - 1, "slow", id="just_below_slow"),
    pytest.param(None, None, id="unknown_output_null"),
]


@pytest.mark.parametrize(("output_kw", "speed"), SPEEDS_AROUND_THE_THRESHOLD)
def test_charger_speed_is_fast_at_the_threshold_slow_just_below_it_and_null_without_output(
    spark: SparkSession, output_kw: int | None, speed: str | None
) -> None:
    # GIVEN one output in an INT column, as dim_charger stores output_kw
    outputs = spark.createDataFrame([(output_kw,)], "output_kw INT")

    # WHEN it is split with the fast threshold at FAST_MIN_KW
    split = charger_speed(F.col("output_kw"), fast_min_kw=FAST_MIN_KW)
    (row,) = outputs.select(split.alias("speed")).collect()

    # THEN an output equal to the threshold is fast, one below it slow, and no output gives NULL
    assert row["speed"] == speed
