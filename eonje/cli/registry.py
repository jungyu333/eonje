from __future__ import annotations

from collections.abc import Callable

from eonje.cli.context import JobContext
from eonje.cli.jobs import (
    dedupe_load_obs,
    derive_transitions,
    ensure_iceberg_tables,
    fetch_delta,
    fetch_master,
    load_dim_date,
    load_dims,
    spark_check,
    upsert_sessions,
)

Job = Callable[[JobContext], int]

JOBS: dict[str, Job] = {
    "fetch-delta": fetch_delta.run,
    "fetch-master": fetch_master.run,
    "spark-check": spark_check.run,
    "ensure-iceberg-tables": ensure_iceberg_tables.run,
    "load-dims": load_dims.run,
    "load-dim-date": load_dim_date.run,
    "dedupe-load-obs": dedupe_load_obs.run,
    "derive-transitions": derive_transitions.run,
    "upsert-sessions": upsert_sessions.run,
}
