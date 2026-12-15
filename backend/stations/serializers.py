"""충전소 응답의 모양. 컬럼 이름이 응답 이름과 만나는 유일한 자리다.

selector가 만든 결과 객체(selectors.StationDetail)를 받아 값을 옮기기만 한다. DB를 읽지 않고
계산하지 않는다. 없는 값은 필드를 빼지 않고 null로 준다. 필드를 더하는 것은 같은 버전에서
하고, 지우거나 뜻을 바꾸지 않는다 (design.md 9장 "조회 API의 규칙").
"""

from typing import Any

from rest_framework import serializers


class _ReadOnlySerializer(serializers.Serializer[Any]):
    """응답만 만드는 serializer. 입력을 받지 않는다."""


class FacilitySerializer(_ReadOnlySerializer):
    code = serializers.CharField(source="station.kind")
    # label은 DRF Field의 속성과 이름이 같다. 선언한 필드는 클래스에서 빠져 실행에는 문제가 없다
    label = serializers.CharField(source="facility_label")  # type: ignore[assignment]
    detail_code = serializers.CharField(source="station.kind_detail")


class OperatorSerializer(_ReadOnlySerializer):
    id = serializers.CharField(source="busi_id")
    name = serializers.CharField(source="busi_nm")
    phone = serializers.CharField(source="busi_call")


class ChargerCountSerializer(_ReadOnlySerializer):
    total = serializers.IntegerField()
    fast = serializers.IntegerField()
    slow = serializers.IntegerField()


class OutputRangeSerializer(_ReadOnlySerializer):
    min = serializers.IntegerField(source="lowest")
    max = serializers.IntegerField(source="highest")


class ConnectorSerializer(_ReadOnlySerializer):
    code = serializers.CharField(source="charger.chger_type")
    label = serializers.CharField(source="connector_label")  # type: ignore[assignment]


class FloorSerializer(_ReadOnlySerializer):
    type = serializers.CharField(source="floor_type")
    number = serializers.CharField(source="floor_num")


class ChargerStatusSerializer(_ReadOnlySerializer):
    code = serializers.CharField(source="status_code")
    label = serializers.CharField()  # type: ignore[assignment]
    group = serializers.CharField()
    observed_at = serializers.DateTimeField()


class ChargerSerializer(_ReadOnlySerializer):
    id = serializers.CharField(source="charger.charger_id")
    connector = ConnectorSerializer(source="*")
    output_kw = serializers.IntegerField(source="charger.output_kw")
    speed = serializers.CharField(source="charger.speed")
    charging_method = serializers.CharField(source="charger.method")
    floor = FloorSerializer(source="charger")
    status = ChargerStatusSerializer()


class SlotSerializer(_ReadOnlySerializer):
    dow = serializers.IntegerField()
    hour = serializers.IntegerField()


class PeriodSerializer(_ReadOnlySerializer):
    start = serializers.DateField(source="period_start")
    end = serializers.DateField(source="period_end")
    weeks = serializers.IntegerField()
    min_observable_weeks = serializers.IntegerField()
    computed_at = serializers.DateTimeField()


class CellSerializer(_ReadOnlySerializer):
    dow = serializers.IntegerField()
    hour = serializers.IntegerField()
    rate = serializers.FloatField()
    insufficient = serializers.BooleanField()
    observable_weeks = serializers.IntegerField()
    session_count = serializers.IntegerField()
    avg_session_seconds = serializers.IntegerField()


class OccupancySerializer(_ReadOnlySerializer):
    period = PeriodSerializer()
    session_count = serializers.IntegerField(source="sessions.session_count")
    avg_session_seconds = serializers.IntegerField(source="sessions.avg_session_seconds")
    cells = CellSerializer(many=True)


class StationDetailSerializer(_ReadOnlySerializer):
    """GET /v1/stations/{stat_id}의 본문."""

    id = serializers.CharField(source="station.stat_id")
    name = serializers.CharField(source="station.stat_nm")
    address = serializers.CharField(source="station.addr")
    address_detail = serializers.CharField(source="station.addr_detail")
    location = serializers.CharField(source="station.location")
    lat = serializers.FloatField(source="station.lat")
    lng = serializers.FloatField(source="station.lng")
    sido_code = serializers.CharField(source="station.zcode")
    sigungu_code = serializers.CharField(source="station.zscode")
    facility = FacilitySerializer(source="*")
    operator = OperatorSerializer(source="station")
    opening_hours = serializers.CharField(source="station.use_time")
    free_parking = serializers.BooleanField()
    restricted = serializers.BooleanField()
    restriction_detail = serializers.CharField(source="station.limit_detail")
    note = serializers.CharField(source="station.note")
    charger_count = ChargerCountSerializer()
    output_kw = OutputRangeSerializer()
    chargers = ChargerSerializer(many=True)
    now = SlotSerializer()
    occupancy = OccupancySerializer()
