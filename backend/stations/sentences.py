"""화면에 그대로 쓰는 한국어 문장. 점유율과 충전기 수를 받아 말로 옮긴다. DB를 읽지 않는다.

문장의 규칙은 web-design.md 7장 "데이터 그림의 규칙"과 8장 "말투"에 있고, 응답의 모양은
design.md 9장 "패턴에 더한 것"에 있다. 기준값은 설정이 아니라 설계다: 바꾸면 그 문서와 함께 바뀐다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class Kind(StrEnum):
    """문장의 종류. 화면은 글이 아니라 이 값으로 갈라 쓴다. 한번 내보낸 값은 바꾸지 않는다."""

    FREE = "free"
    NO_DATA = "no_data"
    OUT_OF_SERVICE = "out_of_service"
    BUSY = "busy"
    QUIET = "quiet"
    MOSTLY_FREE = "mostly_free"
    MOSTLY_FULL = "mostly_full"
    ALL_DAY = "all_day"


@dataclass(frozen=True, slots=True)
class Sentence:
    """문장 하나. highlight는 text 안에서 밑줄을 칠 부분이고 없으면 None이다."""

    kind: Kind
    text: str
    highlight: str | None


@dataclass(frozen=True, slots=True)
class Conclusion:
    """결론 문장의 세 자리. 평일과 주말이 같으면 all만 있고, 다르면 weekday와 weekend만 있다.

    오늘이 어느 쪽인지는 화면이 고른다: 여기서 고르면 금요일에 캐시된 응답이 토요일에 틀린다.
    """

    all: Sentence | None
    weekday: Sentence | None
    weekend: Sentence | None


@dataclass(frozen=True, slots=True)
class DaySentence:
    """한 요일의 문장. dow는 1=월 ... 7=일."""

    dow: int
    sentence: Sentence


# 시간별 점유율 24개 (0시~23시). 값이 없는 시간은 None이다 (occupancy.profile)
Profile = Sequence[float | None]


@dataclass(frozen=True, slots=True)
class Profiles:
    """결론 문장이 읽는 세 묶음: 평일(월~금), 주말(토·일), 일주일 전체."""

    weekday: Profile
    weekend: Profile
    week: Profile


OUT_OF_SERVICE_TEXT = "지금은 충전기가 모두 고장 상태예요"
NO_DATA_TEXT = "아직 기록이 충분하지 않아요"

# 점유율은 소수 넷째 자리까지다 (occupancy.py). 만분의 일로 옮겨 정수로 계산한다:
# 0.25와 0.75 같은 경계가 소수 계산의 오차로 흔들리지 않는다
_SCALE = 10_000
# 충전기가 이보다 적으면 한 대가 큰 몫이라 반올림하지 않고 사이로 말한다
_FEW_CHARGERS = 4
# 빈 대수의 소수 부분이 이 사이이면 "1~2대"처럼 말한다
_BETWEEN = (2_500, 7_500)
# 한 대뿐인 곳은 대수로 말할 수 없어 점유율을 다섯으로 갈라 말로 옮긴다 (그 값 미만이면 그 말)
_SINGLE_CHARGER = (
    (1_250, "거의 늘 비어 있어요"),
    (3_750, "비어 있을 때가 더 많아요"),
    (6_250, "절반쯤 비어 있어요"),
    (8_750, "차 있을 때가 더 많아요"),
)
_SINGLE_CHARGER_FULL = "거의 늘 차 있어요"

# 결론 문장의 기준값 (web-design.md 7장 "결론 문장"). 실제 충전소 열한 곳을 보고 정한 값이다
# 값이 있는 시간이 이보다 적은 묶음은 말하지 않는다
_MIN_KNOWN_HOURS = 12
# 높은 값과 낮은 값을 잡을 때 양 끝에서 버리는 시간의 수. 한 시간짜리 틈을 말하지 않는다
_TRIMMED_HOURS = 2
# 말의 경계. 단계의 30%, 60%와 같다 (occupancy.LEVEL_BOUNDS)
_FREE_BELOW = 0.3
_FULL_FROM = 0.6
# "하루 종일" 문장에서 "절반쯤"이 시작하는 값. 한 대뿐인 곳의 "절반쯤 비어 있어요"가
# 시작하는 값과 같다 (_SINGLE_CHARGER)
_HALF_FROM = 0.375
# 높은 값과 낮은 값의 차가 이보다 작으면 하루가 고르다
_FLAT_BELOW = 0.15
# 붐비는 때는 낮은 값에서 차의 이만큼 위 이상, 한가한 때는 이만큼 위 이하다
_BUSY_FROM_SHARE = 0.6
_QUIET_TO_SHARE = 0.4
# 붐비는 때가 이보다 길면 붐비는 것이 보통인 곳이다: 한가한 때를 말한다
_BUSY_HOURS = (2, 10)
_QUIET_MIN_HOURS = 2
# 평일과 주말의 구간은 시작과 끝이 각각 이 시간 안에서 맞아야 같은 문장이다
_SAME_WITHIN_HOURS = 2
_HOURS_IN_DAY = 24


@dataclass(frozen=True, slots=True)
class _Shape:
    """한 묶음의 하루가 어떤 모양인가. 문장으로 옮기기 전의 값이다.

    start와 length는 구간이 있는 종류(busy, quiet)에서만 쓴다. mean은 all_day에서는 하루의
    평균이고 busy에서는 붐비는 때의 평균이다: 둘 다 어느 말을 쓸지를 정한다.
    """

    kind: Kind
    start: int = 0
    length: int = 0
    mean: float = 0.0


def free_text(rate: float | None, charger_count: int) -> str | None:
    """그 점유율일 때 보통 몇 대가 비어 있는지의 문장. 값이 없거나 충전기가 없으면 None이다.

    빈 대수는 `대수 - 반올림(점유율 × 대수)`다. 충전기가 2~3대이고 빈 대수가 두 정수의 가운데쯤이면
    사이로 말한다. 한 대뿐이면 점유율을 말로 옮긴다. 범위를 벗어난 점유율은 0과 1로 본다.
    """
    if rate is None or charger_count <= 0:
        return None
    occupied = min(max(round(rate * _SCALE), 0), _SCALE)
    if charger_count == 1:
        return _single_charger_text(occupied)
    # 빈 대수를 정수 부분과 소수 부분(만분의 일)으로 나눈다
    whole, part = divmod(charger_count * (_SCALE - occupied), _SCALE)
    if charger_count < _FEW_CHARGERS and _BETWEEN[0] <= part <= _BETWEEN[1]:
        if whole == 0:
            return f"보통 {charger_count}대 중 1대가 비거나 다 차 있어요"
        return f"보통 {charger_count}대 중 {whole}~{whole + 1}대가 비어 있어요"
    # 찬 대수를 반올림하므로 꼭 절반일 때는 빈 대수가 내려간다
    free = whole + (1 if part * 2 > _SCALE else 0)
    if free == 0:
        return "보통 빈 자리가 없어요"
    if free == charger_count:
        return f"보통 {charger_count}대가 모두 비어 있어요"
    return f"보통 {charger_count}대 중 {free}대가 비어 있어요"


def summary(*, out_of_service: bool, rate: float | None, charger_count: int) -> Sentence:
    """목록 한 줄의 한마디. 언제나 문장이 있다: 화면이 빈 줄을 만들지 않는다.

    죽은 충전소가 먼저다. 그다음 그 칸의 빈 자리 문장이고, 말할 값이 없으면 기록이 없다는 문장이다.
    """
    if out_of_service:
        return Sentence(kind=Kind.OUT_OF_SERVICE, text=OUT_OF_SERVICE_TEXT, highlight=None)
    text = free_text(rate, charger_count)
    if text is None:
        return Sentence(kind=Kind.NO_DATA, text=NO_DATA_TEXT, highlight=None)
    return Sentence(kind=Kind.FREE, text=text, highlight=None)


def conclusion(profiles: Profiles | None, *, out_of_service: bool) -> Conclusion:
    """충전소(또는 한 종류)의 결론 문장. profiles가 None이면 집계가 없는 곳이다.

    위에서부터 먼저 맞는 것을 쓴다: 죽은 충전소, 집계가 없는 곳, 평일과 주말이 같은 곳(일주일
    전체로 다시 계산해 한 문장), 다른 곳("평일은 ...", "주말은 ..." 두 문장).
    """
    if out_of_service:
        return _one(Sentence(kind=Kind.OUT_OF_SERVICE, text=OUT_OF_SERVICE_TEXT, highlight=None))
    if profiles is None:
        return _one(_sentence(_Shape(Kind.NO_DATA), None))
    weekday = _shape(profiles.weekday)
    weekend = _shape(profiles.weekend)
    if weekday.kind is Kind.NO_DATA and weekend.kind is Kind.NO_DATA:
        return _one(_sentence(weekday, None))
    if _same(weekday, weekend):
        return _one(_sentence(_shape(profiles.week), None))
    return Conclusion(
        all=None, weekday=_sentence(weekday, "평일"), weekend=_sentence(weekend, "주말")
    )


def day_sentence(profile: Profile) -> Sentence:
    """한 요일의 문장. 결론 문장의 규칙을 그 요일 하나에 쓴다."""
    return _sentence(_shape(profile), None)


def _one(sentence: Sentence) -> Conclusion:
    return Conclusion(all=sentence, weekday=None, weekend=None)


def _shape(profile: Profile) -> _Shape:
    """시간별 점유율 24개가 어떤 모양인지 가른다 (web-design.md 7장의 표, 위에서부터)."""
    known = sorted(value for value in profile if value is not None)
    if len(known) < _MIN_KNOWN_HOURS:
        return _Shape(Kind.NO_DATA)
    low = known[_TRIMMED_HOURS]
    high = known[-_TRIMMED_HOURS - 1]
    # 하루의 평균. 점유율과 같은 자리로 맞춘다: 30%, 37.5%, 60%의 경계가 소수 계산의
    # 오차로 흔들리지 않는다
    mean = round(sum(known) / len(known), 4)
    if high < _FREE_BELOW:
        return _Shape(Kind.MOSTLY_FREE)
    if low >= _FULL_FROM:
        return _Shape(Kind.MOSTLY_FULL)
    # 점유율은 소수 넷째 자리까지다. 차를 같은 자리로 맞춘다: 경계가 소수 계산의 오차로
    # 흔들리지 않는다
    spread = round(high - low, 4)
    if spread < _FLAT_BELOW:
        return _Shape(Kind.ALL_DAY, mean=mean)
    busy_from = low + _BUSY_FROM_SHARE * spread
    start, length = _longest_run([v is not None and v >= busy_from for v in profile])
    if _BUSY_HOURS[0] <= length <= _BUSY_HOURS[1]:
        busy = [profile[(start + offset) % _HOURS_IN_DAY] for offset in range(length)]
        # 붐비는 때의 평균. 점유율과 같은 자리로 맞춘다: 30%와 60%의 경계가 소수 계산의
        # 오차로 흔들리지 않는다
        busy_mean = round(sum(v for v in busy if v is not None) / length, 4)
        # 붐비는 때도 여유가 있으면 붐빈다고 말하지 않는다
        if busy_mean < _FREE_BELOW:
            return _Shape(Kind.MOSTLY_FREE)
        return _Shape(Kind.BUSY, start=start, length=length, mean=busy_mean)

    quiet_to = low + _QUIET_TO_SHARE * spread
    start, length = _longest_run([v is not None and v <= quiet_to for v in profile])
    if length >= _QUIET_MIN_HOURS:
        return _Shape(Kind.QUIET, start=start, length=length)
    return _Shape(Kind.ALL_DAY, mean=mean)


def _longest_run(mask: Sequence[bool]) -> tuple[int, int]:
    """참이 이어지는 가장 긴 구간의 (시작 시, 길이). 자정을 넘어 이어진다.

    길이가 같으면 시작이 이른 쪽이다. 참이 없으면 길이가 0이다.
    """
    hours = len(mask)
    if all(mask):
        return 0, hours
    best = (0, 0)
    for start in range(hours):
        # 구간의 첫 시간만 본다: 참이고 바로 앞 시간이 거짓이다
        if not mask[start] or mask[start - 1]:
            continue
        length = 0
        while mask[(start + length) % hours]:
            length += 1
        if length > best[1]:
            best = (start, length)
    return best


def _same(first: _Shape, second: _Shape) -> bool:
    """평일과 주말을 한 문장으로 말해도 되는가. 종류가 같고, 구간이 있으면 구간도 비슷해야 한다."""
    if first.kind is not second.kind:
        return False
    if first.kind not in (Kind.BUSY, Kind.QUIET):
        return True
    return (
        _hours_apart(first.start, second.start) <= _SAME_WITHIN_HOURS
        and _hours_apart(first.start + first.length, second.start + second.length)
        <= _SAME_WITHIN_HOURS
    )


def _hours_apart(first: int, second: int) -> int:
    """두 시각의 거리. 하루를 돌아서 잰다: 23시와 1시는 2시간이다."""
    apart = abs(first - second) % _HOURS_IN_DAY
    return min(apart, _HOURS_IN_DAY - apart)


def _sentence(shape: _Shape, who: str | None) -> Sentence:
    """모양을 문장으로 옮긴다. who("평일", "주말")를 주면 "평일은 ..."으로 시작한다."""
    lead = f"{who}은 " if who else ""
    if shape.kind is Kind.BUSY or shape.kind is Kind.QUIET:
        span = f"{_hour_name(shape.start)}부터 {_hour_name(shape.start + shape.length)}까지"
        if shape.kind is Kind.QUIET:
            tail = "한가해요"
        else:
            # "붐벼요"는 범례의 말과 같은 뜻이어야 한다 (60% 이상). 그보다 낮으면 그 충전소에서
            # 많이 쓰이는 때일 뿐이다
            tail = "붐벼요" if shape.mean >= _FULL_FROM else "이용이 많아요"
        return Sentence(kind=shape.kind, text=f"{lead}{span} {tail}", highlight=span)
    if shape.kind is Kind.MOSTLY_FREE:
        text = "거의 늘 여유 있어요"
    elif shape.kind is Kind.MOSTLY_FULL:
        text = "거의 늘 차 있어요"
    elif shape.kind is Kind.ALL_DAY:
        text = f"하루 종일 {_all_day_word(shape.mean)}"
    else:
        text = NO_DATA_TEXT
    return Sentence(kind=shape.kind, text=f"{lead}{text}", highlight=None)


def _all_day_word(rate: float) -> str:
    """하루 종일 뒤에 오는 말.

    가운데는 범례의 "보통이에요"가 아니다: 문장에서는 무엇이 보통인지 읽히지 않았다.
    30%대를 "절반쯤"이라고 하면 바로 아래의 "10대 중 7대가 비어 있어요"와 어긋나서 따로 말한다.
    """
    if rate < _FREE_BELOW:
        return "여유 있어요"
    if rate < _HALF_FROM:
        return "여유 있는 편이에요"
    if rate < _FULL_FROM:
        return "절반쯤 사용 중이에요"
    return "붐벼요"


def _hour_name(hour: int) -> str:
    """시각을 가리키는 말: "자정", "아침 8시", "낮 12시", "밤 10시". 24 이상은 다음 날로 돈다.

    0~23시의 규칙은 웹에도 있다 (`web/src/station/pattern.ts`의 `hourName`, 히트맵에서 고른
    칸의 이름). 둘을 묶는 테스트가 없으므로 바꾸면 두 곳을 함께 고친다.
    """
    hour %= _HOURS_IN_DAY
    if hour == 0:
        return "자정"
    if hour == 12:
        return "낮 12시"
    if hour < 6:
        part = "새벽"
    elif hour < 11:
        part = "아침"
    elif hour < 17:
        part = "낮"
    elif hour < 21:
        part = "저녁"
    else:
        part = "밤"
    return f"{part} {hour % 12}시"


def _single_charger_text(occupied: int) -> str:
    for below, text in _SINGLE_CHARGER:
        if occupied < below:
            return text
    return _SINGLE_CHARGER_FULL
