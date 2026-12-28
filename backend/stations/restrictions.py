"""이용 제한의 문장. 운영기관이 쓴 글을 묶음 하나로 가르고 그 묶음의 문장을 돌려준다.

DB를 읽지 않는다.

운영기관의 글은 말투가 제각각이라 ("거주자외 출입제한", "시설 상황에 따라 이용이 제한될 수 있음")
화면에 그대로 보이지 않는다. 묶음과 문장과 가르는 순서는 web-design.md 7장 "이용 제한의 문장"에
있다. 낱말은 설정이 아니라 설계다: 바꾸면 그 문서와 함께 바뀐다.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class RestrictionKind(StrEnum):
    """이용 제한의 묶음. 화면은 글이 아니라 이 값으로 갈라 쓴다. 한번 내보낸 값은 바꾸지 않는다."""

    VEHICLES = "vehicles"
    RESIDENTS = "residents"
    STAFF = "staff"
    OUTSIDERS = "outsiders"
    FACILITY = "facility"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Restriction:
    """이용 제한 하나: 묶음과 화면에 그대로 쓰는 문장."""

    kind: RestrictionKind
    text: str


_TEXTS = {
    RestrictionKind.VEHICLES: "버스나 택시 같은 지정 차량만 이용할 수 있어요",
    RestrictionKind.RESIDENTS: "거주자만 이용할 수 있어요",
    RestrictionKind.STAFF: "직원과 관계자만 이용할 수 있어요",
    RestrictionKind.OUTSIDERS: "외부인은 이용할 수 없어요",
    RestrictionKind.FACILITY: "시설 사정에 따라 이용이 제한될 수 있어요",
    RestrictionKind.OTHER: "이용이 제한된 곳이에요",
}

# 위에서부터 먼저 맞는 묶음이다. 순서가 결과를 바꾼다: "버스전용 충전시설"은 지정 차량을 먼저
# 보지 않으면 "시설" 때문에 시설 사정이 되고, "비개방(관용차 전용)"은 직원을 먼저 보지 않으면
# 외부인이 된다. 지정 차량과 거주자는 시설 사정보다 먼저다 (누가 쓰는 곳인지가 더 알려 준다).
# 직원과 외부인은 시설 사정보다 뒤다: "사정에 따라"가 붙은 글을 "~만"이라고 잘라 말하지 않는다.
# 낱말은 빈칸을 지운 글에서 찾는다: "외부인 사용 불가"와 "외부인사용불가"가 같은 글이다.
# OTHER가 중간에 있는 줄은 "여기서 멈춘다"는 뜻이다: 뒤의 묶음으로 가면 틀린 말이 되는 글이다
_RULES: tuple[tuple[RestrictionKind, re.Pattern[str]], ...] = (
    # 시간을 말하는 글은 누구의 것인지보다 언제인지가 조건이다. "18시 이후 및 주말, 공휴일에는
    # 입주민 외 ... 충전 불가"를 거주자로 보내면 낮에 쓸 수 있는 곳을 못 쓴다고 말하게 된다
    # "시" 뒤의 "설"은 시간이 아니다: 빈칸을 지우면 "주차장2 시설"이 "2시"로 읽힌다
    (
        RestrictionKind.OTHER,
        re.compile(
            r"\d{1,2}(:\d\d|시(?!설))"
            "|평일|주중|주말|휴일|야간|심야|영업시간|운영시간|업무시간|근무시간"
        ),
    ),
    # 찾아온 사람도 쓸 수 있는 곳이다 ("직원 및 방문객 사용가능"). 직원이나 거주자로 보내면
    # "~만 이용할 수 있어요"가 되어 쓸 수 있는 사람에게 못 쓴다고 말한다
    # "고객 및 직원 사용가능", "직원에게 문의 후 이용가능"도 같다: 직원만 쓰는 곳이 아니다
    (RestrictionKind.OTHER, re.compile("방문객|방문자|고객|문의")),
    (RestrictionKind.VEHICLES, re.compile("버스|택시|운수|상용차|차고지|택배|물류")),
    # "상가 입주자"는 사는 사람이 아니다 ("마트(쇼핑몰) 이용자, 상가 입주자로 사용 제한")
    (
        RestrictionKind.RESIDENTS,
        re.compile("거주자|입주민|(?<!상가)입주자|거주지역|공동주택|아파트"),
    ),
    # 직원보다 먼저 본다: "관공서 사정에 따라 이용 제한"은 직원만 쓰는 곳이 아니다.
    # "시설 상황에 따라", "해당 시설 정책에 따라", "소방서 사정에 따라", "여건에 따라",
    # "운영에따라", "관리 시설에 따른"
    (RestrictionKind.FACILITY, re.compile("(상황|정책|사정|여건|운영|시설)에따[라른]")),
    (
        RestrictionKind.STAFF,
        re.compile("직원|관계자|근무자|업무차량|업무용|관용|관공서|입주사|사옥|내부용"),
    ),
    (RestrictionKind.OUTSIDERS, re.compile("외부인|외부차량|비개방|미개방|비공용|비공개")),
)

_SPACES = re.compile(r"\s+")


def restriction_kind(detail: str | None) -> RestrictionKind:
    """운영기관이 쓴 글의 묶음. 글이 없거나 아는 낱말이 없으면 OTHER다."""
    squeezed = _SPACES.sub("", detail or "")
    for kind, words in _RULES:
        if words.search(squeezed):
            return kind
    return RestrictionKind.OTHER


def restriction(detail: str | None) -> Restriction:
    """이용이 제한된 충전소의 문장. 제한된 곳인지는 부르는 쪽이 정한다: 여기서는 글만 본다."""
    kind = restriction_kind(detail)
    return Restriction(kind=kind, text=_TEXTS[kind])
