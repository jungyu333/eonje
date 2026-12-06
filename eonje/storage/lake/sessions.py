"""세션 적재가 Spark로 하는 읽기·쓰기. 계산은 transform/sessions.py가 한다.

전이(core.evt_transition)를 읽어 세션(core.fact_session)에 쓴다. 둘 다 Iceberg다.
처리할 구간은 전이 계산과 같은 모양(ObsRange)으로 받는다. source는 전이의 source
(observed | reconciled)이고 순서는 (detected_at, run_key)다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from eonje.storage.lake.iceberg import EVT_TRANSITION, FACT_SESSION
from eonje.storage.lake.merge import upsert
from eonje.storage.lake.transitions import DayMarks, ObsRange, day_marks
from eonje.storage.postgres.watermark import Watermark

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

# 세션을 닫을 때 바뀌는 컬럼
_CLOSING = ("ended_at", "end_to_status", "end_source", "end_run_key")


def read_transitions(spark: SparkSession) -> DataFrame:
    return spark.table(EVT_TRANSITION.full_name)


def read_open_sessions(spark: SparkSession) -> DataFrame:
    """아직 닫히지 않은 세션. 부를 때가 아니라 Spark가 실제로 계산할 때 읽는다."""
    return spark.table(FACT_SESSION.full_name).where("ended_at IS NULL")


def select_new(trans: DataFrame, ranges: Sequence[ObsRange]) -> DataFrame:
    """구간에 드는 전이만 고른다. 묶음을 나눌 detected_date(KST 날짜) 컬럼이 붙는다.

    종류마다 따로 골라서 합친다. 한 where 안에서 OR로 묶으면 detected_at 범위 조건이 스캔까지
    내려가지 않아 테이블 전체를 읽는다. 전이는 at_date로 파티션돼 있어 detected_at으로는
    파티션을 고르지 못하고, 파일마다 적힌 최솟값·최댓값으로 걸러진다.
    """
    # pyspark 없이도 이 모듈이 import돼야 해서 여기서 가져온다 (레지스트리가 모든 잡을 import한다)
    from pyspark.sql import functions as F

    def mark(w: Watermark):  # type: ignore[no-untyped-def]
        return F.struct(
            F.lit(w.collected_at).alias("detected_at"), F.lit(w.run_key).alias("run_key")
        )

    position = F.struct("detected_at", "run_key")
    picked = trans.limit(0)
    for r in ranges:
        part = trans.where(
            (F.col("source") == r.source)
            & (F.col("detected_at") <= F.lit(r.upto.collected_at))
            & (position <= mark(r.upto))
        )
        if r.after is not None:
            part = part.where(
                (F.col("detected_at") >= F.lit(r.after.collected_at)) & (position > mark(r.after))
            )
        picked = picked.unionByName(part)
    return picked.withColumn("detected_date", F.to_date("detected_at"))


def new_day_marks(new: DataFrame) -> list[DayMarks]:
    """select_new의 결과를 발견한 날짜별 묶음으로 나눈다. 묶음마다 종류별 마지막 전이의 위치."""
    return day_marks(new, at="detected_at", day="detected_date")


def merge_sessions(spark: SparkSession, rows: DataFrame, key: tuple[str, ...]) -> int:
    """세션 행을 core.fact_session에 반영한다. 없는 세션은 넣고, 열려 있던 세션은 닫는다.

    이미 닫힌 세션은 건드리지 않는다. 그래서 같은 행을 다시 넣어도 결과가 같고, 닫힌 세션이
    열린 행으로 되돌아가지도 않는다. 돌려주는 값은 넘긴 행 수다.
    """
    return upsert(
        spark,
        FACT_SESSION,
        key,
        rows,
        update=_CLOSING,
        when="t.ended_at IS NULL AND s.ended_at IS NOT NULL",
    )
