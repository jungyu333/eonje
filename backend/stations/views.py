"""충전소 뷰. HTTP만 한다: 주소의 값을 받고, selector를 부르고, serializer로 답한다."""

from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from stations import selectors
from stations.serializers import StationDetailSerializer


class StationDetailView(APIView):
    """GET /v1/stations/{stat_id}. 충전소 하나: 기본 정보, 충전기와 마지막 상태, 점유 패턴."""

    # 읽기뿐이다. OPTIONS도 닫는다: DRF의 기본 응답은 이 클래스의 설명글을 내보낸다
    http_method_names = ["get", "head"]

    def get(self, request: Request, stat_id: str) -> Response:
        detail = selectors.station_detail(stat_id, now=timezone.now())
        if detail is None:
            # 서빙하지 않는 지역의 충전소도 마트에 없으므로 같은 답이다
            raise NotFound("Station not found.", code="station_not_found")
        return Response(StationDetailSerializer(detail).data)
