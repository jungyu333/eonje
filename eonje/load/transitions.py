"""관측(stg.obs_status)에서 전이(core.evt_transition)를 만들고 충전기 상태를 올리는 흐름.

아직 계산하지 않은 관측을 날짜별 묶음으로 처리한다. 상태 변경분과 마스터 관측을 한 묶음에서
함께 본다. 묶음마다 순서는 이렇다 (design.md 7장 "저장소를 넘는 쓰기").

1. 지금의 charger_state와 비교해 전이와 새 상태를 계산한다
2. 전이를 Iceberg에 넣는다. 키가 이미 있는 행은 무시된다
3. 새 상태와 워터마크를 Postgres 트랜잭션 하나로 반영한다 (commit)

2와 3 사이에 죽으면 상태가 그대로라서, 다시 돌 때 같은 전이를 계산하고 2가 중복을 무시한다.
반대 순서는 안 된다. 상태를 먼저 올리고 죽으면 다시 돌 때 전이가 나오지 않아 영영 잃는다.

상태 읽기(read_state)와 Postgres 반영(commit)은 밖에서 받는다. Postgres 없이 Spark만으로
테스트하기 위해서다. 실제 연결은 derive_transitions 잡이 한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from eonje.storage.lake.transitions import (
    ObsRange,
    day_marks,
    merge_transitions,
    select_pending,
    state_rows,
)
from eonje.storage.postgres.charger_state import StateRow
from eonje.storage.postgres.watermark import Watermark
from eonje.transform.transitions import TRANSITION_KEY, next_state, steps, transitions

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DayResult:
    """하루치 묶음을 처리한 결과."""

    day: date  # 관측 날짜 (KST)
    transitions: int  # 넘긴 전이 행 수. 이미 있어서 무시된 행도 센다
    states: int  # 넣거나 바꾼 charger_state 행 수


def derive_transitions(
    spark: SparkSession,
    obs: DataFrame,
    ranges: Sequence[ObsRange],
    *,
    read_state: Callable[[], DataFrame],
    commit: Callable[[Iterator[StateRow], Mapping[str, Watermark]], int],
) -> list[DayResult]:
    """ranges에 드는 관측으로 전이를 만든다. 결과는 날짜마다 하나이고 오래된 날짜부터다.

    obs는 stg.obs_status다. read_state는 부를 때마다 지금의 charger_state를 돌려줘야 한다.
    commit은 새 상태와, 종류(source)별로 올릴 워터마크를 받아 한 트랜잭션으로 반영하고
    바꾼 상태 행 수를 돌려준다.
    """
    from pyspark.sql import functions as F

    pending = select_pending(obs, ranges)
    results: list[DayResult] = []
    for batch in day_marks(pending):
        day_obs = pending.where(F.col("observed_date") == F.lit(batch.day))
        # 전이와 새 상태가 같은 계산 결과에서 나와야 한다. 붙잡아 두지 않으면 둘이 따로 계산된다
        stepped = steps(day_obs, read_state()).persist()
        try:
            found = merge_transitions(spark, transitions(stepped), TRANSITION_KEY)
            changed = commit(state_rows(next_state(stepped)), batch.marks)  # Iceberg에 쓴 뒤에
        finally:
            stepped.unpersist()

        result = DayResult(batch.day, found, changed)
        log.info("derived %s: %d transitions, %d states", result.day, found, changed)
        results.append(result)
    return results
