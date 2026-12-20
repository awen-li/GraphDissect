#!/usr/bin/env python3
"""Run the complete TOSEM experiment matrix with one worker per runtime group.

Invoke this script again after interruption; validated complete campaigns are
skipped and incomplete continuous campaigns restart from a clean runtime.
Campaigns that mutate the same benchmark directory remain serialized, while
independent staged variants may execute concurrently even for one executable.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import queue
from pathlib import Path
import sys
import time

from run_campaigns import (
    DEFAULT_MATRIX,
    DEFAULT_RESULTS,
    DEFAULT_SUBJECTS,
    ROOT,
    benchmark_directory,
    expand,
    load_json,
    protocol_lock_errors,
    run_one,
    run_directory,
    validate_completed_artifacts,
    terminate_active_processes,
    validate_mfuzz_contract,
    validate_run,
    wait_for_stop,
    write_plan,
)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--subjects", type=Path, default=DEFAULT_SUBJECTS)
    result.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    result.add_argument("--output", type=Path, default=DEFAULT_RESULTS)
    result.add_argument("--mfuzz", type=Path, default=ROOT / "mfuzz" / "build" / "mfuzz")
    result.add_argument("--workers", type=int, default=8)
    result.add_argument("--recover-foreign-lock", action="store_true")
    result.add_argument("--validate-only", action="store_true")
    result.add_argument("--retry-failed", action="store_true",
                        help="retry failed campaigns instead of stopping that subject worker")
    result.add_argument("--retry-delay", type=int, default=3600,
                        help="seconds to wait before retrying a failed campaign")
    result.add_argument("--cpus", help="comma-separated CPU IDs; defaults to one logical CPU per physical core")
    return result


def main() -> int:
    args = parser().parse_args()
    subjects = load_json(args.subjects)
    matrix = load_json(args.matrix)
    lock_errors = protocol_lock_errors(matrix)
    if lock_errors:
        print("Protocol lock verification failed:", file=sys.stderr)
        for error in lock_errors:
            print(f"  - {error}", file=sys.stderr)
        return 2
    experiment_names = matrix.get("execution_order", list(matrix["experiments"]))
    runs = expand(subjects, matrix, experiment_names)
    plan = write_plan(runs, args.output, args.mfuzz)
    errors: set[str] = set()
    for run in runs:
        for error in validate_run(run, args.mfuzz, require_binary=True):
            errors.add(f"{run['subject']['benchmark']}/{run['subject']['executable']}: {error}")
    errors.update(validate_mfuzz_contract(args.mfuzz))
    if errors:
        print("Experiment validation failed:", file=sys.stderr)
        for error in sorted(errors):
            print(f"  - {error}", file=sys.stderr)
        return 2
    print(f"Validated {len(runs)} campaigns; plan: {plan}")
    by_runtime: dict[Path, list[dict]] = {}
    for run in runs:
        directory = run_directory(args.output, run)
        status_path = directory / "status.json"
        if status_path.is_file() and load_json(status_path).get("status") == "complete":
            artifact_errors = validate_completed_artifacts(run, directory)
            if artifact_errors:
                raise SystemExit(f"Invalid completed campaign {run['run_id']}: {artifact_errors}")
            continue
        by_runtime.setdefault(benchmark_directory(run), []).append(run)
    if not by_runtime:
        print("All campaigns are complete and validated.")
        return 0

    allowed_cpus = os.sched_getaffinity(0)
    if args.cpus:
        try:
            cpus = [int(value.strip()) for value in args.cpus.split(",") if value.strip()]
        except ValueError as exc:
            raise SystemExit("--cpus must be a comma-separated list of integer CPU IDs") from exc
        if len(cpus) != len(set(cpus)):
            raise SystemExit("--cpus contains duplicate CPU IDs; workers require exclusive CPUs")
        unavailable = sorted(set(cpus) - allowed_cpus)
        if unavailable:
            raise SystemExit(f"requested CPUs are outside process affinity: {unavailable}")
    else:
        topology: dict[tuple[int, int], int] = {}
        topology_path = Path("/sys/devices/system/cpu")
        for cpu in sorted(allowed_cpus):
            base = topology_path / f"cpu{cpu}" / "topology"
            try:
                package = int((base / "physical_package_id").read_text())
                core = int((base / "core_id").read_text())
            except (OSError, ValueError):
                package, core = 0, cpu
            topology.setdefault((package, core), cpu)
        cpus = list(topology.values())

    if args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    workers = min(args.workers, len(by_runtime))
    if len(cpus) < workers:
        raise SystemExit(f"need {workers} CPUs for fixed affinity, but only {len(cpus)} were supplied")
    lanes: list[list[Path]] = [[] for _ in range(workers)]
    lane_seconds = [0 for _ in range(workers)]
    runtime_groups = sorted(
        by_runtime,
        key=lambda path: (-sum(int(run["duration_seconds"]) for run in by_runtime[path]), str(path)),
    )
    for path in runtime_groups:
        lane_index = min(range(workers), key=lambda index: (lane_seconds[index], index))
        lanes[lane_index].append(path)
        lane_seconds[lane_index] += sum(int(run["duration_seconds"]) for run in by_runtime[path])
    print("CPU affinity: " + ", ".join(
        f"lane{index}=CPU{cpus[index]}[groups={len(lane)},hours={lane_seconds[index] / 3600:g}]"
        for index, lane in enumerate(lanes)
    ), flush=True)
    if args.validate_only:
        return 0

    pending: queue.Queue[Path] = queue.Queue()
    for path in runtime_groups:
        pending.put(path)

    def run_runtime(path: Path, runtime_runs: list[dict], cpu_id: int) -> tuple[Path, dict[str, int]]:
        counts: dict[str, int] = {}
        for run in runtime_runs:
            attempts = 0
            while True:
                status = run_one(run, args.output, args.mfuzz, force=False,
                                 recover_foreign_lock=args.recover_foreign_lock,
                                 cpu_id=cpu_id)
                attempts += 1
                print(f"[{path.name}] {run['run_id']}: {status}", flush=True)
                if status != "failed" or not args.retry_failed:
                    break
                print(f"[{path.name}] retrying {run['run_id']} in "
                      f"{args.retry_delay} seconds", flush=True)
                if wait_for_stop(max(1, args.retry_delay)):
                    status = "interrupted"
                    break
            counts[status] = counts.get(status, 0) + 1
            if attempts > 1:
                print(f"[{path.name}] {run['run_id']}: "
                      f"final={status} attempts={attempts}", flush=True)
            if status in {"failed", "interrupted"}:
                break
        return path, counts

    def run_lane(lane_index: int) -> list[tuple[Path, dict[str, int]]]:
        results = []
        while True:
            try:
                path = pending.get_nowait()
            except queue.Empty:
                break
            results.append(run_runtime(path, by_runtime[path], cpus[lane_index]))
        return results

    total: dict[str, int] = {}
    failed = False
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {executor.submit(run_lane, index): index for index in range(workers)}
        for future in as_completed(futures):
            lane_index = futures[future]
            try:
                lane_results = future.result()
            except Exception as exc:  # keep other executable workers alive
                failed = True
                print(f"[lane{lane_index}/CPU{cpus[lane_index]}] worker failed: {exc}", file=sys.stderr)
                continue
            for _, counts in lane_results:
                for status, count in counts.items():
                    total[status] = total.get(status, 0) + count
                failed = failed or counts.get("failed", 0) > 0
    except KeyboardInterrupt:
        print("Interrupted; terminating active campaign processes. Re-run to resume.", file=sys.stderr)
        terminate_active_processes()
        executor.shutdown(wait=False, cancel_futures=True)
        return 130
    else:
        executor.shutdown(wait=True)
    print("Campaign summary: " + ", ".join(f"{key}={value}" for key, value in sorted(total.items())))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
