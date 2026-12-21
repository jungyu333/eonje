"""화면에 그대로 쓰는 한국어 문장. 점유율과 충전기 수를 받아 말로 옮긴다. DB를 읽지 않는다.

문장의 규칙은 web-design.md 7장 "데이터 그림의 규칙"과 8장 "말투"에 있고, 응답의 모양은
design.md 9장 "패턴에 더한 것"에 있다. 기준값은 설정이 아니라 설계다: 바꾸면 그 문서와 함께 바뀐다.
"""

from dataclasses import dataclass
from enum import StrEnum


class Kind(StrEnum):
    """문장의 종류. 화면은 글이 아니라 이 값으로 갈라 쓴다. 한번 내보낸 값은 바꾸지 않는다."""

    FREE = "free"
    NO_DATA = "no_data"
    OUT_OF_SERVICE = "out_of_service"


@dataclass(frozen=True, slots=True)
class Sentence:
    """문장 하나. highlight는 text 안에서 밑줄을 칠 부분이고 없으면 None이다."""

    kind: Kind
    text: str
    highlight: str | None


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


def _single_charger_text(occupied: int) -> str:
    for below, text in _SINGLE_CHARGER:
        if occupied < below:
            return text
    return _SINGLE_CHARGER_FULL
