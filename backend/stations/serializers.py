"""충전소 응답의 모양과 입력의 이름. 컬럼 이름이 API의 이름과 만나는 유일한 자리다.

응답: selector가 만든 결과 객체(selectors.StationDetail, StationPage, CodeCount)를 받아 값을
옮기기만 한다. DB를 읽지 않고 계산하지 않는다. 없는 값은 필드를 빼지 않고 null로 준다.
필드를 더하는 것은 같은 버전에서 하고, 지우거나 뜻을 바꾸지 않는다
(design.md 9장 "조회 API의 규칙").

입력: 쿼리 파라미터를 읽어 값을 검사하고 selector의 인자 이름으로 옮긴다
(StationListQuerySerializer. design.md 9장 "충전소 목록의 규칙").
"""

from typing import Any

from rest_framework import serializers

from mart.models import Charger

# 한 파라미터에 쉼표로 줄 수 있는 값의 수. 넘으면 400이다
MAX_VALUES = 50
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20
# 검색어의 가장 긴 길이(글자 수). 넘으면 400이다
MAX_QUERY_LENGTH = 50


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
    """칸 하나 (selectors.PatternCell). 값은 cell에, 문장은 그 옆에 있다."""

    dow = serializers.IntegerField(source="cell.dow")
    hour = serializers.IntegerField(source="cell.hour")
    rate = serializers.FloatField(source="cell.rate")
    level = serializers.IntegerField(source="cell.level")
    free_text = serializers.CharField()
    insufficient = serializers.BooleanField(source="cell.insufficient")
    observable_weeks = serializers.IntegerField(source="cell.observable_weeks")
    session_count = serializers.IntegerField(source="cell.session_count")
    avg_session_seconds = serializers.IntegerField(source="cell.avg_session_seconds")


class OccupancySerializer(_ReadOnlySerializer):
    period = PeriodSerializer()
    session_count = serializers.IntegerField(source="sessions.session_count")
    avg_session_seconds = serializers.IntegerField(source="sessions.avg_session_seconds")
    cells = CellSerializer(many=True)


class SentenceSerializer(_ReadOnlySerializer):
    """문장 하나 (sentences.Sentence). kind로 갈라 쓰고 text를 그대로 보여 준다."""

    kind = serializers.CharField()
    text = serializers.CharField()
    highlight = serializers.CharField()


class ConclusionSerializer(_ReadOnlySerializer):
    """결론 문장의 세 자리. all이 있으면 나머지 둘이 null이고, 없으면 둘이 있다."""

    all = SentenceSerializer()
    weekday = SentenceSerializer()
    weekend = SentenceSerializer()


class DaySentenceSerializer(_ReadOnlySerializer):
    """한 요일의 문장 (sentences.DaySentence)."""

    dow = serializers.IntegerField()
    kind = serializers.CharField(source="sentence.kind")
    text = serializers.CharField(source="sentence.text")
    highlight = serializers.CharField(source="sentence.highlight")


class SpeedPatternSerializer(_ReadOnlySerializer):
    """한 종류(급속 또는 완속)의 패턴. charger_count는 전체와 달리 정수 하나다."""

    charger_count = serializers.IntegerField()
    conclusion = ConclusionSerializer()
    days = DaySentenceSerializer(many=True)
    occupancy = OccupancySerializer()


class BySpeedSerializer(_ReadOnlySerializer):
    """종류별 패턴. 그 종류의 집계가 없으면 null이다. 키는 언제나 둘 다 있다."""

    fast = SpeedPatternSerializer()
    slow = SpeedPatternSerializer()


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
    abnormal_count = serializers.IntegerField()
    out_of_service = serializers.BooleanField()
    chargers = ChargerSerializer(many=True)
    now = SlotSerializer()
    conclusion = ConclusionSerializer()
    days = DaySentenceSerializer(many=True)
    occupancy = OccupancySerializer()
    by_speed = BySpeedSerializer()


class StationRowFacilitySerializer(_ReadOnlySerializer):
    """목록의 시설. 상세와 달리 detail_code가 없다."""

    code = serializers.CharField(source="station.kind")
    label = serializers.CharField(source="facility_label")  # type: ignore[assignment]


class SummarySerializer(_ReadOnlySerializer):
    """목록 한 줄의 한마디 (sentences.Sentence).

    밑줄을 칠 부분이 없는 문장이라 highlight는 내보내지 않는다.
    """

    kind = serializers.CharField()
    text = serializers.CharField()


class DayOccupancySerializer(_ReadOnlySerializer):
    """목록 한 줄의 점유. 집계가 없는 충전소는 객체가 아니라 null이다."""

    today = serializers.ListField(child=serializers.FloatField(allow_null=True))
    today_levels = serializers.ListField(child=serializers.IntegerField(allow_null=True))

    def get_attribute(self, instance: Any) -> Any:
        # DRF는 여기서 None을 받으면 필드를 null로 내보낸다. today만 null인 객체가 되지 않게 한다
        return None if instance.today is None else instance


class StationRowSerializer(_ReadOnlySerializer):
    """목록의 한 줄. 이름은 상세와 같다: 한 필드가 두 주소에서 다른 이름을 갖지 않는다."""

    id = serializers.CharField(source="station.stat_id")
    name = serializers.CharField(source="station.stat_nm")
    address = serializers.CharField(source="station.addr")
    lat = serializers.FloatField(source="station.lat")
    lng = serializers.FloatField(source="station.lng")
    sigungu_code = serializers.CharField(source="station.zscode")
    facility = StationRowFacilitySerializer(source="*")
    restricted = serializers.BooleanField()
    charger_count = ChargerCountSerializer()
    abnormal_count = serializers.IntegerField()
    out_of_service = serializers.BooleanField()
    summary = SummarySerializer()
    occupancy = DayOccupancySerializer(source="*")


class StationListSerializer(_ReadOnlySerializer):
    """GET /v1/stations의 본문. 집계를 돌린 적이 없으면 period는 null이다."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    now = SlotSerializer()
    period = PeriodSerializer()
    results = StationRowSerializer(source="stations", many=True)


class CodeCountSerializer(_ReadOnlySerializer):
    """필터의 선택지 한 줄 (selectors.CodeCount). 표에 없는 코드는 label이 null이다."""

    code = serializers.CharField()
    label = serializers.CharField()  # type: ignore[assignment]
    station_count = serializers.IntegerField()


class CodeCountListSerializer(_ReadOnlySerializer):
    """GET /v1/districts와 /v1/facilities의 본문. 줄의 목록을 받아 results 아래에 둔다.

    목록을 그대로 내보내지 않는다: 본문이 객체여야 나중에 필드를 더할 수 있다.
    results는 충전소 목록과 같은 이름이다.
    """

    results = CodeCountSerializer(source="*", many=True)


class CommaSeparatedField(serializers.Field[list[str], str, str, Any]):
    """쉼표로 이은 값들을 목록으로 읽는다 (`a,b,c`). 앞뒤 공백과 빈 조각은 버린다.

    조각이 하나도 남지 않으면 빈 목록이다: 거르지 않는다는 뜻이다. 값을 고치거나 표와 맞춰 보지
    않는다. 없는 코드는 오류가 아니라 결과가 없는 것이다.
    """

    default_error_messages = {
        "invalid": "Not a valid string.",
        "null_characters": "Null characters are not allowed.",
        "too_many": "Ensure this parameter has no more than {max_values} values.",
    }

    def to_internal_value(self, data: str) -> list[str]:
        if not isinstance(data, str):
            self.fail("invalid")
        # NUL 문자는 Postgres가 글자 값으로 받지 않는다. 그대로 보내면 500이다
        if "\x00" in data:
            self.fail("null_characters")
        values = [value for value in (piece.strip() for piece in data.split(",")) if value]
        if len(values) > MAX_VALUES:
            self.fail("too_many", max_values=MAX_VALUES)
        return values

    def to_representation(self, value: list[str]) -> str:
        return ",".join(value)


class TrueFalseField(serializers.Field[bool, str, str, Any]):
    """`true`와 `false`만 받는 불리언. 그 밖의 값은 400이다.

    DRF의 BooleanField는 1, yes, on, t도 받는다. 받는 값을 둘로 좁혀 둔다.
    """

    default_error_messages = {"invalid": "Must be one of: true, false."}

    def to_internal_value(self, data: str) -> bool:
        if data == "true":
            return True
        if data == "false":
            return False
        self.fail("invalid")

    def to_representation(self, value: bool) -> str:
        return "true" if value else "false"


class SearchTermsField(serializers.Field[list[str], str, str, Any]):
    """검색어를 낱말의 목록으로 읽는다. 띄어쓰기로 나누고 빈 조각은 버린다.

    길이는 앞뒤 공백을 뺀 글자 수로 잰다. 공백뿐이면 빈 목록이다: 검색하지 않는다는 뜻이다.
    낱말을 고치지 않는다 (대소문자를 가리지 않는 것은 찾는 쪽이 한다).
    """

    default_error_messages = {
        "invalid": "Not a valid string.",
        "null_characters": "Null characters are not allowed.",
        "too_long": "Ensure this parameter has no more than {max_length} characters.",
    }

    def to_internal_value(self, data: str) -> list[str]:
        if not isinstance(data, str):
            self.fail("invalid")
        # NUL 문자는 Postgres가 글자 값으로 받지 않는다. 그대로 보내면 500이다
        if "\x00" in data:
            self.fail("null_characters")
        text = data.strip()
        if len(text) > MAX_QUERY_LENGTH:
            self.fail("too_long", max_length=MAX_QUERY_LENGTH)
        return text.split()

    def to_representation(self, value: list[str]) -> str:
        return " ".join(value)


class StationListQuerySerializer(serializers.Serializer[Any]):
    """GET /v1/stations의 쿼리 파라미터. 검사한 값은 selectors.station_list의 인자 이름으로 나온다.

    파라미터의 이름은 응답의 이름이고 (sigungu_code, facility), source가 모델의 이름이다.
    주지 않았거나 빈 값이면 기본값이다. 여기 없는 파라미터는 읽지 않는다 (오류가 아니다).
    같은 이름을 되풀이하면 마지막 값만 읽는다. 틀린 값은 ValidationError다 (400 invalid).
    """

    sigungu_code = CommaSeparatedField(source="zscodes", required=False, default=list)
    facility = CommaSeparatedField(source="kinds", required=False, default=list)
    # 기본 문장은 받은 값을 그대로 되돌려 준다. 고정한 문장으로 바꾼다
    speed = serializers.ChoiceField(
        choices=[(speed, speed.label) for speed in Charger.Speed],
        required=False,
        default=None,
        error_messages={"invalid_choice": "Must be one of: fast, slow."},
    )
    restricted = TrueFalseField(required=False, default=None)
    q = SearchTermsField(source="terms", required=False, default=list)
    page = serializers.IntegerField(required=False, default=1, min_value=1)
    # 범위를 넘는 값을 조용히 줄이지 않는다: 부르는 쪽이 받은 줄 수를 잘못 믿는다
    page_size = serializers.IntegerField(
        required=False, default=DEFAULT_PAGE_SIZE, min_value=1, max_value=MAX_PAGE_SIZE
    )
