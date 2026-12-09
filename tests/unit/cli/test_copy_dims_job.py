"""copy-dims job: skip when another run holds the lock.

The flow itself runs on Spark in the spark tests; the mart replace runs against Postgres in
tests/db. Here the job's wiring is checked with the engine, the lock and Spark replaced at the
job module.
"""

import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import copy_dims as job
from eonje.config import Settings
from eonje.storage.postgres.lock import LockNotAvailableError

RUN_AFTER = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)


@pytest.fixture
def ctx(api_key_env: str) -> JobContext:
    return JobContext(
        run_id="manual__copy_dims",
        run_after=RUN_AFTER,
        settings=Settings(),  # type: ignore[call-arg]
    )


@pytest.fixture
def flow(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stand in for eonje.load.mart_dims so run() imports no pyspark."""
    copy_dims = MagicMock(name="copy_dims")
    module = types.ModuleType("eonje.load.mart_dims")
    module.copy_dims = copy_dims  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eonje.load.mart_dims", module)
    return copy_dims


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    engine = MagicMock(name="engine")
    monkeypatch.setattr(job, "make_engine", lambda settings: engine)
    monkeypatch.setattr(job, "make_session_factory", lambda engine: MagicMock(name="factory"))
    return engine


@pytest.fixture
def spark_session(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    spark_session = MagicMock(name="spark_session")
    monkeypatch.setattr(job, "spark_session", spark_session)
    return spark_session


@pytest.fixture
def lock_held(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def held(engine: object, name: str) -> Iterator[None]:
        raise LockNotAvailableError(f"advisory lock {name!r} is held by another session")
        yield  # pragma: no cover

    monkeypatch.setattr(job, "advisory_lock", held)


@pytest.mark.usefixtures("flow", "engine", "spark_session", "lock_held")
def test_run_returns_skipped_when_another_run_holds_the_lock(ctx: JobContext) -> None:
    # GIVEN another run holds the copy_dims advisory lock
    # WHEN the job runs
    code = job.run(ctx)
    # THEN it exits with the skip code
    assert code == exit_codes.SKIPPED


@pytest.mark.usefixtures("flow", "engine", "lock_held")
def test_run_does_not_start_spark_when_the_lock_is_held(
    ctx: JobContext, spark_session: MagicMock
) -> None:
    # GIVEN another run holds the copy_dims advisory lock
    # WHEN the job runs
    job.run(ctx)
    # THEN no SparkSession is built
    spark_session.assert_not_called()


@pytest.mark.usefixtures("flow", "spark_session", "lock_held")
def test_run_disposes_the_engine_when_the_lock_is_held(ctx: JobContext, engine: MagicMock) -> None:
    # GIVEN another run holds the copy_dims advisory lock
    # WHEN the job runs
    job.run(ctx)
    # THEN the engine is still disposed
    engine.dispose.assert_called_once_with()
