import subprocess
import sys

import pytest

from eonje.cli.jobs import (
    agg_occupancy,
    copy_dims,
    dedupe_load_obs,
    derive_transitions,
    lake_maintenance,
    upsert_sessions,
)
from eonje.cli.registry import JOBS, Job


def test_load_dims_is_a_registered_job() -> None:
    # GIVEN the job registry
    # WHEN / THEN load-dims is dispatchable by its CLI name
    assert "load-dims" in JOBS


def test_load_dim_date_is_a_registered_job() -> None:
    # GIVEN the job registry
    # WHEN / THEN load-dim-date is dispatchable by its CLI name
    assert "load-dim-date" in JOBS


def test_dedupe_load_obs_is_registered_and_dispatches_to_its_job() -> None:
    # GIVEN the job registry
    # WHEN the CLI name dedupe-load-obs is looked up
    job = JOBS["dedupe-load-obs"]
    # THEN it is the dedupe_load_obs job's entrypoint
    assert job is dedupe_load_obs.run


def test_derive_transitions_is_registered_and_dispatches_to_its_job() -> None:
    # GIVEN the job registry
    # WHEN the CLI name derive-transitions is looked up
    job = JOBS["derive-transitions"]
    # THEN it is the derive_transitions job's entrypoint
    assert job is derive_transitions.run


def test_upsert_sessions_is_registered_and_dispatches_to_its_job() -> None:
    # GIVEN the job registry
    # WHEN the CLI name upsert-sessions is looked up
    job = JOBS["upsert-sessions"]
    # THEN it is the upsert_sessions job's entrypoint
    assert job is upsert_sessions.run


def test_copy_dims_is_registered_and_dispatches_to_its_job() -> None:
    # GIVEN the job registry
    # WHEN the CLI name copy-dims is looked up
    job = JOBS["copy-dims"]
    # THEN it is the copy_dims job's entrypoint
    assert job is copy_dims.run


def test_agg_occupancy_is_registered_and_dispatches_to_its_job() -> None:
    # GIVEN the job registry
    # WHEN the CLI name agg-occupancy is looked up
    job = JOBS["agg-occupancy"]
    # THEN it is the agg_occupancy job's entrypoint
    assert job is agg_occupancy.run


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("lake-compact", lake_maintenance.compact),
        ("lake-expire", lake_maintenance.expire),
        ("lake-remove-orphans", lake_maintenance.remove_orphans),
        ("lake-list-orphans", lake_maintenance.list_orphans),
    ],
)
def test_lake_maintenance_name_is_registered_and_dispatches_to_its_job(
    name: str, expected: Job
) -> None:
    # GIVEN the job registry
    # WHEN the lake maintenance CLI name is looked up
    job = JOBS[name]
    # THEN it is the matching lake_maintenance entrypoint
    assert job is expected


def test_registry_imports_in_an_interpreter_without_pyspark() -> None:
    # GIVEN a fresh interpreter where any pyspark import fails, as in the collector image
    script = (
        "import sys\n"
        "sys.modules['pyspark'] = None\n"  # makes every 'import pyspark...' raise ImportError
        "import eonje.cli.registry\n"
    )
    # WHEN it imports the registry, which imports every job module
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    # THEN the import succeeds
    assert result.returncode == 0, result.stderr


def test_importing_the_registry_does_not_import_pyspark() -> None:
    # GIVEN a fresh interpreter (this process may already have pyspark loaded)
    script = (
        "import sys\n"
        "import eonje.cli.registry\n"
        "loaded = sorted(m for m in sys.modules if m == 'pyspark' or m.startswith('pyspark.'))\n"
        "print(','.join(loaded))\n"
    )
    # WHEN it imports the registry, as the collector image does
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    # THEN no pyspark module was imported
    assert result.stdout.strip() == ""
