"""충전소 앱. 조회 API(/v1/stations)의 뷰, serializer, 조회, 계산을 가진다. 모델은 없다."""

from django.apps import AppConfig


class StationsConfig(AppConfig):
    name = "stations"
