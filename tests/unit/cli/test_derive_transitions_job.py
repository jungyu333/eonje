"""derive-transitions job: watermark name and import without pyspark.

pending_ranges and commit_day run against Postgres in tests/db/test_derive_transitions_job.py; the
flow itself is tested in tests/spark/load/test_load_transitions.py.
"""

import subprocess
import sys

from eonje.cli.jobs.derive_transitions import watermark_task
from eonje.storage.raw.paths import Dataset


def test_status_watermark_task_is_the_job_name_and_the_status_dataset() -> None:
    # GIVEN the status-delta dataset
    dataset = Dataset.CHARGER_STATUS
    # WHEN its watermark task name is built
    task = watermark_task(dataset)
    # THEN it names the job and the dataset
    assert task == "derive_transitions:charger_status"


def test_importing_the_job_module_does_not_import_pyspark() -> None:
    # GIVEN a fresh interpreter (this process may already have pyspark loaded)
    script = (
        "import sys\n"
        "import eonje.cli.jobs.derive_transitions\n"
        "loaded = sorted(m for m in sys.modules if m == 'pyspark' or m.startswith('pyspark.'))\n"
        "print(','.join(loaded))\n"
    )
    # WHEN it imports the job module directly, as the registry does in the collector image
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    # THEN no pyspark module was imported
    assert result.stdout.strip() == ""
