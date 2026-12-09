from django.urls import URLPattern, path

from config.views import healthz

urlpatterns: list[URLPattern] = [
    path("healthz", healthz, name="healthz"),
]
