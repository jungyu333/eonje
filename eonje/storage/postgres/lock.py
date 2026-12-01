"""Postgres advisory lock. 같은 잡이 동시에 두 개 돌지 않게 한다 (design.md 7장).

행이나 테이블이 아니라 이름에 거는 잠금이다. 잠금을 잡은 연결이 살아 있는 동안 유지되고,
프로세스가 죽어 연결이 끊기면 Postgres가 알아서 푼다. Airflow 설정과 무관하게 걸리므로
수동 CLI 실행도 막는다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text


class LockNotAvailableError(RuntimeError):
    """다른 연결이 같은 이름의 잠금을 잡고 있다."""


@contextmanager
def advisory_lock(engine: Engine, name: str) -> Iterator[None]:
    """블록을 도는 동안 name 잠금을 잡는다. 이미 잡혀 있으면 기다리지 않고 예외를 낸다.

    잠금용 연결을 하나 따로 쓴다. 블록 안의 작업은 다른 연결로 해도 된다.
    """
    # AUTOCOMMIT: 잠금은 트랜잭션이 아니라 연결에 걸린다. 트랜잭션을 열어 둔 채 기다리지 않는다
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        # 잠금 키는 정수라서 이름을 해시한다
        key = {"name": name}
        if not conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:name))"), key).scalar():
            raise LockNotAvailableError(f"advisory lock {name!r} is held by another session")
        try:
            yield
        finally:
            # 연결은 풀로 돌아가 살아 있으므로 직접 풀어야 한다
            conn.execute(text("SELECT pg_advisory_unlock(hashtext(:name))"), key)
