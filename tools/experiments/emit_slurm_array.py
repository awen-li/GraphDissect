#!/usr/bin/env python3
"""Emit a resumable Slurm array script from run_campaigns.py's plan.csv."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import shlex

from run_campaigns import DEFAULT_MATRIX, DEFAULT_SUBJECTS, ROOT


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--subjects", type=Path, default=DEFAULT_SUBJECTS)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--mfuzz", type=Path, default=ROOT / "mfuzz" / "build" / "mfuzz")
    parser.add_argument("--max-concurrent", type=int, default=8)
    parser.add_argument("--time", default="3-06:00:00")
    parser.add_argument("--memory", default="6G")
    args = parser.parse_args()
    with args.plan.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise SystemExit("plan contains no campaigns")
    if args.max_concurrent < 1:
        raise SystemExit("--max-concurrent must be at least 1")
    repo = Path(__file__).resolve().parents[2]
    results = shlex.quote(str(args.results.resolve()))
    plan = shlex.quote(str(args.plan.resolve()))
    runner = shlex.quote(str(repo / "tools" / "experiments" / "run_campaigns.py"))
    subjects = shlex.quote(str(args.subjects.resolve()))
    matrix = shlex.quote(str(args.matrix.resolve()))
    mfuzz = shlex.quote(str(args.mfuzz.resolve()))
    script = f"""#!/bin/bash
#SBATCH --job-name=graphdissect-revision
#SBATCH --array=0-{len(rows) - 1}%{args.max_concurrent}
#SBATCH --cpus-per-task=1
#SBATCH --mem={args.memory}
#SBATCH --time={args.time}
#SBATCH --output={args.results.resolve()}/slurm/%A_%a.out
#SBATCH --error={args.results.resolve()}/slurm/%A_%a.err
set -euo pipefail
mkdir -p {results}/slurm
RUN_ID=$(sed -n \"$((SLURM_ARRAY_TASK_ID + 2))p\" {plan} | cut -d, -f1)
if [ -z \"$RUN_ID\" ]; then
  echo \"Unable to resolve run ID for array index $SLURM_ARRAY_TASK_ID\" >&2
  exit 2
fi
python3 {runner} run --subjects {subjects} --matrix {matrix} --mfuzz {mfuzz} \
  --output {results} --run-id \"$RUN_ID\"
"""
    args.output.parent.mkdir(parents=True, exist_ok=True)
    (args.results / "slurm").mkdir(parents=True, exist_ok=True)
    args.output.write_text(script, encoding="utf-8")
    args.output.chmod(0o755)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
