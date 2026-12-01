"""charger_state 반영. 새 상태를 임시 테이블에 부은 뒤 SQL 한 문장으로 반영한다.

부르는 쪽의 트랜잭션 안에서 돈다. 그래서 상태 반영과 워터마크 올리기를 한 트랜잭션으로 묶을 수
있다 (design.md 7장). 임시 테이블은 세션에만 보이고 커밋하면 비워진다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from eonje.timeutil import require_aware

_STAGE = "charger_state_incoming"


class StateRow(NamedTuple):
    """충전기 하나의 새 상태. transform.transitions.STATE_COLUMNS와 같은 순서다."""

    stat_id: str
    charger_id: str
    status_code: str | None
    observed_at: datetime
    run_key: str


def apply_states(session: Session, rows: Iterable[StateRow], *, now: datetime) -> int:
    """새 상태를 charger_state에 반영하고, 넣거나 바꾼 행 수를 돌려준다.

    없는 충전기는 넣는다. 있는 충전기는 (observed_at, run_key)가 더 뒤일 때만 바꾼다.
    그래서 늦게 도착한 옛 관측이 새 상태를 덮어쓰지 않고, 같은 행을 다시 넣어도 결과가 같다.
    rows에는 충전기마다 한 행만 있어야 한다.
    """

    require_aware("now", now)
    session.execute(
        text(
            f"CREATE TEMP TABLE IF NOT EXISTS {_STAGE} "
            "(LIKE charger_state INCLUDING DEFAULTS) ON COMMIT DELETE ROWS"
        )
    )
    session.execute(text(f"TRUNCATE {_STAGE}"))

    cursor = session.connection().connection.cursor()
    try:
        columns = "stat_id, charger_id, status_code, observed_at, run_key, updated_at"
        with cursor.copy(f"COPY {_STAGE} ({columns}) FROM STDIN") as copy:
            for row in rows:
                require_aware("observed_at", row.observed_at)
                copy.write_row((*row, now))
    finally:
        cursor.close()

    result = session.execute(
        text(
            f"""
            INSERT INTO charger_state AS s
                (stat_id, charger_id, status_code, observed_at, run_key, updated_at)
            SELECT stat_id, charger_id, status_code, observed_at, run_key, updated_at
            FROM {_STAGE}
            ON CONFLICT (stat_id, charger_id) DO UPDATE SET
                status_code = EXCLUDED.status_code,
                observed_at = EXCLUDED.observed_at,
                run_key = EXCLUDED.run_key,
                updated_at = EXCLUDED.updated_at
            WHERE (s.observed_at, s.run_key) < (EXCLUDED.observed_at, EXCLUDED.run_key)
            """
        )
    )
    return int(result.rowcount)  # type: ignore[attr-defined]
