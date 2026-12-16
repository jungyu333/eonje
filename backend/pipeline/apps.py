"""파이프라인 앱. 파이프라인(eonje)이 주인인 테이블을 읽기만 하는 모델을 가진다."""

from django.apps import AppConfig


class PipelineConfig(AppConfig):
    name = "pipeline"
