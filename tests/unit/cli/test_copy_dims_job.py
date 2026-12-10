"""copy-dims job: settings reaching the flow, stage and replace; cleanup; skip on a held lock.

The flow itself runs on Spark in the spark tests; the mart replace runs against Postgres in
tests/db. Here the job's wiring is checked with the engine, the lock, Spark, write_staging and
replace_tables replaced at the job module.
"""

import json
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, MagicMock

import pytest

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import copy_dims as job
from eonje.config import Settings
from eonje.storage.postgres.lock import LockNotAvailableError
from eonje.storage.postgres.mart import MartTable

RUN_AFTER = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)

# Not the defaults, so an assertion only passes when the job takes the value from the settings
MART_SCHEMA = "mart_copy_test"
MART_LOCK_TIMEOUT_SEC = 3
SERVE_ZCODES = ["11", "41"]
FAST_CHARGER_MIN_KW = 50

STATION = MartTable(name="station", columns=("stat_id", "name"))


class _FlowFailed(RuntimeError):
    pass


@pytest.fixture
def ctx(api_key_env: str, database_url_env: str, monkeypatch: pytest.MonkeyPatch) -> JobContext:
    monkeypatch.setenv("EONJE_MART_SCHEMA", MART_SCHEMA)
    monkeypatch.setenv("EONJE_MART_LOCK_TIMEOUT_SEC", str(MART_LOCK_TIMEOUT_SEC))
    monkeypatch.setenv("EONJE_SERVE_ZCODES", json.dumps(SERVE_ZCODES))
    monkeypatch.setenv("EONJE_FAST_CHARGER_MIN_KW", str(FAST_CHARGER_MIN_KW))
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
def write_staging(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    write_staging = MagicMock(name="write_staging")
    monkeypatch.setattr(job, "write_staging", write_staging)
    return write_staging


@pytest.fixture
def replace_tables(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    replace_tables = MagicMock(name="replace_tables", return_value={"station": 3})
    monkeypatch.setattr(job, "replace_tables", replace_tables)
    return replace_tables


@pytest.fixture
def lock_held(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def held(engine: object, name: str) -> Iterator[None]:
        raise LockNotAvailableError(f"advisory lock {name!r} is held by another session")
        yield  # pragma: no cover

    monkeypatch.setattr(job, "advisory_lock", held)


@pytest.fixture
def lock_free(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def free(engine: object, name: str) -> Iterator[None]:
        yield

    monkeypatch.setattr(job, "advisory_lock", free)


@pytest.mark.usefixtures("engine", "spark_session", "lock_free")
def test_run_calls_the_flow_once_and_returns_ok_when_it_gets_the_lock(
    ctx: JobContext, flow: MagicMock
) -> None:
    # GIVEN no other run holds the copy_dims advisory lock
    # WHEN the job runs
    code = job.run(ctx)
    # THEN the flow is called once
    flow.assert_called_once()
    # AND the job exits OK
    assert code == exit_codes.OK


@pytest.mark.usefixtures("engine", "spark_session", "lock_free")
def test_run_passes_the_served_zcodes_and_the_fast_charger_threshold_from_the_settings(
    ctx: JobContext, flow: MagicMock
) -> None:
    # GIVEN settings serving zcodes 11 and 41 with a fast-charger threshold of 50 kW
    # WHEN the job runs
    job.run(ctx)
    # THEN the flow gets exactly those values
    kwargs = flow.call_args.kwargs
    assert (kwargs["zcodes"], kwargs["fast_min_kw"]) == (SERVE_ZCODES, FAST_CHARGER_MIN_KW)


@pytest.mark.usefixtures("engine", "spark_session", "lock_free")
def test_stage_given_to_the_flow_writes_to_the_mart_schema_of_the_configured_database(
    ctx: JobContext, flow: MagicMock, write_staging: MagicMock, database_url_env: str
) -> None:
    # GIVEN the job has run and handed its stage callback to the flow
    job.run(ctx)
    stage = flow.call_args.kwargs["stage"]
    rows = MagicMock(name="rows")

    # WHEN the flow stages rows for a mart table
    stage(rows, STATION)

    # THEN write_staging gets those rows and that table, the settings' database URL and mart schema
    write_staging.assert_called_once_with(
        rows, STATION, database_url=database_url_env, schema=MART_SCHEMA
    )


@pytest.mark.usefixtures("engine", "spark_session", "lock_free")
def test_replace_given_to_the_flow_uses_the_mart_schema_and_lock_timeout_from_the_settings(
    ctx: JobContext, flow: MagicMock, replace_tables: MagicMock
) -> None:
    # GIVEN the job has run and handed its replace callback to the flow
    job.run(ctx)
    replace = flow.call_args.kwargs["replace"]
    tables = [STATION]

    # WHEN the flow replaces the mart tables
    replace(tables)

    # THEN replace_tables gets those tables with the settings' mart schema and lock timeout
    replace_tables.assert_called_once_with(
        ANY, tables, schema=MART_SCHEMA, lock_timeout=timedelta(seconds=MART_LOCK_TIMEOUT_SEC)
    )


@pytest.mark.usefixtures("engine", "spark_session", "lock_free")
def test_run_raises_the_flow_error_unchanged(ctx: JobContext, flow: MagicMock) -> None:
    # GIVEN a flow that fails
    error = _FlowFailed("replace failed")
    flow.side_effect = error

    # WHEN the job runs
    # THEN the very same error reaches the caller
    with pytest.raises(_FlowFailed) as raised:
        job.run(ctx)
    assert raised.value is error


@pytest.mark.usefixtures("engine", "lock_free")
def test_run_stops_spark_when_the_flow_fails(
    ctx: JobContext, flow: MagicMock, spark_session: MagicMock
) -> None:
    # GIVEN a flow that fails
    flow.side_effect = _FlowFailed("replace failed")

    # WHEN the job runs and fails
    with pytest.raises(_FlowFailed):
        job.run(ctx)

    # THEN the Spark session it built is still stopped once
    spark_session.return_value.stop.assert_called_once_with()


@pytest.mark.usefixtures("spark_session", "lock_free")
def test_run_disposes_the_engine_when_the_flow_fails(
    ctx: JobContext, flow: MagicMock, engine: MagicMock
) -> None:
    # GIVEN a flow that fails
    flow.side_effect = _FlowFailed("replace failed")

    # WHEN the job runs and fails
    with pytest.raises(_FlowFailed):
        job.run(ctx)

    # THEN the engine is still disposed
    engine.dispose.assert_called_once_with()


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
