#!/usr/bin/env python3
"""Observe the existing FFmpeg supervisor without controlling experiment processes."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "experiment-results-r2"
DEFAULT_OUTPUT = RESULTS / "recovery-20261208"
TRIAL_ROOT = RESULTS / "runs/temporal/ffmpeg/ffmpeg/single"


def read_json(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def atomic_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def proc_record(pid):
    try:
        base = Path("/proc") / str(pid)
        command = (base / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        values = dict(line.split(":", 1) for line in (base / "status").read_text().splitlines()
                      if ":" in line)
        return {"pid": pid, "ppid": int(values["PPid"]),
                "command": command,
                **{key: values.get(key, "").strip() for key in
                   ["Name", "State", "VmRSS", "VmSwap", "VmSize", "Cpus_allowed_list"]}}
    except (FileNotFoundError, ProcessLookupError):
        return None


def snapshot():
    processes = []
    for name in ["supervisor", "runner"]:
        pid = int((RESULTS / (name + ".pid")).read_text().strip())
        record = proc_record(pid)
        expected = "supervise_experiments.py" if name == "supervisor" else "run_experiments.py"
        if record and expected in record["command"]:
            processes.append(record | {"role": name})
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            name = (directory / "comm").read_text().strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if name not in {"mfuzz", "honggfuzz"}:
            continue
        record = proc_record(int(directory.name))
        if record and str(ROOT / "benchmarks/baseline/ffmpeg/ffmpeg") in record["command"]:
            processes.append(record | {"role": name})
    memory = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    vmstat = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
    trials = {}
    for number in [1, 2, 3]:
        directory = TRIAL_ROOT / f"trial-{number:02}"
        status = read_json(directory / "status.json") or {"status": "not_started"}
        last = None
        coverage = directory / "coverage.csv"
        if coverage.exists():
            with coverage.open() as handle:
                for row in csv.DictReader(handle):
                    if row.get("cfg_edges"):
                        last = row
        trials[str(number)] = {"status": status, "last_checkpoint": last}
    return {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "unix_time": time.time(), "pid_namespace": os.readlink("/proc/self/ns/pid"),
            "processes": processes, "trials": trials,
            "memory": {key: memory[key].strip() for key in
                       ["MemTotal", "MemAvailable", "SwapTotal", "SwapFree"]},
            "vmstat": {key: int(vmstat[key]) for key in ["pswpin", "pswpout", "pgmajfault"]},
            "swaps": Path("/proc/swaps").read_text()}


def validate_finished_trials():
    sys.path.insert(0, str(ROOT / "tools/experiments"))
    from run_campaigns import expand, load_json, validate_completed_artifacts
    matrix = load_json(ROOT / "experiments/experiments.json")
    runs = expand(load_json(ROOT / "experiments/subjects.json"), matrix, ["temporal"])
    errors = {}
    for run in runs:
        if (run["subject"]["executable"] == "ffmpeg"
                and run["condition"]["name"] == "single" and run["trial"] in [2, 3]):
            errors[run["run_id"]] = validate_completed_artifacts(
                run, TRIAL_ROOT / f"trial-{run['trial']:02}")
    assert len(errors) == 2
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--background", action="store_true",
                        help="launch a detached observer, writing observer.log and observer.pid")
    args = parser.parse_args()
    if args.interval < 10:
        parser.error("interval must be at least 10 seconds")
    if args.once and args.background:
        parser.error("--once and --background are mutually exclusive")
    # The observer must never become another large memory consumer.
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024**2, 256 * 1024**2))
    args.output.mkdir(parents=True, exist_ok=True)
    if args.background:
        with (args.output / "observer.log").open("ab") as log:
            child = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()),
                 "--output", str(args.output.resolve()), "--interval", str(args.interval)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)
        time.sleep(0.5)
        if child.poll() is not None:
            raise SystemExit("Observer exited at startup; inspect observer.log.")
        (args.output / "observer.pid").write_text(str(child.pid) + "\n")
        print(f"Observer started: pid={child.pid}; interval={args.interval}s; output={args.output}")
        return 0
    with (args.output / "observer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            value = snapshot()
            complete = all(value["trials"][str(n)]["status"].get("status") == "complete"
                           for n in [2, 3])
            if not value["processes"] and not complete:
                raise SystemExit("No matching host processes visible: inspect host PID namespace; "
                                 "do not interpret sandbox invisibility as a dead experiment.")
            atomic_json(args.output / "latest-health.json", value)
            with (args.output / "resource-history.jsonl").open("a") as handle:
                handle.write(json.dumps(value) + "\n")
            if complete:
                errors = validate_finished_trials()
                atomic_json(args.output / "completion-validation.json",
                            {"timestamp_utc": value["timestamp_utc"],
                             "validation_errors": errors,
                             "valid": not any(errors.values()),
                             "note": "Resource-change cohort; review comparability before pooling."})
                return int(any(errors.values()))
            if args.once:
                print(json.dumps(value, indent=2))
                return 0
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
