"""전이(core.evt_transition)에서 세션(core.fact_session)을 만드는 잡.

흐름은 load/sessions.py에 있고 여기는 연결만 한다. 처리할 구간은 워터마크 두 쌍으로 정한다.
전이 계산(derive_transitions)이 끝낸 곳이 상한이고, 이 잡이 끝낸 곳이 하한이다. 전이 계산처럼
데이터셋마다 워터마크를 따로 둔다. 마스터에서 찾은 전이(reconciled)는 상태 변경분에서 찾은
전이(observed)보다 늦게 써지므로, 하나로 두면 먼저 지나가 버려 놓친다.

도는 동안 advisory lock을 잡는다. 이미 다른 실행이 돌고 있으면 건너뛴다. 못 한 일은 다음
실행이 워터마크부터 이어서 한다.

pyspark가 필요한 load.sessions는 run() 안에서 import한다. 레지스트리가 모든 잡 모듈을
import하는데 collector 이미지에는 pyspark가 없다.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import derive_transitions
from eonje.storage.lake.sessions import read_transitions
from eonje.storage.lake.spark import spark_session
from eonje.storage.lake.transitions import ObsRange
from eonje.storage.postgres.db import make_engine, make_session_factory, session_scope
from eonje.storage.postgres.lock import LockNotAvailableError, advisory_lock
from eonje.storage.postgres.watermark import Watermark, advance_watermark, read_watermark
from eonje.storage.raw.paths import Dataset

log = logging.getLogger(__name__)

TASK = "upsert_sessions"

# 전이의 source → 그 전이가 나온 원본 데이터셋
_DATASET = {"observed": Dataset.CHARGER_STATUS, "reconciled": Dataset.CHARGER_INFO}


def watermark_task(dataset: Dataset) -> str:
    """데이터셋별 워터마크 이름 (transform_watermark.task)."""
    return f"{TASK}:{dataset}"


def pending_ranges(session: Session) -> list[ObsRange]:
    """종류(source)마다 아직 세션으로 만들지 않은 전이 구간. 할 일이 없는 종류는 빠진다."""
    ranges: list[ObsRange] = []
    for source, dataset in _DATASET.items():
        upto = read_watermark(session, derive_transitions.watermark_task(dataset))
        after = read_watermark(session, watermark_task(dataset))
        if upto is None or (after is not None and after >= upto):
            continue
        ranges.append(ObsRange(source, after, upto))
    return ranges


def advance_day(session: Session, marks: Mapping[str, Watermark]) -> None:
    """하루치 묶음의 종류별 워터마크를 같은 트랜잭션에 올린다."""
    now = datetime.now(UTC)
    for source, mark in marks.items():
        advance_watermark(session, watermark_task(_DATASET[source]), mark, now=now)


def run(ctx: JobContext) -> int:
    from eonje.load.sessions import upsert_sessions

    settings = ctx.settings
    engine = make_engine(settings)
    factory = make_session_factory(engine)

    def advance(marks: Mapping[str, Watermark]) -> None:
        with session_scope(factory) as session:
            advance_day(session, marks)

    try:
        with advisory_lock(engine, TASK):
            with session_scope(factory) as session:
                ranges = pending_ranges(session)
            if not ranges:
                log.info("no new transitions")
                return exit_codes.OK

            spark = spark_session(settings, app_name=TASK)
            try:
                upsert_sessions(spark, read_transitions(spark), ranges, advance=advance)
            finally:
                spark.stop()
    except LockNotAvailableError:
        log.warning("another %s is running, skipping", TASK)
        return exit_codes.SKIPPED
    finally:
        engine.dispose()
    return exit_codes.OK
