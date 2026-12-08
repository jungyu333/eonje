"""Iceberg 테이블 유지보수 잡 넷 (design.md 7장 `lake_maintenance_daily`).

프로시저 호출은 storage/lake/maintenance.py에 있고, 여기는 어느 테이블에 무엇을 할지만 정한다.

- compact: 관측·전이의 지난 날짜 파일을 합친다
- expire: 모든 테이블의 오래된 스냅샷을 지운다
- remove_orphans: 모든 테이블의 고아 파일을 지운다
- list_orphans: 지우지 않고 고아 파일 목록만 본다. 운영에서 처음 지우기 전에 돌린다

순서가 있다. 합친 뒤에 스냅샷을 지워야 합치기 전 파일이 지워진다. 순서는 DAG가 정한다.
"오늘"과 "지금"은 실행 시각이 아니라 run_after에서 구한다.

워터마크도 advisory lock도 쓰지 않는다. 세 작업 모두 다시 돌려도 결과가 같고, 변환과는
Airflow pool `spark`(1칸)로 겹치지 않는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.storage.lake import maintenance
from eonje.storage.lake.iceberg import EVT_TRANSITION, OBS_STATUS, TABLES
from eonje.storage.lake.spark import spark_session
from eonje.timeutil import KST

if TYPE_CHECKING:
    from pyspark.sql import SparkSession

log = logging.getLogger(__name__)

# 추가만 하는 테이블. 10분마다 작은 파일이 하나씩 쌓인다.
# 세션과 차원은 쓸 때마다 파일을 통째로 다시 써서 합칠 것이 없다
COMPACTED = (OBS_STATUS, EVT_TRANSITION)

# 목록만 볼 때 로그에 찍는 경로 수 (테이블마다)
_LISTED = 20


def _with_spark(ctx: JobContext, app_name: str, work: Callable[[SparkSession], None]) -> int:
    spark = spark_session(ctx.settings, app_name=app_name)
    try:
        work(spark)
    finally:
        spark.stop()
    return exit_codes.OK


def compact(ctx: JobContext) -> int:
    # 오늘(KST) 파티션은 변환이 쓰고 있어 건드리지 않는다
    before = ctx.run_after.astimezone(KST).date()

    def work(spark: SparkSession) -> None:
        for table in COMPACTED:
            done = maintenance.compact(spark, table, before=before)
            log.info(
                "compacted %s before %s: %d files -> %d",
                table.full_name,
                before,
                done.rewritten_files,
                done.added_files,
            )

    return _with_spark(ctx, "lake_compact", work)


def expire(ctx: JobContext) -> int:
    older_than = ctx.run_after - ctx.settings.iceberg_snapshot_retention

    def work(spark: SparkSession) -> None:
        for table in TABLES:
            done = maintenance.expire(spark, table, older_than=older_than)
            log.info(
                "expired %s older than %s: %d data files, %d manifests, %d manifest lists",
                table.full_name,
                older_than.isoformat(),
                done.data_files,
                done.manifest_files,
                done.manifest_lists,
            )

    return _with_spark(ctx, "lake_expire", work)


def remove_orphans(ctx: JobContext) -> int:
    def work(spark: SparkSession) -> None:
        for table in TABLES:
            removed = maintenance.remove_orphans(spark, table)
            kinds = maintenance.orphan_kinds(removed)
            log.info(
                "removed %d orphan files from %s (metadata=%d, data=%d, other=%d)",
                len(removed),
                table.full_name,
                kinds.metadata,
                kinds.data,
                kinds.other,
            )

    return _with_spark(ctx, "lake_remove_orphans", work)


def list_orphans(ctx: JobContext) -> int:
    def work(spark: SparkSession) -> None:
        for table in TABLES:
            found = maintenance.remove_orphans(spark, table, dry_run=True)
            kinds = maintenance.orphan_kinds(found)
            log.info(
                "%d orphan files in %s (not removed; metadata=%d, data=%d, other=%d)",
                len(found),
                table.full_name,
                kinds.metadata,
                kinds.data,
                kinds.other,
            )
            for path in found[:_LISTED]:
                log.info("  %s", path)
            if len(found) > _LISTED:
                log.info("  ... and %d more", len(found) - _LISTED)

    return _with_spark(ctx, "lake_list_orphans", work)
