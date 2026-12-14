from __future__ import annotations

from datetime import timedelta
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# S3 버킷 이름 규칙. 스킴(s3://, s3a://)은 쓰는 쪽이 붙인다
_BUCKET_PATTERN = r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$"


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EONJE_", env_file=".env", extra="ignore")

    database_url: SecretStr = SecretStr("postgresql+psycopg://eonje:eonje@localhost:5432/eonje")


class Settings(DatabaseSettings):
    # API
    api_service_key: SecretStr = Field(min_length=1)
    api_base_url: str = "https://apis.data.go.kr/B552584/EvCharger"
    holiday_api_base_url: str = "https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService"
    api_daily_limit: int = Field(default=1000, gt=0)
    page_size: int = Field(default=9999, gt=10, le=9999)
    api_timeout_sec: float = Field(default=30.0, gt=0)
    api_max_attempts: int = Field(default=3, ge=1, le=5)
    budget_safety_ratio: float = Field(default=0.95, gt=0, le=1)
    budget_reserve_calls: int = Field(default=0, ge=0)

    # 수집
    status_period_min: int = Field(default=10, ge=1, le=10)
    status_interval_min: int = Field(default=10, gt=0)
    # run_after와 지금의 차이 허용치. 비우면 status_period_min과 같다.
    # API 창(최근 status_period_min분)보다 클 수 없다. 크면 창이 덮지 못하는 run까지 받는다
    fetch_max_lag_min: int | None = Field(default=None, ge=1)
    master_max_lag_min: int = Field(default=60, ge=1)
    collect_timeout_min: int = Field(default=5, ge=1)
    master_timeout_min: int = Field(default=20, ge=1)
    # 마스터 run의 행 수가 지금 차원의 충전기 수의 이 비율보다 작으면 차원에 반영하지 않는다.
    # 일부만 받은 run이 나머지를 없어진 것으로 기록하지 않게 한다
    master_min_row_ratio: float = Field(default=0.9, gt=0, le=1)
    serve_zcodes: list[str] = Field(default_factory=list)
    # dim_date가 시작하는 해. 서비스 데이터가 쌓이기 시작한 해다
    dim_date_first_year: int = Field(default=2026, ge=2000, le=2100)

    # 저장
    raw_bucket: str = Field(default="eonje-raw", pattern=_BUCKET_PATTERN)
    # Iceberg 테이블 데이터 (s3://<warehouse_bucket>/)
    warehouse_bucket: str = Field(default="eonje-warehouse", pattern=_BUCKET_PATTERN)
    # SeaweedFS S3. 컨테이너 안에서는 http://seaweedfs:8333
    s3_endpoint_url: str = "http://127.0.0.1:8333"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    # Iceberg 스냅샷을 남기는 날 수. 이보다 오래된 스냅샷과 그것만 잡고 있던 파일을 지운다
    iceberg_snapshot_retention_days: int = Field(default=3, ge=1)
    # 마트 (Django가 만든 서빙 테이블, design.md 6장 "마트에 쓰는 방법")
    # 마트 테이블이 있는 스키마. 접속 옵션(currentSchema, search_path)에
    # 그대로 들어가므로 이름 규칙을 검사한다
    mart_schema: str = Field(default="mart", pattern=r"^[a-z_][a-z0-9_]*$")
    # 마트 교체가 테이블 잠금을 기다리는 최대 시간(초). 넘으면 잡이 실패하고 마트는 그대로 남는다
    mart_lock_timeout_sec: int = Field(default=10, ge=1)
    # 출력(kW)이 이 값 이상이면 급속, 미만이면 완속
    fast_charger_min_kw: int = Field(default=40, gt=0)
    # 집계 (design.md 6장 "집계 규칙")
    # 집계 기간의 주 수. 어제(KST)로 끝나는 이 주 수 × 7일을 다시 계산한다
    agg_weeks: int = Field(default=4, ge=1)
    # "부족" 기준: 한 칸을 본 주가 이보다 적으면 조회 API가 "데이터 부족"으로 보여 준다.
    # 집계 잡은 계산에 쓰지 않고 agg_period에 적기만 한다
    agg_min_observable_weeks: int = Field(default=2, ge=1)
    # 한 칸(1시간)을 이 초 이상 봐야 그 주를 "본 주"로 센다
    agg_week_min_seconds: int = Field(default=1800, ge=1, le=3600)

    # Spark
    # 컨테이너 안(compose)에서는 spark://spark-master:7077. 호스트에서 직접 돌릴 때는 로컬 모드
    spark_master: str = "local[2]"

    @property
    def fetch_max_lag(self) -> timedelta:
        return timedelta(minutes=self.fetch_max_lag_min or self.status_period_min)

    @property
    def master_max_lag(self) -> timedelta:
        return timedelta(minutes=self.master_max_lag_min)

    @property
    def status_settle(self) -> timedelta:
        """상태 변경분 run이 더 나타날 수 없게 되기까지의 시간: 지연 허용치 + 수집 타임아웃."""
        return self.fetch_max_lag + timedelta(minutes=self.collect_timeout_min)

    @property
    def master_settle(self) -> timedelta:
        """마스터 run이 더 나타날 수 없게 되기까지의 시간: 지연 허용치 + 수집 타임아웃."""
        return self.master_max_lag + timedelta(minutes=self.master_timeout_min)

    @property
    def iceberg_snapshot_retention(self) -> timedelta:
        return timedelta(days=self.iceberg_snapshot_retention_days)

    @property
    def mart_lock_timeout(self) -> timedelta:
        return timedelta(seconds=self.mart_lock_timeout_sec)

    @model_validator(mode="after")
    def _lag_within_api_window(self) -> Settings:
        if self.fetch_max_lag_min is not None and self.fetch_max_lag_min > self.status_period_min:
            raise ValueError(
                f"fetch_max_lag_min ({self.fetch_max_lag_min}) must not exceed "
                f"status_period_min ({self.status_period_min}): the API window would not cover "
                "the accepted run_after"
            )
        return self

    @model_validator(mode="after")
    def _min_observable_weeks_within_agg_weeks(self) -> Settings:
        if self.agg_min_observable_weeks > self.agg_weeks:
            raise ValueError(
                f"agg_min_observable_weeks ({self.agg_min_observable_weeks}) must not exceed "
                f"agg_weeks ({self.agg_weeks}): every cell would be reported as not enough data"
            )
        return self

    @field_validator("api_service_key", mode="before")
    @classmethod
    def _strip_api_service_key(cls, v: object) -> object:
        """앞뒤 공백 제거. 공백뿐인 값은 min_length로 거부된다."""
        return v.strip() if isinstance(v, str) else v

    @field_validator("s3_access_key", "s3_secret_key", mode="before")
    @classmethod
    def _blank_secret_is_unset(cls, v: object) -> object:
        """빈 값(.env.example 그대로)은 '설정 안 함'으로 본다. 빈 키로 접속을 시도하지 않게."""
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


@lru_cache
def get_database_settings() -> DatabaseSettings:
    return DatabaseSettings()
