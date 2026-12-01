"""관측 + 충전기별 현재 상태 → 전이 행과 새 상태. 순수 함수: DataFrame in → DataFrame out, I/O 없음.

충전기마다 지금 아는 상태보다 새로운 관측만 시간순으로 놓고, 앞의 상태와 다르면 전이로 본다.
순서는 (observed_at, run_key)다. 상태 변경분과 마스터 관측을 함께 넘겨도 된다 (design.md 7장).
"""

from __future__ import annotations

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

CHARGER_KEY = ("stat_id", "charger_id")
TRANSITION_KEY = ("stat_id", "charger_id", "at", "run_key")
TRANSITION_COLUMNS = (
    "stat_id",
    "charger_id",
    "at",
    "at_date",
    "run_key",
    "from_status",
    "to_status",
    "detected_at",
    "source",
)
STATE_COLUMNS = ("stat_id", "charger_id", "status_code", "observed_at", "run_key")

_ORDER = ("observed_at", "run_key")


def steps(obs: DataFrame, state: DataFrame) -> DataFrame:
    """상태보다 새로운 관측만 남기고, 관측마다 그 충전기의 직전 상태를 붙인다.

    obs는 stg.obs_status의 행, state는 STATE_COLUMNS를 가진 충전기별 현재 상태다.
    붙는 컬럼: has_prev(직전 상태가 있는지), prev_status, prev_at(직전 상태를 알려 준 관측의 시각).
    충전기의 첫 관측은 has_prev가 False다. 비교할 상태가 없어 전이가 되지 않는다.
    """

    known = state.select(
        *CHARGER_KEY,
        F.col("status_code").alias("_state_status"),
        F.col("observed_at").alias("_state_at"),
        F.col("run_key").alias("_state_run"),
    )

    joined = obs.join(known, list(CHARGER_KEY), "left")
    newer = joined.where(
        F.col("_state_at").isNull()
        | (F.col("observed_at") > F.col("_state_at"))
        | ((F.col("observed_at") == F.col("_state_at")) & (F.col("run_key") > F.col("_state_run")))
    )

    order = Window.partitionBy(*CHARGER_KEY).orderBy(*_ORDER)
    first = F.row_number().over(order) == 1
    return newer.select(
        *obs.columns,
        (~first | F.col("_state_at").isNotNull()).alias("has_prev"),
        F.when(first, F.col("_state_status"))
        .otherwise(F.lag("status_code").over(order))
        .alias("prev_status"),
        F.when(first, F.col("_state_at"))
        .otherwise(F.lag("observed_at").over(order))
        .alias("prev_at"),
    )


def transitions(stepped: DataFrame) -> DataFrame:
    """steps의 결과에서 상태가 바뀐 관측만 전이 행으로 만든다. 결과 컬럼은 TRANSITION_COLUMNS다.

    at은 바뀐 상태가 보고된 시각이다. 그 관측의 stat_upd_dt가 직전 관측보다 뒤이고 수집 시각을
    넘지 않으면 그 값을, 아니면 수집 시각(observed_at)을 쓴다. 마스터에서 찾은 전이는 reconciled다.
    """

    changed = stepped.where(
        F.col("has_prev") & ~F.col("status_code").eqNullSafe(F.col("prev_status"))
    )
    reported = (F.col("stat_upd_dt") > F.col("prev_at")) & (
        F.col("stat_upd_dt") <= F.col("observed_at")
    )
    at = F.when(reported, F.col("stat_upd_dt")).otherwise(F.col("observed_at"))
    return changed.select(
        "stat_id",
        "charger_id",
        at.alias("at"),
        F.to_date(at).alias("at_date"),
        "run_key",
        F.col("prev_status").alias("from_status"),
        F.col("status_code").alias("to_status"),
        F.col("observed_at").alias("detected_at"),
        F.when(F.col("source") == "full", "reconciled").otherwise("observed").alias("source"),
    )


def next_state(stepped: DataFrame) -> DataFrame:
    """steps의 결과에서 충전기마다 가장 나중 관측을 새 상태로 고른다. 컬럼은 STATE_COLUMNS다."""
    last = Window.partitionBy(*CHARGER_KEY).orderBy(*[F.col(c).desc() for c in _ORDER])
    picked = stepped.withColumn("_rn", F.row_number().over(last)).where(F.col("_rn") == 1)
    return picked.select(*STATE_COLUMNS)
