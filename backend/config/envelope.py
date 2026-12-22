"""응답의 틀. /v1의 모든 응답은 성공이든 오류든 같은 세 필드에 담긴다 (design.md 9장 "응답의 틀").

    {"code": 200, "message": "OK", "data": {...}}

성공의 틀은 여기 렌더러 한 곳에서 씌운다. 뷰와 serializer는 data에 들어갈 것만 만든다.
오류의 틀은 config/errors.py의 error_body가 같은 envelope으로 만든다.
"""

from collections.abc import Mapping
from typing import Any

from rest_framework.renderers import JSONRenderer

_OK = "OK"


def envelope(status: int, message: str, data: Any) -> dict[str, Any]:
    """맨 위의 세 필드. 여기에 필드를 더하지 않는다. status는 응답의 상태 코드와 같은 값이다."""
    return {"code": status, "message": message, "data": data}


class EnvelopeRenderer(JSONRenderer):
    """성공 응답의 본문을 틀에 담아 JSON으로 내보낸다 (REST_FRAMEWORK의 DEFAULT_RENDERER_CLASSES).

    예외로 만들어진 응답은 exception_handler가 이미 틀에 담았으므로 그대로 둔다.
    204도 그대로 둔다: 본문이 없어야 하는 응답이다. 그 밖에는 data가 None이어도 담는다
    ("data": null). 뷰가 실수로 None을 넘겨도 빈 본문이 나가지 않는다.
    """

    def render(
        self,
        data: Any,
        accepted_media_type: str | None = None,
        renderer_context: Mapping[str, Any] | None = None,
    ) -> Any:
        response = (renderer_context or {}).get("response")
        if response is not None and response.status_code != 204 and not response.exception:
            data = envelope(response.status_code, _OK, data)
        return super().render(data, accepted_media_type, renderer_context)
