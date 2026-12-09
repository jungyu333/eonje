"""기능에 속하지 않는 뷰."""

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def healthz(request: HttpRequest) -> JsonResponse:
    """프로세스가 요청을 받는지만 답한다. DB를 보지 않는다"""
    return JsonResponse({"status": "ok"})
