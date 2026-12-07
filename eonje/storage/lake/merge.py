"""날짜로 파티션한 Iceberg 테이블에 쓰는 MERGE 두 가지 (design.md 6장).

- insert_missing: 없는 키만 넣는다. 추가만 하는 테이블(관측, 전이)
- upsert: 없는 키는 넣고, 있는 행은 조건이 맞을 때 일부 컬럼만 바꾼다 (세션)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

    from eonje.storage.lake.iceberg import IcebergTable


def freeze(rows: DataFrame) -> DataFrame:
    """rows를 지금 계산해 결과를 고정한다. 돌려준 DataFrame은 rows를 만든 테이블을 다시 읽지 않는다.

    대상 테이블을 읽어 만든 rows를 그대로 MERGE 소스로 쓰면 소스가 대상을 다시 참조해 Spark 4.1에서
    계획 수립이 실패한다. 그래서 먼저 고정한다.

    결과는 executor의 디스크에 둔다. 기본값은 메모리 우선인데, Spark는 고정한 결과를 드라이버가
    GC할 때에야 치운다. 한 프로세스가 묶음을 여러 개 도는 동안에는 그대로 쌓여 executor 메모리를
    채운다 (2026.12.06 운영 첫 실행: 세션 묶음 8개 뒤 OutOfMemoryError, design.md 7장 "세션").
    """
    from pyspark import StorageLevel

    return rows.localCheckpoint(storageLevel=StorageLevel.DISK_ONLY)


def insert_missing(
    spark: SparkSession, table: IcebergTable, key: tuple[str, ...], rows: DataFrame
) -> int:
    """rows 중 키가 테이블에 없는 행만 넣는다. 이미 있는 행은 그대로 둔다. 한 번의 커밋이다.

    같은 행을 다시 넣어도 결과가 같다. 테이블은 날짜 컬럼 하나로 파티션돼 있어야 한다.
    ON 절에 rows에 나온 날짜를 함께 걸어 그 파티션만 읽게 한다. 파티션 날짜는 키의 시각에서
    나오므로, 키가 같은 기존 행은 반드시 같은 파티션에 있다.
    돌려주는 값은 넘긴 행 수다. 이미 있어서 무시된 행도 센다.
    """

    if len(table.partitioned_by) != 1:
        raise ValueError(f"{table.full_name}: expected exactly one partition column")
    (partition,) = table.partitioned_by

    per_date = rows.groupBy(partition).count().collect()
    if not per_date:
        return 0

    view = f"eonje_new_{table.name}"
    rows.createOrReplaceTempView(view)
    dates = ", ".join(f"DATE'{day:%Y-%m-%d}'" for day in sorted(r[partition] for r in per_date))
    same_key = " AND ".join(f"t.{column} = s.{column}" for column in key)
    names = [column.name for column in table.columns]
    spark.sql(
        f"""
        MERGE INTO {table.full_name} t
        USING {view} s
        ON t.{partition} IN ({dates}) AND {same_key}
        WHEN NOT MATCHED THEN
          INSERT ({", ".join(names)})
          VALUES ({", ".join(f"s.{name}" for name in names)})
        """
    )
    return sum(r["count"] for r in per_date)


def upsert(
    spark: SparkSession,
    table: IcebergTable,
    key: tuple[str, ...],
    rows: DataFrame,
    *,
    update: tuple[str, ...],
    when: str,
) -> int:
    """rows 중 키가 없는 행은 넣고, 있는 행은 when이 참일 때 update 컬럼만 바꾼다. 한 번의 커밋이다.

    when은 테이블의 행을 t, rows의 행을 s로 부르는 SQL 조건이다. 조건을 "아직 안 바뀐 행만"으로
    잡으면 같은 rows를 다시 넣어도 결과가 같다. rows 안에서 키는 하나씩이어야 한다.
    테이블은 날짜 컬럼 하나로 파티션돼 있어야 하고, 고칠 행의 날짜도 rows에 들어 있어야 한다.
    돌려주는 값은 넘긴 행 수다. 바뀌지 않은 행도 센다.
    """
    if len(table.partitioned_by) != 1:
        raise ValueError(f"{table.full_name}: expected exactly one partition column")
    (partition,) = table.partitioned_by

    # rows는 대상 테이블(열린 세션)을 읽어 만든 것일 수 있다
    frozen = freeze(rows)
    per_date = frozen.groupBy(partition).count().collect()
    if not per_date:
        return 0

    view = f"eonje_upsert_{table.name}"
    frozen.createOrReplaceTempView(view)
    dates = ", ".join(f"DATE'{day:%Y-%m-%d}'" for day in sorted(r[partition] for r in per_date))
    same_key = " AND ".join(f"t.{column} = s.{column}" for column in key)
    names = [column.name for column in table.columns]
    try:
        spark.sql(
            f"""
            MERGE INTO {table.full_name} t
            USING {view} s
            ON t.{partition} IN ({dates}) AND {same_key}
            WHEN MATCHED AND {when} THEN
              UPDATE SET {", ".join(f"t.{column} = s.{column}" for column in update)}
            WHEN NOT MATCHED THEN
              INSERT ({", ".join(names)})
              VALUES ({", ".join(f"s.{name}" for name in names)})
            """
        )
    finally:
        spark.catalog.dropTempView(view)

    return sum(r["count"] for r in per_date)
