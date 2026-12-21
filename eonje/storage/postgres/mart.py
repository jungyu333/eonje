"""마트 테이블 통째 교체. 스테이징 테이블의 내용으로 대상 테이블을 한 트랜잭션에 바꾼다.

마트 테이블은 Django(backend/)가 만든다. 여기서는 내용만 바꾼다. Spark가 스테이징 테이블
(<테이블>__stg)에 먼저 써 두고(storage/lake/mart.py), 이 모듈이 부르는 쪽의 트랜잭션 안에서
대상을 스테이징의 내용으로 바꾼다. 커밋 전에는 조회에 이전 내용이 보이고, 실패하면 이전 내용이
그대로 남는다 (design.md 6장 "마트에 쓰는 방법").

바꾸는 방법은 테이블마다 둘 중 하나다.

- 비우고 넣기 (기본): TRUNCATE + INSERT. 넣는 동안 조회를 막는다. 작은 테이블에 쓴다
- 바꿔 끼우기 (swap=True): 같은 모양의 새 테이블(<테이블>__new)에 미리 넣어 두고(prepare_tables),
  교체 때는 이름만 바꾼다. 조회를 막는 것은 이름을 바꾸는 순간뿐이다. 큰 테이블에 쓴다
  (design.md 6장 "큰 테이블의 교체")
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

_STAGING_SUFFIX = "__stg"
_FRESH_SUFFIX = "__new"
_RETIRED_SUFFIX = "__old"


@dataclass(frozen=True)
class MartTable:
    """교체할 마트 테이블 하나.

    columns는 스테이징에서 옮길 컬럼이다. id는 DB가 채우므로 넣지 않는다.
    swap이 참이면 비우고 넣는 대신 새 테이블과 바꿔 끼운다.
    """

    name: str
    columns: tuple[str, ...]
    swap: bool = False

    @property
    def staging(self) -> str:
        return f"{self.name}{_STAGING_SUFFIX}"

    @property
    def fresh(self) -> str:
        """바꿔 끼울 새 테이블. prepare_tables가 만들고 replace_tables가 대상의 이름을 준다."""
        return f"{self.name}{_FRESH_SUFFIX}"

    @property
    def retired(self) -> str:
        """바꿔 끼우는 트랜잭션 안에서만 있는, 지워질 옛 테이블의 이름."""
        return f"{self.name}{_RETIRED_SUFFIX}"


class EmptyStagingError(RuntimeError):
    """스테이징 테이블이 비어 있다. 그대로 교체하면 서빙 테이블이 비워진다."""


class MartShapeError(RuntimeError):
    """바꿔 끼울 수 없는 모양이다. 새 테이블이 대상과 달라졌거나, 베낄 수 없는 것이 대상에 있다."""


def _clear_sql(tables: Sequence[MartTable]) -> str:
    """대상 테이블을 비우는 문장. 비우는 방식은 여기 한 곳에서만 정한다.

    TRUNCATE는 커밋까지 조회를 막는다. 작은 테이블에서는 1초 안쪽이다. 큰 테이블은 swap으로
    바꿔 끼운다.
    """
    return "TRUNCATE " + ", ".join(t.name for t in tables)


def _set_search_path(session: Session, path: str) -> None:
    """이 트랜잭션 동안의 search_path. 트랜잭션이 끝나면 접속의 원래 값으로 돌아간다."""
    session.execute(text("SELECT set_config('search_path', :path, true)"), {"path": path})


def _caller_path(session: Session) -> str:
    return str(session.execute(text("SELECT current_setting('search_path')")).scalar_one())


def _count(session: Session, table: str) -> int:
    return int(session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def _quoted(name: str) -> str:
    """카탈로그에서 읽은 이름을 문장에 넣을 때 쓴다."""
    return '"' + name.replace('"', '""') + '"'


def prepare_tables(session: Session, tables: Sequence[MartTable], *, schema: str) -> None:
    """swap인 테이블마다 새 테이블을 만들어 스테이징의 내용을 넣어 둔다. 나머지는 건너뛴다.

    대상 테이블을 건드리지 않으므로 조회를 막지 않는다. 오래 걸리는 것은 이 단계다. 부르는 쪽이
    커밋한 뒤에 replace_tables를 부른다. 그 사이에 죽으면 새 테이블이 남고 마트는 이전 내용
    그대로다. 다음 호출이 남은 것을 지우고 다시 만든다.

    새 테이블은 대상의 지금 구조를 베낀다 (LIKE ... INCLUDING ALL). 컬럼·기본값·체크 제약·
    인덱스가 따라온다. 베끼지 못하는 외래 키와 트리거가 대상에 있으면 MartShapeError를 낸다.
    스테이징이 비어 있으면 아무것도 만들지 않고 EmptyStagingError를 낸다.

    옮겨 넣은 스테이징은 여기서 지운다. 교체까지 두면 대상·스테이징·새 테이블이 함께 있어
    디스크를 그만큼 더 쓴다.

    이 트랜잭션이 끝날 때까지 대상에 읽기 잠금(ACCESS SHARE)이 남는다. 조회는 막지 않지만,
    그동안 들어온 ALTER TABLE(마이그레이션)은 기다리고 그 뒤로 새 조회가 줄을 선다.
    """
    swapped = [t for t in tables if t.swap]
    caller_path = _caller_path(session)
    _set_search_path(session, schema)
    for table in swapped:
        if _count(session, table.staging) == 0:
            _set_search_path(session, caller_path)
            raise EmptyStagingError(f"{table.staging} is empty: {table.name} is left unchanged")
    for table in swapped:
        _refuse_uncopied(session, table)
        session.execute(text(f"DROP TABLE IF EXISTS {table.fresh}, {table.retired}"))
        session.execute(text(f"CREATE TABLE {table.fresh} (LIKE {table.name} INCLUDING ALL)"))
        columns = ", ".join(table.columns)
        session.execute(
            text(f"INSERT INTO {table.fresh} ({columns}) SELECT {columns} FROM {table.staging}")
        )
        # 통계가 없으면 교체 직후의 조회가 나쁜 계획으로 돈다
        session.execute(text(f"ANALYZE {table.fresh}"))
        session.execute(text(f"DROP TABLE {table.staging}"))
    _set_search_path(session, caller_path)


def replace_tables(
    session: Session, tables: Sequence[MartTable], *, schema: str, lock_timeout: timedelta
) -> dict[str, int]:
    """tables를 각자의 스테이징 테이블 내용으로 바꾸고, 테이블별로 넣은 행 수를 돌려준다.

    부르는 쪽의 트랜잭션 안에서 돈다. 여러 테이블을 함께 넘기면 조회에는 모두 바뀌기 전이거나
    모두 바뀐 뒤만 보인다. schema는 마트 테이블과 스테이징 테이블이 있는 스키마다. swap인
    테이블은 prepare_tables가 만들어 둔 새 테이블과 이름을 바꾼다.

    - 스테이징(swap이면 새 테이블)이 하나라도 비어 있으면 아무것도 건드리지 않고
      EmptyStagingError를 낸다
    - lock_timeout 안에 테이블 잠금을 얻지 못하면 Postgres 오류가 그대로 올라온다. 오래 걸리는
      조회 뒤에서 기다리는 동안 새 조회가 모두 줄을 서는 것을 막는다
    - swap인 테이블의 새 테이블이 대상과 구조가 다르면 MartShapeError를 낸다 (준비한 뒤에
      마이그레이션이 대상을 바꾼 경우). 그대로 끼우면 그 변경이 조용히 사라진다
    - 끝나면 스테이징 테이블을 지운다 (swap인 테이블의 것은 prepare_tables가 이미 지웠다)

    부르는 쪽의 search_path는 돌려줄 때 원래 값으로 되돌린다. 같은 트랜잭션에서 이어서 다른
    스키마의 테이블(워터마크 등)을 쓸 수 있다. lock_timeout은 되돌리지 않는다. 트랜잭션이 끝날
    때까지 남아 뒤따르는 문장에도 걸린다. DB 오류로 끝나면 트랜잭션이 이미 깨져 있어 되돌리는
    문장을 돌릴 수 없다. 그때는 부르는 쪽의 롤백이 두 값을 모두 원래대로 돌린다.

    끝나면 걸린 시간을 셋으로 나눠 로그에 남긴다: 행 수를 센 시간, 잠금을 기다린 시간, 그
    나머지(잠근 채 비교하고 바꾸고 넣은 시간). 조회는 세는 동안에만 영향이 없다. 잠금을
    기다리는 동안에도 새 조회는 그 뒤에 줄을 선다. 커밋은 부르는 쪽이 하므로 여기에 들어 있지
    않다 (design.md 6장 "큰 테이블의 교체").

    - 잠금을 기다린 시간은 LOCK TABLE과 TRUNCATE 문장이 걸린 시간의 합이다. 가장 길었던 한
      번도 함께 남긴다: lock_timeout은 문장마다 따로 걸리므로 그것과 견줄 값은 합이 아니다
    - 세기를 마친 뒤에 실패하면 그때까지의 시간을 WARNING으로 남기고 오류를 그대로 올린다.
      잠금을 쥔 채 실패한 날에 조회가 얼마나 멈췄는지 알 수 있다
    """
    if not tables:
        raise ValueError("tables is empty")

    started = time.monotonic()
    caller_path = _caller_path(session)
    _set_search_path(session, schema)
    rows: dict[str, int] = {}
    for table in tables:
        source = table.fresh if table.swap else table.staging
        rows[table.name] = _count(session, source)
        if rows[table.name] == 0:
            _set_search_path(session, caller_path)
            raise EmptyStagingError(f"{source} is empty: {table.name} is left unchanged")
    counted = time.monotonic()

    # 트랜잭션이 끝나면 원래 값으로 돌아간다 (is_local = true)
    timeout_ms = int(lock_timeout.total_seconds() * 1000)
    session.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": f"{timeout_ms}ms"}
    )
    # 바꿔 끼울 테이블을 먼저 잠근다. 그 잠금은 오래 걸리는 조회 뒤에서 lock_timeout까지 기다릴
    # 수 있다. 작은 테이블을 먼저 비우면 그동안 그 테이블의 조회까지 함께 막힌다
    waits: list[float] = []
    try:
        for table in tables:
            if table.swap:
                _swap(session, table, waits)
        cleared = [t for t in tables if not t.swap]
        if cleared:
            # 작은 테이블이라 이 문장의 시간은 거의 전부 잠금을 기다린 시간이다
            clear_started = time.monotonic()
            session.execute(text(_clear_sql(cleared)))
            waits.append(time.monotonic() - clear_started)
        for table in cleared:
            columns = ", ".join(table.columns)
            result = session.execute(
                text(f"INSERT INTO {table.name} ({columns}) SELECT {columns} FROM {table.staging}")
            )
            rows[table.name] = int(result.rowcount)  # type: ignore[attr-defined]
        for table in cleared:
            session.execute(text(f"DROP TABLE {table.staging}"))
        _set_search_path(session, caller_path)
    except Exception:
        # 얻지 못한 잠금을 기다린 시간은 waits에 없다. 세기 뒤로 흐른 시간에 들어 있다
        log.warning(
            "mart replace failed %.1f s after the count: counted in %.1f s, "
            "waited %.1f s for the locks it got (longest %.1f s)",
            time.monotonic() - counted,
            counted - started,
            sum(waits),
            max(waits, default=0.0),
        )
        raise
    finished = time.monotonic()
    log.info(
        "mart replace: counted in %.1f s, waited %.1f s for locks (longest %.1f s), "
        "worked %.1f s under them",
        counted - started,
        sum(waits),
        max(waits, default=0.0),
        finished - counted - sum(waits),
    )
    return rows


def _swap(session: Session, table: MartTable, waits: list[float]) -> None:
    """새 테이블에 대상의 이름을 주고 옛 테이블을 지운다. 딸린 이름도 원래대로 되돌린다.

    LIKE로 베낀 테이블은 인덱스와 시퀀스의 이름이 새로 지어져 있다 (체크 제약의 이름은 그대로
    따라온다). Django의 마이그레이션은 이름으로 인덱스와 제약을 찾으므로, 정의가 같은 것끼리
    짝지어 원래 이름을 돌려준다.

    바꾸기 전에 대상을 잠그고 새 테이블과 구조를 비교한다: 컬럼, 체크 제약, 인덱스. 새 테이블을
    만든 뒤에 대상이 바뀌었으면 (그 사이에 마이그레이션이 돌았다) MartShapeError를 낸다. 잠근
    뒤에 읽어야 비교와 교체 사이에 대상이 다시 바뀌지 않는다. 잠금에도 lock_timeout이 걸린다.
    잠금을 기다린 시간(초)을 waits에 더한다. 잠근 뒤에 실패해도 그 시간은 남는다.
    """
    lock_started = time.monotonic()
    session.execute(text(f"LOCK TABLE {table.name} IN ACCESS EXCLUSIVE MODE"))
    waits.append(time.monotonic() - lock_started)
    want_indexes = _indexes(session, table.name)
    want_sequences = _sequences(session, table.name)
    if _shape(session, table.fresh) != _shape(session, table.name):
        raise MartShapeError(
            f"{table.fresh} no longer has the columns and check constraints of {table.name}"
        )
    have_indexes = _indexes(session, table.fresh)
    if have_indexes.keys() != want_indexes.keys():
        raise MartShapeError(f"{table.fresh} no longer has the indexes of {table.name}")

    session.execute(text(f"ALTER TABLE {table.name} RENAME TO {table.retired}"))
    session.execute(text(f"ALTER TABLE {table.fresh} RENAME TO {table.name}"))
    session.execute(text(f"DROP TABLE {table.retired}"))
    for definition, (index, constraint) in have_indexes.items():
        want_index, want_constraint = want_indexes[definition]
        if constraint is not None and want_constraint is not None:
            if constraint != want_constraint:
                # 제약의 이름을 바꾸면 딸린 인덱스의 이름도 같이 바뀐다
                session.execute(
                    text(
                        f"ALTER TABLE {table.name} RENAME CONSTRAINT {_quoted(constraint)} "
                        f"TO {_quoted(want_constraint)}"
                    )
                )
        elif index != want_index:
            session.execute(text(f"ALTER INDEX {_quoted(index)} RENAME TO {_quoted(want_index)}"))
    for column, sequence in _sequences(session, table.name).items():
        want_sequence = want_sequences.get(column)
        if want_sequence is not None and sequence != want_sequence:
            session.execute(
                text(f"ALTER SEQUENCE {_quoted(sequence)} RENAME TO {_quoted(want_sequence)}")
            )

    if _indexes(session, table.name) != want_indexes:
        raise MartShapeError(f"index or constraint names of {table.name} changed in the swap")
    if _sequences(session, table.name) != want_sequences:
        raise MartShapeError(f"sequence names of {table.name} changed in the swap")


def _indexes(session: Session, table: str) -> dict[str, tuple[str, str | None]]:
    """table의 인덱스: 정의 → (인덱스 이름, 딸린 제약의 이름). 정의에는 이름이 들어 있지 않다.

    정의의 컬럼은 번호가 아니라 이름으로 적는다. 컬럼을 지운 테이블은 그 번호가 빈자리로 남는데
    LIKE로 베낀 테이블은 번호를 다시 매겨서, 번호로 비교하면 같은 인덱스가 다르게 보인다.
    식으로 된 자리는 빈 이름이고 식은 따로 비교한다.
    """
    found = session.execute(
        text(
            "SELECT concat_ws('|', i.indisprimary, i.indisunique, "
            "         (SELECT string_agg(coalesce(a.attname, ''), ',' ORDER BY k.ord) "
            "          FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) "
            "          LEFT JOIN pg_attribute a "
            "               ON a.attrelid = i.indrelid AND a.attnum = k.attnum), "
            "         i.indclass::text, i.indoption::text, i.indcollation::text, "
            "         coalesce(pg_get_expr(i.indexprs, i.indrelid), ''), "
            "         coalesce(pg_get_expr(i.indpred, i.indrelid), '')) AS definition, "
            "       c.relname, con.conname "
            "FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "LEFT JOIN pg_constraint con ON con.conindid = i.indexrelid "
            "     AND con.conrelid = i.indrelid AND con.contype IN ('p', 'u', 'x') "
            "WHERE i.indrelid = to_regclass(:t)"
        ),
        {"t": table},
    ).all()
    indexes = {str(row[0]): (str(row[1]), None if row[2] is None else str(row[2])) for row in found}
    if len(indexes) != len(found):
        raise MartShapeError(f"{table} has two indexes with the same definition")
    return indexes


def _shape(session: Session, table: str) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]]]:
    """table의 컬럼과 체크 제약. 대상과 새 테이블이 같은 모양인지 비교하는 데 쓴다.

    컬럼은 순서대로 (이름, 타입, collation, NOT NULL, identity, generated, 기본값 식)이고, 체크
    제약은 (이름, 정의)다. 인덱스와 시퀀스는 이름이 달라 따로 본다 (_indexes, _sequences).
    """
    columns = session.execute(
        text(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod), "
            "       coalesce(a.attcollation::regcollation::text, ''), a.attnotnull::text, "
            "       a.attidentity::text, a.attgenerated::text, "
            "       coalesce(pg_get_expr(d.adbin, d.adrelid), '') "
            "FROM pg_attribute a "
            "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "WHERE a.attrelid = to_regclass(:t) AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY a.attnum"
        ),
        {"t": table},
    ).all()
    checks = session.execute(
        text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass(:t) AND contype = 'c' ORDER BY conname"
        ),
        {"t": table},
    ).all()
    return (
        [tuple(str(value) for value in row) for row in columns],
        [tuple(str(value) for value in row) for row in checks],
    )


def _sequences(session: Session, table: str) -> dict[str, str]:
    """table의 컬럼이 가진 시퀀스: 컬럼 이름 → 시퀀스 이름 (identity, serial)."""
    found = session.execute(
        text(
            "SELECT a.attname, s.relname "
            "FROM pg_attribute a "
            "JOIN pg_class s ON s.oid = pg_get_serial_sequence(:t, a.attname)::regclass "
            "WHERE a.attrelid = to_regclass(:t) AND a.attnum > 0 AND NOT a.attisdropped"
        ),
        {"t": table},
    ).all()
    return {str(row[0]): str(row[1]) for row in found}


def _refuse_uncopied(session: Session, table: MartTable) -> None:
    """LIKE가 베끼지 않는 것이 대상에 있으면 멈춘다. 모르고 바꿔 끼우면 조용히 사라진다.

    이 테이블이 다른 테이블을 가리키는 외래 키, 트리거, 테이블 저장 옵션(자동 정리 설정 등),
    행 수준 보안과 그 정책이 그렇다. 다른 테이블이 이 테이블을 가리키는 외래 키와 이 테이블을
    읽는 뷰는 옛 테이블을 지울 때 Postgres가 막아 준다.
    """
    foreign_keys, triggers, options, policies = session.execute(
        text(
            "SELECT (SELECT count(*) FROM pg_constraint "
            "        WHERE conrelid = c.oid AND contype = 'f'), "
            "       (SELECT count(*) FROM pg_trigger "
            "        WHERE tgrelid = c.oid AND NOT tgisinternal), "
            "       coalesce(array_length(c.reloptions, 1), 0), "
            "       (SELECT count(*) FROM pg_policy WHERE polrelid = c.oid) "
            "       + c.relrowsecurity::int "
            "FROM pg_class c WHERE c.oid = to_regclass(:t)"
        ),
        {"t": table.name},
    ).one()
    if foreign_keys or triggers or options or policies:
        raise MartShapeError(
            f"{table.name} has {foreign_keys} foreign key(s), {triggers} trigger(s), "
            f"{options} storage option(s) and {policies} row security setting(s) "
            "that a swapped-in copy would lose"
        )
