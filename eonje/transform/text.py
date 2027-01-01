"""원본 문자열 값 정리. 원본을 읽는 변환(dims, observations)과 마트 복사(mart_dims)가 같이 쓴다."""

from __future__ import annotations

from pyspark.sql import Column
from pyspark.sql import functions as F

_SPACE = r"[\s\p{Z}]+"  # 공백 (탭·줄바꿈·전각 공백 포함)
_EDGE_SPACE = rf"^{_SPACE}|{_SPACE}$"  # 앞뒤 공백

# 충전소 이름의 맨 앞에서 떼는 괄호 표시. 괄호 안의 글이 이 가운데 하나와 통째로 맞아야 한다.
# 법인 표시((주), (사), (학))는 이름의 일부라 넣지 않는다. (임시중단 …)도 넣지 않는다: 아직
# 유효한 표시를 떼면 쓸 수 없는 곳이 쓸 수 있어 보인다 (design.md 6장 "충전소 이름의 정리")
_NAME_MARKS = (r"\d{2}년", "출입제한")
# 문자 묶음 하나로 쓴다. 묶음을 되풀이하는 식((?:_|공백+)+)은 밑줄이 수천 자 이어지면 JVM의
# 스택이 넘친다
_LEAD_UNDERSCORE = r"^[_\s\p{Z}]+"
_LEAD_MARK = rf"^\((?:{'|'.join(_NAME_MARKS)})\)"


def blank_to_null(api_field: str) -> Column:
    """앞뒤 공백을 지우고, 남는 게 없으면 NULL. trim은 ASCII 공백만 지워서 정규식을 쓴다."""
    return F.nullif(F.regexp_replace(F.col(api_field), _EDGE_SPACE, ""), F.lit(""))


def clean_station_name(name: Column) -> Column:
    """충전소 이름에서 운영기관의 관리용 표시를 뗀다. 남는 것이 없으면 받은 이름 그대로다.

    순서대로: 앞의 밑줄을 떼고, 앞의 괄호 표시(_NAME_MARKS)를 하나 떼고, 남은 밑줄을 공백으로
    바꾸고, 이어진 공백을 하나로 줄이고 앞뒤 공백을 뗀다. NULL은 NULL이다.
    """
    cleaned = F.regexp_replace(name, _LEAD_UNDERSCORE, "")
    cleaned = F.regexp_replace(cleaned, _LEAD_MARK, "")
    cleaned = F.regexp_replace(cleaned, "_", " ")
    cleaned = F.regexp_replace(cleaned, _SPACE, " ")
    cleaned = F.regexp_replace(cleaned, _EDGE_SPACE, "")
    return F.coalesce(F.nullif(cleaned, F.lit("")), name)
