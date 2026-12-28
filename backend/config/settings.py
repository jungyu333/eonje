"""Django 설정. 환경 변수(DJANGO_ 접두사)는 이 파일에서만 읽는다."""

from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 레포 루트의 .env. 개발 PC에서 manage.py를 바로 돌릴 때 읽는다. 이미지에는 없고, 없으면 건너뛴다
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_DEV_SECRET_KEY = "dev-only-not-a-secret"

# Django가 만드는 테이블이 들어가는 스키마 (design.md 6장, 9장)
MART_SCHEMA = "mart"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Env(BaseSettings):
    """환경에서 읽는 값. 빈 값은 없는 것으로 본다 (compose가 빈 문자열로 넘겨도 기본값이 쓰인다)."""

    # hide_input_in_errors: 검증 오류가 입력값을 찍지 않게 한다. 찍으면 같은 환경에 있는
    # EONJE_DATABASE_URL(비밀번호 포함)의 일부가 배포 로그에 남는다
    model_config = SettingsConfigDict(
        env_prefix="DJANGO_",
        env_file=_ENV_FILE,
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    debug: bool = False
    secret_key: SecretStr = SecretStr("")
    # JSON 목록으로 준다: DJANGO_ALLOWED_HOSTS=["localhost","127.0.0.1"]
    allowed_hosts: list[str] = []
    # 대문자 이름만 받는다. 모르는 값은 기본값으로 넘어가지 않고 시작할 때 멈춘다
    log_level: LogLevel = "INFO"
    # 쿼리 하나의 시간 제한(ms). 0이면 제한이 없다. 조회 서버(compose의 backend 서비스)만 값을 준다:
    # 마이그레이션과 테스트에는 걸리지 않아야 한다 (design.md 9장 "조회 서버의 DB 접속")
    db_statement_timeout_ms: int = Field(default=0, ge=0)
    # 파이프라인과 같이 쓰는 DB 주소. DJANGO_ 접두사가 붙지 않는 유일한 값이다
    database_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://eonje:eonje@localhost:5432/eonje"),
        validation_alias="EONJE_DATABASE_URL",
    )

    @model_validator(mode="after")
    def _secret_key_required(self) -> Self:
        """비밀 키가 비어 있으면 멈춘다. 디버그를 켠 개발 환경만 고정된 개발용 키로 돈다."""
        if self.secret_key.get_secret_value().strip():
            return self
        if not self.debug:
            raise ValueError("DJANGO_SECRET_KEY is empty (only allowed with DJANGO_DEBUG=1)")
        self.secret_key = SecretStr(_DEV_SECRET_KEY)
        return self


def database_config(
    url: str, *, search_path: str, statement_timeout_ms: int = 0
) -> dict[str, object]:
    """SQLAlchemy 형식의 주소(postgresql+psycopg://...)를 Django의 DATABASES 항목으로 바꾼다.

    statement_timeout_ms가 0보다 크면 이 접속의 쿼리는 그 시간 뒤에 끊긴다.
    잠금을 기다린 시간도 들어간다.
    """
    parts = urlsplit(url)
    if not parts.scheme.startswith("postgresql"):
        raise ValueError("EONJE_DATABASE_URL must be a postgresql URL")
    options = f"-c search_path={search_path}"
    if statement_timeout_ms > 0:
        options += f" -c statement_timeout={statement_timeout_ms}"
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": parts.path.lstrip("/"),
        "USER": unquote(parts.username or ""),
        "PASSWORD": unquote(parts.password or ""),
        "HOST": parts.hostname or "",
        "PORT": str(parts.port or ""),
        "OPTIONS": {"options": options},
        # 접속을 요청마다 새로 맺지 않는다. 워커마다 접속 하나를 쥐고 다시 쓴다
        "CONN_MAX_AGE": 600,
        # 다시 쓰기 전에 살아 있는지 확인한다. Postgres가 다시 뜨면 쥐고 있던 접속이 끊기는데,
        # 확인하지 않으면 그 뒤 첫 요청이 500이다
        "CONN_HEALTH_CHECKS": True,
    }


def logging_config(level: LogLevel) -> dict[str, Any]:
    """로그를 표준 출력에 한 줄씩 쓰는 LOGGING 설정을 만든다 (design.md 9장 "API의 기반").

    Django의 기본 설정은 디버그가 꺼져 있으면 콘솔에 찍지 않고 관리자 메일로만 보낸다.
    그대로 두면 운영에서 500의 원인이 컨테이너 로그에 남지 않는다.
    """
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            # 시각에 시간대를 붙인다 (컨테이너는 UTC라 +0000).
            # 없으면 어느 시간대인지 로그만 보고 알 수 없다
            "line": {
                "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
                "datefmt": "%Y-%m-%dT%H:%M:%S%z",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "line",
            },
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            # 핸들러를 적지 않으면 Django가 기본으로 붙인 것(디버그일 때만 찍는 콘솔, 관리자 메일)이
            # 떨어지고 root로 올라간다. 처리되지 않은 예외는 django.request가 스택과 함께 남긴다
            "django": {"level": level, "propagate": True},
        },
    }


_env = Env()

DEBUG = _env.debug
SECRET_KEY = _env.secret_key.get_secret_value()
# 컨테이너 헬스체크가 127.0.0.1로 묻는다. 목록에 무엇을 넣든 이 주소는 받는다
ALLOWED_HOSTS = list(dict.fromkeys([*_env.allowed_hosts, "127.0.0.1"]))

# 골격은 DB를 쓰지 않는다. 테이블이 필요한 앱(auth, admin)은 마트 테이블 PR에서 넣는다
# (design.md 9장)
INSTALLED_APPS = [
    "rest_framework",
    "drf_spectacular",
    "mart",
    "pipeline",
    "stations",
]

# 앞의 mart에 Django의 테이블이 생기고, 뒤의 public은 파이프라인 테이블을 읽기 위한 것이다.
# mart 스키마가 없으면 테이블이 조용히 public에 생기므로 migrate 앞에 ensure_schema를 돌린다
DATABASES = {
    "default": database_config(
        _env.database_url.get_secret_value(),
        search_path=f"{MART_SCHEMA},public",
        statement_timeout_ms=_env.db_statement_timeout_ms,
    )
}

LOGGING = logging_config(_env.log_level)

# JSON만 주고받는다. 인증 클래스를 두지 않는다: DRF의 기본값은 auth 앱에 기대는데 그 앱이 없어,
# 그대로 두면 모든 DRF 뷰가 500이다 (design.md 9장 "API의 기반"). 계정 기능에서 auth와 함께 넣는다
REST_FRAMEWORK = {
    # 성공 응답을 code/message/data의 틀에 담는다 (design.md 9장 "응답의 틀")
    "DEFAULT_RENDERER_CLASSES": ["config.envelope.EnvelopeRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "EXCEPTION_HANDLER": "config.errors.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # 시각은 초까지만 준다. 기본 형식은 마이크로초가 있는 값에만 소수를 붙여 모양이 값마다 달라진다.
    # TIME_ZONE이 UTC인 동안만 맞는 형식이다: DRF는 그 시간대로 옮긴 뒤 찍는다
    "DATETIME_FORMAT": "%Y-%m-%dT%H:%M:%SZ",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "eonje API",
    "VERSION": "1",
    # 3.1의 스키마는 JSON Schema 그대로다: 응답을 스펙에 대는 테스트가 변환 없이 검사한다
    "OAS_VERSION": "3.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Swagger 화면(/docs)의 스크립트. 기본은 @latest라 화면이 어느 날 바뀐다.
    # 5는 OpenAPI 3.1을 그리는 버전이다
    "SWAGGER_UI_DIST": "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5",
    "SWAGGER_UI_FAVICON_HREF": "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/favicon-32x32.png",
    "SCHEMA_PATH_PREFIX": "/v1",
    "ENUM_GENERATE_CHOICE_DESCRIPTION": False,
    "ENUM_NAME_OVERRIDES": {
        "SentenceKind": "stations.serializers.SENTENCE_KINDS",
        "RestrictionKind": "stations.serializers.RESTRICTION_KINDS",
        "StatusGroup": "stations.serializers.STATUS_GROUPS",
        "ChargerSpeed": "mart.models.Charger.Speed",
    },
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "config.schema.wrap_in_envelope",
    ],
}

# Swagger 화면(/docs)의 틀 하나만을 위한 것이다. 패키지 안의 템플릿을 읽는다
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

USE_TZ = True
# 번역을 쓰지 않는다. 켜 두면 /schema가 ?lang= 값마다 번역 객체를 만들어 프로세스에 남긴다
USE_I18N = False
TIME_ZONE = "UTC"
