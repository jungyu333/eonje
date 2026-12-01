"""추가만 하는 Iceberg 테이블에 '없는 키만 넣기'. 관측과 전이가 같이 쓴다 (design.md 6장)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

    from eonje.storage.lake.iceberg import IcebergTable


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
