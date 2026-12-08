"""lake maintenance jobs: which procedure runs on which table with which arguments, and Spark.

spark_session and the maintenance procedures are replaced by fakes. The procedures themselves run
against Iceberg in tests/spark/storage/test_lake_maintenance.py.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pytest

from eonje.cli import exit_codes
from eonje.cli.context import JobContext
from eonje.cli.jobs import lake_maintenance
from eonje.config import Settings
from eonje.storage.lake import maintenance
from eonje.storage.lake.iceberg import (
    DIM_CHARGER,
    DIM_DATE,
    DIM_STATION,
    EVT_TRANSITION,
    FACT_SESSION,
    OBS_STATUS,
    IcebergTable,
)

RUN_ID = "scheduled__2026-12-06T19:30:00+00:00"
# 2026-12-07 04:30 KST, when lake_maintenance_daily is scheduled
RUN_AFTER = datetime(2026, 12, 6, 19, 30, tzinfo=UTC)

ALL_TABLES = (DIM_STATION, DIM_CHARGER, DIM_DATE, OBS_STATUS, EVT_TRANSITION, FACT_SESSION)

Job = Callable[[JobContext], int]

EVERY_JOB = [
    pytest.param(lake_maintenance.compact, id="compact"),
    pytest.param(lake_maintenance.expire, id="expire"),
    pytest.param(lake_maintenance.remove_orphans, id="remove_orphans"),
    pytest.param(lake_maintenance.list_orphans, id="list_orphans"),
]


class _TableFailed(RuntimeError):
    pass


class _FakeSpark:
    def __init__(self) -> None:
        self.stops = 0

    def stop(self) -> None:
        self.stops += 1


@dataclass
class _Call:
    procedure: str
    table: IcebergTable
    kwargs: dict[str, Any]


class _FakeLake:
    """Stands in for spark_session and the maintenance procedures; records each procedure call."""

    def __init__(self) -> None:
        self.spark = _FakeSpark()
        self.calls: list[_Call] = []
        # table full name -> paths remove_orphans finds there
        self.orphans: dict[str, tuple[str, ...]] = {}
        self.fail_at: int | None = None  # 1-based procedure call that raises
        self.error = _TableFailed("procedure failed")

    def spark_session(self, settings: Settings, app_name: str) -> _FakeSpark:
        return self.spark

    def _record(self, procedure: str, table: IcebergTable, kwargs: dict[str, Any]) -> None:
        self.calls.append(_Call(procedure, table, kwargs))
        if self.fail_at == len(self.calls):
            raise self.error

    def compact(self, spark: object, table: IcebergTable, **kwargs: Any) -> maintenance.Compacted:
        self._record("compact", table, kwargs)
        return maintenance.Compacted(rewritten_files=4, added_files=1)

    def expire(self, spark: object, table: IcebergTable, **kwargs: Any) -> maintenance.Expired:
        self._record("expire", table, kwargs)
        return maintenance.Expired(data_files=2, manifest_files=1, manifest_lists=1)

    def remove_orphans(self, spark: object, table: IcebergTable, **kwargs: Any) -> tuple[str, ...]:
        self._record("remove_orphans", table, kwargs)
        return self.orphans.get(table.full_name, ())


@pytest.fixture
def lake(monkeypatch: pytest.MonkeyPatch) -> _FakeLake:
    fake = _FakeLake()
    monkeypatch.setattr(lake_maintenance, "spark_session", fake.spark_session)
    monkeypatch.setattr(maintenance, "compact", fake.compact)
    monkeypatch.setattr(maintenance, "expire", fake.expire)
    monkeypatch.setattr(maintenance, "remove_orphans", fake.remove_orphans)
    return fake


def _ctx(run_after: datetime = RUN_AFTER, **overrides: Any) -> JobContext:
    settings = Settings(**{"api_service_key": "test-service-key", **overrides})
    return JobContext(run_id=RUN_ID, run_after=run_after, settings=settings)


def _orphan_paths(count: int) -> tuple[str, ...]:
    return tuple(
        f"s3://eonje-warehouse/stg/obs_status/data/orphan-{i:02d}.parquet" for i in range(count)
    )


def _orphan_paths_of_kinds(*, metadata: int, data: int, other: int) -> tuple[str, ...]:
    """Orphan paths in obs_status: old metadata.json, partition data files, top-level files."""
    table_dir = "s3://eonje-warehouse/stg/obs_status"
    return (
        *(f"{table_dir}/metadata/{i:05d}-orphan.metadata.json" for i in range(metadata)),
        *(f"{table_dir}/data/observed_date=2026-12-01/orphan-{i:02d}.parquet" for i in range(data)),
        *(f"{table_dir}/orphan-{i:02d}.tmp" for i in range(other)),
    )


def _table_line(caplog: pytest.LogCaptureFixture, table: IcebergTable) -> str:
    """The single log line naming the table (path lines show its folder, not its full name)."""
    lines = [r.getMessage() for r in caplog.records if table.full_name in r.getMessage()]
    assert len(lines) == 1, lines
    return lines[0]


def _kind_counts(line: str) -> dict[str, int]:
    """The metadata=, data= and other= counts in a log line."""
    return {k: int(n) for k, n in re.findall(r"\b(metadata|data|other)=(\d+)", line)}


def test_compact_runs_on_the_observation_and_transition_tables_only(lake: _FakeLake) -> None:
    # GIVEN a maintenance run
    ctx = _ctx()

    # WHEN the compact job runs
    lake_maintenance.compact(ctx)

    # THEN only obs_status and evt_transition are compacted, once each, and nothing else is called
    called = sorted((c.procedure, c.table.full_name) for c in lake.calls)
    assert called == sorted(("compact", t.full_name) for t in (OBS_STATUS, EVT_TRANSITION))


@pytest.mark.parametrize(
    ("run_after", "expected_before"),
    [
        pytest.param(
            datetime(2026, 12, 6, 20, 0, tzinfo=UTC),
            date(2026, 12, 7),
            id="utc-20h-is-next-kst-day",
        ),
        pytest.param(
            datetime(2026, 12, 7, 3, 0, tzinfo=UTC),
            date(2026, 12, 7),
            id="utc-03h-is-same-kst-day",
        ),
    ],
)
def test_compact_before_is_the_kst_date_of_run_after(
    lake: _FakeLake, run_after: datetime, expected_before: date
) -> None:
    # GIVEN a run whose UTC and KST dates may differ
    ctx = _ctx(run_after)

    # WHEN the compact job runs
    lake_maintenance.compact(ctx)

    # THEN every table is compacted only before the KST date of run_after (today, KST)
    assert [c.kwargs.get("before") for c in lake.calls] == [expected_before] * 2


def test_expire_runs_on_all_six_tables(lake: _FakeLake) -> None:
    # GIVEN a maintenance run
    ctx = _ctx()

    # WHEN the expire job runs
    lake_maintenance.expire(ctx)

    # THEN snapshots are expired on every table, once each, and nothing else is called
    called = sorted((c.procedure, c.table.full_name) for c in lake.calls)
    assert called == sorted(("expire", t.full_name) for t in ALL_TABLES)


def test_expire_older_than_is_run_after_minus_the_default_retention(lake: _FakeLake) -> None:
    # GIVEN a run at 2026-12-06 19:30 UTC and the default retention (3 days)
    ctx = _ctx(RUN_AFTER)

    # WHEN the expire job runs
    lake_maintenance.expire(ctx)

    # THEN every table expires snapshots older than 3 days before run_after
    expected = datetime(2026, 12, 3, 19, 30, tzinfo=UTC)
    assert [c.kwargs.get("older_than") for c in lake.calls] == [expected] * len(ALL_TABLES)


def test_expire_older_than_follows_the_retention_setting(lake: _FakeLake) -> None:
    # GIVEN a run at 2026-12-06 19:30 UTC and a retention of 7 days
    ctx = _ctx(RUN_AFTER, iceberg_snapshot_retention_days=7)

    # WHEN the expire job runs
    lake_maintenance.expire(ctx)

    # THEN every table expires snapshots older than 7 days before run_after
    expected = datetime(2026, 11, 29, 19, 30, tzinfo=UTC)
    assert [c.kwargs.get("older_than") for c in lake.calls] == [expected] * len(ALL_TABLES)


def test_remove_orphans_deletes_on_all_six_tables_without_dry_run(lake: _FakeLake) -> None:
    # GIVEN a maintenance run
    ctx = _ctx()

    # WHEN the remove_orphans job runs
    lake_maintenance.remove_orphans(ctx)

    # THEN orphan removal runs on every table, once each, and actually deletes (no dry run)
    called = sorted(
        (c.procedure, c.table.full_name, c.kwargs.get("dry_run", False)) for c in lake.calls
    )
    assert called == sorted(("remove_orphans", t.full_name, False) for t in ALL_TABLES)


def test_list_orphans_runs_on_all_six_tables_as_a_dry_run_only(lake: _FakeLake) -> None:
    # GIVEN a maintenance run
    ctx = _ctx()

    # WHEN the list_orphans job runs
    lake_maintenance.list_orphans(ctx)

    # THEN orphan removal runs on every table, once each, and every call is a dry run
    called = sorted(
        (c.procedure, c.table.full_name, c.kwargs.get("dry_run", False)) for c in lake.calls
    )
    assert called == sorted(("remove_orphans", t.full_name, True) for t in ALL_TABLES)


@pytest.mark.parametrize("job", EVERY_JOB)
def test_job_exits_ok_when_every_table_is_done(lake: _FakeLake, job: Job) -> None:
    # GIVEN procedures that succeed on every table
    ctx = _ctx()

    # WHEN the job runs
    code = job(ctx)

    # THEN it tells Airflow it succeeded
    assert code == exit_codes.OK


@pytest.mark.parametrize("job", EVERY_JOB)
def test_job_stops_spark_when_every_table_is_done(lake: _FakeLake, job: Job) -> None:
    # GIVEN procedures that succeed on every table
    ctx = _ctx()

    # WHEN the job runs
    job(ctx)

    # THEN the Spark session it opened is stopped once
    assert lake.spark.stops == 1


@pytest.mark.parametrize("job", EVERY_JOB)
def test_job_raises_the_procedure_error_unchanged_when_a_table_fails(
    lake: _FakeLake, job: Job
) -> None:
    # GIVEN a procedure that fails on the second table
    lake.fail_at = 2
    ctx = _ctx()

    # WHEN the job runs
    # THEN the very same error reaches the caller
    with pytest.raises(_TableFailed) as raised:
        job(ctx)
    assert raised.value is lake.error


@pytest.mark.parametrize("job", EVERY_JOB)
def test_job_stops_spark_even_when_a_table_fails(lake: _FakeLake, job: Job) -> None:
    # GIVEN a procedure that fails on the second table
    lake.fail_at = 2
    ctx = _ctx()

    # WHEN the job runs and fails
    with pytest.raises(_TableFailed):
        job(ctx)

    # THEN the Spark session it opened is still stopped once
    assert lake.spark.stops == 1


def test_list_orphans_logs_only_twenty_paths_of_a_table_with_more(
    lake: _FakeLake, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN 25 orphan files in obs_status and none elsewhere
    paths = _orphan_paths(25)
    lake.orphans[OBS_STATUS.full_name] = paths
    caplog.set_level(logging.INFO, logger=lake_maintenance.__name__)

    # WHEN the list_orphans job runs
    lake_maintenance.list_orphans(_ctx())

    # THEN exactly 20 of the 25 paths appear in the log
    messages = [r.getMessage() for r in caplog.records]
    logged = [p for p in paths if any(p in m for m in messages)]
    assert len(logged) == 20


def test_list_orphans_reports_how_many_paths_were_not_logged(
    lake: _FakeLake, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN 25 orphan files in obs_status and none elsewhere
    lake.orphans[OBS_STATUS.full_name] = _orphan_paths(25)
    caplog.set_level(logging.INFO, logger=lake_maintenance.__name__)

    # WHEN the list_orphans job runs
    lake_maintenance.list_orphans(_ctx())

    # THEN the log says the remaining 5 were not listed
    messages = [r.getMessage() for r in caplog.records]
    assert any("5 more" in m for m in messages)


def test_remove_orphans_log_line_has_the_total_and_the_count_of_each_kind(
    lake: _FakeLake, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN 7 orphan files in obs_status: 4 metadata, 2 data, 1 other
    lake.orphans[OBS_STATUS.full_name] = _orphan_paths_of_kinds(metadata=4, data=2, other=1)
    caplog.set_level(logging.INFO, logger=lake_maintenance.__name__)

    # WHEN the remove_orphans job runs
    lake_maintenance.remove_orphans(_ctx())

    # THEN the obs_status line carries the total and the count of each kind
    line = _table_line(caplog, OBS_STATUS)
    assert re.search(r"\b7\b", line), line
    assert _kind_counts(line) == {"metadata": 4, "data": 2, "other": 1}


def test_list_orphans_log_line_has_the_total_and_the_count_of_each_kind(
    lake: _FakeLake, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN 25 orphan files in obs_status: 17 metadata, 5 data, 3 other
    lake.orphans[OBS_STATUS.full_name] = _orphan_paths_of_kinds(metadata=17, data=5, other=3)
    caplog.set_level(logging.INFO, logger=lake_maintenance.__name__)

    # WHEN the list_orphans job runs
    lake_maintenance.list_orphans(_ctx())

    # THEN the obs_status line carries the total and the count of each kind
    line = _table_line(caplog, OBS_STATUS)
    assert re.search(r"\b25\b", line), line
    assert _kind_counts(line) == {"metadata": 17, "data": 5, "other": 3}


def test_list_orphans_still_logs_only_twenty_paths_of_mixed_kinds(
    lake: _FakeLake, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN 25 orphan files of every kind in obs_status and none elsewhere
    paths = _orphan_paths_of_kinds(metadata=17, data=5, other=3)
    lake.orphans[OBS_STATUS.full_name] = paths
    caplog.set_level(logging.INFO, logger=lake_maintenance.__name__)

    # WHEN the list_orphans job runs
    lake_maintenance.list_orphans(_ctx())

    # THEN exactly 20 of the 25 paths appear in the log
    messages = [r.getMessage() for r in caplog.records]
    logged = [p for p in paths if any(p in m for m in messages)]
    assert len(logged) == 20
