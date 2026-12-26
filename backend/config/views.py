"""기능에 속하지 않는 뷰."""

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from drf_spectacular.views import SpectacularAPIView
from rest_framework.request import Request


@require_GET
def healthz(request: HttpRequest) -> JsonResponse:
    """프로세스가 요청을 받는지만 답한다. DB를 보지 않는다"""
    return JsonResponse({"status": "ok"})


class SchemaView(SpectacularAPIView):
    """GET /schema. API 스펙(OpenAPI)을 내준다. 틀에 담지 않는다 (design.md 9장 "API 스펙")."""

    # 읽기뿐이다. 패키지의 기본은 OPTIONS에 200과 설명글로 답한다
    http_method_names = ["get", "head"]

    def _get_version_parameter(self, request: Request) -> None:
        """쿼리의 version을 읽지 않는다.

        패키지의 뷰는 그 값을 응답 헤더(Content-Disposition)에 그대로 넣는다: 줄바꿈이 든 값에
        500으로 답한다. 버전을 나눈 스펙이 없으므로 읽을 까닭도 없다.
        """
        return None
