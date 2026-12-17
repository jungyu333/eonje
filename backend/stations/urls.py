"""/v1/ 아래의 충전소 주소. 끝에 /를 붙이지 않는다 (design.md 9장 "조회 API의 규칙")."""

from django.urls import URLPattern, path

from stations.views import StationDetailView, StationListView

urlpatterns: list[URLPattern] = [
    path("stations", StationListView.as_view(), name="station-list"),
    path("stations/<str:stat_id>", StationDetailView.as_view(), name="station-detail"),
]
