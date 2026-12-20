"""세션 + 본 시간 → 마트의 점유 집계 행. 순수 함수: DataFrame in → DataFrame out, I/O 없음.

충전기마다 요일×시간 168칸의 값을 낸다 (design.md 6장 "집계 규칙").
- 볼 수 있었던 시간(분모): 본 시간 중, 그 충전기가 차원에 나타난 뒤의 것
- 점유된 시간(분자): 세션이 볼 수 있었던 시간과 겹친 부분. 그래서 점유율이 1을 넘지 않는다
- 세션 수와 평균 길이: 세션이 시작한 칸에 넣는다

입력 표의 모양:
- chargers: stat_id, charger_id, first_seen_at(차원에 처음 나타난 시각), del_yn, output_kw.
  충전기마다 한 행 (known_chargers가 만든다)
- sessions: stat_id, charger_id, started_at, ended_at(진행 중이면 NULL)
- cells: 기간의 모든 한 시간. cell_start, dow, hour, week, observed_seconds (load/observed.py)
- intervals: 본 시간의 토막. obs_start, obs_end. 서로 겹치지 않는다
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

from eonje.timeutil import require_aware
from eonje.transform.mart_dims import charger_speed

CHARGER_KEY = ("stat_id", "charger_id")
CELL = ("dow", "hour")
_MEASURES = (
    "occupied_seconds",
    "observable_seconds",
    "observable_weeks",
    "session_count",
    "avg_session_seconds",
)
# backend/mart/models.py의 컬럼과 같아야 한다 (id는 DB가 채우므로 없다)
CHARGER_HOURLY_COLUMNS = (*CHARGER_KEY, *CELL, *_MEASURES)
STATION_HOURLY_COLUMNS = ("stat_id", *CELL, *_MEASURES)
STATION_SPEED_HOURLY_COLUMNS = ("stat_id", "speed", *CELL, *_MEASURES)

_MICROS = 1_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def known_chargers(chargers: DataFrame, stations: DataFrame) -> DataFrame:
    """core.dim_charger → 집계할 충전기.

    컬럼은 stat_id, charger_id, first_seen_at, del_yn, output_kw다.

    stations는 transform/mart_dims.py의 mart_stations가 고른 충전소다. 현재 버전이면서 그
    충전소에 속한 충전기만 남긴다. mart.charger와 같은 기준이다. first_seen_at은 그 충전기의
    모든 버전 중 가장 이른 valid_from이다. 속성이 바뀌어 새 버전이 생겨도 처음 나타난 때는
    그대로다. del_yn과 output_kw는 현재 버전의 값이고 거르지 않는다 (station_rows와
    station_speed_rows가 본다).
    """
    first_seen = chargers.groupBy(*CHARGER_KEY).agg(F.min("valid_from").alias("first_seen_at"))
    return (
        chargers.where(F.col("is_current"))
        .join(stations.select("stat_id"), "stat_id", "left_semi")
        .join(first_seen, list(CHARGER_KEY))
        .select(*CHARGER_KEY, "first_seen_at", "del_yn", "output_kw")
    )


def occupancy(
    chargers: DataFrame,
    sessions: DataFrame,
    cells: DataFrame,
    intervals: DataFrame,
    *,
    start: datetime,
    end: datetime,
    week_min_seconds: int,
) -> DataFrame:
    """충전기 × 요일 × 시간의 중간 결과. charger_rows, station_rows,
    station_speed_rows가 이것을 받는다.

    start와 end는 기간의 경계다 (end는 들어가지 않는다). 충전기마다 168행이 나오고, 한 번도
    보지 못한 칸도 0으로 들어 있다. 컬럼은 CHARGER_HOURLY_COLUMNS에서 avg_session_seconds를
    빼고 closed_count·closed_seconds(끝난 세션의 수와 전체 길이의 합)를 더한 것이다. 평균은
    충전소로 합친 뒤에도 정확히 내야 해서 나눗셈을 맨 끝으로 미룬다.

    한 칸을 week_min_seconds 이상 본 주만 observable_weeks에 센다.
    """
    require_aware("start", start)
    require_aware("end", end)
    known = chargers.select(
        *CHARGER_KEY, _next_full_hour(F.col("first_seen_at")).alias("observable_from")
    )
    base = _observable(known, cells, start=start, week_min_seconds=week_min_seconds)
    mine = sessions.join(known, list(CHARGER_KEY)).select(
        *CHARGER_KEY, "started_at", "ended_at", "observable_from"
    )
    occupied = _occupied(mine, cells, intervals, start=start, end=end)
    counted = _session_counts(mine, cells, intervals, start=start, end=end)
    key = [*CHARGER_KEY, *CELL]
    return (
        base.join(occupied, key, "left")
        .join(counted, key, "left")
        .na.fill(0, ["occupied_seconds", "session_count", "closed_count", "closed_seconds"])
        .select(
            *key,
            "occupied_seconds",
            "observable_seconds",
            "observable_weeks",
            "session_count",
            "closed_count",
            "closed_seconds",
        )
    )


def charger_rows(occ: DataFrame) -> DataFrame:
    """occupancy의 결과 → mart.agg_occupancy_hourly의 행. 컬럼은 CHARGER_HOURLY_COLUMNS다."""
    return occ.withColumn("avg_session_seconds", _average()).select(*CHARGER_HOURLY_COLUMNS)


def station_rows(occ: DataFrame, chargers: DataFrame) -> DataFrame:
    """occupancy의 결과 → mart.agg_station_hourly의 행. 컬럼은 STATION_HOURLY_COLUMNS다.

    충전기의 시간과 세션 수를 더한다 (점유율의 평균이 아니다). 삭제 표시(del_yn = 'Y')인
    충전기는 뺀다: 없어진 충전기의 비어 있던 시간이 충전소의 점유율을 낮추지 않게 한다.
    observable_weeks는 충전기 중 가장 큰 값이다. 새로 생긴 충전기 하나가 충전소를 '부족'으로
    만들지 않는다. 충전기가 모두 삭제 표시인 충전소는 행이 없다.
    """
    alive = _alive(chargers).select(*CHARGER_KEY)
    return _summed(occ.join(alive, list(CHARGER_KEY), "left_semi"), ["stat_id"]).select(
        *STATION_HOURLY_COLUMNS
    )


def station_speed_rows(occ: DataFrame, chargers: DataFrame, *, fast_min_kw: int) -> DataFrame:
    """occupancy의 결과 → mart.agg_station_speed_hourly의 행.

    컬럼은 STATION_SPEED_HOURLY_COLUMNS다. 충전소의 급속과 완속을 따로 더한다. 더하는 방법은
    station_rows와 같다. 속도는 mart.charger.speed와 같은 함수로 가른다. 출력을 모르는 충전기는
    어느 쪽에도 넣지 않는다: 그래서 급속과 완속의 합이 충전소 전체와 다를 수 있다. 그 속도의
    충전기(삭제 표시 아님)가 없는 충전소는 그 속도의 행이 없다 (design.md 6장 "속도별 충전소
    집계").
    """
    speeds = (
        _alive(chargers)
        .withColumn("speed", charger_speed(F.col("output_kw"), fast_min_kw=fast_min_kw))
        .where(F.col("speed").isNotNull())
        .select(*CHARGER_KEY, "speed")
    )
    return _summed(occ.join(speeds, list(CHARGER_KEY)), ["stat_id", "speed"]).select(
        *STATION_SPEED_HOURLY_COLUMNS
    )


def _alive(chargers: DataFrame) -> DataFrame:
    """삭제 표시(del_yn = 'Y')가 아닌 충전기. del_yn이 NULL이면 남긴다."""
    return chargers.where(F.coalesce(F.col("del_yn"), F.lit("N")) != "Y")


def _summed(occ: DataFrame, by: list[str]) -> DataFrame:
    """충전기 × 칸의 값을 by와 칸으로 묶어 더한다. 충전소 집계 둘이 같은 정의를 쓰게 한다."""
    return (
        occ.groupBy(*by, *CELL)
        .agg(
            F.sum("occupied_seconds").alias("occupied_seconds"),
            F.sum("observable_seconds").alias("observable_seconds"),
            F.max("observable_weeks").alias("observable_weeks"),
            F.sum("session_count").alias("session_count"),
            F.sum("closed_count").alias("closed_count"),
            F.sum("closed_seconds").alias("closed_seconds"),
        )
        .withColumn("avg_session_seconds", _average())
    )


def _observable(
    known: DataFrame, cells: DataFrame, *, start: datetime, week_min_seconds: int
) -> DataFrame:
    """충전기 × 칸의 볼 수 있었던 시간과 본 주 수.

    기간 전부터 있던 충전기는 값이 모두 같다. 그 168행을 한 번만 계산해 붙인다 (충전기 수 ×
    672행을 모으지 않는다). 기간 중에 나타난 충전기만 나타난 뒤의 칸을 따로 센다.
    """
    seconds = F.col("observed_seconds")
    old = known.where(F.col("observable_from") <= _ts(start)).select(*CHARGER_KEY)
    new = known.where(F.col("observable_from") > _ts(start))
    whole = _per_cell(cells, [], seconds, week_min_seconds)
    after = F.when(F.col("cell_start") >= F.col("observable_from"), seconds).otherwise(0)
    part = _per_cell(new.crossJoin(F.broadcast(cells)), list(CHARGER_KEY), after, week_min_seconds)
    return old.crossJoin(F.broadcast(whole)).unionByName(part)


def _per_cell(rows: DataFrame, by: list[str], seconds: Column, week_min_seconds: int) -> DataFrame:
    """시간 하나하나(한 주에 한 번)를 요일×시간 칸으로 모은다."""
    return rows.groupBy(*by, *CELL).agg(
        F.sum(seconds).cast("long").alias("observable_seconds"),
        F.sum(F.when(seconds >= week_min_seconds, 1).otherwise(0))
        .cast("int")
        .alias("observable_weeks"),
    )


def _occupied(
    mine: DataFrame, cells: DataFrame, intervals: DataFrame, *, start: datetime, end: datetime
) -> DataFrame:
    """충전기 × 칸의 점유된 시간. 세션을 기간과 본 시간으로 자른 뒤 한 시간 단위로 나눈다."""
    lo = F.greatest(F.col("started_at"), F.col("observable_from"), _ts(start))
    hi = F.least(F.coalesce(F.col("ended_at"), _ts(end)), _ts(end))
    clipped = mine.select(*CHARGER_KEY, lo.alias("lo"), hi.alias("hi")).where("lo < hi")
    seen = F.broadcast(intervals)
    pieces = clipped.join(
        seen, (F.col("obs_start") < F.col("hi")) & (F.col("obs_end") > F.col("lo"))
    ).select(
        *CHARGER_KEY,
        F.greatest("lo", "obs_start").alias("lo"),
        F.least("hi", "obs_end").alias("hi"),
    )
    # 조각이 걸친 시간마다 한 행. 끝 시각은 들어가지 않으므로 정각에 끝난 조각은 그 전 시간까지다
    last = F.date_trunc("hour", F.col("hi") - F.expr("INTERVAL 1 MICROSECOND"))
    hours = pieces.withColumn(
        "cell_start", F.explode(F.sequence(F.date_trunc("hour", "lo"), last, _hour()))
    )
    micros = F.unix_micros(F.least("hi", F.col("cell_start") + _hour())) - F.unix_micros(
        F.greatest("lo", "cell_start")
    )
    return (
        hours.join(F.broadcast(cells.select("cell_start", *CELL)), "cell_start")
        .groupBy(*CHARGER_KEY, *CELL)
        .agg(F.floor(F.sum(micros) / _MICROS).cast("long").alias("occupied_seconds"))
    )


def _session_counts(
    mine: DataFrame, cells: DataFrame, intervals: DataFrame, *, start: datetime, end: datetime
) -> DataFrame:
    """충전기 × 칸에서 시작한 세션의 수, 그중 끝난 세션의 수와 전체 길이의 합.

    기간 안, 충전기가 나타난 뒤, 본 시간에 시작한 세션만 센다. 길이는 자르지 않은 값이다.

    여기서만 본 시간의 끝 시각을 넣어 센다 (점유된 시간은 끝 시각을 넣지 않는다). 전이의 시각은
    stat_upd_dt를 쓸 수 없으면 수집 시각(collected_at)이고, 그 run이 본 시간은 collected_at에서
    끝난다. 끝을 빼면 다음 run이 빠졌을 때 그 run이 알려 준 세션을 세지 못한다. 그 세션이 든
    칸은 본 시간이 0일 수 있다.
    """
    at = F.col("started_at")
    started = mine.where((at >= _ts(start)) & (at < _ts(end)) & (at >= F.col("observable_from")))
    seen = F.broadcast(intervals)
    in_sight = started.join(
        seen, (F.col("obs_start") <= at) & (at <= F.col("obs_end")), "left_semi"
    )
    closed = F.col("ended_at").isNotNull()
    length = (F.unix_micros("ended_at") - F.unix_micros("started_at")) / _MICROS
    return (
        in_sight.withColumn("cell_start", F.date_trunc("hour", at))
        .join(F.broadcast(cells.select("cell_start", *CELL)), "cell_start")
        .groupBy(*CHARGER_KEY, *CELL)
        .agg(
            F.count(F.lit(1)).cast("int").alias("session_count"),
            F.sum(F.when(closed, 1).otherwise(0)).cast("int").alias("closed_count"),
            F.floor(F.sum(F.when(closed, length).otherwise(0)))
            .cast("long")
            .alias("closed_seconds"),
        )
    )


def _average() -> Column:
    """끝난 세션의 평균 길이(초). 끝난 세션이 없으면 NULL."""
    closed = F.col("closed_count")
    return F.when(closed > 0, F.round(F.col("closed_seconds") / closed).cast("int"))


def _next_full_hour(at: Column) -> Column:
    """at이 정각이면 그대로, 아니면 다음 정각. 충전기가 나타난 시간 칸은 세지 않는다."""
    hour = F.date_trunc("hour", at)
    return F.when(hour == at, at).otherwise(hour + _hour())


def _hour() -> Column:
    """한 시간. Column은 Spark가 뜬 뒤에만 만들 수 있어 모듈 상수로 두지 않는다."""
    return F.expr("INTERVAL 1 HOUR")


def _ts(value: datetime) -> Column:
    """시간대가 있는 datetime → TIMESTAMP 리터럴. 세션 시간대 설정과 무관하게 같은 순간이다."""
    return F.timestamp_micros(F.lit((value - _EPOCH) // timedelta(microseconds=1)))
