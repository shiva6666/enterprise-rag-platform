import subprocess
import sys


def test_worker_module_runs_without_preimport_warning() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-W",
            "error::RuntimeWarning",
            "-c",
            "import runpy; runpy.run_module('rag_ingest.worker', run_name='_worker_probe')",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
