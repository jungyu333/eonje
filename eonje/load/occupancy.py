"""점유 집계를 계산해 마트를 바꾸는 흐름.

바꾸는 테이블은 agg_occupancy_hourly, agg_station_hourly, agg_station_speed_hourly, agg_period다.

순서는 이렇다.

1. 상태 변경분 run의 manifest에서 기간 안의 본 시간을 고른다 (load/observed.py)
2. 충전소와 충전기를 고르고 요일×시간 값을 계산한다 (transform/occupancy.py)
3. 네 스테이징 테이블에 쓴다 (stage)
4. 큰 테이블 셋의 새 테이블을 만들어 넣어 둔다 (prepare). 조회를 막지 않는다
5. 네 테이블을 한 트랜잭션으로 바꾼다 (replace)

5 전에 죽으면 마트는 이전 내용 그대로이고, 다음 실행이 스테이징과 새 테이블을 다시 만든다.
매번 기간 전체를 다시 계산해 통째로 바꾸므로 몇 번을 돌려도 결과가 같다. 워터마크는 없다.

고른 충전기와 계산 결과는 한 번만 계산해 고정한다 (freeze). 계산 결과는 충전기 행, 충전소 행,
속도별 충전소 행에 세 번 쓰인다. 그때마다 차원과 세션을 다시 읽으면 사이에 바뀐 것 때문에
테이블끼리 어긋날 수 있다.

스테이징 쓰기(stage), 준비(prepare), 교체(replace)는 밖에서 받는다. Postgres 없이 Spark만으로
테스트하기 위해서다. 기간을 정하고 변환이 거기까지 왔는지 보는 것은 agg_occupancy 잡이 한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from eonje.load.observed import AggWindow, HourCell, Interval, hour_cells, observed_intervals
from eonje.storage.lake.merge import freeze
from eonje.storage.postgres.mart import MartTable
from eonje.storage.raw.run import RunManifest
from eonje.timeutil import require_aware
from eonje.transform.mart_dims import mart_stations
from eonje.transform.occupancy import (
    CHARGER_HOURLY_COLUMNS,
    STATION_HOURLY_COLUMNS,
    STATION_SPEED_HOURLY_COLUMNS,
    charger_rows,
    known_chargers,
    occupancy,
    station_rows,
    station_speed_rows,
)

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

log = logging.getLogger(__name__)

# backend/mart/models.py의 AggPeriod 컬럼과 같아야 한다 (id는 DB가 채우므로 없다)
PERIOD_COLUMNS = ("period_start", "period_end", "weeks", "computed_at", "min_observable_weeks")

# 큰 테이블 셋은 새 테이블과 바꿔 끼운다 (design.md 6장 "큰 테이블의 교체")
CHARGER_HOURLY = MartTable("agg_occupancy_hourly", CHARGER_HOURLY_COLUMNS, swap=True)
STATION_HOURLY = MartTable("agg_station_hourly", STATION_HOURLY_COLUMNS, swap=True)
STATION_SPEED_HOURLY = MartTable(
    "agg_station_speed_hourly", STATION_SPEED_HOURLY_COLUMNS, swap=True
)
PERIOD = MartTable("agg_period", PERIOD_COLUMNS)
# 교체는 이 순서대로 테이블을 잠근다. 먼저 잠근 테이블은 뒤의 잠금을 기다리는 동안에도 잠겨
# 있으므로 덜 읽히는 것부터 둔다: 충전기별(API가 읽지 않는다), 속도별(상세와 speed로 거른 목록),
# 충전소별(모든 목록과 상세). agg_period는 순서와 상관없이 바꿔 끼운 뒤에 비운다
# (design.md 6장 "속도별 충전소 집계", 9장 "패턴에 더한 것")
TABLES = (CHARGER_HOURLY, STATION_SPEED_HOURLY, STATION_HOURLY, PERIOD)


class NothingObservedError(RuntimeError):
    """기간 안에 본 시간이 없다. 그대로 계산하면 모든 칸이 0인 집계로 마트를 덮는다."""


@dataclass(frozen=True)
class AggResult:
    """마트에 넣은 행 수와 기간 안에서 본 시간."""

    charger_rows: int
    station_rows: int
    station_speed_rows: int
    observed_seconds: int


def aggregate_occupancy(
    stations: DataFrame,
    chargers: DataFrame,
    sessions: DataFrame,
    manifests: Iterable[RunManifest],
    *,
    window: AggWindow,
    status_period: timedelta,
    zcodes: Sequence[str],
    week_min_seconds: int,
    min_observable_weeks: int,
    fast_min_kw: int,
    now: datetime,
    stage: Callable[[DataFrame, MartTable], None],
    prepare: Callable[[Sequence[MartTable]], None],
    replace: Callable[[Sequence[MartTable]], Mapping[str, int]],
) -> AggResult:
    """기간의 점유 집계를 계산해 마트의 네 테이블을 바꾸고, 넣은 행 수를 돌려준다.

    stations와 chargers는 core.dim_station, core.dim_charger다. sessions는 기간에 걸친 세션이고
    manifests는 상태 변경분 run의 것이다 (기간 밖의 것이 섞여 있어도 된다). now는 agg_period에
    적을 계산 시각이다. fast_min_kw는 급속으로 치는 가장 낮은 출력이고 mart.charger.speed를
    만들 때와 같은 값이어야 한다.

    stage는 행을 테이블의 스테이징에 쓴다. prepare는 바꿔 끼울 테이블의 새 테이블을 만들어
    두고, replace는 넘긴 테이블들을 한꺼번에 바꾼 뒤 테이블별 행 수를 돌려준다.

    기간 안에 본 시간이 없으면 NothingObservedError를 내고 아무것도 쓰지 않는다. 쓸 행이 없으면
    prepare나 replace가 실패하고 마트는 그대로 남는다.
    """
    require_aware("now", now)
    intervals = observed_intervals(manifests, window=window, period=status_period)
    if not intervals:
        raise NothingObservedError(
            f"no observed time between {window.start_date} and {window.end_date}: "
            "the mart is left unchanged"
        )
    cells = hour_cells(intervals, window=window)
    observed_seconds = sum(i.seconds for i in intervals)

    spark = chargers.sparkSession
    served = freeze(mart_stations(stations, zcodes=zcodes))
    known = freeze(known_chargers(chargers, served))
    occ = freeze(
        occupancy(
            known,
            sessions,
            _cell_frame(spark, cells),
            _interval_frame(spark, intervals),
            start=window.start,
            end=window.end,
            week_min_seconds=week_min_seconds,
        )
    )

    stage(charger_rows(occ), CHARGER_HOURLY)
    stage(station_rows(occ, known), STATION_HOURLY)
    stage(station_speed_rows(occ, known, fast_min_kw=fast_min_kw), STATION_SPEED_HOURLY)
    stage(_period_frame(spark, window, now, min_observable_weeks), PERIOD)
    prepare(TABLES)
    inserted = replace(TABLES)

    result = AggResult(
        charger_rows=inserted[CHARGER_HOURLY.name],
        station_rows=inserted[STATION_HOURLY.name],
        station_speed_rows=inserted[STATION_SPEED_HOURLY.name],
        observed_seconds=observed_seconds,
    )
    log.info(
        "occupancy replaced for %s..%s: %d charger rows, %d station rows, "
        "%d station speed rows, observed %d of %d s",
        window.start_date,
        window.end_date,
        result.charger_rows,
        result.station_rows,
        result.station_speed_rows,
        observed_seconds,
        int((window.end - window.start).total_seconds()),
    )
    return result


def _cell_frame(spark: SparkSession, cells: Sequence[HourCell]) -> DataFrame:
    """기간의 한 시간 칸. transform/occupancy.py가 받는 cells의 모양이다."""
    return spark.createDataFrame(
        [(c.start, c.dow, c.hour, c.week, c.observed_seconds) for c in cells],
        "cell_start timestamp, dow int, hour int, week int, observed_seconds bigint",
    )


def _interval_frame(spark: SparkSession, intervals: Sequence[Interval]) -> DataFrame:
    """본 시간의 토막. transform/occupancy.py가 받는 intervals의 모양이다."""
    return spark.createDataFrame(
        [(i.start, i.end) for i in intervals], "obs_start timestamp, obs_end timestamp"
    )


def _period_frame(
    spark: SparkSession, window: AggWindow, now: datetime, min_observable_weeks: int
) -> DataFrame:
    """agg_period의 한 행."""
    return spark.createDataFrame(
        [(window.start_date, window.end_date, window.weeks, now, min_observable_weeks)],
        "period_start date, period_end date, weeks int, computed_at timestamp, "
        "min_observable_weeks int",
    )
