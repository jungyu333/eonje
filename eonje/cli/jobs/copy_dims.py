"""차원의 현재 버전을 마트(mart.station, mart.charger)로 복사하는 잡.

흐름은 load/mart_dims.py에 있고 여기는 연결만 한다: 차원은 Iceberg에서 읽고, 스테이징은
Spark가 JDBC로 쓰고, 교체는 드라이버가 DB 접속 하나로 한 트랜잭션에 한다
(design.md 6장 "마트에 쓰는 방법").

워터마크는 없다. 매번 지금의 차원으로 통째로 바꾼다. 실패하면 마트는 이전 내용 그대로다:
지역 목록이 비었거나, 쓸 행이 없거나, 잠금을 시간 안에 얻지 못하면 예외로 끝난다.

도는 동안 advisory lock을 잡는다. 스테이징 테이블의 이름이 고정이라 두 실행이 겹치면 서로의
스테이징을 덮어쓴다. 이미 다른 실행이 돌고 있으면 건너뛴다.

pyspark가 필요한 load.mart_dims는 run() 안에서 import한다. 레지스트리가 모든 잡 모듈을
import하는데 collector 이미지에는 pyspark가 없다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.storage.lake.mart import read_chargers, read_stations, write_staging
from eonje.storage.lake.spark import spark_session
from eonje.storage.postgres.db import make_engine, make_session_factory, session_scope
from eonje.storage.postgres.lock import LockNotAvailableError, advisory_lock
from eonje.storage.postgres.mart import MartTable, replace_tables

if TYPE_CHECKING:
    from pyspark.sql import DataFrame

log = logging.getLogger(__name__)

TASK = "copy_dims"


def run(ctx: JobContext) -> int:
    from eonje.load.mart_dims import copy_dims  # pyspark가 있어야 import된다

    settings = ctx.settings
    database_url = settings.database_url.get_secret_value()
    engine = make_engine(settings)
    factory = make_session_factory(engine)

    def stage(rows: DataFrame, table: MartTable) -> None:
        write_staging(rows, table, database_url=database_url, schema=settings.mart_schema)

    def replace(tables: Sequence[MartTable]) -> dict[str, int]:
        with session_scope(factory) as session:
            return replace_tables(
                session,
                tables,
                schema=settings.mart_schema,
                lock_timeout=settings.mart_lock_timeout,
            )

    try:
        with advisory_lock(engine, TASK):
            spark = spark_session(settings, app_name=TASK)
            try:
                copy_dims(
                    read_stations(spark),
                    read_chargers(spark),
                    zcodes=settings.serve_zcodes,
                    fast_min_kw=settings.fast_charger_min_kw,
                    stage=stage,
                    replace=replace,
                )
            finally:
                spark.stop()
    except LockNotAvailableError:
        log.warning("another %s is running, skipping", TASK)
        return exit_codes.SKIPPED
    finally:
        engine.dispose()
    return exit_codes.OK
