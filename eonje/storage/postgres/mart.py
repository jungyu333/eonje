"""마트 테이블 통째 교체. 스테이징 테이블의 내용으로 대상 테이블을 한 트랜잭션에 바꾼다.

마트 테이블은 Django(backend/)가 만든다. 여기서는 내용만 바꾼다. Spark가 스테이징 테이블
(<테이블>__stg)에 먼저 써 두고(storage/lake/mart.py), 이 모듈이 부르는 쪽의 트랜잭션 안에서
대상을 비우고 스테이징에서 옮겨 넣는다. 커밋 전에는 조회에 이전 내용이 보이고, 실패하면
이전 내용이 그대로 남는다 (design.md 6장 "마트에 쓰는 방법").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

_STAGING_SUFFIX = "__stg"


@dataclass(frozen=True)
class MartTable:
    """교체할 마트 테이블 하나.

    columns는 스테이징에서 옮길 컬럼이다. id는 DB가 채우므로 넣지 않는다.
    """

    name: str
    columns: tuple[str, ...]

    @property
    def staging(self) -> str:
        return f"{self.name}{_STAGING_SUFFIX}"


class EmptyStagingError(RuntimeError):
    """스테이징 테이블이 비어 있다. 그대로 교체하면 서빙 테이블이 비워진다."""


def _clear_sql(tables: Sequence[MartTable]) -> str:
    """대상 테이블을 비우는 문장. 비우는 방식은 여기 한 곳에서만 정한다.

    TRUNCATE는 커밋까지 조회를 막는다. 작은 테이블에서는 1초 안쪽이다. 큰 집계 테이블은
    다른 방식이 필요할 수 있다 (design.md 12장).
    """
    return "TRUNCATE " + ", ".join(t.name for t in tables)


def _set_search_path(session: Session, path: str) -> None:
    """이 트랜잭션 동안의 search_path. 트랜잭션이 끝나면 접속의 원래 값으로 돌아간다."""
    session.execute(text("SELECT set_config('search_path', :path, true)"), {"path": path})


def replace_tables(
    session: Session, tables: Sequence[MartTable], *, schema: str, lock_timeout: timedelta
) -> dict[str, int]:
    """tables를 각자의 스테이징 테이블 내용으로 바꾸고, 테이블별로 넣은 행 수를 돌려준다.

    부르는 쪽의 트랜잭션 안에서 돈다. 여러 테이블을 함께 넘기면 조회에는 모두 바뀌기 전이거나
    모두 바뀐 뒤만 보인다. schema는 마트 테이블과 스테이징 테이블이 있는 스키마다.

    - 스테이징이 하나라도 비어 있으면 아무것도 건드리지 않고 EmptyStagingError를 낸다
    - lock_timeout 안에 테이블 잠금을 얻지 못하면 Postgres 오류가 그대로 올라온다. 오래 걸리는
      조회 뒤에서 기다리는 동안 새 조회가 모두 줄을 서는 것을 막는다
    - 끝나면 스테이징 테이블을 지운다

    부르는 쪽의 search_path는 돌려줄 때 원래 값으로 되돌린다. 같은 트랜잭션에서 이어서 다른
    스키마의 테이블(워터마크 등)을 쓸 수 있다. lock_timeout은 되돌리지 않는다. 트랜잭션이 끝날
    때까지 남아 뒤따르는 문장에도 걸린다. DB 오류로 끝나면 트랜잭션이 이미 깨져 있어 되돌리는
    문장을 돌릴 수 없다. 그때는 부르는 쪽의 롤백이 두 값을 모두 원래대로 돌린다.
    """
    if not tables:
        raise ValueError("tables is empty")

    caller_path = session.execute(text("SELECT current_setting('search_path')")).scalar_one()
    _set_search_path(session, schema)
    for table in tables:
        staged = session.execute(text(f"SELECT count(*) FROM {table.staging}")).scalar_one()
        if staged == 0:
            _set_search_path(session, caller_path)
            raise EmptyStagingError(f"{table.staging} is empty: {table.name} is left unchanged")

    # 트랜잭션이 끝나면 원래 값으로 돌아간다 (is_local = true)
    timeout_ms = int(lock_timeout.total_seconds() * 1000)
    session.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": f"{timeout_ms}ms"}
    )
    session.execute(text(_clear_sql(tables)))

    inserted: dict[str, int] = {}
    for table in tables:
        columns = ", ".join(table.columns)
        result = session.execute(
            text(f"INSERT INTO {table.name} ({columns}) SELECT {columns} FROM {table.staging}")
        )
        inserted[table.name] = int(result.rowcount)  # type: ignore[attr-defined]
    for table in tables:
        session.execute(text(f"DROP TABLE {table.staging}"))
    _set_search_path(session, caller_path)
    return inserted
