from django.urls import URLPattern, URLResolver, include, path

from config.views import healthz

urlpatterns: list[URLPattern | URLResolver] = [
    path("healthz", healthz, name="healthz"),
    path("v1/", include("stations.urls")),
]

# DRF 밖에서 난 오류도 같은 모양의 JSON으로 답한다 (design.md 9장 "API의 기반")
handler400 = "config.errors.bad_request"
handler403 = "config.errors.permission_denied"
handler404 = "config.errors.not_found"
handler500 = "config.errors.server_error"
