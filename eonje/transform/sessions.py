"""전이 + 열린 세션 → 넣거나 고칠 세션 행. 순수 함수: DataFrame in → DataFrame out, I/O 없음.

세션은 상태 3(충전중)이 이어진 구간이다. 3으로 들어온 전이에서 열고, 그 충전기의 바로 다음
전이에서 닫는다. 전이는 앞뒤가 이어지므로(앞 전이의 to가 뒤 전이의 from) 다음 전이는 3에서
나가는 전이다. 재는 것은 충전이 아니라 점유다 (design.md 7장 "세션").
"""

from __future__ import annotations

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

from eonje.transform.transitions import CHARGER_KEY, TRANSITION_KEY

CHARGING = "3"
SESSION_KEY = ("stat_id", "charger_id", "started_at")
SESSION_COLUMNS = (
    "stat_id",
    "charger_id",
    "started_at",
    "started_date",
    "ended_at",
    "start_from_status",
    "end_to_status",
    "start_source",
    "end_source",
    "start_run_key",
    "end_run_key",
)

_EVENT = ("stat_id", "charger_id", "at", "run_key", "from_status", "to_status", "source")


def sessions(opens: DataFrame, trans: DataFrame) -> DataFrame:
    """새 전이로 생기거나 닫히는 세션 행. 결과 컬럼은 SESSION_COLUMNS다.

    opens는 아직 닫히지 않은 세션(core.fact_session에서 ended_at이 NULL인 행), trans는 새로
    처리할 core.evt_transition의 행이다. 결과에는 두 가지가 들어 있다.

    - trans에서 3으로 들어온 전이마다 세션 하나. 같은 묶음에 다음 전이가 있으면 닫힌 채로,
      없으면 열린 채로(ended_at이 NULL) 나온다
    - opens 중 이번에 닫히는 세션. 시작 쪽 값은 그대로이고 끝 쪽 값이 채워진다

    그대로 열려 있는 세션은 결과에 없다. 3에서 나가는 전이가 있어도 그 충전기에 열린 세션이
    없으면 세션을 만들지 않는다 (시작을 모른다).
    """

    fresh = trans.select(*_EVENT, F.lit(False).alias("_known"))
    # 열린 세션을 '3으로 들어온 전이' 모양으로 되돌려 새 전이와 한 줄에 세운다.
    # 새 전이가 있는 충전기의 것만 본다. 나머지는 이번에 바뀔 일이 없다
    known = (
        opens.join(trans.select(*CHARGER_KEY).distinct(), list(CHARGER_KEY), "left_semi")
        .select(
            *CHARGER_KEY,
            F.col("started_at").alias("at"),
            F.col("start_run_key").alias("run_key"),
            F.col("start_from_status").alias("from_status"),
            F.lit(CHARGING).alias("to_status"),
            F.col("start_source").alias("source"),
            F.lit(True).alias("_known"),
        )
        # 다시 돌릴 때는 이 묶음이 연 세션이 이미 opens에 있다. 같은 전이를 두 번 세우지 않는다
        .join(trans.select(*TRANSITION_KEY), list(TRANSITION_KEY), "left_anti")
    )

    order = Window.partitionBy(*CHARGER_KEY).orderBy("at", "run_key")
    lined = fresh.unionByName(known).select(
        "*",
        F.lead("at").over(order).alias("_next_at"),
        F.lead("to_status").over(order).alias("_next_to"),
        F.lead("source").over(order).alias("_next_source"),
        F.lead("run_key").over(order).alias("_next_run"),
    )
    # 열려 있던 세션은 닫힐 때만 내보낸다
    changed = lined.where(
        (F.col("to_status") == CHARGING) & (~F.col("_known") | F.col("_next_at").isNotNull())
    )

    return changed.select(
        "stat_id",
        "charger_id",
        F.col("at").alias("started_at"),
        F.to_date("at").alias("started_date"),
        F.col("_next_at").alias("ended_at"),
        F.col("from_status").alias("start_from_status"),
        F.col("_next_to").alias("end_to_status"),
        F.col("source").alias("start_source"),
        F.col("_next_source").alias("end_source"),
        F.col("run_key").alias("start_run_key"),
        F.col("_next_run").alias("end_run_key"),
    )
