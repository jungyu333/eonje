"""/v1/ 아래의 주소: 충전소, 그리고 충전소를 거르는 시군구와 시설 유형.

끝에 /를 붙이지 않는다 (design.md 9장 "조회 API의 규칙").
"""

from django.urls import URLPattern, path

from stations.views import (
    DistrictListView,
    FacilityListView,
    StationDetailView,
    StationListView,
)

urlpatterns: list[URLPattern] = [
    path("stations", StationListView.as_view(), name="station-list"),
    path("stations/<str:stat_id>", StationDetailView.as_view(), name="station-detail"),
    path("districts", DistrictListView.as_view(), name="district-list"),
    path("facilities", FacilityListView.as_view(), name="facility-list"),
]
