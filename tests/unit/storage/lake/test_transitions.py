"""eonje.storage.lake.transitions imports without pulling in pyspark.

The functions themselves are tested in tests/spark/storage/test_lake_transitions.py.
"""

import subprocess
import sys


def test_importing_the_module_does_not_import_pyspark() -> None:
    # GIVEN a fresh interpreter (this process may already have pyspark loaded)
    script = (
        "import sys\n"
        "import eonje.storage.lake.transitions\n"
        "loaded = sorted(m for m in sys.modules if m == 'pyspark' or m.startswith('pyspark.'))\n"
        "print(','.join(loaded))\n"
    )
    # WHEN it imports the module, as a job module would at its top
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    # THEN no pyspark module was imported
    assert result.stdout.strip() == ""
