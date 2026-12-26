"""API 스펙(OpenAPI)에서 응답의 틀과 오류 응답을 씌운다 (design.md 9장 "API 스펙").

뷰는 data에 들어갈 serializer만 적는다 (@extend_schema). 실제 응답에서 렌더러가 틀을 씌우듯이
스펙에서는 여기 훅 하나가 씌운다. 오류 응답의 스키마도 여기서 붙인다.
"""

from typing import Any

# 응답에 나갈 수 있는 reason. 웹이 분기하는 값이라 한번 내보낸 값은 바꾸지 않는다.
# 뷰가 새 code를 주고 던지면 여기에도 적는다. 값을 더하는 것은 웹이 모르는 값을 받게 되는
# 변경이다: 스펙의 diff에 보인다
REASONS = [
    "invalid",
    "bad_request",
    "permission_denied",
    "not_found",
    "station_not_found",
    "method_not_allowed",
    "not_acceptable",
    "server_error",
]

_JSON = "application/json"
_ERROR = "Error"
_ERROR_REASON = "ErrorReason"
# 상태 코드의 범위로 적는다: 어느 주소든 404, 405, 500으로 답할 수 있고 모양은 하나다
_ERROR_STATUSES = {"4XX": "요청이 틀렸다. data.reason으로 갈라 쓴다.", "5XX": "서버의 오류."}

_ERROR_SCHEMAS: dict[str, Any] = {
    _ERROR_REASON: {"type": "string", "enum": REASONS},
    _ERROR: {
        "type": "object",
        "description": "오류 응답. code는 HTTP 상태 코드와 같은 숫자다.",
        "properties": {
            "code": {"type": "integer"},
            "message": {
                "type": "string",
                "description": "개발자가 읽는 한 줄. 화면에 쓰지 않는다.",
            },
            "data": {
                "type": "object",
                "properties": {
                    "reason": {"$ref": f"#/components/schemas/{_ERROR_REASON}"},
                    "fields": {
                        "type": "object",
                        "description": "입력이 틀린 요청(invalid)에만 있다. 키는 파라미터 이름.",
                        "additionalProperties": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "required": ["reason"],
            },
        },
        "required": ["code", "message", "data"],
    },
}


def wrap_in_envelope(result: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """drf-spectacular의 후처리 훅 (SPECTACULAR_SETTINGS의 POSTPROCESSING_HOOKS).

    2xx 응답의 스키마를 code, message, data에 담고, 모든 주소에 오류 응답을 붙인다.
    """
    for path in result.get("paths", {}).values():
        for operation in path.values():
            responses = operation.setdefault("responses", {})
            for status, response in responses.items():
                media = response.get("content", {}).get(_JSON)
                if status.startswith("2") and media is not None:
                    media["schema"] = _success(int(status), media["schema"])
            for status, description in _ERROR_STATUSES.items():
                responses[status] = {
                    "description": description,
                    "content": {_JSON: {"schema": {"$ref": f"#/components/schemas/{_ERROR}"}}},
                }
    schemas = result.setdefault("components", {}).setdefault("schemas", {})
    schemas.update(_ERROR_SCHEMAS)
    # 패키지는 이름순으로 내보낸다. 더한 것도 그 순서에 넣는다: 스펙 파일의 diff가 흔들리지 않는다
    result["components"]["schemas"] = dict(sorted(schemas.items()))
    return result


def _success(status: int, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "code": {"type": "integer", "enum": [status]},
            "message": {"type": "string"},
            "data": data,
        },
        "required": ["code", "message", "data"],
    }
