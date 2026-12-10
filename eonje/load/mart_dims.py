"""차원의 현재 버전을 마트(mart.station, mart.charger)로 복사하는 흐름.

순서는 이렇다.

1. 차원에서 서빙하는 지역의 충전소와 그 충전기를 고른다 (transform/mart_dims.py)
2. 두 스테이징 테이블에 쓴다 (stage)
3. 두 대상 테이블을 한 트랜잭션으로 바꾼다 (replace)

2와 3 사이에 죽으면 마트는 이전 내용 그대로이고, 다음 실행이 스테이징을 새로 쓴다. 매번
통째로 바꾸므로 몇 번을 돌려도 결과가 같다. 워터마크는 없다.

고른 충전소는 한 번만 계산해 고정한다 (freeze). 충전소 행은 스테이징에 쓸 때와 충전기를 고를
때 두 번 쓰이는데, 그때마다 차원을 다시 읽으면 사이에 차원이 바뀌었을 때 마트에 없는 충전소의
충전기가 들어갈 수 있다. 마트에는 외래 키 제약이 없어 DB가 막아 주지 않는다.

스테이징 쓰기(stage)와 교체(replace)는 밖에서 받는다. Postgres 없이 Spark만으로 테스트하기
위해서다. 실제 연결은 copy_dims 잡이 한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from eonje.storage.lake.merge import freeze
from eonje.storage.postgres.mart import MartTable
from eonje.transform.mart_dims import (
    CHARGER_COLUMNS,
    STATION_COLUMNS,
    mart_chargers,
    mart_stations,
)

if TYPE_CHECKING:
    from pyspark.sql import DataFrame

log = logging.getLogger(__name__)

STATION = MartTable("station", STATION_COLUMNS)
CHARGER = MartTable("charger", CHARGER_COLUMNS)


@dataclass(frozen=True)
class CopyResult:
    """마트에 넣은 행 수."""

    stations: int
    chargers: int


def copy_dims(
    stations: DataFrame,
    chargers: DataFrame,
    *,
    zcodes: Sequence[str],
    fast_min_kw: int,
    stage: Callable[[DataFrame, MartTable], None],
    replace: Callable[[Sequence[MartTable]], Mapping[str, int]],
) -> CopyResult:
    """차원을 마트로 복사하고 넣은 행 수를 돌려준다.

    stations와 chargers는 core.dim_station, core.dim_charger다. stage는 행을 테이블의 스테이징에
    쓰고, replace는 넘긴 테이블들을 스테이징 내용으로 한꺼번에 바꾼 뒤 테이블별 행 수를 돌려준다.
    충전소를 먼저 넘긴다. 쓸 행이 없으면 replace가 실패하고 마트는 그대로 남는다.
    """
    station_rows = freeze(mart_stations(stations, zcodes=zcodes))
    charger_rows = mart_chargers(chargers, station_rows, fast_min_kw=fast_min_kw)

    stage(station_rows, STATION)
    stage(charger_rows, CHARGER)
    inserted = replace([STATION, CHARGER])

    result = CopyResult(stations=inserted[STATION.name], chargers=inserted[CHARGER.name])
    log.info("mart dims replaced: %d stations, %d chargers", result.stations, result.chargers)
    return result
