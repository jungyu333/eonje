"""Spark tests for eonje.storage.lake.maintenance, the three Iceberg procedures of
lake_maintenance_daily (design.md section 7).

compact rewrites the small files of each date partition before `before` into one file and leaves
`before` itself alone; rows do not change. expire deletes the snapshots that are both older than
`older_than` and outside the last `retain_last`, together with the files only they held.
remove_orphans deletes the files in the table folder that no snapshot holds and that are older than
Iceberg's default of 3 days, and returns their paths.

Every test uses a small probe table (id, event_date, value) partitioned by event_date, created
empty with create_table_sql in the throwaway `lake` catalog of tests/spark/conftest.py and dropped
when the test ends. A date gets its files from separate one-row appends: one commit (snapshot) and
one data file each, as the 10-minute transform adds them. A date that should be compacted gets 6
files: Iceberg rewrites a partition's small files only from 5 files up, so 6 also makes the
`before` day one that would be compacted if compact took it in.

expire's older_than is set from the commit times in the table's snapshots metadata table, not from
the clock. remove_orphans takes no time: its 3-day cutoff is Iceberg's, counted back from the clock
when it runs, so a planted orphan's modification time is set 5 days back from the clock.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DateType, StringType, StructField, StructType

from eonje.storage.lake.iceberg import Column, IcebergTable, create_table_sql
from eonje.storage.lake.maintenance import (
    Compacted,
    Expired,
    compact,
    expire,
    remove_orphans,
)
from eonje.storage.lake.spark import CATALOG

KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

PROBE = IcebergTable(
    namespace="test",
    name="maintenance_probe",
    columns=(
        Column("id", "STRING", nullable=False),
        Column("event_date", "DATE", nullable=False),
        Column("value", "STRING"),
    ),
    partitioned_by=("event_date",),
)
# A second table built like PROBE, for comparing two expire calls on the same history
TWIN = replace(PROBE, name="maintenance_twin")
SCHEMA = StructType(
    [
        StructField("id", StringType(), False),
        StructField("event_date", DateType(), False),
        StructField("value", StringType(), True),
    ]
)

# compact's `before`: the day the transform is still writing. OLD_DAY is the day before it.
BEFORE = date(2026, 12, 6)
OLD_DAY = date(2026, 12, 5)
FILES_PER_DAY = 6
# How far older_than is put after the last commit or before the first one
MARGIN = timedelta(minutes=1)

Row = dict[str, Any]


def _create(spark: SparkSession, table: IcebergTable) -> None:
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG}.{table.namespace}")
    spark.sql(create_table_sql(table))


@pytest.fixture
def probe(spark: SparkSession) -> Iterator[None]:
    """The probe table, created empty and dropped (with its folder) when the test ends."""
    _create(spark, PROBE)
    yield
    spark.sql(f"DROP TABLE IF EXISTS {PROBE.full_name}")


@pytest.fixture
def twin(spark: SparkSession) -> Iterator[None]:
    """The twin of the probe table, created empty and dropped when the test ends."""
    _create(spark, TWIN)
    yield
    spark.sql(f"DROP TABLE IF EXISTS {TWIN.full_name}")


def _append(spark: SparkSession, table: IcebergTable, day: date, files: int) -> None:
    """Give `day` `files` data files in `table`: one one-row append (one commit) per file."""
    for i in range(files):
        row = (f"{day.isoformat()}-{i}", day, f"v{i}")
        spark.createDataFrame([row], SCHEMA).writeTo(table.full_name).append()


def _fill(spark: SparkSession) -> None:
    """OLD_DAY and BEFORE in the probe table, FILES_PER_DAY files each."""
    _append(spark, PROBE, OLD_DAY, FILES_PER_DAY)
    _append(spark, PROBE, BEFORE, FILES_PER_DAY)


def _rows(spark: SparkSession) -> list[Row]:
    """The probe table's rows, sorted so comparisons ignore Spark's output order."""
    rows = [r.asDict() for r in spark.table(PROBE.full_name).collect()]
    return sorted(rows, key=lambda r: r["id"])


def _read_files(spark: SparkSession) -> set[str]:
    """Paths of the data files the probe table reads now (its current snapshot)."""
    files = spark.table(f"{PROBE.full_name}.files").select("file_path")
    return {r["file_path"] for r in files.collect()}


def _held_files(spark: SparkSession) -> set[str]:
    """Paths of the data files any snapshot of the probe table holds. all_data_files lists a file
    once per manifest it is in, so it is reduced to distinct paths."""
    files = spark.table(f"{PROBE.full_name}.all_data_files").select("file_path")
    return {r["file_path"] for r in files.collect()}


def _files_per_day(spark: SparkSession) -> dict[date, int]:
    """Number of data files the probe table reads now, per event_date."""
    files = spark.table(f"{PROBE.full_name}.files")
    counts = files.groupBy(F.col("partition.event_date").alias("day")).count()
    return {r["day"]: r["count"] for r in counts.collect()}


def _snapshots(spark: SparkSession, table: IcebergTable = PROBE) -> int:
    return spark.table(f"{table.full_name}.snapshots").count()


def _commit_times(spark: SparkSession, table: IcebergTable) -> list[datetime]:
    """Commit time of each snapshot as a UTC datetime (collect() alone gives naive local time)."""
    snapshots = spark.table(f"{table.full_name}.snapshots")
    micros = snapshots.select(F.unix_micros("committed_at").alias("us")).collect()
    return [EPOCH + timedelta(microseconds=r["us"]) for r in micros]


def _after_every_snapshot(spark: SparkSession, *tables: IcebergTable) -> datetime:
    return max(t for table in tables for t in _commit_times(spark, table)) + MARGIN


def _before_every_snapshot(spark: SparkSession, *tables: IcebergTable) -> datetime:
    return min(t for table in tables for t in _commit_times(spark, table)) - MARGIN


def _data_dir(spark: SparkSession) -> Path:
    """The probe table's data folder. The conftest catalog is a Hadoop catalog: a table lives in
    <warehouse>/<namespace>/<name> and its data files under data/ there."""
    warehouse = spark.conf.get(f"spark.sql.catalog.{CATALOG}.warehouse")
    assert warehouse is not None
    return Path(warehouse) / PROBE.namespace / PROBE.name / "data"


def _plant(spark: SparkSession, name: str, *, age: timedelta) -> Path:
    """A file no snapshot holds, put in the probe table's data folder and last modified `age`
    before the clock (remove_orphans' cutoff is counted from the clock, see the module docstring).
    """
    path = _data_dir(spark) / name
    path.write_bytes(b"not a data file of the table")
    modified = time.time() - age.total_seconds()
    os.utime(path, (modified, modified))
    return path.resolve()


def _local(location: str) -> Path:
    """A file location as Iceberg returns it (file:/...) as a local path."""
    return Path(unquote(urlparse(location).path)).resolve()


# --- compact ----------------------------------------------------------------


@pytest.mark.usefixtures("probe")
def test_compact_leaves_one_file_on_a_day_before_before_and_keeps_the_files_of_before(
    spark: SparkSession,
) -> None:
    # GIVEN the day before `before` and `before` itself with 6 files each
    _fill(spark)

    # WHEN the table is compacted before `before`
    compact(spark, PROBE, before=BEFORE)

    # THEN the earlier day has one file, and `before` still has its 6
    assert _files_per_day(spark) == {OLD_DAY: 1, BEFORE: FILES_PER_DAY}


@pytest.mark.usefixtures("probe")
def test_compact_does_not_change_the_rows(spark: SparkSession) -> None:
    # GIVEN the day before `before` and `before` itself with 6 one-row files each
    _fill(spark)
    rows = _rows(spark)

    # WHEN the table is compacted before `before`
    compact(spark, PROBE, before=BEFORE)

    # THEN the table holds the same rows
    assert _rows(spark) == rows


@pytest.mark.usefixtures("probe")
def test_compact_returns_the_number_of_files_that_left_and_joined_the_table(
    spark: SparkSession,
) -> None:
    # GIVEN the day before `before` and `before` itself with 6 files each
    _fill(spark)
    files_before = _read_files(spark)

    # WHEN the table is compacted before `before`
    compacted = compact(spark, PROBE, before=BEFORE)

    # THEN the counts returned are the files that left the table and the files that joined it:
    # the earlier day's 6 files replaced by 1
    files_after = _read_files(spark)
    left, joined = files_before - files_after, files_after - files_before
    assert (compacted, len(left), len(joined)) == (Compacted(6, 1), 6, 1)


@pytest.mark.usefixtures("probe")
def test_compacting_again_right_away_rewrites_nothing_and_adds_no_snapshot(
    spark: SparkSession,
) -> None:
    # GIVEN the day before `before` and `before` itself with 6 files each, compacted once
    _fill(spark)
    compact(spark, PROBE, before=BEFORE)
    snapshots = _snapshots(spark)

    # WHEN the table is compacted before the same day again
    again = compact(spark, PROBE, before=BEFORE)

    # THEN no file is rewritten and the table has no new snapshot
    assert (again.rewritten_files, _snapshots(spark)) == (0, snapshots)


@pytest.mark.usefixtures("probe")
def test_compact_with_no_day_before_before_returns_zero_files(spark: SparkSession) -> None:
    # GIVEN a table whose only day is `before`, with 6 files
    _append(spark, PROBE, BEFORE, FILES_PER_DAY)

    # WHEN the table is compacted before `before`
    compacted = compact(spark, PROBE, before=BEFORE)

    # THEN nothing is rewritten or added
    assert compacted == Compacted(rewritten_files=0, added_files=0)


@pytest.mark.usefixtures("probe")
def test_compacting_an_empty_table_returns_zero_files(spark: SparkSession) -> None:
    # GIVEN the newly created, empty table

    # WHEN it is compacted
    compacted = compact(spark, PROBE, before=BEFORE)

    # THEN nothing is rewritten or added, and no error is raised
    assert compacted == Compacted(rewritten_files=0, added_files=0)


def test_compact_rejects_a_table_without_a_partition_column(spark: SparkSession) -> None:
    # GIVEN the probe table definition without its partition column
    table = replace(PROBE, partitioned_by=())

    # WHEN / THEN compacting it raises ValueError
    with pytest.raises(ValueError, match="partition"):
        compact(spark, table, before=BEFORE)


# --- expire -----------------------------------------------------------------


@pytest.mark.usefixtures("probe")
def test_expire_with_older_than_after_every_snapshot_keeps_retain_last_snapshots(
    spark: SparkSession,
) -> None:
    # GIVEN a table with 6 snapshots
    _append(spark, PROBE, OLD_DAY, FILES_PER_DAY)

    # WHEN it is expired with older_than after every snapshot, keeping the last 3
    expire(spark, PROBE, older_than=_after_every_snapshot(spark, PROBE), retain_last=3)

    # THEN 3 snapshots are left
    assert _snapshots(spark) == 3


@pytest.mark.usefixtures("probe")
def test_expire_with_older_than_before_every_snapshot_deletes_nothing_even_keeping_only_one(
    spark: SparkSession,
) -> None:
    # GIVEN a table with 6 snapshots
    _append(spark, PROBE, OLD_DAY, FILES_PER_DAY)

    # WHEN it is expired with older_than before every snapshot, keeping only the last one
    expired = expire(spark, PROBE, older_than=_before_every_snapshot(spark, PROBE), retain_last=1)

    # THEN nothing is deleted: every snapshot is left
    assert (expired, _snapshots(spark)) == (Expired(0, 0, 0), FILES_PER_DAY)


@pytest.mark.usefixtures("probe")
def test_expire_after_compact_deletes_the_files_compaction_replaced(spark: SparkSession) -> None:
    # GIVEN the day before `before` and `before` itself with 6 files each, compacted before
    # `before`
    _fill(spark)
    replaced = _files_per_day(spark)[OLD_DAY]
    compact(spark, PROBE, before=BEFORE)

    # WHEN the table is expired with older_than after every snapshot, keeping only the last one
    expired = expire(spark, PROBE, older_than=_after_every_snapshot(spark, PROBE), retain_last=1)

    # THEN the data files deleted are the files compaction replaced, and the snapshots left hold
    # as many files as the table reads
    assert (expired.data_files, len(_held_files(spark))) == (replaced, len(_read_files(spark)))


@pytest.mark.usefixtures("probe")
def test_expire_after_compact_does_not_change_the_rows(spark: SparkSession) -> None:
    # GIVEN the day before `before` and `before` itself with 6 one-row files each, compacted
    # before `before`
    _fill(spark)
    rows = _rows(spark)
    compact(spark, PROBE, before=BEFORE)

    # WHEN the table is expired with older_than after every snapshot, keeping only the last one
    expire(spark, PROBE, older_than=_after_every_snapshot(spark, PROBE), retain_last=1)

    # THEN the table holds the same rows as before compaction
    assert _rows(spark) == rows


@pytest.mark.parametrize(
    ("instant", "kept"),
    [
        pytest.param(_after_every_snapshot, 1, id="after_every_snapshot"),
        pytest.param(_before_every_snapshot, 3, id="before_every_snapshot"),
    ],
)
@pytest.mark.usefixtures("probe", "twin")
def test_older_than_in_seoul_time_expires_the_same_as_the_same_instant_in_utc(
    spark: SparkSession,
    instant: Callable[..., datetime],
    kept: int,
) -> None:
    # GIVEN two tables with 3 snapshots each, and an instant after (or before) every snapshot of
    # both. Read 9 hours off, the instant would fall on the other side of all of them.
    _append(spark, PROBE, OLD_DAY, 3)
    _append(spark, TWIN, OLD_DAY, 3)
    at = instant(spark, PROBE, TWIN)

    # WHEN one is expired with the instant in Seoul time and the other with it in UTC, both
    # keeping only the last snapshot
    expire(spark, PROBE, older_than=at.astimezone(KST), retain_last=1)
    expire(spark, TWIN, older_than=at.astimezone(UTC), retain_last=1)

    # THEN both are left with the same snapshots: only the last one when the instant is after
    # them, all 3 when it is before them
    assert (_snapshots(spark, PROBE), _snapshots(spark, TWIN)) == (kept, kept)


def test_expire_rejects_older_than_without_a_timezone(spark: SparkSession) -> None:
    # GIVEN an older_than without a timezone
    naive = datetime(2026, 12, 4, 4, 30)

    # WHEN / THEN expiring with it raises ValueError
    with pytest.raises(ValueError, match="older_than"):
        expire(spark, PROBE, older_than=naive)


def test_expire_rejects_retain_last_zero(spark: SparkSession) -> None:
    # GIVEN an older_than with a timezone, and retain_last 0
    older_than = datetime(2026, 12, 4, 4, 30, tzinfo=KST)

    # WHEN / THEN expiring with them raises ValueError
    with pytest.raises(ValueError, match="retain_last"):
        expire(spark, PROBE, older_than=older_than, retain_last=0)


# --- remove_orphans ---------------------------------------------------------


@pytest.mark.usefixtures("probe")
def test_remove_orphans_returns_and_deletes_only_the_file_older_than_three_days(
    spark: SparkSession,
) -> None:
    # GIVEN a table with data, and two files no snapshot holds in its data folder: one last
    # modified 5 days ago, one just made
    _append(spark, PROBE, OLD_DAY, 1)
    old = _plant(spark, "orphan-old.parquet", age=timedelta(days=5))
    new = _plant(spark, "orphan-new.parquet", age=timedelta(0))

    # WHEN orphan files are removed
    found = remove_orphans(spark, PROBE)

    # THEN only the 5-day-old file's path is returned, and only that file is gone
    assert (tuple(_local(p) for p in found), old.exists(), new.exists()) == ((old,), False, True)


@pytest.mark.usefixtures("probe")
def test_remove_orphans_dry_run_returns_the_same_path_and_keeps_the_file(
    spark: SparkSession,
) -> None:
    # GIVEN a table with data, and a file no snapshot holds in its data folder, last modified 5
    # days ago
    _append(spark, PROBE, OLD_DAY, 1)
    old = _plant(spark, "orphan-old.parquet", age=timedelta(days=5))

    # WHEN orphan files are removed as a dry run
    found = remove_orphans(spark, PROBE, dry_run=True)

    # THEN the file's path is returned, and the file is still there
    assert (tuple(_local(p) for p in found), old.exists()) == ((old,), True)


@pytest.mark.usefixtures("probe")
def test_remove_orphans_without_orphan_files_returns_an_empty_tuple(spark: SparkSession) -> None:
    # GIVEN a table with data and nothing else in its folder
    _append(spark, PROBE, OLD_DAY, 3)

    # WHEN orphan files are removed
    found = remove_orphans(spark, PROBE)

    # THEN no path is returned
    assert found == ()


@pytest.mark.usefixtures("probe")
def test_table_reads_the_same_rows_after_remove_orphans(spark: SparkSession) -> None:
    # GIVEN a table with data, and a file no snapshot holds in its data folder, last modified 5
    # days ago
    _append(spark, PROBE, OLD_DAY, 3)
    rows = _rows(spark)
    _plant(spark, "orphan-old.parquet", age=timedelta(days=5))

    # WHEN orphan files are removed
    remove_orphans(spark, PROBE)

    # THEN the table still reads the same rows
    assert _rows(spark) == rows
