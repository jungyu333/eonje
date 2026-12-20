"""코드의 뜻. 마트와 파이프라인 테이블은 코드를 받은 그대로 저장하고, 뜻은 응답을 만들 때 붙인다.

표는 design.md 13장에서 옮겼다 (원천은 활용가이드 v1.25). 모르는 코드는 오류가 아니다:
뜻은 None이고 상태의 묶음은 unknown이다. 새 코드가 와도 조회는 실패하지 않는다.
"""

from enum import StrEnum

STATUS_LABELS = {
    "0": "알수없음",
    "1": "통신이상",
    "2": "충전대기",
    "3": "충전중",
    "4": "운영중지",
    "5": "점검중",
    "6": "예약중",
    "9": "상태미확인",
}

FACILITY_LABELS = {
    "A0": "공공",
    "B0": "주차",
    "C0": "휴게",
    "D0": "관광",
    "E0": "상업",
    "F0": "차량정비",
    "G0": "기타",
    "H0": "공동주택",
    "I0": "근린생활",
    "J0": "교육문화",
}

# 시군구 코드(zscode)의 이름. 서빙하는 지역인 서울의 25개 구다
# (design.md 9장 "찾기에 더한 것"). 코드는 법정동 코드의 앞 다섯 자리다.
# 지역을 넓히면 여기에 채운다: 표에 없는 코드는 이름이 None으로 나간다
DISTRICT_LABELS = {
    "11110": "종로구",
    "11140": "중구",
    "11170": "용산구",
    "11200": "성동구",
    "11215": "광진구",
    "11230": "동대문구",
    "11260": "중랑구",
    "11290": "성북구",
    "11305": "강북구",
    "11320": "도봉구",
    "11350": "노원구",
    "11380": "은평구",
    "11410": "서대문구",
    "11440": "마포구",
    "11470": "양천구",
    "11500": "강서구",
    "11530": "구로구",
    "11545": "금천구",
    "11560": "영등포구",
    "11590": "동작구",
    "11620": "관악구",
    "11650": "서초구",
    "11680": "강남구",
    "11710": "송파구",
    "11740": "강동구",
}


class StatusGroup(StrEnum):
    """상태의 묶음. 부르는 쪽은 코드가 아니라 이 값으로 분기한다. 한번 내보낸 값은 바꾸지 않는다."""

    AVAILABLE = "available"
    OCCUPIED = "occupied"
    ABNORMAL = "abnormal"
    UNKNOWN = "unknown"


# 점유는 3(충전중)과 6(예약중), 비정상은 1·4·5·9다 (design.md 13장). 0과 표에 없는 코드는 unknown
_STATUS_GROUPS = {
    "2": StatusGroup.AVAILABLE,
    "3": StatusGroup.OCCUPIED,
    "6": StatusGroup.OCCUPIED,
    "1": StatusGroup.ABNORMAL,
    "4": StatusGroup.ABNORMAL,
    "5": StatusGroup.ABNORMAL,
    "9": StatusGroup.ABNORMAL,
}


def status_label(code: str | None) -> str | None:
    """상태 코드의 이름. 모르는 코드와 None은 None."""
    return STATUS_LABELS.get(code) if code is not None else None


def status_group(code: str | None) -> StatusGroup:
    """상태 코드의 묶음. 모르는 코드와 None은 unknown."""
    if code is None:
        return StatusGroup.UNKNOWN
    return _STATUS_GROUPS.get(code, StatusGroup.UNKNOWN)


def facility_label(code: str | None) -> str | None:
    """시설 코드(kind)의 이름. 모르는 코드와 None은 None."""
    return FACILITY_LABELS.get(code) if code is not None else None


def district_label(code: str | None) -> str | None:
    """시군구 코드(zscode)의 이름. 모르는 코드와 None은 None."""
    return DISTRICT_LABELS.get(code) if code is not None else None


def yes_no(value: str | None) -> bool | None:
    """Y/N 문자를 참/거짓으로 옮긴다. 그 밖의 값과 None은 None (모른다는 뜻이다)."""
    if value == "Y":
        return True
    if value == "N":
        return False
    return None


def connector_label(code: str | None) -> str | None:
    """커넥터 코드(chger_type)의 이름. 표를 아직 옮기지 않아 언제나 None이다 (design.md 9장)."""
    return None
