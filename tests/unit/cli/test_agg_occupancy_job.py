"""agg-occupancy job: skip until sessions reach the window end, what reaches the flow, cleanup.

The flow itself runs on Spark in tests/spark/load/test_load_occupancy.py; the mart prepare and
replace run against Postgres in tests/db/test_mart_replace.py. Here the job's wiring is checked
with the engine, the lock, the watermark read, Spark, the raw filesystem, the readers and the mart
writers replaced at the job module.
"""

import json
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from unittest.mock import ANY, MagicMock, create_autospec

import pytest

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import agg_occupancy as job
from eonje.cli.jobs import derive_transitions, upsert_sessions
from eonje.config import Settings
from eonje.load.observed import AggWindow
from eonje.storage.postgres.lock import LockNotAvailableError
from eonje.storage.postgres.mart import MartTable
from eonje.storage.postgres.watermark import Watermark
from eonje.storage.raw.paths import Dataset
from eonje.storage.raw.run import MANIFEST_VERSION, RunManifest
from eonje.timeutil import KST

RUN_AFTER = datetime(2026, 12, 9, 16, 0, tzinfo=UTC)  # 2026-12-10 01:00 KST, still 12-09 in UTC

# Not the defaults, so an assertion only passes when the job takes the value from the settings
MART_SCHEMA = "mart_agg_test"
MART_LOCK_TIMEOUT_SEC = 4
SERVE_ZCODES = ["11", "41"]
STATUS_PERIOD_MIN = 7
AGG_WEEKS = 5
AGG_MIN_OBSERVABLE_WEEKS = 3
AGG_WEEK_MIN_SECONDS = 2400
FAST_CHARGER_MIN_KW = 50

# The window for RUN_AFTER: AGG_WEEKS * 7 days ending 2026-12-09, the day before in KST
WINDOW_START_DATE = date(2026, 11, 5)
WINDOW_END_DATE = date(2026, 12, 9)
WINDOW_START = datetime(2026, 11, 4, 15, 0, tzinfo=UTC)  # 2026-11-05 00:00 KST
WINDOW_END = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)  # 2026-12-10 00:00 KST, outside the window

CAUGHT_UP = WINDOW_END + timedelta(minutes=50)  # 00:50 KST the day after the window
LAST_RUN_BEFORE_END = WINDOW_END - timedelta(minutes=10)  # 23:50 KST on the window's last day
# Two status watermarks past the window end, one earlier than the other
EARLIER_MARK = WINDOW_END + timedelta(minutes=30)  # 00:30 KST
LATER_MARK = CAUGHT_UP  # 00:50 KST

TRANSITIONS_TASK = derive_transitions.watermark_task(Dataset.CHARGER_STATUS)
SESSIONS_TASK = upsert_sessions.watermark_task(Dataset.CHARGER_STATUS)
MASTER_TRANSITIONS_TASK = derive_transitions.watermark_task(Dataset.CHARGER_INFO)
MASTER_SESSIONS_TASK = upsert_sessions.watermark_task(Dataset.CHARGER_INFO)

AGG_PERIOD = MartTable(name="agg_period", columns=("weeks", "computed_at"))


def _mark(collected_at: datetime) -> Watermark:
    return Watermark(collected_at=collected_at, run_key=f"scheduled__{collected_at:%Y%m%dT%H%M}")


def _run(collected: datetime) -> RunManifest:
    """A complete charger_status run collected at `collected`, as the raw writer records it."""
    collected_at = collected.astimezone(UTC).isoformat()
    return RunManifest(
        version=MANIFEST_VERSION,
        dataset=str(Dataset.CHARGER_STATUS),
        operation="getChargerStatus",
        dt=collected.astimezone(KST).date().isoformat(),
        run_key=f"scheduled__{collected_at}",
        collected_at=collected_at,
        total_count=10,
        row_count=10,
        page_size=9999,
        expected_pages=1,
        pages=[1],
    )


def _manifests_given(flow: MagicMock) -> list[RunManifest]:
    """The manifests the job handed to the flow, its fourth positional argument."""
    return list(flow.call_args.args[3])


class _FlowFailed(RuntimeError):
    pass


@pytest.fixture
def ctx(api_key_env: str, database_url_env: str, monkeypatch: pytest.MonkeyPatch) -> JobContext:
    monkeypatch.setenv("EONJE_MART_SCHEMA", MART_SCHEMA)
    monkeypatch.setenv("EONJE_MART_LOCK_TIMEOUT_SEC", str(MART_LOCK_TIMEOUT_SEC))
    monkeypatch.setenv("EONJE_SERVE_ZCODES", json.dumps(SERVE_ZCODES))
    monkeypatch.setenv("EONJE_STATUS_PERIOD_MIN", str(STATUS_PERIOD_MIN))
    monkeypatch.setenv("EONJE_AGG_WEEKS", str(AGG_WEEKS))
    monkeypatch.setenv("EONJE_AGG_MIN_OBSERVABLE_WEEKS", str(AGG_MIN_OBSERVABLE_WEEKS))
    monkeypatch.setenv("EONJE_AGG_WEEK_MIN_SECONDS", str(AGG_WEEK_MIN_SECONDS))
    monkeypatch.setenv("EONJE_FAST_CHARGER_MIN_KW", str(FAST_CHARGER_MIN_KW))
    return JobContext(
        run_id="manual__agg_occupancy",
        run_after=RUN_AFTER,
        settings=Settings(),  # type: ignore[call-arg]
    )


# Every external call of the job is replaced for every test (autouse), so none can reach a real
# store by accident. Tests ask for a fixture by name only to look at its calls.


@pytest.fixture(autouse=True)
def flow(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stand in for eonje.load.occupancy so run() imports no pyspark."""
    aggregate_occupancy = MagicMock(name="aggregate_occupancy")
    module = types.ModuleType("eonje.load.occupancy")
    module.aggregate_occupancy = aggregate_occupancy  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eonje.load.occupancy", module)
    return aggregate_occupancy


@pytest.fixture(autouse=True)
def engine(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    engine = MagicMock(name="engine")
    monkeypatch.setattr(job, "make_engine", lambda settings: engine)
    monkeypatch.setattr(job, "make_session_factory", lambda engine: MagicMock(name="factory"))
    return engine


@pytest.fixture(autouse=True)
def free_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def free(engine: object, name: str) -> Iterator[None]:
        yield

    monkeypatch.setattr(job, "advisory_lock", free)


@pytest.fixture
def lock_held(free_lock: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replaces the free lock (asked for first, so this one is set last)."""

    @contextmanager
    def held(engine: object, name: str) -> Iterator[None]:
        raise LockNotAvailableError(f"advisory lock {name!r} is held by another session")
        yield  # pragma: no cover

    monkeypatch.setattr(job, "advisory_lock", held)


@pytest.fixture(autouse=True)
def watermarks() -> dict[str, Watermark]:
    """The transform_watermark rows by task. Empty unless a test fills it."""
    return {}


@pytest.fixture(autouse=True)
def read_watermark(monkeypatch: pytest.MonkeyPatch, watermarks: dict[str, Watermark]) -> MagicMock:
    read = MagicMock(name="read_watermark", side_effect=lambda session, task: watermarks.get(task))
    monkeypatch.setattr(job, "read_watermark", read)
    return read


@pytest.fixture
def caught_up(watermarks: dict[str, Watermark]) -> None:
    """Transitions and sessions of the status deltas are built past the window end."""
    watermarks[TRANSITIONS_TASK] = _mark(CAUGHT_UP)
    watermarks[SESSIONS_TASK] = _mark(CAUGHT_UP)


@pytest.fixture(autouse=True)
def spark_session(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    spark_session = MagicMock(name="spark_session")
    monkeypatch.setattr(job, "spark_session", spark_session)
    return spark_session


@pytest.fixture(autouse=True)
def raw_filesystem(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    raw_filesystem = MagicMock(name="raw_filesystem")
    monkeypatch.setattr(job, "raw_filesystem", raw_filesystem)
    return raw_filesystem


@pytest.fixture(autouse=True)
def list_manifests(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    list_manifests = create_autospec(job.list_manifests, return_value=[])
    monkeypatch.setattr(job, "list_manifests", list_manifests)
    return list_manifests


@pytest.fixture(autouse=True)
def read_sessions(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    read_sessions = create_autospec(job.read_sessions)
    monkeypatch.setattr(job, "read_sessions", read_sessions)
    return read_sessions


@pytest.fixture(autouse=True)
def write_staging(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    write_staging = create_autospec(job.write_staging)
    monkeypatch.setattr(job, "write_staging", write_staging)
    return write_staging


@pytest.fixture(autouse=True)
def prepare_tables(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    prepare_tables = create_autospec(job.prepare_tables)
    monkeypatch.setattr(job, "prepare_tables", prepare_tables)
    return prepare_tables


@pytest.fixture(autouse=True)
def replace_tables(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    replace_tables = create_autospec(job.replace_tables, return_value={"agg_period": 1})
    monkeypatch.setattr(job, "replace_tables", replace_tables)
    return replace_tables


ONE_SIDE_BEHIND = pytest.mark.parametrize(
    ("transitions_at", "sessions_at"),
    [
        pytest.param(LAST_RUN_BEFORE_END, CAUGHT_UP, id="transitions_behind"),
        pytest.param(CAUGHT_UP, LAST_RUN_BEFORE_END, id="sessions_behind"),
    ],
)


# --- when the job runs or skips ---


@pytest.mark.usefixtures("caught_up")
def test_run_calls_the_flow_once_and_returns_ok_when_both_watermarks_are_past_the_window_end(
    ctx: JobContext, flow: MagicMock
) -> None:
    # GIVEN transitions and sessions of the status deltas built past the window end
    # WHEN the job runs
    code = job.run(ctx)
    # THEN the flow is called once
    flow.assert_called_once()
    # AND the job exits OK
    assert code == exit_codes.OK


def test_run_calls_the_flow_when_the_earlier_watermark_is_exactly_the_window_end(
    ctx: JobContext, flow: MagicMock, watermarks: dict[str, Watermark]
) -> None:
    # GIVEN sessions built exactly up to the window end (00:00 KST) and transitions past it
    watermarks[TRANSITIONS_TASK] = _mark(CAUGHT_UP)
    watermarks[SESSIONS_TASK] = _mark(WINDOW_END)

    # WHEN the job runs
    code = job.run(ctx)

    # THEN the flow is called once and the job exits OK
    flow.assert_called_once()
    assert code == exit_codes.OK


@ONE_SIDE_BEHIND
def test_run_returns_skipped_when_the_earlier_watermark_is_before_the_window_end(
    ctx: JobContext,
    watermarks: dict[str, Watermark],
    transitions_at: datetime,
    sessions_at: datetime,
) -> None:
    # GIVEN one of the two status watermarks stops at the last run before the window end
    watermarks[TRANSITIONS_TASK] = _mark(transitions_at)
    watermarks[SESSIONS_TASK] = _mark(sessions_at)
    # WHEN the job runs
    code = job.run(ctx)
    # THEN it exits with the skip code
    assert code == exit_codes.SKIPPED


@ONE_SIDE_BEHIND
def test_run_does_not_start_spark_when_the_earlier_watermark_is_before_the_window_end(
    ctx: JobContext,
    watermarks: dict[str, Watermark],
    spark_session: MagicMock,
    transitions_at: datetime,
    sessions_at: datetime,
) -> None:
    # GIVEN one of the two status watermarks stops at the last run before the window end
    watermarks[TRANSITIONS_TASK] = _mark(transitions_at)
    watermarks[SESSIONS_TASK] = _mark(sessions_at)
    # WHEN the job runs
    job.run(ctx)
    # THEN no SparkSession is built
    spark_session.assert_not_called()


@ONE_SIDE_BEHIND
def test_run_does_not_call_the_flow_when_the_earlier_watermark_is_before_the_window_end(
    ctx: JobContext,
    watermarks: dict[str, Watermark],
    flow: MagicMock,
    transitions_at: datetime,
    sessions_at: datetime,
) -> None:
    # GIVEN one of the two status watermarks stops at the last run before the window end
    watermarks[TRANSITIONS_TASK] = _mark(transitions_at)
    watermarks[SESSIONS_TASK] = _mark(sessions_at)
    # WHEN the job runs
    job.run(ctx)
    # THEN the flow is not called, so the mart is left as it was
    flow.assert_not_called()


@pytest.mark.parametrize(
    "present",
    [
        pytest.param({SESSIONS_TASK: _mark(CAUGHT_UP)}, id="transitions_missing"),
        pytest.param({TRANSITIONS_TASK: _mark(CAUGHT_UP)}, id="sessions_missing"),
        pytest.param({}, id="both_missing"),
    ],
)
def test_run_returns_skipped_when_a_status_watermark_is_missing(
    ctx: JobContext, watermarks: dict[str, Watermark], present: dict[str, Watermark]
) -> None:
    # GIVEN a status watermark that was never written; any other one is past the window end
    watermarks.update(present)
    # WHEN the job runs
    code = job.run(ctx)
    # THEN it exits with the skip code
    assert code == exit_codes.SKIPPED


@pytest.mark.parametrize(
    "master",
    [
        pytest.param({}, id="master_missing"),
        pytest.param(
            {
                MASTER_TRANSITIONS_TASK: _mark(WINDOW_END - timedelta(days=2)),
                MASTER_SESSIONS_TASK: _mark(WINDOW_END - timedelta(days=2)),
            },
            id="master_behind",
        ),
    ],
)
@pytest.mark.usefixtures("caught_up")
def test_run_calls_the_flow_whatever_the_master_watermarks_are(
    ctx: JobContext,
    flow: MagicMock,
    watermarks: dict[str, Watermark],
    master: dict[str, Watermark],
) -> None:
    # GIVEN status watermarks past the window end and master (charger_info) watermarks
    # that are missing or behind it
    watermarks.update(master)
    # WHEN the job runs
    code = job.run(ctx)
    # THEN the flow is called once and the job exits OK
    flow.assert_called_once()
    assert code == exit_codes.OK


# --- what reaches the flow ---


@pytest.mark.usefixtures("caught_up")
def test_flow_window_is_agg_weeks_ending_the_day_before_run_after_in_kst(
    ctx: JobContext, flow: MagicMock
) -> None:
    # GIVEN run_after at 01:00 KST on 2026-12-10 (still 2026-12-09 in UTC) and 5 aggregate weeks
    # WHEN the job runs
    job.run(ctx)
    # THEN the flow gets the 35 days from 2026-11-05 to 2026-12-09
    assert flow.call_args.kwargs["window"] == AggWindow(
        start_date=WINDOW_START_DATE, end_date=WINDOW_END_DATE, weeks=AGG_WEEKS
    )


@pytest.mark.parametrize(
    ("kwarg", "expected"),
    [
        pytest.param("status_period", timedelta(minutes=STATUS_PERIOD_MIN), id="status_period"),
        pytest.param("zcodes", SERVE_ZCODES, id="zcodes"),
        pytest.param("week_min_seconds", AGG_WEEK_MIN_SECONDS, id="week_min_seconds"),
        pytest.param("min_observable_weeks", AGG_MIN_OBSERVABLE_WEEKS, id="min_observable_weeks"),
        pytest.param("fast_min_kw", FAST_CHARGER_MIN_KW, id="fast_min_kw"),
    ],
)
@pytest.mark.usefixtures("caught_up")
def test_run_passes_the_setting_to_the_flow(
    ctx: JobContext, flow: MagicMock, kwarg: str, expected: object
) -> None:
    # GIVEN settings with non-default aggregation values
    # WHEN the job runs
    job.run(ctx)
    # THEN the flow gets the value from the settings
    assert flow.call_args.kwargs[kwarg] == expected


@pytest.mark.usefixtures("caught_up")
def test_run_lists_the_status_delta_manifests_from_the_window_first_day(
    ctx: JobContext, list_manifests: MagicMock
) -> None:
    # GIVEN a window starting on 2026-11-05
    # WHEN the job runs
    job.run(ctx)
    # THEN the completed runs are listed for the status deltas from that day on
    list_manifests.assert_called_once_with(
        ANY, ANY, Dataset.CHARGER_STATUS, since=WINDOW_START_DATE
    )


@pytest.mark.parametrize(
    ("transitions_at", "sessions_at"),
    [
        pytest.param(EARLIER_MARK, LATER_MARK, id="transitions_earlier"),
        pytest.param(LATER_MARK, EARLIER_MARK, id="sessions_earlier"),
    ],
)
def test_flow_gets_the_runs_collected_up_to_the_earlier_watermark_and_none_after_it(
    ctx: JobContext,
    flow: MagicMock,
    list_manifests: MagicMock,
    watermarks: dict[str, Watermark],
    transitions_at: datetime,
    sessions_at: datetime,
) -> None:
    # GIVEN status watermarks at 00:30 and 00:50 KST, both past the window end
    watermarks[TRANSITIONS_TASK] = _mark(transitions_at)
    watermarks[SESSIONS_TASK] = _mark(sessions_at)
    # AND completed runs before the earlier one, at it, between the two, at the later one and
    # after both
    list_manifests.return_value = [
        _run(LAST_RUN_BEFORE_END),
        _run(EARLIER_MARK),
        _run(EARLIER_MARK + timedelta(minutes=10)),
        _run(LATER_MARK),
        _run(LATER_MARK + timedelta(minutes=5)),
    ]

    # WHEN the job runs
    job.run(ctx)

    # THEN the flow gets only the runs up to the earlier watermark, the one collected at it included
    assert [m.collected for m in _manifests_given(flow)] == [LAST_RUN_BEFORE_END, EARLIER_MARK]


@pytest.mark.usefixtures("caught_up")
def test_run_reads_the_sessions_of_the_window_with_its_start_end_and_last_day(
    ctx: JobContext, read_sessions: MagicMock, spark_session: MagicMock
) -> None:
    # GIVEN a window from 2026-11-05 00:00 KST up to 2026-12-10 00:00 KST
    # WHEN the job runs
    job.run(ctx)
    # THEN the sessions are read with that span and the window's last day for partition pruning
    read_sessions.assert_called_once_with(
        spark_session.return_value,
        start=WINDOW_START,
        end=WINDOW_END,
        last_date=WINDOW_END_DATE,
    )


# --- the callbacks handed to the flow ---


@pytest.mark.usefixtures("caught_up")
def test_stage_given_to_the_flow_writes_to_the_mart_schema_of_the_configured_database(
    ctx: JobContext, flow: MagicMock, write_staging: MagicMock, database_url_env: str
) -> None:
    # GIVEN the job has run and handed its stage callback to the flow
    job.run(ctx)
    stage = flow.call_args.kwargs["stage"]
    rows = MagicMock(name="rows")

    # WHEN the flow stages rows for a mart table
    stage(rows, AGG_PERIOD)

    # THEN write_staging gets those rows and that table, the settings' database URL and mart schema
    write_staging.assert_called_once_with(
        rows, AGG_PERIOD, database_url=database_url_env, schema=MART_SCHEMA
    )


@pytest.mark.usefixtures("caught_up")
def test_prepare_given_to_the_flow_uses_the_mart_schema_from_the_settings(
    ctx: JobContext, flow: MagicMock, prepare_tables: MagicMock
) -> None:
    # GIVEN the job has run and handed its prepare callback to the flow
    job.run(ctx)
    prepare = flow.call_args.kwargs["prepare"]
    tables = [AGG_PERIOD]

    # WHEN the flow prepares the mart tables
    prepare(tables)

    # THEN prepare_tables gets those tables with the settings' mart schema
    prepare_tables.assert_called_once_with(ANY, tables, schema=MART_SCHEMA)


@pytest.mark.usefixtures("caught_up")
def test_replace_given_to_the_flow_uses_the_mart_schema_and_lock_timeout_from_the_settings(
    ctx: JobContext, flow: MagicMock, replace_tables: MagicMock
) -> None:
    # GIVEN the job has run and handed its replace callback to the flow
    job.run(ctx)
    replace = flow.call_args.kwargs["replace"]
    tables = [AGG_PERIOD]

    # WHEN the flow replaces the mart tables
    replace(tables)

    # THEN replace_tables gets those tables with the settings' mart schema and lock timeout
    replace_tables.assert_called_once_with(
        ANY, tables, schema=MART_SCHEMA, lock_timeout=timedelta(seconds=MART_LOCK_TIMEOUT_SEC)
    )


# --- the lock ---


@pytest.mark.usefixtures("caught_up", "lock_held")
def test_run_returns_skipped_when_another_run_holds_the_lock(ctx: JobContext) -> None:
    # GIVEN another run holds the agg_occupancy advisory lock
    # WHEN the job runs
    code = job.run(ctx)
    # THEN it exits with the skip code
    assert code == exit_codes.SKIPPED


@pytest.mark.usefixtures("caught_up", "lock_held")
def test_run_reads_no_watermark_when_the_lock_is_held(
    ctx: JobContext, read_watermark: MagicMock
) -> None:
    # GIVEN another run holds the agg_occupancy advisory lock
    # WHEN the job runs
    job.run(ctx)
    # THEN no watermark is read
    read_watermark.assert_not_called()


# --- failure and cleanup ---


@pytest.mark.usefixtures("caught_up")
def test_run_raises_the_flow_error_unchanged(ctx: JobContext, flow: MagicMock) -> None:
    # GIVEN a flow that fails
    error = _FlowFailed("replace failed")
    flow.side_effect = error

    # WHEN the job runs
    # THEN the very same error reaches the caller
    with pytest.raises(_FlowFailed) as raised:
        job.run(ctx)
    assert raised.value is error


@pytest.mark.usefixtures("caught_up")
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


@pytest.mark.usefixtures("caught_up")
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


def test_run_disposes_the_engine_when_it_skips_for_sessions_behind_the_window_end(
    ctx: JobContext, watermarks: dict[str, Watermark], engine: MagicMock
) -> None:
    # GIVEN sessions built only up to the last run before the window end
    watermarks[TRANSITIONS_TASK] = _mark(CAUGHT_UP)
    watermarks[SESSIONS_TASK] = _mark(LAST_RUN_BEFORE_END)
    # WHEN the job runs and skips
    job.run(ctx)
    # THEN the engine is still disposed
    engine.dispose.assert_called_once_with()


@pytest.mark.usefixtures("caught_up", "lock_held")
def test_run_disposes_the_engine_when_the_lock_is_held(ctx: JobContext, engine: MagicMock) -> None:
    # GIVEN another run holds the agg_occupancy advisory lock
    # WHEN the job runs and skips
    job.run(ctx)
    # THEN the engine is still disposed
    engine.dispose.assert_called_once_with()
