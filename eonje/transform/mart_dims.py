"""차원의 현재 버전 → 마트의 충전소·충전기 행. 순수 함수: DataFrame in → DataFrame out, I/O 없음.

mart.station·mart.charger는 서빙하는 지역의 충전소와 그 충전기를 차원에서 복사한 것이다.
컬럼 이름은 차원의 것을 그대로 쓴다. 값을 바꾸는 것은 둘이다: 급속/완속(speed)을 계산하고,
충전소 이름(stat_nm)을 다듬는다 (design.md 6장 "copy-dims 규칙", "충전소 이름의 정리").
"""

from __future__ import annotations

from collections.abc import Sequence

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

from eonje.transform.text import clean_station_name

FAST = "fast"
SLOW = "slow"

# backend/mart/models.py의 컬럼과 같아야 한다 (id는 DB가 채우므로 없다)
STATION_COLUMNS = (
    "stat_id",
    "stat_nm",
    "addr",
    "addr_detail",
    "location",
    "lat",
    "lng",
    "zcode",
    "zscode",
    "kind",
    "kind_detail",
    "busi_id",
    "busi_nm",
    "busi_call",
    "use_time",
    "parking_free",
    "limit_yn",
    "limit_detail",
    "note",
)
CHARGER_COLUMNS = (
    "stat_id",
    "charger_id",
    "chger_type",
    "output_kw",
    "method",
    "floor_type",
    "floor_num",
    "del_yn",
    "speed",
)


def charger_speed(output_kw: Column, *, fast_min_kw: int) -> Column:
    """출력(kW) → 급속/완속. fast_min_kw 이상이면 fast, 미만이면 slow, 출력을 모르면 NULL이다.

    mart.charger.speed와 속도별 집계(transform/occupancy.py)가 함께 쓴다. 두 곳이 다르게
    가르면 충전기 대수와 패턴이 어긋난다 (design.md 6장 "속도별 충전소 집계").
    """
    return F.when(output_kw >= fast_min_kw, FAST).when(output_kw < fast_min_kw, SLOW)


def mart_stations(stations: DataFrame, *, zcodes: Sequence[str]) -> DataFrame:
    """core.dim_station → mart.station의 행. 결과 컬럼은 STATION_COLUMNS다.

    현재 버전(is_current)이면서 시도 코드(zcode)가 zcodes에 있는 충전소만 남긴다.
    zcodes가 비어 있으면 실패한다. 빈 목록을 전국으로 읽으면 설정이 빠졌을 때 전부 복사한다.
    이름(stat_nm)은 다듬은 것이다. 다른 컬럼은 차원의 값 그대로다.
    """

    if not zcodes:
        raise ValueError("zcodes is empty: set EONJE_SERVE_ZCODES to the regions to serve")
    return (
        stations.where(F.col("is_current") & F.col("zcode").isin(*zcodes))
        .withColumn("stat_nm", clean_station_name(F.col("stat_nm")))
        .select(*STATION_COLUMNS)
    )


def mart_chargers(chargers: DataFrame, stations: DataFrame, *, fast_min_kw: int) -> DataFrame:
    """core.dim_charger → mart.charger의 행. 결과 컬럼은 CHARGER_COLUMNS다.

    stations는 mart_stations의 결과다. 현재 버전이면서 그 충전소에 속한 충전기만 남긴다.
    마트에는 외래 키 제약이 없어, 없는 충전소를 가리키는 충전기를 여기서 걸러야 한다.
    speed는 출력이 fast_min_kw 이상이면 fast, 미만이면 slow, 출력을 모르면 NULL이다.
    삭제 표시(del_yn)는 거르지 않는다.
    """
    return (
        chargers.where(F.col("is_current"))
        .join(stations.select("stat_id"), "stat_id", "left_semi")
        .withColumn("speed", charger_speed(F.col("output_kw"), fast_min_kw=fast_min_kw))
        .select(*CHARGER_COLUMNS)
    )
