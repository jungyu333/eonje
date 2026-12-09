"""Django 설정. 환경 변수(DJANGO_ 접두사)는 이 파일에서만 읽는다."""

from pathlib import Path
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 레포 루트의 .env. 개발 PC에서 manage.py를 바로 돌릴 때 읽는다. 이미지에는 없고, 없으면 건너뛴다
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_DEV_SECRET_KEY = "dev-only-not-a-secret"


class Env(BaseSettings):
    """환경에서 읽는 값. 빈 값은 없는 것으로 본다 (compose가 빈 문자열로 넘겨도 기본값이 쓰인다)."""

    model_config = SettingsConfigDict(
        env_prefix="DJANGO_", env_file=_ENV_FILE, env_ignore_empty=True, extra="ignore"
    )

    debug: bool = False
    secret_key: SecretStr = SecretStr("")
    # JSON 목록으로 준다: DJANGO_ALLOWED_HOSTS=["localhost","127.0.0.1"]
    allowed_hosts: list[str] = []

    @model_validator(mode="after")
    def _secret_key_required(self) -> Self:
        """비밀 키가 비어 있으면 멈춘다. 디버그를 켠 개발 환경만 고정된 개발용 키로 돈다."""
        if self.secret_key.get_secret_value().strip():
            return self
        if not self.debug:
            raise ValueError("DJANGO_SECRET_KEY is empty (only allowed with DJANGO_DEBUG=1)")
        self.secret_key = SecretStr(_DEV_SECRET_KEY)
        return self


_env = Env()

DEBUG = _env.debug
SECRET_KEY = _env.secret_key.get_secret_value()
# 컨테이너 헬스체크가 127.0.0.1로 묻는다. 목록에 무엇을 넣든 이 주소는 받는다
ALLOWED_HOSTS = list(dict.fromkeys([*_env.allowed_hosts, "127.0.0.1"]))

# 골격은 DB를 쓰지 않는다. 테이블이 필요한 앱(auth, admin)은 마트 테이블 PR에서 넣는다
# (design.md 9장)
INSTALLED_APPS = [
    "rest_framework",
]
DATABASES: dict[str, dict[str, object]] = {}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

USE_TZ = True
TIME_ZONE = "UTC"
