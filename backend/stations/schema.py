"""직접 만든 입력 필드가 API 스펙에 어떻게 나가는지 (design.md 9장 "API 스펙").

drf-spectacular는 모르는 필드를 경고와 함께 string으로 적는다. 여기서 알려 준다.
클래스를 정의하는 것으로 등록된다: stations/views.py가 이 모듈을 import한다.
"""

from typing import Any

from drf_spectacular.extensions import OpenApiSerializerFieldExtension
from drf_spectacular.openapi import AutoSchema

from stations.serializers import MAX_QUERY_LENGTH


class CommaSeparatedFieldSchema(OpenApiSerializerFieldExtension):  # type: ignore[no-untyped-call]
    target_class = "stations.serializers.CommaSeparatedField"

    def map_serializer_field(self, auto_schema: AutoSchema, direction: str) -> dict[str, Any]:
        return {"type": "string", "description": "쉼표로 이은 값들 (`a,b,c`)."}


class TrueFalseFieldSchema(OpenApiSerializerFieldExtension):  # type: ignore[no-untyped-call]
    target_class = "stations.serializers.TrueFalseField"

    def map_serializer_field(self, auto_schema: AutoSchema, direction: str) -> dict[str, Any]:
        return {"type": "boolean"}


class SearchTermsFieldSchema(OpenApiSerializerFieldExtension):  # type: ignore[no-untyped-call]
    target_class = "stations.serializers.SearchTermsField"

    def map_serializer_field(self, auto_schema: AutoSchema, direction: str) -> dict[str, Any]:
        return {"type": "string", "maxLength": MAX_QUERY_LENGTH}
