"""Spark tests for eonje.load.mart_dims.copy_dims: the current versions of core.dim_station /
core.dim_charger are staged for mart.station, then mart.charger, and both tables are replaced
together in one call; the result holds the row counts that replace returned.

Inputs are dimension rows built from the real getChargerInfo page in tests/fixtures/evcharger,
with the Iceberg columns of DIM_STATION / DIM_CHARGER: attributes as the dimension stores them
(blank -> NULL, numbers typed) plus the SCD2 columns. They are handed to copy_dims as DataFrames,
so no table is created. stage and replace are a fake (FakeMart) that records every call in call
order and collects the rows it is asked to stage.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import DataFrame, SparkSession

from eonje.load.mart_dims import CHARGER, STATION, CopyResult, copy_dims
from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION, IcebergTable
from eonje.storage.postgres.mart import EmptyStagingError, MartTable
from eonje.timeutil import KST
from eonje.transform.mart_dims import CHARGER_COLUMNS, STATION_COLUMNS

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "evcharger"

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


def _load_items() -> list[dict[str, str]]:
    body = json.loads((FIXTURES / "real_info_page.json").read_text(encoding="utf-8"))
    return list(body["items"]["item"])


# 10 real chargers, all in Seoul (zcode "11") with an output of 50 kW.
INFO_ITEMS = _load_items()
# A, B, C: real one-charger stations (ME174013, ME174027, ME174039).
# D1, D2: the two chargers of real station ME178009.
A, B, C, D1, D2 = INFO_ITEMS[:5]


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
    copy_dims; any value of the stored type does."""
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


def _mart_station(version: Row) -> Row:
    """The mart.station row a dim_station version should give: its columns copied unchanged."""
    return {c: version[c] for c in STATION_COLUMNS}


def _mart_charger(version: Row, speed: str | None) -> Row:
    """The mart.charger row a dim_charger version should give: its columns copied unchanged,
    plus speed."""
    return {**{c: version[c] for c in CHARGER_COLUMNS if c != "speed"}, "speed": speed}


def _order(row: Mapping[str, Any]) -> tuple[str, str]:
    return (row["stat_id"], row.get("charger_id") or "")


def _sorted(rows: Sequence[Row]) -> list[Row]:
    return sorted(rows, key=_order)


def _rows(df: DataFrame) -> list[Row]:
    """Collected rows as dicts in a fixed order, so comparisons ignore Spark's output order."""
    return _sorted([r.asDict() for r in df.collect()])


# Stations: A and D current in Seoul; A also has a closed version under an old name; B current in
# Busan; C with only a closed version.
A_STATION = _station(A)
D_STATION = _station(D1)
STATION_VERSIONS = [
    _station(A, current=False, stat_nm="old name"),
    A_STATION,
    _station(B, zcode=BUSAN),
    _station(C, current=False),
    D_STATION,
]
# Chargers: A's current 50 kW charger and a closed 7 kW version of it; the current chargers of B
# (station in Busan) and C (station closed); D's two current chargers, 50 kW and 7 kW.
A_CHARGER = _charger(A)
D1_CHARGER = _charger(D1)
D2_CHARGER = _charger(D2, output_kw=7)
CHARGER_VERSIONS = [
    _charger(A, current=False, output_kw=7),
    A_CHARGER,
    _charger(B),
    _charger(C),
    D1_CHARGER,
    D2_CHARGER,
]


@dataclass(frozen=True)
class Staged:
    """One stage call: the table, and the columns and rows of the DataFrame it was given."""

    table: MartTable
    columns: list[str]
    rows: list[Row]


class FakeMart:
    """stage and replace as copy_dims takes them.

    Every call is recorded in `calls`, in call order: ("stage", table) or ("replace", tables).
    stage also collects the rows it is given into `staged`. replace returns `inserted` when given,
    else the number of rows staged for each table it is passed; with `error` it raises that error
    instead (after recording the call).
    """

    def __init__(
        self, *, inserted: Mapping[str, int] | None = None, error: Exception | None = None
    ) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.staged: list[Staged] = []
        self._inserted = inserted
        self._error = error

    def stage(self, rows: DataFrame, table: MartTable) -> None:
        self.calls.append(("stage", table))
        self.staged.append(Staged(table, rows.columns, _rows(rows)))

    def replace(self, tables: Sequence[MartTable]) -> Mapping[str, int]:
        self.calls.append(("replace", list(tables)))
        if self._error is not None:
            raise self._error
        if self._inserted is not None:
            return self._inserted
        return {t.name: sum(len(s.rows) for s in self.staged if s.table == t) for t in tables}


def _frame(spark: SparkSession, table: IcebergTable, rows: Sequence[Row]) -> DataFrame:
    """Rows as the dim table reads: its Iceberg columns, with their types, in table order."""
    ddl = ", ".join(f"`{c.name}` {c.type}" for c in table.columns)
    data = [tuple(row[c.name] for c in table.columns) for row in rows]
    return spark.createDataFrame(data, ddl)


def _copy(spark: SparkSession, mart: FakeMart, *, zcodes: Sequence[str] = SERVED) -> CopyResult:
    """copy_dims over STATION_VERSIONS and CHARGER_VERSIONS, staging and replacing into `mart`."""
    return copy_dims(
        _frame(spark, DIM_STATION, STATION_VERSIONS),
        _frame(spark, DIM_CHARGER, CHARGER_VERSIONS),
        zcodes=zcodes,
        fast_min_kw=FAST_MIN_KW,
        stage=mart.stage,
        replace=mart.replace,
    )


def _staged_for(mart: FakeMart, table: MartTable) -> Staged:
    """The one stage call made for `table`."""
    staged = [s for s in mart.staged if s.table == table]
    assert len(staged) == 1, [s.table for s in mart.staged]
    return staged[0]


# --- stage ------------------------------------------------------------------


def test_stage_is_called_twice_first_for_station_then_for_charger(spark: SparkSession) -> None:
    # GIVEN the station and charger versions of the dimensions, and a fake mart
    mart = FakeMart()

    # WHEN the dimensions are copied for Seoul
    _copy(spark, mart)

    # THEN stage was called twice: for STATION, then for CHARGER
    assert [s.table for s in mart.staged] == [STATION, CHARGER]


def test_rows_staged_for_station_are_the_current_stations_of_the_served_regions(
    spark: SparkSession,
) -> None:
    # GIVEN A and D current in Seoul, A also with a closed version, B current in Busan, and C
    # with only a closed version
    mart = FakeMart()

    # WHEN the dimensions are copied for Seoul
    _copy(spark, mart)

    # THEN the rows staged for STATION are A's and D's current versions, in STATION_COLUMNS
    staged = _staged_for(mart, STATION)
    assert staged.columns == list(STATION_COLUMNS)
    assert staged.rows == _sorted([_mart_station(A_STATION), _mart_station(D_STATION)])


def test_rows_staged_for_charger_are_the_current_chargers_of_those_stations_with_speed(
    spark: SparkSession,
) -> None:
    # GIVEN A's current 50 kW charger and a closed 7 kW version of it, the current chargers of B
    # (station in Busan) and C (station closed), and D's current 50 kW and 7 kW chargers
    mart = FakeMart()

    # WHEN the dimensions are copied for Seoul with the fast threshold at 40 kW
    _copy(spark, mart)

    # THEN the rows staged for CHARGER are A's and D's current chargers, in CHARGER_COLUMNS,
    # each with its speed
    staged = _staged_for(mart, CHARGER)
    assert staged.columns == list(CHARGER_COLUMNS)
    assert staged.rows == _sorted(
        [
            _mart_charger(A_CHARGER, "fast"),
            _mart_charger(D1_CHARGER, "fast"),
            _mart_charger(D2_CHARGER, "slow"),
        ]
    )


# --- replace ----------------------------------------------------------------


def test_replace_is_called_once_after_both_stages_with_station_then_charger(
    spark: SparkSession,
) -> None:
    # GIVEN the station and charger versions of the dimensions, and a fake mart
    mart = FakeMart()

    # WHEN the dimensions are copied for Seoul
    _copy(spark, mart)

    # THEN the calls are the two stages, then one replace given [STATION, CHARGER]
    assert mart.calls == [
        ("stage", STATION),
        ("stage", CHARGER),
        ("replace", [STATION, CHARGER]),
    ]


def test_result_counts_are_the_row_counts_replace_returned(spark: SparkSession) -> None:
    # GIVEN a replace that reports 1201 stations and 3407 chargers inserted (unlike the 2 and 3
    # rows staged, so the counts can only come from replace)
    mart = FakeMart(inserted={"station": 1201, "charger": 3407})

    # WHEN the dimensions are copied for Seoul
    result = _copy(spark, mart)

    # THEN the result holds replace's counts, each for its own table
    assert result == CopyResult(stations=1201, chargers=3407)


def test_replace_error_propagates_unchanged(spark: SparkSession) -> None:
    # GIVEN a replace that fails because a staging table is empty
    failure = EmptyStagingError("charger__stg is empty: charger is left unchanged")
    mart = FakeMart(error=failure)

    # WHEN the dimensions are copied for Seoul, the error propagates
    with pytest.raises(EmptyStagingError) as caught:
        _copy(spark, mart)

    # THEN it is replace's own error
    assert caught.value is failure


# --- no region --------------------------------------------------------------


def test_empty_region_list_raises_value_error_and_never_stages_or_replaces(
    spark: SparkSession,
) -> None:
    # GIVEN the station and charger versions of the dimensions, and a fake mart
    mart = FakeMart()

    # WHEN the dimensions are copied with no region
    # THEN it fails with ValueError, and neither stage nor replace was called
    with pytest.raises(ValueError):
        _copy(spark, mart, zcodes=[])
    assert mart.calls == []


# --- mart tables ------------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "name", "columns"),
    [
        pytest.param(STATION, "station", STATION_COLUMNS, id="station"),
        pytest.param(CHARGER, "charger", CHARGER_COLUMNS, id="charger"),
    ],
)
def test_mart_table_has_the_backend_table_name_and_the_transform_columns(
    table: MartTable, name: str, columns: tuple[str, ...]
) -> None:
    # GIVEN a mart table copy_dims stages and replaces
    # WHEN its name and columns are read
    # THEN the name is the backend's table name and the columns are the transform's column list
    assert (table.name, table.columns) == (name, columns)
