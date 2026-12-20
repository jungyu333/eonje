"""점유 집계를 계산해 마트(agg_occupancy_hourly, agg_station_hourly, agg_period)를 바꾸는 잡.

흐름은 load/occupancy.py에 있고 여기는 연결만 한다: 차원과 세션은 Iceberg에서, 본 시간은
상태 변경분 run의 manifest에서 읽고, 스테이징은 Spark가 JDBC로 쓰고, 준비와 교체는 드라이버가
DB 접속 하나로 한다 (design.md 6장 "큰 테이블의 교체", "집계 잡의 규칙").

기간은 run_after의 전날(KST)로 끝나는 최근 N주다. 전이 계산과 세션 적재가 기간의 끝까지 오지
않았으면 건너뛴다: 아직 변환되지 않은 시간을 '비어 있음'으로 세지 않기 위해서다. 마트는 이전
내용 그대로 남는다. 워터마크는 없다. 매번 기간 전체를 다시 계산해 통째로 바꾼다.

도는 동안 advisory lock을 잡는다. 스테이징과 새 테이블의 이름이 고정이라 두 실행이 겹치면
서로의 것을 덮어쓴다. 이미 다른 실행이 돌고 있으면 건너뛴다.

pyspark가 필요한 load.occupancy는 run() 안에서 import한다. 레지스트리가 모든 잡 모듈을
import하는데 collector 이미지에는 pyspark가 없다.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import derive_transitions, upsert_sessions
from eonje.load.observed import agg_window
from eonje.storage.lake.mart import read_chargers, read_sessions, read_stations, write_staging
from eonje.storage.lake.spark import spark_session
from eonje.storage.postgres.db import make_engine, make_session_factory, session_scope
from eonje.storage.postgres.lock import LockNotAvailableError, advisory_lock
from eonje.storage.postgres.mart import MartTable, prepare_tables, replace_tables
from eonje.storage.postgres.watermark import read_watermark
from eonje.storage.raw.fs import raw_filesystem
from eonje.storage.raw.paths import Dataset
from eonje.storage.raw.run import list_manifests

if TYPE_CHECKING:
    from pyspark.sql import DataFrame

log = logging.getLogger(__name__)

TASK = "agg_occupancy"


def transformed_upto(session: Session) -> datetime | None:
    """세션이 어디까지 만들어졌는가: 전이와 세션의 변경분 워터마크 중 이른 쪽의 시각.

    둘 중 하나라도 없으면 None이다 (한 번도 돌지 않았다). 마스터 쪽 워터마크는 보지 않는다.
    마스터에서 찾는 전이는 하루 한 번의 보정이고, 본 시간은 변경분 run에서만 나온다.
    """
    marks = [
        read_watermark(session, derive_transitions.watermark_task(Dataset.CHARGER_STATUS)),
        read_watermark(session, upsert_sessions.watermark_task(Dataset.CHARGER_STATUS)),
    ]
    reached = [mark.collected_at for mark in marks if mark is not None]
    return min(reached) if len(reached) == len(marks) else None


def run(ctx: JobContext) -> int:
    from eonje.load.occupancy import aggregate_occupancy  # pyspark가 있어야 import된다

    settings = ctx.settings
    window = agg_window(ctx.run_after, weeks=settings.agg_weeks)
    database_url = settings.database_url.get_secret_value()
    engine = make_engine(settings)
    factory = make_session_factory(engine)

    def stage(rows: DataFrame, table: MartTable) -> None:
        write_staging(rows, table, database_url=database_url, schema=settings.mart_schema)

    def prepare(tables: Sequence[MartTable]) -> None:
        started = time.monotonic()
        with session_scope(factory) as session:
            prepare_tables(session, tables, schema=settings.mart_schema)
        log.info("mart tables prepared in %.1f s", time.monotonic() - started)

    def replace(tables: Sequence[MartTable]) -> dict[str, int]:
        started = time.monotonic()
        with session_scope(factory) as session:
            rows = replace_tables(
                session,
                tables,
                schema=settings.mart_schema,
                lock_timeout=settings.mart_lock_timeout,
            )
        log.info("mart tables replaced in %.1f s", time.monotonic() - started)
        return rows

    try:
        with advisory_lock(engine, TASK):
            with session_scope(factory) as session:
                upto = transformed_upto(session)
            if upto is None or upto < window.end:
                log.warning(
                    "sessions are built up to %s but the window ends at %s: skipping, "
                    "the mart is left unchanged",
                    upto,
                    window.end,
                )
                return exit_codes.SKIPPED

            # 세션으로 만들어진 run까지만 본 것으로 친다. 그 뒤의 run은 전이가 아직 세션에 없어,
            # 넣으면 그 run이 덮는 시간이 '점유 없는 본 시간'이 된다
            manifests = [
                manifest
                for manifest in list_manifests(
                    raw_filesystem(settings),
                    settings.raw_bucket,
                    Dataset.CHARGER_STATUS,
                    since=window.start_date,
                )
                if manifest.collected <= upto
            ]
            spark = spark_session(settings, app_name=TASK)
            try:
                aggregate_occupancy(
                    read_stations(spark),
                    read_chargers(spark),
                    read_sessions(
                        spark, start=window.start, end=window.end, last_date=window.end_date
                    ),
                    manifests,
                    window=window,
                    status_period=timedelta(minutes=settings.status_period_min),
                    zcodes=settings.serve_zcodes,
                    week_min_seconds=settings.agg_week_min_seconds,
                    min_observable_weeks=settings.agg_min_observable_weeks,
                    fast_min_kw=settings.fast_charger_min_kw,
                    now=datetime.now(UTC),
                    stage=stage,
                    prepare=prepare,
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
