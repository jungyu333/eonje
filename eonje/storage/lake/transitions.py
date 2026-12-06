"""전이 계산이 Spark로 하는 읽기·쓰기. 계산은 transform/transitions.py가 한다.

관측과 전이는 Iceberg에, 충전기 상태는 Postgres에 있다. 상태 쓰기는 Spark를 거치지 않고
storage/postgres/charger_state.py가 한다.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from eonje.storage.lake.iceberg import EVT_TRANSITION, OBS_STATUS
from eonje.storage.lake.merge import insert_missing
from eonje.storage.lake.spark import jdbc_url
from eonje.storage.postgres.charger_state import StateRow
from eonje.storage.postgres.models import ChargerState
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import partition_date

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_PG_DRIVER = "org.postgresql.Driver"
_FETCH_SIZE = "10000"


@dataclass(frozen=True)
class ObsRange:
    """한 종류(source)의 관측 중 아직 전이로 계산하지 않은 구간. after 초과, upto 이하다."""

    source: str  # delta | full
    after: Watermark | None  # 전이 계산이 끝낸 마지막 run. 없으면 처음부터
    upto: Watermark  # 관측 적재가 끝낸 마지막 run


@dataclass(frozen=True)
class DayMarks:
    """하루치 묶음과, 그 묶음을 끝냈을 때 종류별로 올릴 워터마크."""

    day: date
    marks: dict[str, Watermark]  # source → 그 날짜의 마지막 run


def read_observations(spark: SparkSession) -> DataFrame:
    return spark.table(OBS_STATUS.full_name)


def read_state(spark: SparkSession, database_url: str) -> DataFrame:
    """Postgres의 charger_state를 읽는다. 컬럼은 StateRow와 같다.

    부를 때가 아니라 Spark가 실제로 계산할 때 읽는다. 그래서 하루치 묶음마다 새로 불러야
    앞 묶음이 반영한 상태가 보인다.
    """
    url, user, password = jdbc_url(database_url, schema=None)
    properties = {
        "user": user,
        "password": password,
        "driver": _PG_DRIVER,
        "fetchsize": _FETCH_SIZE,
    }
    state = spark.read.jdbc(url, ChargerState.__tablename__, properties=properties)
    return state.select(*StateRow._fields)


def select_pending(obs: DataFrame, ranges: Sequence[ObsRange]) -> DataFrame:
    """구간에 드는 관측만 고른다. 날짜 조건을 함께 걸어 필요한 파티션만 읽게 한다.

    순서는 워터마크와 같은 (observed_at, run_key)다.
    """
    # pyspark 없이도 이 모듈이 import돼야 해서 여기서 가져온다 (레지스트리가 모든 잡을 import한다)
    from pyspark.sql import functions as F

    def mark(w: Watermark):  # type: ignore[no-untyped-def]
        return F.struct(
            F.lit(w.collected_at).alias("observed_at"), F.lit(w.run_key).alias("run_key")
        )

    position = F.struct("observed_at", "run_key")
    wanted = F.lit(False)
    for r in ranges:
        cond = (
            (F.col("source") == r.source)
            & (F.col("observed_date") <= F.lit(partition_date(r.upto.collected_at)))
            & (position <= mark(r.upto))
        )
        if r.after is not None:
            cond = (
                cond
                & (F.col("observed_date") >= F.lit(partition_date(r.after.collected_at)))
                & (position > mark(r.after))
            )
        wanted = wanted | cond
    return obs.where(wanted)


def day_marks(
    pending: DataFrame, *, at: str = "observed_at", day: str = "observed_date"
) -> list[DayMarks]:
    """골라낸 행을 날짜별 묶음으로 나누고, 묶음마다 종류별 마지막 run을 구한다. 날짜 오름차순.

    at은 순서를 정하는 시각 컬럼, day는 묶음을 나누는 날짜 컬럼이다. 기본값은 관측의 것이고,
    전이를 나눌 때는 detected_at과 그 날짜를 넘긴다 (storage/lake/sessions.py).
    """
    from pyspark.sql import functions as F

    last = F.max(F.struct(F.col(at).alias("at"), "run_key")).alias("last")
    rows = (
        pending.groupBy(F.col(day).alias("day"), "source")
        .agg(last)
        .select(
            "day",
            "source",
            # 시각은 마이크로초 정수로 꺼낸다. collect()가 주는 datetime은 시간대가 없어서
            # 파이썬 프로세스의 시간대에 따라 다른 시각이 된다
            F.unix_micros(F.col("last.at")).alias("micros"),
            F.col("last.run_key").alias("run_key"),
        )
        .collect()
    )
    by_day: dict[date, dict[str, Watermark]] = {}
    for row in rows:
        moment = _EPOCH + timedelta(microseconds=row["micros"])
        by_day.setdefault(row["day"], {})[row["source"]] = Watermark(moment, row["run_key"])
    return [DayMarks(day, by_day[day]) for day in sorted(by_day)]


def state_rows(state: DataFrame) -> Iterator[StateRow]:
    """새 상태(컬럼은 StateRow와 같다)를 드라이버로 가져와 한 행씩 내놓는다.

    toLocalIterator는 파티션 하나씩 가져오므로 전체를 한꺼번에 메모리에 올리지 않는다.
    """
    from pyspark.sql import functions as F

    # day_marks와 같은 이유로 시각은 마이크로초 정수로 꺼낸다
    picked = state.select(
        "stat_id",
        "charger_id",
        "status_code",
        F.unix_micros("observed_at").alias("micros"),
        "run_key",
    )
    for row in picked.toLocalIterator():
        at = _EPOCH + timedelta(microseconds=row["micros"])
        yield StateRow(row["stat_id"], row["charger_id"], row["status_code"], at, row["run_key"])


def merge_transitions(spark: SparkSession, rows: DataFrame, key: tuple[str, ...]) -> int:
    """전이 행을 core.evt_transition에 넣는다. 키가 이미 있는 행은 무시한다 (insert_missing)."""
    return insert_missing(spark, EVT_TRANSITION, key, rows)
