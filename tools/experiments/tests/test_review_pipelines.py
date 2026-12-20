#!/usr/bin/env python3
"""Fast regression tests for reviewer-facing statistical and crash pipelines."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "tools" / "experiments"
WORK_TMP = ROOT / ".work-tmp" / "tests"


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    WORK_TMP.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="graphdissect-review-", dir=WORK_TMP) as raw:
        root = Path(raw)
        lock_code = (
            "import pathlib,sys,time; sys.path.insert(0,sys.argv[1]); "
            "from run_campaigns import acquire_runtime_lock,release_runtime_lock; "
            "fd,_=acquire_runtime_lock(pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3])); "
            "print('acquired',flush=True); time.sleep(float(sys.argv[4])); release_runtime_lock(fd)"
        )
        lock_root = root / "locks"
        benchmark = root / "benchmark"
        benchmark.mkdir()
        holder = subprocess.Popen(
            [sys.executable, "-c", lock_code, str(TOOLS), str(lock_root), str(benchmark), "1"],
            stdout=subprocess.PIPE, text=True,
        )
        assert holder.stdout and holder.stdout.readline().strip() == "acquired"
        started = time.monotonic()
        waiter = subprocess.run(
            [sys.executable, "-c", lock_code, str(TOOLS), str(lock_root), str(benchmark), "0"],
            capture_output=True, text=True, check=True,
        )
        elapsed = time.monotonic() - started
        holder.wait(timeout=3)
        assert waiter.stdout.strip() == "acquired" and elapsed >= 0.8, (waiter.stdout, elapsed)

        run = root / "results" / "runs" / "crash" / "fake" / "fake" / "policy" / "trial-01"
        crash_dir = run / "artifacts" / "crashes"
        crash_dir.mkdir(parents=True)
        (crash_dir / "SIGSEGV.fake").write_bytes(b"input")
        write_json(run / "status.json", {"status": "complete"})
        write_json(run / "provenance.json", {
            "run_id": "crash__fake__fake__policy__t01", "experiment": "crash",
            "subject": {"benchmark": "fake", "executable": "fake"},
            "condition": {"name": "policy"}, "trial": 1,
            "shared_benchmark_directory": str(root),
        })
        write_json(run / "resolved_driver_commands.json", {"drivers": [{
            "driver_id": 1, "argv": [str(TOOLS / "tests" / "fake_crasher.sh"), "___FILE___"]
        }]})
        with (run / "crashes.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                "filename", "driver_id", "time_to_first_discovery_seconds"
            ])
            writer.writeheader()
            writer.writerow({"filename": "SIGSEGV.fake", "driver_id": 1,
                             "time_to_first_discovery_seconds": 7})
        output = root / "crash-analysis"
        subprocess.run([
            sys.executable, str(TOOLS / "replay_crashes.py"), "--results", str(root / "results"),
            "--output", str(output), "--repeats", "2", "--timeout", "2",
        ], check=True, cwd=ROOT)
        replays = list(csv.DictReader((output / "crash_replays.csv").open()))
        bugs = list(csv.DictReader((output / "deduplicated_bugs.csv").open()))
        assert replays[0]["replay_status"] == "deterministic", replays
        assert len(bugs) == 1 and bugs[0]["reproducing_trials"] == "1", bugs

        subjects_path = root / "subjects.json"
        matrix_path = root / "matrix.json"
        write_json(subjects_path, {"subjects": [{
            "benchmark": "fake", "executable": "fake", "path": "unused",
        }]})
        write_json(matrix_path, {
            "base_seed": 1, "trials": 3,
            "comparisons": [{
                "name": "candidate_vs_reference",
                "reference": {"experiment": "long", "condition": "reference"},
                "candidate": {"experiment": "short", "condition": "candidate"},
                "checkpoints_seconds": [10],
            }],
            "experiments": {
                "long": {"duration_seconds": 20, "checkpoint_seconds": 10,
                         "analysis_checkpoints_seconds": [10],
                         "conditions": [{"name": "reference"}]},
                "short": {"duration_seconds": 10, "checkpoint_seconds": 10,
                          "analysis_checkpoints_seconds": [10],
                          "conditions": [{"name": "candidate"}]},
                "driver_seed": {"duration_seconds": 10, "checkpoint_seconds": 10,
                                "analysis_checkpoints_seconds": [10],
                                "conditions": [
                                    {"name": f"d{driver}_n{size}", "subjects": ["fake/fake"],
                                     "sensitivity": {"study": "driver_seed", "driver_id": driver,
                                                     "corpus_size": size}}
                                    for driver in (1, 2) for size in (1, 2)
                                ]},
                "driver_portfolio": {"duration_seconds": 10, "checkpoint_seconds": 10,
                                     "analysis_checkpoints_seconds": [10],
                                     "conditions": [
                                         {"name": f"k{size}", "subjects": ["fake/fake"],
                                          "sensitivity": {"study": "driver_portfolio",
                                                          "portfolio_size": size}}
                                         for size in (1, 2)
                                     ]},
            },
        })
        stats_results = root / "stats-results"
        for experiment, condition, value in (("long", "reference", 10), ("short", "candidate", 15)):
            for trial in range(1, 4):
                run_id = f"{experiment}__fake__fake__{condition}__t{trial:02d}"
                run_dir = stats_results / "runs" / experiment / "fake" / "fake" / condition / f"trial-{trial:02d}"
                write_json(run_dir / "status.json", {"status": "complete"})
                write_json(run_dir / "provenance.json", {
                    "run_id": run_id, "experiment": experiment,
                    "subject": {"benchmark": "fake", "executable": "fake"},
                    "condition": {"name": condition}, "trial": trial,
                    "duration_seconds": 20 if experiment == "long" else 10,
                })
                with (run_dir / "coverage.csv").open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=["elapsed_seconds", "cg_nodes", "cfg_edges"])
                    writer.writeheader()
                    writer.writerow({"elapsed_seconds": 10, "cg_nodes": value, "cfg_edges": value * 2})
        sensitivity_conditions = [
            ("driver_seed", f"d{driver}_n{size}",
             {"study": "driver_seed", "driver_id": driver, "corpus_size": size},
             driver * 10 + size)
            for driver in (1, 2) for size in (1, 2)
        ] + [
            ("driver_portfolio", f"k{size}",
             {"study": "driver_portfolio", "portfolio_size": size}, size * 10)
            for size in (1, 2)
        ]
        for experiment, condition, sensitivity, value in sensitivity_conditions:
            for trial in range(1, 4):
                run_id = f"{experiment}__fake__fake__{condition}__t{trial:02d}"
                run_dir = stats_results / "runs" / experiment / "fake" / "fake" / condition / f"trial-{trial:02d}"
                write_json(run_dir / "status.json", {"status": "complete"})
                write_json(run_dir / "provenance.json", {
                    "run_id": run_id, "experiment": experiment,
                    "subject": {"benchmark": "fake", "executable": "fake"},
                    "condition": {"name": condition, "sensitivity": sensitivity},
                    "trial": trial, "duration_seconds": 10,
                })
                with (run_dir / "coverage.csv").open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=["elapsed_seconds", "cg_nodes", "cfg_edges"])
                    writer.writeheader()
                    writer.writerow({"elapsed_seconds": 10, "cg_nodes": value, "cfg_edges": value * 2})
        stats_output = root / "statistics"
        subprocess.run([
            sys.executable, str(TOOLS / "analyze_statistics.py"),
            "--results", str(stats_results), "--subjects", str(subjects_path),
            "--matrix", str(matrix_path), "--output", str(stats_output),
        ], check=True, cwd=ROOT)
        inference = list(csv.DictReader((stats_output / "paired_inference.csv").open()))
        assert len(inference) == 2, inference
        assert {row["comparison"] for row in inference} == {"candidate_vs_reference"}, inference
        assert {float(row["median_candidate_minus_reference"]) for row in inference} == {5.0, 10.0}, inference
        assert len(list(csv.DictReader((stats_output / "driver_seed_cells.csv").open()))) == 8
        assert len(list(csv.DictReader((stats_output / "driver_seed_interactions.csv").open()))) == 8
        assert len(list(csv.DictReader((stats_output / "driver_portfolio_effects.csv").open()))) == 4
    print("review-pipeline regression test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
