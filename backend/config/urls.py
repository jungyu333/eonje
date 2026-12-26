from django.conf import settings
from django.urls import URLPattern, URLResolver, include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from config.views import healthz

urlpatterns: list[URLPattern | URLResolver] = [
    path("healthz", healthz, name="healthz"),
    path("schema", SpectacularAPIView.as_view(http_method_names=["get", "head"]), name="schema"),
    path("v1/", include("stations.urls")),
]

# Swagger 화면은 디버그일 때만 연다 (개발 PC). 화면의 스크립트를 밖(CDN)에서 받으므로 운영에서는
# 주소를 등록하지 않는다 (design.md 9장 "API 스펙")
if settings.DEBUG:
    urlpatterns.append(
        path(
            "docs",
            SpectacularSwaggerView.as_view(url_name="schema", http_method_names=["get", "head"]),
            name="docs",
        )
    )

# DRF 밖에서 난 오류도 같은 모양의 JSON으로 답한다 (design.md 9장 "API의 기반")
handler400 = "config.errors.bad_request"
handler403 = "config.errors.permission_denied"
handler404 = "config.errors.not_found"
handler500 = "config.errors.server_error"
