#!/usr/bin/env python3
"""Run the revision matrix durably, report hourly status, and restart on failure."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "experiments"))
from run_campaigns import (
    DEFAULT_MATRIX, DEFAULT_RESULTS, DEFAULT_SUBJECTS, expand,
    load_json, local_temp_environment,
)

RESULTS = DEFAULT_RESULTS
STOP = False
CHILD: subprocess.Popen[bytes] | None = None


def log(message: str, path: Path) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def status_counts(results: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    for path in results.glob("runs/**/status.json"):
        try:
            status = json.loads(path.read_text(encoding="utf-8")).get("status", "unknown")
            if status == "running":
                lock_path = path.with_name(".lock")
                try:
                    owner = json.loads(lock_path.read_text(encoding="utf-8"))
                    if owner.get("hostname") != socket.gethostname():
                        status = "foreign_running"
                    else:
                        owner_pid = int(owner["pid"])
                        os.kill(owner_pid, 0)
                except (OSError, ValueError, KeyError):
                    status = "stale_running"
            counts[status] += 1
        except (OSError, ValueError):
            counts["unreadable"] += 1
    return counts


def stop(_signum: int, _frame: object) -> None:
    global STOP
    STOP = True
    if CHILD is not None and CHILD.poll() is None:
        try:
            os.killpg(CHILD.pid, signal.SIGINT)
        except ProcessLookupError:
            pass


def main() -> int:
    global CHILD
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--interval", type=int, default=3600)
    parser.add_argument("--restart-delay", type=int, default=60)
    parser.add_argument("--output", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--subjects", type=Path, default=DEFAULT_SUBJECTS)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--mfuzz", type=Path, default=ROOT / "mfuzz" / "build" / "mfuzz")
    parser.add_argument("--cpus", default="0,2,4,6,8,10,12,14,16,17,18,19,20,21,22,23")
    args = parser.parse_args()
    if args.workers < 1 or args.interval < 1 or args.restart_delay < 1:
        raise SystemExit("workers, interval, and restart-delay must all be positive")

    global RESULTS
    RESULTS = args.output
    matrix = load_json(args.matrix)
    expected = len(expand(load_json(args.subjects), matrix, list(matrix["experiments"])))
    RESULTS.mkdir(parents=True, exist_ok=True)
    monitor_log = RESULTS / "monitor.log"
    runner_log = RESULTS / "runner.log"
    (RESULTS / "supervisor.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    command = [
        sys.executable, str(ROOT / "tools/experiments/run_experiments.py"),
        "--workers", str(args.workers), "--cpus", args.cpus, "--output", str(RESULTS),
        "--subjects", str(args.subjects), "--matrix", str(args.matrix), "--mfuzz", str(args.mfuzz),
        "--retry-failed", "--retry-delay", str(args.interval),
    ]
    while not STOP:
        with runner_log.open("ab") as output:
            CHILD = subprocess.Popen(
                command, cwd=ROOT, env=local_temp_environment(), stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            (RESULTS / "runner.pid").write_text(f"{CHILD.pid}\n", encoding="utf-8")
            log(f"runner_started pid={CHILD.pid} workers={args.workers}", monitor_log)
            next_report = time.monotonic()
            while not STOP and CHILD.poll() is None:
                now = time.monotonic()
                if now >= next_report:
                    log(f"runner_alive pid={CHILD.pid} status={dict(status_counts(RESULTS))}", monitor_log)
                    next_report = now + args.interval
                time.sleep(min(60, max(1, args.interval)))
            returncode = CHILD.wait()

        if STOP:
            break
        log(f"runner_exited returncode={returncode} status={dict(status_counts(RESULTS))}", monitor_log)
        if returncode == 0 and status_counts(RESULTS).get("complete", 0) == expected:
            log(f"all_{expected}_campaigns_complete", monitor_log)
            return 0
        time.sleep(max(1, args.restart_delay))

    log("supervisor_stopped", monitor_log)
    return 130


if __name__ == "__main__":
    raise SystemExit(main())
