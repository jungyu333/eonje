"""충전소와 그 필터의 뷰. HTTP만 한다: 주소의 값을 받고, selector를 부르고, serializer로 답한다."""

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

# 직접 만든 입력 필드를 스펙에 알려 주는 클래스들이 import될 때 등록된다
from stations import schema as schema
from stations import selectors
from stations.serializers import (
    CodeCountListSerializer,
    StationDetailSerializer,
    StationListQuerySerializer,
    StationListSerializer,
)


class StationDetailView(APIView):
    """GET /v1/stations/{stat_id}. 충전소 하나: 기본 정보, 충전기와 마지막 상태, 점유 패턴."""

    # 읽기뿐이다. OPTIONS도 닫는다: DRF의 기본 응답은 이 클래스의 설명글을 내보낸다
    http_method_names = ["get", "head"]

    @extend_schema(operation_id="stations_retrieve", responses=StationDetailSerializer)
    def get(self, request: Request, stat_id: str) -> Response:
        detail = selectors.station_detail(stat_id, now=timezone.now())
        if detail is None:
            # 서빙하지 않는 지역의 충전소도 마트에 없으므로 같은 답이다
            raise NotFound("Station not found.", code="station_not_found")
        return Response(StationDetailSerializer(detail).data)


class StationListView(APIView):
    """GET /v1/stations. 거른 충전소의 한 페이지와 오늘 요일의 점유 패턴."""

    http_method_names = ["get", "head"]

    @extend_schema(
        operation_id="stations_list",
        parameters=[StationListQuerySerializer],
        responses=StationListSerializer,
    )
    def get(self, request: Request) -> Response:
        query = StationListQuerySerializer(data=request.query_params)
        # 틀린 값은 여기서 400 invalid로 끝난다. fields의 키는 파라미터의 이름이다
        query.is_valid(raise_exception=True)
        page = selectors.station_list(**query.validated_data, now=timezone.now())
        return Response(StationListSerializer(page).data)


class DistrictListView(APIView):
    """GET /v1/districts. 목록에 나오는 충전소가 있는 시군구와 그 충전소 수."""

    http_method_names = ["get", "head"]

    @extend_schema(operation_id="districts_list", responses=CodeCountListSerializer)
    def get(self, request: Request) -> Response:
        # 파라미터가 없다. 주어도 읽지 않는다 (오류가 아니다)
        return Response(CodeCountListSerializer(selectors.districts()).data)


class FacilityListView(APIView):
    """GET /v1/facilities. 목록에 나오는 충전소가 있는 시설 유형과 그 충전소 수."""

    http_method_names = ["get", "head"]

    @extend_schema(operation_id="facilities_list", responses=CodeCountListSerializer)
    def get(self, request: Request) -> Response:
        return Response(CodeCountListSerializer(selectors.facilities()).data)
