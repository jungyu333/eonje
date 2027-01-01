"""마트 테이블. 집계 잡(Spark)이 쓰고 조회 API가 읽는다.

테이블 이름과 컬럼이 eonje(파이프라인)와 backend가 만나는 유일한 지점이다. 그래서 이름을
db_table로 고정하고, 컬럼 이름은 DW의 내부 이름(stat_id, charger_id, ...)을 그대로 쓴다.
코드 값(kind, chger_type, Y/N)은 받은 그대로 두고 뜻은 응답을 만들 때 붙인다.

테이블 사이에 DB 외래 키 제약을 두지 않는다 (db_constraint=False). 집계 잡이 테이블을 통째로
교체하므로 순서와 TRUNCATE가 제약에 걸리지 않게 한다. id는 교체 때마다 바뀌므로 밖으로
내보내지 않는다 (design.md 6장).
"""

from django.db import models
from django.db.models import F, Q, Value


class Station(models.Model):
    """충전소. core.dim_station의 현재 버전을 복사한 것이다.

    stat_nm만 차원의 값과 다를 수 있다: 파이프라인이 복사하면서 이름을 다듬는다
    (design.md 6장 "충전소 이름의 정리").
    """

    stat_id = models.TextField(primary_key=True)
    stat_nm = models.TextField(null=True)
    addr = models.TextField(null=True)
    addr_detail = models.TextField(null=True)
    location = models.TextField(null=True)
    lat = models.FloatField(null=True)
    lng = models.FloatField(null=True)
    zcode = models.TextField(null=True)
    zscode = models.TextField(null=True)
    kind = models.TextField(null=True)
    kind_detail = models.TextField(null=True)
    busi_id = models.TextField(null=True)
    busi_nm = models.TextField(null=True)
    busi_call = models.TextField(null=True)
    use_time = models.TextField(null=True)
    parking_free = models.TextField(null=True)
    limit_yn = models.TextField(null=True)
    limit_detail = models.TextField(null=True)
    note = models.TextField(null=True)

    class Meta:
        db_table = "station"
        indexes = [
            models.Index(fields=["zscode"], name="station_zscode_idx"),
            models.Index(fields=["kind"], name="station_kind_idx"),
        ]

    def __str__(self) -> str:
        return self.stat_id


class Charger(models.Model):
    """충전기. core.dim_charger의 현재 버전을 복사한 것이다."""

    class Speed(models.TextChoices):
        FAST = "fast"
        SLOW = "slow"

    station = models.ForeignKey(
        Station,
        on_delete=models.DO_NOTHING,
        db_column="stat_id",
        db_constraint=False,
        db_index=False,
        related_name="chargers",
    )
    charger_id = models.TextField()
    chger_type = models.TextField(null=True)
    output_kw = models.IntegerField(null=True)
    method = models.TextField(null=True)
    floor_type = models.TextField(null=True)
    floor_num = models.TextField(null=True)
    del_yn = models.TextField(null=True)
    speed = models.TextField(null=True, choices=Speed.choices)

    class Meta:
        db_table = "charger"
        constraints = [
            models.UniqueConstraint(fields=["station", "charger_id"], name="charger_key_uniq"),
            models.CheckConstraint(
                condition=Q(speed__in=["fast", "slow"]), name="charger_speed_known"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.station_id}/{self.charger_id}"


class HourlyMeasures(models.Model):
    """요일×시간 칸 하나의 값. 시간별 집계 테이블 셋이 같이 쓴다.

    dow는 1=월 ... 7=일 (ISO, core.dim_date.day_of_week와 같다). hour는 KST 0~23.
    점유율은 저장하지 않는다: occupied_seconds / observable_seconds.
    """

    dow = models.PositiveSmallIntegerField()
    hour = models.PositiveSmallIntegerField()
    occupied_seconds = models.PositiveBigIntegerField()
    observable_seconds = models.PositiveBigIntegerField()
    observable_weeks = models.PositiveSmallIntegerField()
    session_count = models.PositiveIntegerField()
    avg_session_seconds = models.PositiveIntegerField(null=True)

    class Meta:
        abstract = True


def _cell_checks(prefix: str) -> list[models.CheckConstraint]:
    return [
        models.CheckConstraint(condition=Q(dow__gte=1, dow__lte=7), name=f"{prefix}_dow_range"),
        models.CheckConstraint(condition=Q(hour__gte=0, hour__lte=23), name=f"{prefix}_hour_range"),
    ]


class AggOccupancyHourly(HourlyMeasures):
    """충전기 × 요일 × 시간. 최근 N주를 하루 한 번 통째로 다시 계산한다."""

    station = models.ForeignKey(
        Station,
        on_delete=models.DO_NOTHING,
        db_column="stat_id",
        db_constraint=False,
        db_index=False,
        related_name="+",
    )
    charger_id = models.TextField()

    class Meta:
        db_table = "agg_occupancy_hourly"
        constraints = [
            models.UniqueConstraint(
                fields=["station", "charger_id", "dow", "hour"],
                name="agg_occupancy_hourly_key_uniq",
            ),
            *_cell_checks("agg_occupancy_hourly"),
        ]

    def __str__(self) -> str:
        return f"{self.station_id}/{self.charger_id} dow={self.dow} hour={self.hour}"


class AggStationHourly(HourlyMeasures):
    """충전소 × 요일 × 시간. 충전기의 시간을 합친 값이다 (점유율의 평균이 아니다)."""

    station = models.ForeignKey(
        Station,
        on_delete=models.DO_NOTHING,
        db_column="stat_id",
        db_constraint=False,
        db_index=False,
        related_name="+",
    )

    class Meta:
        db_table = "agg_station_hourly"
        constraints = [
            models.UniqueConstraint(
                fields=["station", "dow", "hour"], name="agg_station_hourly_key_uniq"
            ),
            *_cell_checks("agg_station_hourly"),
        ]

    def __str__(self) -> str:
        return f"{self.station_id} dow={self.dow} hour={self.hour}"


class AggStationSpeedHourly(HourlyMeasures):
    """충전소 × 급속/완속 × 요일 × 시간. 그 속도의 충전기만 합친 값이다 (FR-13).

    값의 정의는 AggStationHourly와 같다. 출력을 모르는 충전기(speed가 NULL)는 어느 쪽에도
    들어 있지 않아서, 급속과 완속의 합이 충전소 전체와 다를 수 있다 (design.md 6장).
    """

    station = models.ForeignKey(
        Station,
        on_delete=models.DO_NOTHING,
        db_column="stat_id",
        db_constraint=False,
        db_index=False,
        related_name="+",
    )
    speed = models.TextField(choices=Charger.Speed.choices)

    class Meta:
        db_table = "agg_station_speed_hourly"
        constraints = [
            models.UniqueConstraint(
                fields=["station", "speed", "dow", "hour"],
                name="agg_station_speed_hourly_key_uniq",
            ),
            models.CheckConstraint(
                condition=Q(speed__in=["fast", "slow"]), name="agg_station_speed_hourly_speed_known"
            ),
            *_cell_checks("agg_station_speed_hourly"),
        ]

    def __str__(self) -> str:
        return f"{self.station_id}/{self.speed} dow={self.dow} hour={self.hour}"


class AggPeriod(models.Model):
    """집계 테이블이 담은 기간. 행은 하나뿐이고 집계 테이블과 같은 트랜잭션에서 교체된다.

    날짜는 KST이고 period_end도 기간에 들어간다. min_observable_weeks는 계산에 쓴 "부족"
    기준값이다: 집계 잡은 적기만 하고, 판정은 조회 API가 이 값으로 한다 (design.md 6장).
    """

    period_start = models.DateField()
    period_end = models.DateField()
    weeks = models.PositiveSmallIntegerField()
    computed_at = models.DateTimeField()
    min_observable_weeks = models.PositiveSmallIntegerField()

    class Meta:
        db_table = "agg_period"
        constraints = [
            models.CheckConstraint(
                condition=Q(period_start__lte=F("period_end")),
                name="agg_period_start_not_after_end",
            ),
            models.CheckConstraint(condition=Q(weeks__gte=1), name="agg_period_weeks_positive"),
            # 설정 검증(eonje/config.py)과 같은 조건이다. API가 이 값으로 "부족"을 판정한다
            models.CheckConstraint(
                condition=Q(min_observable_weeks__gte=1) & Q(min_observable_weeks__lte=F("weeks")),
                name="agg_period_min_weeks_within_weeks",
            ),
            # 행은 하나뿐이다: 모든 행의 값이 같은 식에 유니크를 걸어 두 번째 행을 막는다.
            # 자연 키가 없는 테이블이라 다른 마트 테이블의 유니크 제약이 하던 일을 이것이 한다
            models.UniqueConstraint(Value(1), name="agg_period_single_row"),
        ]

    def __str__(self) -> str:
        return f"{self.period_start}~{self.period_end} ({self.weeks}w)"
