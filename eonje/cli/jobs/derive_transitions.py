"""관측(stg.obs_status)에서 전이(core.evt_transition)를 만들고 charger_state를 올리는 잡.

흐름은 load/transitions.py에 있고 여기는 연결만 한다. 처리할 구간은 워터마크 두 쌍으로 정한다.
관측 적재(dedupe_load_obs)가 끝낸 곳이 상한이고, 이 잡이 끝낸 곳이 하한이다. 관측 적재처럼
데이터셋마다 워터마크를 따로 둔다 (마스터 관측은 더 늦게 확정된다).

도는 동안 advisory lock을 잡는다. 이미 다른 실행이 돌고 있으면 건너뛴다. 못 한 일은 다음
실행이 워터마크부터 이어서 한다.

pyspark가 필요한 load.transitions는 run() 안에서 import한다. 레지스트리가 모든 잡 모듈을
import하는데 collector 이미지에는 pyspark가 없다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import dedupe_load_obs
from eonje.storage.lake.spark import spark_session
from eonje.storage.lake.transitions import ObsRange, read_observations, read_state
from eonje.storage.postgres.charger_state import StateRow, apply_states
from eonje.storage.postgres.db import make_engine, make_session_factory, session_scope
from eonje.storage.postgres.lock import LockNotAvailableError, advisory_lock
from eonje.storage.postgres.watermark import Watermark, advance_watermark, read_watermark
from eonje.storage.raw.paths import Dataset

log = logging.getLogger(__name__)

TASK = "derive_transitions"

# 관측의 source → 그 관측이 나온 원본 데이터셋
_DATASET = {"delta": Dataset.CHARGER_STATUS, "full": Dataset.CHARGER_INFO}


def watermark_task(dataset: Dataset) -> str:
    """데이터셋별 워터마크 이름 (transform_watermark.task)."""
    return f"{TASK}:{dataset}"


def pending_ranges(session: Session) -> list[ObsRange]:
    """종류(source)마다 아직 전이로 계산하지 않은 관측 구간. 할 일이 없는 종류는 빠진다."""
    ranges: list[ObsRange] = []
    for source, dataset in _DATASET.items():
        upto = read_watermark(session, dedupe_load_obs.watermark_task(dataset))
        after = read_watermark(session, watermark_task(dataset))
        if upto is None or (after is not None and after >= upto):
            continue
        ranges.append(ObsRange(source, after, upto))
    return ranges


def commit_day(session: Session, rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
    """하루치 새 상태와 워터마크를 같은 트랜잭션에 반영한다. 바꾼 상태 행 수를 돌려준다."""
    now = datetime.now(UTC)
    changed = apply_states(session, rows, now=now)
    for source, mark in marks.items():
        advance_watermark(session, watermark_task(_DATASET[source]), mark, now=now)
    return changed


def run(ctx: JobContext) -> int:
    from eonje.load.transitions import derive_transitions

    settings = ctx.settings
    database_url = settings.database_url.get_secret_value()
    engine = make_engine(settings)
    factory = make_session_factory(engine)

    def commit(rows: Iterator[StateRow], marks: Mapping[str, Watermark]) -> int:
        with session_scope(factory) as session:
            return commit_day(session, rows, marks)

    try:
        with advisory_lock(engine, TASK):
            with session_scope(factory) as session:
                ranges = pending_ranges(session)
            if not ranges:
                log.info("nothing to derive")
                return exit_codes.OK

            spark = spark_session(settings, app_name=TASK)
            try:
                derive_transitions(
                    spark,
                    read_observations(spark),
                    ranges,
                    read_state=lambda: read_state(spark, database_url),
                    commit=commit,
                )
            finally:
                spark.stop()
    except LockNotAvailableError:
        log.warning("another %s is running, skipping", TASK)
        return exit_codes.SKIPPED
    finally:
        engine.dispose()
    return exit_codes.OK
