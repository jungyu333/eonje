"""오류 응답. 어디서 난 오류든 모양이 하나다 (design.md 9장 "API의 기반").

    {"error": {"code": "not_found", "message": "Not found."}}

code는 웹이 분기하는 값이라 한번 내보낸 값은 바꾸지 않는다. message는 개발자가 읽는 한 줄이다.
"""

from typing import Any

from django.http import HttpRequest, JsonResponse
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler as drf_exception_handler

_INVALID = "invalid"
_SERVER_ERROR_MESSAGE = "Internal server error."


def error_body(code: str, message: str, *, fields: dict[str, Any] | None = None) -> dict[str, Any]:
    """오류 응답의 본문. fields는 입력이 틀린 요청에서만 넣는다 (어느 값이 왜 틀렸는지)."""
    error: dict[str, Any] = {"code": code, "message": message}
    if fields is not None:
        error["fields"] = fields
    return {"error": error}


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """DRF 뷰에서 난 예외를 오류 응답으로 바꾼다 (REST_FRAMEWORK의 EXCEPTION_HANDLER).

    상태 코드와 헤더(Retry-After 등)는 DRF가 정한 것을 그대로 쓰고 본문만 바꾼다.
    DRF가 모르는 예외는 None을 돌려준다. 그러면 DRF가 다시 던지고, Django가 스택을 로그에 남긴 뒤
    아래 server_error로 답한다. 여기서 잡아 버리면 로그에 남지 않는다.
    """
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, exceptions.ValidationError):
        detail = exc.detail
        fields: dict[str, Any]
        if isinstance(detail, dict):
            fields = {str(name): errors for name, errors in detail.items()}
        else:
            # 필드와 무관한 오류는 목록으로 온다. 필드 오류와 같은 모양이 되게 DRF의 키 아래에 둔다
            fields = {api_settings.NON_FIELD_ERRORS_KEY: detail}
        response.data = error_body(_INVALID, "Invalid input.", fields=fields)
    elif isinstance(exc, exceptions.APIException):
        codes = exc.get_codes()
        code = codes if isinstance(codes, str) else exc.default_code
        # detail을 목록이나 사전으로 주고 던졌으면 그 표현이 나가지 않게 기본 문장을 쓴다
        message = str(exc.detail) if isinstance(exc.detail, str) else str(exc.default_detail)
        response.data = error_body(code, message)
    else:
        # Http404와 Django의 PermissionDenied. DRF가 상태 코드만 정해 준다.
        # 메시지는 고정한다: get_object_or_404의 메시지에는 모델 이름이 들어 있다
        if response.status_code == 404:
            response.data = error_body("not_found", "Not found.")
        else:
            response.data = error_body("permission_denied", "Permission denied.")
    return response


# 아래 넷은 DRF 밖에서 난 오류다 (없는 주소, 허용하지 않는 Host, 처리되지 않은 예외).
# config/urls.py의 handler400~handler500에 건다. 예외의 내용은 응답에 넣지 않는다


def bad_request(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(error_body("bad_request", "Bad request."), status=400)


def permission_denied(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(error_body("permission_denied", "Permission denied."), status=403)


def not_found(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(error_body("not_found", "Not found."), status=404)


def server_error(request: HttpRequest) -> JsonResponse:
    """처리되지 않은 예외. 스택은 Django가 이미 로그에 남겼다 (django.request)."""
    return JsonResponse(error_body("server_error", _SERVER_ERROR_MESSAGE), status=500)
