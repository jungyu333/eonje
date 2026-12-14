"""마트 잡이 Spark로 하는 읽기·쓰기. 어떤 행을 넣을지는 transform/이 정한다.

차원과 세션은 Iceberg에서 읽고, 마트에 넣을 행은 Postgres의 스테이징 테이블에 JDBC로 쓴다.
대상 테이블을 바꾸는 것은 Spark를 거치지 않고 storage/postgres/mart.py가 한다.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from eonje.storage.lake.iceberg import DIM_CHARGER, DIM_STATION, FACT_SESSION
from eonje.storage.lake.spark import PG_DRIVER, jdbc_url
from eonje.storage.postgres.mart import MartTable
from eonje.timeutil import require_aware

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

_SESSION_COLUMNS = ("stat_id", "charger_id", "started_at", "ended_at")


def read_stations(spark: SparkSession) -> DataFrame:
    return spark.table(DIM_STATION.full_name)


def read_chargers(spark: SparkSession) -> DataFrame:
    return spark.table(DIM_CHARGER.full_name)


def read_sessions(
    spark: SparkSession, *, start: datetime, end: datetime, last_date: date
) -> DataFrame:
    """[start, end)에 걸친 세션. 컬럼은 stat_id, charger_id, started_at, ended_at이다.

    end 전에 시작했고, start 뒤에 끝났거나 아직 끝나지 않은 세션이다. 기간 전에 시작한 세션도
    기간 안에 걸쳐 있으면 나온다. last_date는 기간의 마지막 날(KST)이고 파티션을 고르는 데 쓴다.

    닫힌 세션과 열린 세션을 따로 골라 합친다. 한 where 안에서 OR로 묶으면 ended_at 조건이
    스캔까지 내려가지 않아 테이블 전체를 읽는다. 세션은 started_date로 파티션돼 있어, 기간 전에
    시작한 세션은 파티션으로 고르지 못하고 파일마다 적힌 ended_at의 최솟값·최댓값(닫힌 세션)과
    NULL 개수(열린 세션)로 걸러진다.
    """
    # pyspark 없이도 이 모듈이 import돼야 해서 여기서 가져온다 (레지스트리가 모든 잡을 import한다)
    from pyspark.sql import functions as F

    require_aware("start", start)
    require_aware("end", end)
    sessions = spark.table(FACT_SESSION.full_name)
    before_end = (F.col("started_date") <= F.lit(last_date)) & (F.col("started_at") < F.lit(end))
    closed = sessions.where(before_end & (F.col("ended_at") > F.lit(start)))
    still_open = sessions.where(before_end & F.col("ended_at").isNull())
    return closed.unionByName(still_open).select(*_SESSION_COLUMNS)


def write_staging(rows: DataFrame, table: MartTable, *, database_url: str, schema: str) -> None:
    """rows를 table의 스테이징 테이블에 쓴다. 컬럼은 table.columns만, 그 순서로 쓴다.

    스테이징 테이블은 schema(마트 스키마)에 생긴다. 이미 있으면 지우고 새로 만들므로, 앞선 실행이
    남긴 테이블이 있어도 결과가 같다. Spark는 파티션마다 따로 커밋한다. 그래서 대상 테이블이
    아니라 조회가 보지 않는 스테이징에 쓴다 (design.md 6장 "마트에 쓰는 방법").
    """
    url, user, password = jdbc_url(database_url, schema=schema)
    properties = {"user": user, "password": password, "driver": PG_DRIVER}
    rows.select(*table.columns).write.jdbc(
        url, table.staging, mode="overwrite", properties=properties
    )
