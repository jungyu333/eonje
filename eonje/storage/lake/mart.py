"""마트 복사가 Spark로 하는 읽기·쓰기. 어떤 행을 넣을지는 transform/mart_dims.py가 정한다.

차원은 Iceberg에서 읽고, 마트에 넣을 행은 Postgres의 스테이징 테이블에 JDBC로 쓴다.
대상 테이블을 바꾸는 것은 Spark를 거치지 않고 storage/postgres/mart.py가 한다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION
from eonje.storage.lake.spark import jdbc_url
from eonje.storage.postgres.mart import MartTable

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

_PG_DRIVER = "org.postgresql.Driver"


def read_stations(spark: SparkSession) -> DataFrame:
    return spark.table(DIM_STATION.full_name)


def read_chargers(spark: SparkSession) -> DataFrame:
    return spark.table(DIM_CHARGER.full_name)


def write_staging(rows: DataFrame, table: MartTable, *, database_url: str, schema: str) -> None:
    """rows를 table의 스테이징 테이블에 쓴다. 컬럼은 table.columns만, 그 순서로 쓴다.

    스테이징 테이블은 schema(마트 스키마)에 생긴다. 이미 있으면 지우고 새로 만들므로, 앞선 실행이
    남긴 테이블이 있어도 결과가 같다. Spark는 파티션마다 따로 커밋한다. 그래서 대상 테이블이
    아니라 조회가 보지 않는 스테이징에 쓴다 (design.md 6장 "마트에 쓰는 방법").
    """
    url, user, password = jdbc_url(database_url, schema=schema)
    properties = {"user": user, "password": password, "driver": _PG_DRIVER}
    rows.select(*table.columns).write.jdbc(
        url, table.staging, mode="overwrite", properties=properties
    )
