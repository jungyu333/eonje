"""Iceberg 테이블 유지보수 프로시저 세 가지 (design.md 7장 `lake_maintenance_daily`).

- compact: 지난 날짜의 작은 파일을 합친다. 추가만 하는 테이블(관측, 전이)
- expire: 오래된 스냅샷과, 그 스냅샷만 잡고 있던 파일을 지운다
- remove_orphans: 어느 스냅샷에도 없는 파일을 지운다

용량은 compact만으로 줄지 않는다. 합치기 전 파일을 이전 스냅샷이 잡고 있어서다.
expire까지 가야 준다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, NamedTuple

from eonje.storage.lake.spark import CATALOG

if TYPE_CHECKING:
    from pyspark.sql import SparkSession

    from eonje.storage.lake.iceberg import IcebergTable

# 보존 기간이 지났어도 남기는 최근 스냅샷 수. 며칠 쓰지 않은 테이블도 되돌아갈 곳이 남는다
RETAIN_LAST = 10


class Compacted(NamedTuple):
    rewritten_files: int
    added_files: int


class Expired(NamedTuple):
    data_files: int
    manifest_files: int
    manifest_lists: int


class OrphanKinds(NamedTuple):
    metadata: int
    data: int
    other: int


def compact(spark: SparkSession, table: IcebergTable, *, before: date) -> Compacted:
    """before보다 앞선 날짜 파티션의 작은 파일을 합친다. 행은 바뀌지 않는다.

    before 당일과 그 뒤는 건드리지 않는다. 변환이 쓰고 있는 날짜를 피하려는 것이다.
    이미 합쳐서 파일이 적은 날짜는 Iceberg가 건너뛴다. 매일 돌려도 새로 지난 날짜만 다시 쓴다.
    """
    if len(table.partitioned_by) != 1:
        raise ValueError(f"{table.full_name}: expected exactly one partition column")
    (partition,) = table.partitioned_by

    row = spark.sql(
        f"""
        CALL {CATALOG}.system.rewrite_data_files(
          table => '{table.full_name}',
          where => "{partition} < DATE '{before:%Y-%m-%d}'"
        )
        """
    ).first()
    assert row is not None
    return Compacted(
        rewritten_files=row["rewritten_data_files_count"],
        added_files=row["added_data_files_count"],
    )


def expire(
    spark: SparkSession,
    table: IcebergTable,
    *,
    older_than: datetime,
    retain_last: int = RETAIN_LAST,
) -> Expired:
    """older_than보다 오래됐고 최근 retain_last개에도 들지 않는 스냅샷을 지운다.

    두 조건에 모두 해당해야 지워진다. 지운 스냅샷만 잡고 있던 파일이 함께 지워진다.
    지금 테이블이 읽는 파일은 지워지지 않는다.
    """
    if older_than.tzinfo is None:
        raise ValueError("older_than must be timezone-aware")
    if retain_last < 1:
        raise ValueError(f"retain_last must be at least 1: {retain_last}")

    # 시간대를 붙여 넘긴다. 붙이지 않으면 Spark 세션의 시간대로 읽는다
    at = older_than.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S+00:00")
    row = spark.sql(
        f"""
        CALL {CATALOG}.system.expire_snapshots(
          table => '{table.full_name}',
          older_than => TIMESTAMP '{at}',
          retain_last => {retain_last}
        )
        """
    ).first()
    assert row is not None
    return Expired(
        data_files=row["deleted_data_files_count"],
        manifest_files=row["deleted_manifest_files_count"],
        manifest_lists=row["deleted_manifest_lists_count"],
    )


def remove_orphans(
    spark: SparkSession, table: IcebergTable, *, dry_run: bool = False
) -> tuple[str, ...]:
    """테이블 폴더에 있지만 어느 스냅샷에도 없는 파일을 지우고 그 경로를 돌려준다.

    대부분은 옛 metadata.json이다. Iceberg는 커밋마다 하나씩 쓰고 최근 100개만 추적한다.
    실패한 쓰기와 재시도가 남긴 파일도 여기서 지워진다.
    Iceberg 기본값대로 3일보다 오래된 파일만 대상이다. 쓰는 중인 파일을 지우지 않게 하는 여유다.
    dry_run이면 지우지 않고 경로만 돌려준다.
    """
    flag = ", dry_run => true" if dry_run else ""
    rows = spark.sql(
        f"CALL {CATALOG}.system.remove_orphan_files(table => '{table.full_name}'{flag})"
    ).collect()
    return tuple(r["orphan_file_location"] for r in rows)


def orphan_kinds(paths: Iterable[str]) -> OrphanKinds:
    """고아 파일 경로를 Iceberg 테이블 폴더의 어느 쪽에 있었는지로 센다.

    metadata는 `<테이블>/metadata/` 바로 아래의 파일이다 (metadata.json, 매니페스트).
    data는 `<테이블>/data/` 아래의 파일이다 (파티션 폴더 안의 Parquet). 나머지는 other다.
    data가 0이 아니면 무엇이 지워졌는지 봐야 한다. 평소에는 실패한 쓰기가 남긴 몇 개뿐이다.
    """
    metadata = data = other = 0
    for path in paths:
        folders = path.split("/")[:-1]
        if folders and folders[-1] == "metadata":
            metadata += 1
        elif "data" in folders:
            data += 1
        else:
            other += 1

    return OrphanKinds(metadata=metadata, data=data, other=other)
