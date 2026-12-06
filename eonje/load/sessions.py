"""전이(core.evt_transition)에서 세션(core.fact_session)을 만드는 흐름.

아직 세션으로 만들지 않은 전이를 발견한 날짜별 묶음으로 처리한다. 묶음마다 순서는 이렇다.

1. 지금 열려 있는 세션을 읽어 새 전이와 함께 세션 행을 계산한다
2. 세션을 Iceberg에 반영한다. 없는 세션은 넣고, 열려 있던 세션은 닫는다
3. 워터마크를 올린다 (advance)

2와 3 사이에 죽으면 같은 묶음을 다시 처리한다. 이미 넣은 세션은 키가 같아 다시 들어가지 않고,
이미 닫은 세션은 건드리지 않으므로 결과가 같다. 열린 세션은 묶음마다 새로 읽는다. 앞 묶음이
연 세션을 뒤 묶음이 닫아야 하기 때문이다.

워터마크 올리기(advance)는 밖에서 받는다. Postgres 없이 Spark만으로 테스트하기 위해서다.
실제 연결은 upsert_sessions 잡이 한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from eonje.storage.lake.sessions import (
    merge_sessions,
    new_day_marks,
    read_open_sessions,
    select_new,
)
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.watermark import Watermark
from eonje.transform.sessions import SESSION_KEY, sessions

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DayResult:
    """하루치 묶음을 처리한 결과."""

    day: date  # 전이를 발견한 날짜 (KST)
    sessions: int  # 넘긴 세션 행 수 (새 세션 + 닫은 세션). 이미 반영돼 있던 행도 센다


def upsert_sessions(
    spark: SparkSession,
    trans: DataFrame,
    ranges: Sequence[ObsRange],
    *,
    advance: Callable[[Mapping[str, Watermark]], None],
) -> list[DayResult]:
    """ranges에 드는 전이로 세션을 만든다. 결과는 날짜마다 하나이고 오래된 날짜부터다.

    trans는 core.evt_transition이다. advance는 종류(source)별로 올릴 워터마크를 받아 기록한다.
    """
    from pyspark.sql import functions as F

    new = select_new(trans, ranges)
    results: list[DayResult] = []
    for batch in new_day_marks(new):
        day_new = new.where(F.col("detected_date") == F.lit(batch.day)).drop("detected_date")
        rows = sessions(read_open_sessions(spark), day_new)
        count = merge_sessions(spark, rows, SESSION_KEY)
        advance(batch.marks)  # Iceberg에 쓴 뒤에 올린다

        result = DayResult(batch.day, count)
        log.info("sessions %s: %d rows", result.day, count)
        results.append(result)
    return results
