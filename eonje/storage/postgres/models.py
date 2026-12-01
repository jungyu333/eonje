from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Integer, MetaData, SmallInteger, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ApiCallLog(Base):
    __tablename__ = "api_call_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    job: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(250))
    operation: Mapped[str] = mapped_column(String(64))
    page_no: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(SmallInteger)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    http_status: Mapped[int | None] = mapped_column(SmallInteger)
    result_code: Mapped[str | None] = mapped_column(String(16))
    total_count: Mapped[int | None] = mapped_column(Integer)
    elapsed_ms: Mapped[int] = mapped_column(Integer)


class TransformWatermark(Base):
    """변환 태스크별로 처리한 마지막 원본 run. 태스크가 자기 쓰기를 커밋한 뒤 올린다.

    처리 대상은 (collected_at, run_key)가 이 값보다 뒤인 완료 run이다 (design.md 7장).
    """

    __tablename__ = "transform_watermark"

    task: Mapped[str] = mapped_column(String(64), primary_key=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_key: Mapped[str] = mapped_column(String(250, collation="C"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ChargerState(Base):
    """충전기별로 마지막에 반영한 관측의 상태. 전이 계산에서 직전 상태로 쓴다 (design.md 7장).

    derive_transitions만 쓴다. 전이를 Iceberg에 커밋한 뒤에 이 테이블과 워터마크를 한 트랜잭션으로
    갱신한다. 전이 이력에서 다시 만들 수 있는 파생 캐시다.

    (observed_at, run_key)가 이 값보다 뒤인 관측만 반영한다. 그래서 늦게 도착한 옛 관측(마스터)이
    새 상태를 덮어쓰지 않는다. run_key는 워터마크와 같은 순서로 비교하려고 C collation을 쓴다.
    """

    __tablename__ = "charger_state"

    # 응답에서 온 값이라 길이를 제한하지 않는다. 예상보다 긴 값 때문에 적재가 실패하지 않게 한다
    stat_id: Mapped[str] = mapped_column(String(collation="C"), primary_key=True)
    charger_id: Mapped[str] = mapped_column(String(collation="C"), primary_key=True)
    status_code: Mapped[str | None] = mapped_column(String)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_key: Mapped[str] = mapped_column(String(250, collation="C"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
