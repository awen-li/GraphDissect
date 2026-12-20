#!/usr/bin/env python3
"""Integration test: fail one segment, then resume without repeating completed work."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[3]
WORK_TMP = ROOT / ".work-tmp" / "tests"


def invoke(output: Path, matrix: Path,
           environment: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    command = [
        sys.executable, str(ROOT / "tools" / "experiments" / "run_campaigns.py"), "run",
        "--experiments", "queue", "--output", str(output), "--matrix", str(matrix),
        "--mfuzz", str(ROOT / "tools" / "experiments" / "tests" / "fake_mfuzz.py"),
        "--run-id", "queue__snort3__snort__shared__t01",
    ]
    return subprocess.run(command, cwd=ROOT, env=environment, check=False, capture_output=True, text=True)


def main() -> int:
    WORK_TMP.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="graphdissect-resume-", dir=WORK_TMP))
    try:
        # Exercise the optional segmented/recovery path. Production revision
        # campaigns are continuous so scheduler state is never reset hourly.
        matrix_data = json.loads((ROOT / "experiments" / "experiments.json").read_text())
        # This deliberately altered integration-test protocol must not claim
        # conformance to the frozen production lock.
        matrix_data.pop("protocol_lock", None)
        matrix_data["continuous_campaigns"] = False
        matrix_data["experiments"]["queue"]["window_seconds"] = 3600
        # The production matrix reuses temporal/mfuzz as its shared-queue
        # baseline. This recovery test needs a local queue/shared campaign so
        # it can exercise segmented restart behavior in isolation.
        matrix_data["experiments"]["queue"]["conditions"].insert(0, {
            "name": "shared", "schedule": "fixed_round_robin", "queue": "shared",
        })
        matrix = output / "segmented-experiments.json"
        matrix.write_text(json.dumps(matrix_data))
        environment = os.environ.copy()
        environment["FAKE_MFUZZ_FAIL_OFFSET"] = "7200"
        first = invoke(output, matrix, environment)
        assert first.returncode == 1, first.stderr
        run_dir = output / "runs" / "queue" / "snort3" / "snort" / "shared" / "trial-01"
        progress = json.loads((run_dir / "progress.json").read_text())
        assert progress["completed_seconds"] == 7200, progress
        # Simulate shutdown after MFuzz atomically committed hour two but before
        # the runner recorded the subprocess return.
        progress["completed_seconds"] = 3600
        progress["completed_segments"] = progress["completed_segments"][:1]
        (run_dir / "progress.json").write_text(json.dumps(progress))
        second = invoke(output, matrix)
        assert second.returncode == 0, (
            second.stdout + second.stderr + "\n" + (run_dir / "status.json").read_text()
        )
        progress = json.loads((run_dir / "progress.json").read_text())
        assert progress["completed_seconds"] == 86400, progress
        assert len(progress["completed_segments"]) == 23, progress
        assert progress["recovered_checkpoints"][0]["elapsed_seconds"] == 7200, progress
        status = json.loads((run_dir / "status.json").read_text())
        assert status["status"] == "complete", status
        print("resume integration test passed")
        return 0
    finally:
        shutil.rmtree(output)


if __name__ == "__main__":
    raise SystemExit(main())
