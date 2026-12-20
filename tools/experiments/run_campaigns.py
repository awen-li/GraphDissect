#!/usr/bin/env python3
"""Plan, validate, and run reproducible GraphDissect revision campaigns.

MFuzz writes mutable state into its benchmark directory while running. Before
the next campaign can clean that directory, the runner freezes all
analysis-critical metrics, profiles, graphs, crash inputs, and metadata in the
campaign result directory.
"""

from __future__ import annotations

import argparse
import csv
from collections import deque
from functools import lru_cache
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SUBJECTS = ROOT / "experiments" / "subjects.json"
DEFAULT_MATRIX = ROOT / "experiments" / "experiments.json"
DEFAULT_RESULTS = ROOT / "experiment-results-r2"
WORK_TMP = ROOT / ".work-tmp"
RUNTIME_ARTIFACTS = (
    "driver_runtimes", "final_marked_callgraph.dot", "fuzz",
    "honggfuzz_profiling.txt", "mfuzz_drv_switch_cost.log", "mfuzz_f_coverage.log",
    "HONGGFUZZ.REPORT.TXT",
)
CRASH_PATTERNS = ("SIG*.fuzz*", "TIMEOUT*.fuzz*", "ABORT*.fuzz*")
REQUIRED_RUN_FILES = (
    "coverage.csv", "driver_windows.csv", "seed_provenance.csv",
    "final_marked_callgraph.dot", "crashes.csv", "resolved_config.json",
    "resolved_driver_commands.json", "tool_versions.json", "artifact_manifest.json",
)
SCHEDULE_OPTIONS = {
    "fixed_round_robin": "fixed", "single": "fixed",
    "random_round": "random", "coverage_progress": "progress",
}
_ACTIVE_PIDS: set[int] = set()
_ACTIVE_PIDS_LOCK = threading.Lock()
_STOP_REQUESTED = threading.Event()
MAX_LOG_BYTES = 8 * 1024 * 1024


def terminate_active_processes() -> None:
    _STOP_REQUESTED.set()
    with _ACTIVE_PIDS_LOCK:
        pids = list(_ACTIVE_PIDS)
    for pid in pids:
        try:
            # MFuzz handles SIGINT by stopping and reaping its separately
            # sessioned honggfuzz child. SIGTERM would orphan that child.
            os.killpg(pid, signal.SIGINT)
        except (ProcessLookupError, PermissionError):
            pass


def wait_for_stop(timeout: float) -> bool:
    """Wait up to timeout seconds; return early when shutdown is requested."""
    return _STOP_REQUESTED.wait(timeout=max(0.0, timeout))


def capture_tail(pipe: Any, path: Path, limit: int = MAX_LOG_BYTES) -> None:
    """Drain a child pipe while retaining only its final bounded tail."""
    chunks: deque[bytes] = deque()
    size = 0
    while True:
        chunk = pipe.read(64 * 1024)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        while size > limit and chunks:
            excess = size - limit
            first = chunks[0]
            if len(first) <= excess:
                chunks.popleft()
                size -= len(first)
            else:
                chunks[0] = first[excess:]
                size -= excess
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(b"--- retaining final output tail for this segment ---\n")
        handle.write(b"".join(chunks))


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def local_temp_environment(environment: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment that keeps all experiment scratch data in-repository."""
    result = os.environ.copy() if environment is None else environment.copy()
    WORK_TMP.mkdir(parents=True, exist_ok=True)
    work_tmp = str(WORK_TMP.resolve())
    result["GRAPHDISSECT_WORK_TMP"] = work_tmp
    result["TMPDIR"] = work_tmp
    result["TMP"] = work_tmp
    result["TEMP"] = work_tmp
    return result


def protocol_lock_errors(matrix: dict[str, Any]) -> list[str]:
    configured = matrix.get("protocol_lock")
    if not configured:
        return []
    lock_path = (ROOT / configured).resolve()
    if not lock_path.is_file():
        return [f"protocol lock is missing: {lock_path}"]
    try:
        from freeze_protocol import verify
        return verify(lock_path)
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return [f"unable to verify protocol lock: {exc}"]


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
    temporary.replace(path)


def stable_seed(base: int, *parts: object) -> int:
    digest = hashlib.sha256("\0".join(map(str, parts)).encode()).digest()
    return (base + int.from_bytes(digest[:4], "big")) % 2147483647


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=None)
def shared_input_manifest(subject_dir: Path) -> list[dict[str, Any]]:
    candidates = [subject_dir / "cmdspec.yaml", subject_dir / "drivers" / "driver_list.json"]
    target_binary = (subject_dir / subject_dir.name).resolve()
    for path in sorted((subject_dir / "drivers").rglob("*")):
        if not path.is_file():
            continue
        # Driver executable links all resolve to the separately hashed target
        # binary. Seed links are distinct corpus membership records and must be
        # retained in provenance even when multiple drivers share content.
        if path.is_symlink() and path.resolve() == target_binary:
            continue
        candidates.append(path)
    configuration = subject_dir / "conf"
    if configuration.is_dir():
        candidates.extend(sorted(path for path in configuration.rglob("*") if path.is_file()))
    for name in ("callgraph.dot", "callgraph_final.dot", "marked_callgraph.dot", "faddr_id.map"):
        candidates.append(subject_dir / name)
    candidates.append(subject_dir / subject_dir.name)
    manifest = []
    for path in dict.fromkeys(candidates):
        if path.is_file():
            entry = {
                "path": str(path.resolve()), "relative_path": str(path.relative_to(subject_dir)),
                "size_bytes": path.stat().st_size, "sha256": file_sha256(path),
            }
            if path.is_symlink():
                entry["symlink_target"] = os.readlink(path)
            manifest.append(entry)
    # pathlib.rglob does not descend through a directory symlink. Sensitivity
    # variants deliberately use such links for immutable corpora, so enumerate
    # every referenced corpus explicitly and retain its logical driver path.
    listing_path = subject_dir / "drivers" / "driver_list.json"
    if listing_path.is_file():
        for item in load_json(listing_path).get("drivers", []):
            _, name = next(iter(item.items()))
            profile_path = subject_dir / "drivers" / name / f"{name}.json"
            if not profile_path.is_file():
                continue
            profile = load_json(profile_path)
            seed_dir = subject_dir / "drivers" / name / str(profile.get("seed_dir", "seeds"))
            if not seed_dir.is_dir():
                continue
            for seed in sorted(path for path in seed_dir.rglob("*") if path.is_file()):
                logical = seed.relative_to(subject_dir)
                if any(entry["relative_path"] == str(logical) for entry in manifest):
                    continue
                manifest.append({
                    "path": str(seed.resolve()), "relative_path": str(logical),
                    "size_bytes": seed.stat().st_size, "sha256": file_sha256(seed),
                })
    return manifest


def expand(subjects: dict[str, Any], matrix: dict[str, Any], names: Iterable[str]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    base_seed = int(matrix["base_seed"])
    trials = int(matrix["trials"])
    for experiment_name in names:
        experiment = matrix["experiments"][experiment_name]
        paired_seed_group = experiment.get("paired_seed_group", experiment_name)
        for subject in subjects["subjects"]:
            for condition in experiment["conditions"]:
                subject_key = f"{subject['benchmark']}/{subject['executable']}"
                selected_subjects = condition.get("subjects")
                if selected_subjects is not None and subject_key not in selected_subjects:
                    continue
                for trial in range(1, trials + 1):
                    run_id = f"{experiment_name}__{subject['benchmark']}__{subject['executable']}__{condition['name']}__t{trial:02d}"
                    runs.append({
                        "run_id": run_id,
                        "experiment": experiment_name,
                        "subject": subject,
                        "condition": condition,
                        "trial": trial,
                        # A trial uses one registered seed across conditions so
                        # paired comparisons do not confound the policy with a
                        # condition-specific seed assignment.
                        "random_seed": stable_seed(base_seed, paired_seed_group, subject["benchmark"], subject["executable"], trial),
                        "duration_seconds": int(experiment["duration_seconds"]),
                    "checkpoint_seconds": int(experiment["checkpoint_seconds"]),
                    "window_seconds": int(condition.get("window_seconds", experiment.get("window_seconds", 900))),
                    "segment_seconds": int(matrix.get("segment_seconds", experiment["checkpoint_seconds"])),
                        "continuous_campaign": bool(matrix.get("continuous_campaigns", False)),
                        "protocol_id": matrix.get("protocol_id", "unregistered"),
                        "protocol_lock": matrix.get("protocol_lock"),
                        "protocol_lock_sha256": (
                            file_sha256((ROOT / matrix["protocol_lock"]).resolve())
                            if matrix.get("protocol_lock") and (ROOT / matrix["protocol_lock"]).is_file()
                            else None
                        ),
                })
    # Interleave executables in the emitted plan. Local execution regroups by
    # subject into fixed CPU lanes, while a Slurm array consumes this order
    # directly; interleaving prevents its first workers from all blocking on
    # the same benchmark runtime lock.
    queues: dict[tuple[str, str], deque[dict[str, Any]]] = {}
    for run in runs:
        key = (run["subject"]["benchmark"], run["subject"]["executable"])
        queues.setdefault(key, deque()).append(run)
    interleaved = []
    while any(queues.values()):
        for queue in queues.values():
            if queue:
                interleaved.append(queue.popleft())
    return interleaved


def driver_ids(subject_dir: Path) -> list[int]:
    listing = subject_dir / "drivers" / "driver_list.json"
    data = load_json(listing)
    return sorted(int(next(iter(entry))) for entry in data["drivers"])


@lru_cache(maxsize=None)
def validate_benchmark_directory(subject_dir: Path, executable: str) -> tuple[tuple[int, ...], int, tuple[str, ...]]:
    """Validate the immutable inputs consumed by MFuzz and honggfuzz."""
    errors: list[str] = []
    for name in ("cmdspec.yaml", "drivers/driver_list.json", "callgraph_final.dot",
                 "marked_callgraph.dot", executable):
        path = subject_dir / name
        if not path.is_file():
            errors.append(f"missing {path}")
        elif name in {"callgraph_final.dot", "marked_callgraph.dot", executable} and path.stat().st_size == 0:
            errors.append(f"empty {path}")
    binary = subject_dir / executable
    if binary.is_file() and not os.access(binary, os.X_OK):
        errors.append(f"target is not executable: {binary}")

    listing_path = subject_dir / "drivers" / "driver_list.json"
    if not listing_path.is_file():
        return (), 0, tuple(errors)
    try:
        listing = load_json(listing_path)
        entries = listing["drivers"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("drivers must be a non-empty list")
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"invalid {listing_path}: {exc}")
        return (), 0, tuple(errors)
    if listing.get("number") != len(entries):
        errors.append(
            f"driver_list number mismatch: declared={listing.get('number')} actual={len(entries)}"
        )

    ids: list[int] = []
    names: list[str] = []
    seed_references = 0
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or len(entry) != 1:
            errors.append(f"driver entry {index} must contain exactly one ID/name pair")
            continue
        raw_id, name = next(iter(entry.items()))
        try:
            driver_id = int(raw_id)
        except (TypeError, ValueError):
            errors.append(f"invalid driver ID at entry {index}: {raw_id!r}")
            continue
        if driver_id <= 0 or driver_id >= 8192:
            errors.append(f"driver ID outside [1, 8192): {driver_id}")
        if not isinstance(name, str) or not name or Path(name).name != name:
            errors.append(f"invalid driver name at entry {index}: {name!r}")
            continue
        ids.append(driver_id)
        names.append(name)
        profile_path = subject_dir / "drivers" / name / f"{name}.json"
        try:
            profile = load_json(profile_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"invalid {profile_path}: {exc}")
            continue
        required = {"id", "name", "driver", "args", "seed_dir", "priority", "output"}
        missing = required - set(profile)
        if missing:
            errors.append(f"{profile_path}: missing fields {sorted(missing)}")
            continue
        if profile["id"] != driver_id or profile["name"] != name:
            errors.append(
                f"{profile_path}: catalog/profile identity mismatch "
                f"({driver_id}, {name}) != ({profile['id']}, {profile['name']})"
            )
        args = profile["args"]
        if not isinstance(args, list) or any(not isinstance(value, str) for value in args):
            errors.append(f"{profile_path}: args must be a list of strings")
        elif len([token for chunk in args for token in chunk.split()]) >= 32:
            errors.append(f"{profile_path}: flattened args exceed honggfuzz MAX_ARGC")
        output = profile["output"]
        if not (isinstance(output, str) or
                isinstance(output, list) and all(isinstance(value, str) for value in output)):
            errors.append(f"{profile_path}: output must be a string or list of strings")
        driver_name = profile["driver"]
        driver_path = subject_dir / "drivers" / name / str(driver_name)
        if not driver_path.is_file() or not os.access(driver_path, os.X_OK):
            errors.append(f"missing or non-executable driver target: {driver_path}")
        seed_name = profile["seed_dir"]
        seed_dir = subject_dir / "drivers" / name / str(seed_name)
        if not seed_dir.is_dir():
            errors.append(f"missing seed directory: {seed_dir}")
        else:
            seeds = [path for path in seed_dir.iterdir() if path.is_file()]
            if not seeds:
                errors.append(f"empty seed directory: {seed_dir}")
            seed_references += len(seeds)
            oversized = [path for path in seeds if path.stat().st_size > 10 * 1024 * 1024]
            if oversized:
                errors.append(f"{seed_dir}: {len(oversized)} seeds exceed the 10 MiB input limit")
    if len(ids) != len(set(ids)):
        errors.append("driver IDs are not unique")
    if len(names) != len(set(names)):
        errors.append("driver names are not unique")
    return tuple(sorted(ids)), seed_references, tuple(errors)


def benchmark_directory(run: dict[str, Any]) -> Path:
    configured_variant = run["condition"].get("benchmark_path")
    if configured_variant:
        return (ROOT / configured_variant).resolve()
    if run["condition"].get("requires_best_driver"):
        configured = run["subject"].get("baseline_path")
        if configured:
            return (ROOT / configured).resolve()
        relative = Path(run["subject"]["path"])
        return (ROOT / relative.parent.parent / "baseline" / relative.parent.name / relative.name).resolve()
    return (ROOT / run["subject"]["path"]).resolve()


def effective_driver_count(run: dict[str, Any]) -> int:
    if run["condition"].get("requires_best_driver"):
        return 1
    return int(run["condition"].get("driver_count", run["subject"]["driver_count"]))


def validate_run(run: dict[str, Any], mfuzz: Path, require_binary: bool) -> list[str]:
    errors: list[str] = []
    subject = run["subject"]
    subject_dir = benchmark_directory(run)
    expected_drivers = effective_driver_count(run)
    ids, seed_references, directory_errors = validate_benchmark_directory(
        subject_dir, subject["executable"]
    )
    errors.extend(directory_errors)
    if ids:
        if len(ids) != expected_drivers:
            errors.append(f"driver count mismatch: expected={expected_drivers} actual={len(ids)}")
        if (run["condition"].get("requires_best_driver") and
            subject.get("best_driver_id") is not None and
            list(ids) != [int(subject["best_driver_id"])]):
            errors.append(
                f"single-driver baseline mismatch: registered={subject['best_driver_id']} "
                f"configured={ids}"
            )
    if run["condition"].get("requires_best_driver") and subject.get("best_driver_id") is None:
        errors.append("single-driver condition has no registered best_driver_id")
    if run["condition"].get("queue") == "independent" and seed_references > 4096:
        errors.append(
            f"independent queues need {seed_references} seed hashes, exceeding MAX_SEED_HASHES=4096"
        )
    if require_binary:
        resolved = shutil.which(str(mfuzz)) if not mfuzz.is_absolute() else str(mfuzz)
        if not resolved or not Path(resolved).is_file() or not os.access(resolved, os.X_OK):
            errors.append(f"MFuzz revision binary not found: {mfuzz}")
    if run["condition"].get("schedule") not in SCHEDULE_OPTIONS:
        errors.append(f"unknown schedule: {run['condition'].get('schedule')!r}")
    if run["condition"].get("queue") not in {"shared", "independent"}:
        errors.append(f"unknown queue policy: {run['condition'].get('queue')!r}")
    for field in ("duration_seconds", "checkpoint_seconds", "window_seconds", "segment_seconds"):
        if int(run[field]) <= 0:
            errors.append(f"{field} must be positive")
    if run["duration_seconds"] % run["checkpoint_seconds"]:
        errors.append("duration_seconds must be divisible by checkpoint_seconds")
    if (run["condition"]["schedule"] == "coverage_progress" and
        run["duration_seconds"] < expected_drivers * run["window_seconds"]):
        errors.append(
            "progress warm-up cannot execute every driver once: "
            f"duration={run['duration_seconds']} drivers={expected_drivers} "
            f"window={run['window_seconds']}"
        )
    return errors


def validate_mfuzz_contract(mfuzz: Path) -> list[str]:
    required = ("-b", "-t", "-s", "-q", "-w", "-r")
    try:
        result = subprocess.run([str(mfuzz), "-h"], check=False, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"unable to inspect MFuzz CLI: {exc}"]
    help_text = result.stdout + result.stderr
    missing = [option for option in required if option not in help_text]
    return [f"MFuzz CLI is missing required options: {', '.join(missing)}"] if missing else []


def command_for(run: dict[str, Any], mfuzz: Path, run_dir: Path, duration: int | None = None,
                elapsed_offset: int = 0, resume: bool = False) -> list[str]:
    condition = run["condition"]
    command = [
        str(mfuzz),
        "-b", str(benchmark_directory(run)),
        "-t", str(duration if duration is not None else run["duration_seconds"]),
        "-s", SCHEDULE_OPTIONS[condition["schedule"]],
        "-q", condition["queue"],
        "-w", str(run["window_seconds"]),
        "-r", str(run["random_seed"]),
    ]
    return command


def clean_runtime(subject_dir: Path) -> None:
    """Remove only mutable campaign outputs; preserve binaries, graphs, seeds, and drivers."""
    for name in RUNTIME_ARTIFACTS:
        path = subject_dir / name
        if path.is_dir():
            try:
                shutil.rmtree(path)
            except OSError:
                # A stale fuzzer may still have an open writer. Rename first so
                # the new campaign gets a clean path, then remove what is safe.
                stale = path.with_name(f"{path.name}.stale-{os.getpid()}")
                try:
                    path.rename(stale)
                    shutil.rmtree(stale, ignore_errors=True)
                except FileNotFoundError:
                    pass
        elif path.exists():
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    for pattern in CRASH_PATTERNS:
        for path in subject_dir.glob(pattern):
            if path.is_file():
                path.unlink(missing_ok=True)


def copy_runtime_artifacts(subject_dir: Path, run_dir: Path) -> None:
    """Freeze every analysis-critical mutable artifact before the next run."""
    artifacts = run_dir / "artifacts"
    temporary = run_dir / "artifacts.tmp"
    if temporary.exists():
        shutil.rmtree(temporary)
    temporary.mkdir(parents=True)

    for name in (
        "honggfuzz_profiling.txt", "mfuzz_drv_switch_cost.log", "mfuzz_f_coverage.log",
        "HONGGFUZZ.REPORT.TXT",
    ):
        source = subject_dir / name
        if source.is_file():
            shutil.copy2(source, temporary / name)
    runtime = subject_dir / "driver_runtimes"
    if runtime.is_dir():
        shutil.copytree(runtime, temporary / "driver_runtimes")

    crashes = temporary / "crashes"
    crashes.mkdir()
    crash_rows: list[dict[str, object]] = []
    provenance = load_json(run_dir / "provenance.json")
    started_unix = int(provenance.get("started_unix", 0))
    windows = []
    windows_path = run_dir / "driver_windows.csv"
    if windows_path.is_file():
        with windows_path.open(newline="", encoding="utf-8") as handle:
            windows = list(csv.DictReader(handle))
    for pattern in CRASH_PATTERNS:
        for source in sorted(subject_dir.glob(pattern)):
            if not source.is_file():
                continue
            destination = crashes / source.name
            shutil.copy2(source, destination)
            fields = source.name.split(".")
            discovered_seconds = max(0, int(source.stat().st_mtime) - started_unix)
            active_driver = ""
            for window in windows:
                if int(window["start_seconds"]) <= discovered_seconds < int(window["end_seconds"]):
                    active_driver = window["driver_id"]
                    break
            crash_rows.append({
                "filename": source.name,
                "size_bytes": source.stat().st_size,
                "sha256": file_sha256(source),
                "signal": fields[0] if fields else "unknown",
                "stack_hash": fields[4] if len(fields) > 4 and fields[3] == "STACK" else "",
                "replay_status": "pending",
                "driver_id": active_driver,
                "discovering_policy": provenance["condition"]["name"],
                "time_to_first_discovery_seconds": discovered_seconds,
                "trial": provenance["trial"],
            })
    crash_csv = run_dir / "crashes.csv"
    with crash_csv.open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "filename", "size_bytes", "sha256", "signal", "stack_hash", "replay_status",
            "driver_id", "discovering_policy", "time_to_first_discovery_seconds", "trial",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(crash_rows)

    if artifacts.exists():
        shutil.rmtree(artifacts)
    temporary.replace(artifacts)
    graph = subject_dir / "final_marked_callgraph.dot"
    if graph.is_file():
        shutil.copy2(graph, run_dir / "final_marked_callgraph.dot")


def write_run_metadata(run: dict[str, Any], run_dir: Path, command: list[str],
                       mfuzz: Path) -> None:
    atomic_json(run_dir / "resolved_config.json", {
        "run": run,
        "command": command,
        "environment": {
            "GRAPHDISSECT_RUN_DIR": str(run_dir.resolve()),
            "GRAPHDISSECT_ELAPSED_OFFSET": "0",
        },
    })
    subject_dir = benchmark_directory(run)
    listing = load_json(subject_dir / "drivers" / "driver_list.json")
    driver_commands = []
    for entry in listing["drivers"]:
        driver_id, name = next(iter(entry.items()))
        profile = load_json(subject_dir / "drivers" / name / f"{name}.json")
        argv = [str(subject_dir / "drivers" / name / profile["driver"])]
        argv.extend(token for chunk in profile["args"] for token in chunk.split())
        argv.append("___FILE___")
        output = profile["output"]
        output_chunks = [output] if isinstance(output, str) else output
        argv.extend(token for chunk in output_chunks for token in chunk.split())
        driver_commands.append({"driver_id": int(driver_id), "name": name, "argv": argv})
    atomic_json(run_dir / "resolved_driver_commands.json", {
        "tokenization": "split ASCII whitespace in each profile chunk; no shell expansion",
        "drivers": driver_commands,
    })
    repository_honggfuzz = ROOT / "honggfuzz" / "honggfuzz"
    honggfuzz = (str(repository_honggfuzz) if repository_honggfuzz.is_file()
                 else shutil.which("honggfuzz"))
    versions: dict[str, object] = {
        "python": sys.version,
        "mfuzz": str(mfuzz.resolve()),
        "mfuzz_sha256": file_sha256(mfuzz.resolve()),
    }
    try:
        versions["repository_head"] = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, check=True,
            capture_output=True, text=True, timeout=30,
        ).stdout
        versions["repository_dirty"] = bool(status)
        versions["repository_status_sha256"] = hashlib.sha256(status.encode()).hexdigest()
    except (OSError, subprocess.SubprocessError):
        versions["repository_head"] = "unavailable"
    if honggfuzz and Path(honggfuzz).is_file():
        versions["honggfuzz"] = str(Path(honggfuzz).resolve())
        versions["honggfuzz_sha256"] = file_sha256(Path(honggfuzz).resolve())
    atomic_json(run_dir / "tool_versions.json", versions)


def write_artifact_manifest(run_dir: Path) -> None:
    entries = []
    for path in sorted(run_dir.rglob("*")):
        # The lock is removed after the run and status.json transitions from
        # running to complete after validation; neither is an immutable
        # experiment artifact. Excluding them prevents immediately stale
        # hashes while retaining hashes for all analysis inputs.
        if (not path.is_file() or path.name in {
                ".lock", "artifact_manifest.json", "status.json"
        }):
            continue
        entries.append({
            "relative_path": str(path.relative_to(run_dir)),
            "size_bytes": path.stat().st_size,
            "sha256": file_sha256(path),
        })
    atomic_json(run_dir / "artifact_manifest.json", {"files": entries})


def coverage_rows(path: Path) -> list[dict[str, int]]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        rows = []
        for row in csv.DictReader(handle):
            try:
                rows.append({key: int(row[key]) for key in ("elapsed_seconds", "cg_nodes", "cfg_edges")})
            except (KeyError, TypeError, ValueError):
                return []
        return rows


def validate_completed_artifacts(run: dict[str, Any], run_dir: Path) -> list[str]:
    errors: list[str] = []
    for name in REQUIRED_RUN_FILES:
        path = run_dir / name
        if not path.is_file():
            errors.append(f"missing {name}")
    rows = coverage_rows(run_dir / "coverage.csv")
    expected = list(range(run["checkpoint_seconds"], run["duration_seconds"] + 1,
                          run["checkpoint_seconds"]))
    observed = [row["elapsed_seconds"] for row in rows]
    if observed != expected:
        errors.append(f"coverage checkpoints differ: expected={expected} observed={observed}")
    for previous, current in zip(rows, rows[1:]):
        if current["cg_nodes"] < previous["cg_nodes"] or current["cfg_edges"] < previous["cfg_edges"]:
            errors.append(
                "coverage is non-monotonic at "
                f"{previous['elapsed_seconds']}->{current['elapsed_seconds']}"
            )
            break
    if rows and (rows[-1]["cg_nodes"] <= 0 or rows[-1]["cfg_edges"] <= 0):
        errors.append("final coverage is zero; instrumentation likely failed")

    window_path = run_dir / "driver_windows.csv"
    if window_path.is_file():
        try:
            with window_path.open(newline="", encoding="utf-8") as handle:
                window_rows = list(csv.DictReader(handle))
            required_columns = {
                "window", "driver_id", "start_seconds", "end_seconds",
                "allocation_seconds", "new_cg_nodes", "new_callgraph_edges",
                "new_cfg_edges", "total_cg_nodes", "total_cfg_edges", "policy", "phase",
            }
            if not window_rows or not required_columns.issubset(window_rows[0]):
                errors.append("driver_windows.csv has no data or an obsolete schema")
            else:
                expected_windows = (
                    run["duration_seconds"] + run["window_seconds"] - 1
                ) // run["window_seconds"]
                if len(window_rows) != expected_windows:
                    errors.append(
                        f"driver window count differs: expected={expected_windows} "
                        f"observed={len(window_rows)}"
                    )
                previous_end = 0
                driver_sequence = []
                for index, row in enumerate(window_rows, start=1):
                    start = int(row["start_seconds"])
                    end = int(row["end_seconds"])
                    allocation = int(row["allocation_seconds"])
                    driver_sequence.append(int(row["driver_id"]))
                    if (int(row["window"]) != index or start != previous_end or
                        end - start != allocation or allocation <= 0):
                        errors.append(f"invalid driver window sequence at row {index}")
                        break
                    previous_end = end
                if previous_end != run["duration_seconds"]:
                    errors.append(
                        f"driver windows end at {previous_end}, expected {run['duration_seconds']}"
                    )
                if run["condition"]["schedule"] == "coverage_progress":
                    expected_drivers = effective_driver_count(run)
                    warmup = window_rows[:expected_drivers]
                    if (len(warmup) != expected_drivers or
                        any(row["phase"] != "warmup" for row in warmup) or
                        len(set(driver_sequence[:expected_drivers])) != expected_drivers):
                        errors.append("progress scheduler did not warm every driver exactly once")
        except (OSError, TypeError, ValueError) as exc:
            errors.append(f"invalid driver_windows.csv: {exc}")

    provenance_path = run_dir / "seed_provenance.csv"
    if provenance_path.is_file():
        try:
            with provenance_path.open(newline="", encoding="utf-8") as handle:
                provenance_rows = list(csv.DictReader(handle))
            if not provenance_rows or sum(int(row["executions"]) for row in provenance_rows) <= 0:
                errors.append("seed_provenance.csv contains no executions")
        except (OSError, KeyError, TypeError, ValueError) as exc:
            errors.append(f"invalid seed_provenance.csv: {exc}")

    commands_path = run_dir / "resolved_driver_commands.json"
    if commands_path.is_file():
        try:
            commands = load_json(commands_path)["drivers"]
            expected_drivers = effective_driver_count(run)
            if len(commands) != expected_drivers or any(not item.get("argv") for item in commands):
                errors.append("resolved_driver_commands.json has an invalid driver inventory")
        except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"invalid resolved_driver_commands.json: {exc}")

    graph = run_dir / "final_marked_callgraph.dot"
    if graph.is_file() and graph.stat().st_size < 16:
        errors.append("final_marked_callgraph.dot is empty")

    manifest_path = run_dir / "artifact_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = load_json(manifest_path)
            entries = manifest["files"]
            listed: set[str] = set()
            for entry in entries:
                relative = str(entry["relative_path"])
                listed.add(relative)
                path = run_dir / relative
                if not path.is_file():
                    errors.append(f"manifest entry is missing: {relative}")
                    continue
                if path.stat().st_size != int(entry["size_bytes"]):
                    errors.append(f"manifest size mismatch: {relative}")
                elif file_sha256(path) != entry["sha256"]:
                    errors.append(f"manifest hash mismatch: {relative}")
            actual = {
                str(path.relative_to(run_dir)) for path in run_dir.rglob("*")
                if path.is_file() and path.name not in {
                    ".lock", "artifact_manifest.json", "status.json"
                }
            }
            if listed != actual:
                errors.append(
                    "artifact manifest inventory differs: "
                    f"unlisted={sorted(actual - listed)} missing={sorted(listed - actual)}"
                )
        except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"invalid artifact_manifest.json: {exc}")
    return errors


def append_coverage(run_dir: Path, subject_dir: Path, elapsed_seconds: int) -> bool:
    coverage = run_dir / "coverage.csv"
    prior = coverage_rows(coverage)
    if any(row["elapsed_seconds"] == elapsed_seconds for row in prior):
        return True
    minimum_nodes = prior[-1]["cg_nodes"] if prior else 0
    minimum_edges = prior[-1]["cfg_edges"] if prior else 0

    nodes: int | None = None
    edges: int | None = None
    # MFuzz and honggfuzz replace their small status files independently. A
    # checkpoint must observe a mutually consistent, cumulative pair rather
    # than recording a transient empty/zero overview file.
    for _ in range(100):
        try:
            log = subject_dir / "mfuzz_f_coverage.log"
            values = [
                line.strip().split(",") for line in log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            candidate_nodes = int(values[-1][1])
            overview = subject_dir / "driver_runtimes" / "overview.stat"
            fields = dict(
                field.strip().split(":", 1)
                for field in overview.read_text(encoding="utf-8").strip().split(",")
                if ":" in field
            )
            candidate_edges = int(fields["edges"])
            if candidate_nodes >= minimum_nodes and candidate_edges >= minimum_edges:
                nodes, edges = candidate_nodes, candidate_edges
                break
        except (FileNotFoundError, IndexError, KeyError, TypeError, ValueError):
            pass
        time.sleep(0.1)
    if nodes is None or edges is None:
        return False

    new_file = not coverage.exists()
    with coverage.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(["elapsed_seconds", "cg_nodes", "cfg_edges"])
        writer.writerow([elapsed_seconds, nodes, edges])
    return True


def latest_coverage_timestamp(subject_dir: Path) -> int | None:
    log = subject_dir / "mfuzz_f_coverage.log"
    if not log.is_file():
        return None
    lines = [line for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        return int(lines[-1].split(",", 1)[0])
    except (ValueError, IndexError):
        return None


def wait_and_sample(process: subprocess.Popen[bytes], run: dict[str, Any], run_dir: Path,
                    subject_dir: Path, completed_seconds: int) -> int:
    """Wait for one continuous MFuzz process while recording hourly snapshots."""
    checkpoint = int(run["checkpoint_seconds"])
    total = int(run["duration_seconds"])
    next_checkpoint = ((completed_seconds // checkpoint) + 1) * checkpoint
    started_wall = int(time.time())
    started_monotonic = time.monotonic()

    while True:
        try:
            return process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass

        process_elapsed = int(time.monotonic() - started_monotonic)
        logical_elapsed = completed_seconds + process_elapsed
        while next_checkpoint < total and logical_elapsed >= next_checkpoint:
            expected_timestamp = started_wall + (next_checkpoint - completed_seconds)
            observed_timestamp = latest_coverage_timestamp(subject_dir)
            # Normally MFuzz writes at the same boundary. Allow a bounded
            # grace period for graph synchronization on large targets.
            ready = observed_timestamp is not None and observed_timestamp >= expected_timestamp
            if not ready and logical_elapsed < next_checkpoint + 60:
                break
            if append_coverage(run_dir, subject_dir, next_checkpoint):
                next_checkpoint += checkpoint
            elif logical_elapsed < next_checkpoint + 60:
                break
            else:
                raise RuntimeError(f"unable to capture monotonic checkpoint {next_checkpoint}")


def run_directory(output: Path, run: dict[str, Any]) -> Path:
    """Return a collision-free directory scoped by experiment and trial."""
    return (
        output / "runs" / run["experiment"] / run["subject"]["benchmark"] /
        run["subject"]["executable"] / run["condition"]["name"] /
        f"trial-{int(run['trial']):02d}"
    )


def write_plan(runs: list[dict[str, Any]], output: Path, mfuzz: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    plan_path = output / "plan.csv"
    with plan_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["run_id", "experiment", "benchmark", "executable", "condition", "trial", "seed", "duration_seconds", "command"])
        for run in runs:
            run_dir = run_directory(output, run)
            writer.writerow([
                run["run_id"], run["experiment"], run["subject"]["benchmark"], run["subject"]["executable"],
                run["condition"]["name"], run["trial"], run["random_seed"], run["duration_seconds"],
                json.dumps(command_for(run, mfuzz, run_dir)),
            ])
    return plan_path


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire_lock(lock_path: Path, recover_foreign: bool = False) -> None:
    if lock_path.exists():
        try:
            owner = load_json(lock_path)
        except (OSError, ValueError, json.JSONDecodeError):
            owner = {}
        same_host = owner.get("hostname") == socket.gethostname()
        owner_pid = int(owner.get("pid", -1))
        if same_host and owner_pid > 0 and process_alive(owner_pid):
            raise RuntimeError(f"campaign is locked by live pid {owner_pid}")
        if not same_host and not recover_foreign:
            raise RuntimeError(
                f"campaign lock belongs to host {owner.get('hostname', 'unknown')}; "
                "use --recover-foreign-lock only after verifying that host/job is dead"
            )
        lock_path.unlink(missing_ok=True)
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        raise RuntimeError("campaign lock was acquired concurrently") from exc
    payload = json.dumps({"pid": os.getpid(), "hostname": socket.gethostname(), "created_unix": int(time.time())}) + "\n"
    os.write(lock_fd, payload.encode())
    os.close(lock_fd)


def acquire_runtime_lock(output: Path, subject_dir: Path) -> tuple[int, Path]:
    """Serialize all campaigns that write one benchmark-local runtime tree."""
    key = hashlib.sha256(str(subject_dir.resolve()).encode()).hexdigest()
    lock_path = output / ".runtime-locks" / f"{key}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            payload = json.dumps({
                "pid": os.getpid(), "hostname": socket.gethostname(),
                "benchmark_directory": str(subject_dir.resolve()),
                "acquired_unix": int(time.time()),
            }) + "\n"
            os.ftruncate(descriptor, 0)
            os.write(descriptor, payload.encode())
            os.fsync(descriptor)
            return descriptor, lock_path
        except BlockingIOError:
            if wait_for_stop(1.0):
                os.close(descriptor)
                raise KeyboardInterrupt


def release_runtime_lock(descriptor: int | None) -> None:
    if descriptor is None:
        return
    try:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def reconcile_checkpoint(run_dir: Path, progress: dict[str, Any], total_seconds: int) -> int:
    """Trust an atomically committed MFuzz checkpoint if it is ahead of runner state."""
    checkpoint_path = run_dir / "checkpoint.json"
    completed = int(progress.get("completed_seconds", 0))
    if not checkpoint_path.is_file():
        return completed
    checkpoint = load_json(checkpoint_path)
    committed = int(checkpoint.get("elapsed_seconds", -1))
    if committed < completed or committed > total_seconds:
        raise RuntimeError(f"invalid committed checkpoint {committed}; runner progress is {completed}")
    if committed > completed:
        progress["completed_seconds"] = committed
        progress.setdefault("recovered_checkpoints", []).append({
            "elapsed_seconds": committed, "recovered_unix": int(time.time())
        })
        atomic_json(run_dir / "progress.json", progress)
    return committed


def prepare_campaign(run: dict[str, Any], run_dir: Path, subject_dir: Path,
                     status_path: Path, mfuzz: Path, force: bool,
                     cpu_id: int | None) -> tuple[dict[str, Any], int]:
    """Prepare shared runtime state and immutable metadata under an acquired lock."""
    progress_path = run_dir / "progress.json"
    progress = load_json(progress_path) if progress_path.is_file() and not force else {
        "completed_seconds": 0, "completed_segments": [], "total_seconds": run["duration_seconds"]
    }
    completed_seconds = reconcile_checkpoint(run_dir, progress, run["duration_seconds"])
    if completed_seconds < 0 or completed_seconds > run["duration_seconds"]:
        raise RuntimeError(f"invalid completed_seconds in {progress_path}")
    if completed_seconds == 0 and not progress.get("completed_segments"):
        clean_runtime(subject_dir)
        for name in REQUIRED_RUN_FILES:
            (run_dir / name).unlink(missing_ok=True)
        for name in ("artifacts", "artifacts.tmp"):
            path = run_dir / name
            if path.is_dir():
                shutil.rmtree(path)
    remaining_seconds = run["duration_seconds"] - completed_seconds
    first_duration = (remaining_seconds if run.get("continuous_campaign")
                      else min(run["segment_seconds"], remaining_seconds))
    command = command_for(run, mfuzz, run_dir, duration=first_duration,
                          elapsed_offset=completed_seconds, resume=completed_seconds > 0)
    provenance = {
        **run,
        "subject": dict(run["subject"]),
        "command_template": command,
        "repository": str(ROOT),
        "shared_benchmark_directory": str(subject_dir),
        "shared_inputs": shared_input_manifest(subject_dir),
        "cpu_id": cpu_id,
        "started_unix": int(time.time()),
    }
    atomic_json(run_dir / "provenance.json", provenance)
    write_run_metadata(run, run_dir, command, mfuzz)
    atomic_json(status_path, {"status": "running", "started_unix": provenance["started_unix"]})
    return progress, completed_seconds


def run_one(run: dict[str, Any], output: Path, mfuzz: Path, force: bool,
            recover_foreign_lock: bool, cpu_id: int | None = None) -> str:
    run_dir = run_directory(output, run)
    status_path = run_dir / "status.json"
    if status_path.is_file() and not force:
        status = load_json(status_path).get("status")
        if status == "complete":
            errors = validate_completed_artifacts(run, run_dir)
            if errors:
                raise RuntimeError(
                    f"completed campaign is missing revision artifacts: {'; '.join(errors)}; "
                    "use a new results directory or --force after archiving the old run"
                )
            return "skipped"
    run_dir.mkdir(parents=True, exist_ok=True)
    subject_dir = benchmark_directory(run)
    if run_dir.resolve().is_relative_to(subject_dir):
        raise RuntimeError("runtime output directory must not be inside the shared benchmark directory")
    lock_path = run_dir / ".lock"
    acquire_lock(lock_path, recover_foreign=recover_foreign_lock)
    runtime_lock_fd: int | None = None
    completed_process: subprocess.Popen[bytes] | None = None
    completed_seconds = 0
    progress_path = run_dir / "progress.json"
    try:
        runtime_lock_fd, _ = acquire_runtime_lock(output, subject_dir)
        progress, completed_seconds = prepare_campaign(
            run, run_dir, subject_dir, status_path, mfuzz, force, cpu_id
        )
    except KeyboardInterrupt:
        _STOP_REQUESTED.set()
        if completed_process is not None and completed_process.poll() is None:
            try:
                os.killpg(completed_process.pid, signal.SIGINT)
                completed_process.wait(timeout=30)
            except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                try:
                    os.killpg(completed_process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        atomic_json(status_path, {
            "status": "interrupted",
            "returncode": completed_process.returncode if completed_process is not None else 130,
            "completed_seconds": completed_seconds, "finished_unix": int(time.time()),
        })
        release_runtime_lock(runtime_lock_fd)
        lock_path.unlink(missing_ok=True)
        return "interrupted"
    except Exception as exc:
        atomic_json(status_path, {
            "status": "failed", "returncode": 2, "completed_seconds": completed_seconds,
            "finished_unix": int(time.time()), "error": f"{type(exc).__name__}: {exc}",
        })
        release_runtime_lock(runtime_lock_fd)
        lock_path.unlink(missing_ok=True)
        return "failed"
    try:
        while completed_seconds < run["duration_seconds"]:
            segment_number = len(progress["completed_segments"]) + 1
            remaining_seconds = run["duration_seconds"] - completed_seconds
            segment_duration = (remaining_seconds if run.get("continuous_campaign")
                                else min(run["segment_seconds"], remaining_seconds))
            command = command_for(run, mfuzz, run_dir, duration=segment_duration,
                                  elapsed_offset=completed_seconds, resume=completed_seconds > 0)
            launch_command = (["taskset", "--cpu-list", str(cpu_id), *command]
                              if cpu_id is not None else command)
            segment_record = {
                "segment": segment_number, "elapsed_offset": completed_seconds,
                "duration_seconds": segment_duration, "command": launch_command,
                "started_unix": int(time.time()),
            }
            atomic_json(run_dir / "current_segment.json", segment_record)
            environment = local_temp_environment()
            environment["GRAPHDISSECT_RUN_DIR"] = str(run_dir.resolve())
            environment["GRAPHDISSECT_ELAPSED_OFFSET"] = str(completed_seconds)
            environment["PATH"] = str(ROOT / "honggfuzz") + os.pathsep + environment.get("PATH", "")
            completed_process = subprocess.Popen(
                launch_command, cwd=ROOT, env=environment, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, bufsize=0, start_new_session=True,
            )
            output_threads = [
                threading.Thread(target=capture_tail, args=(completed_process.stdout, run_dir / "stdout.log"), daemon=True),
                threading.Thread(target=capture_tail, args=(completed_process.stderr, run_dir / "stderr.log"), daemon=True),
            ]
            for output_thread in output_threads:
                output_thread.start()
            try:
                with _ACTIVE_PIDS_LOCK:
                    _ACTIVE_PIDS.add(completed_process.pid)
                try:
                    returncode = wait_and_sample(
                        completed_process, run, run_dir, subject_dir, completed_seconds
                    )
                except KeyboardInterrupt:
                    try:
                        os.killpg(completed_process.pid, signal.SIGINT)
                    except (ProcessLookupError, PermissionError):
                        pass
                    completed_process.wait()
                    raise
                except Exception:
                    # The capture threads cannot finish while the child keeps
                    # its stdout/stderr pipes open, so stop it before joining
                    # them in the enclosing finally block.
                    try:
                        os.killpg(completed_process.pid, signal.SIGINT)
                        completed_process.wait(timeout=30)
                    except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                        try:
                            os.killpg(completed_process.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass
                        try:
                            completed_process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            pass
                    raise
                finally:
                    with _ACTIVE_PIDS_LOCK:
                        _ACTIVE_PIDS.discard(completed_process.pid)
                completed = subprocess.CompletedProcess(launch_command, returncode)
            finally:
                for output_thread in output_threads:
                    output_thread.join()
            segment_record["returncode"] = completed.returncode
            segment_record["finished_unix"] = int(time.time())
            if _STOP_REQUESTED.is_set():
                final = {"status": "interrupted", "returncode": completed.returncode,
                         "completed_seconds": completed_seconds, "finished_unix": int(time.time())}
                atomic_json(status_path, final)
                return "interrupted"
            if completed.returncode != 0:
                atomic_json(run_dir / "last_failed_segment.json", segment_record)
                final = {"status": "failed", "returncode": completed.returncode,
                         "completed_seconds": completed_seconds, "finished_unix": int(time.time())}
                atomic_json(status_path, final)
                return "failed"
            completed_seconds += segment_duration
            if not append_coverage(run_dir, subject_dir, completed_seconds):
                raise RuntimeError(f"unable to capture final checkpoint {completed_seconds}")
            progress["completed_seconds"] = completed_seconds
            progress["completed_segments"].append(segment_record)
            atomic_json(progress_path, progress)
            (run_dir / "current_segment.json").unlink(missing_ok=True)
        copy_runtime_artifacts(subject_dir, run_dir)
        write_artifact_manifest(run_dir)
        artifact_errors = validate_completed_artifacts(run, run_dir)
        if artifact_errors:
            final = {"status": "failed", "returncode": 2,
                     "completed_seconds": completed_seconds, "finished_unix": int(time.time()),
                     "artifact_errors": artifact_errors}
            atomic_json(status_path, final)
            return "failed"
        final = {"status": "complete", "returncode": 0, "completed_seconds": completed_seconds,
                 "finished_unix": int(time.time())}
        atomic_json(status_path, final)
        return final["status"]
    except KeyboardInterrupt:
        _STOP_REQUESTED.set()
        if completed_process is not None and completed_process.poll() is None:
            try:
                os.killpg(completed_process.pid, signal.SIGINT)
                completed_process.wait(timeout=30)
            except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                try:
                    os.killpg(completed_process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        atomic_json(status_path, {
            "status": "interrupted",
            "returncode": completed_process.returncode if completed_process is not None else 130,
            "completed_seconds": completed_seconds, "finished_unix": int(time.time()),
        })
        return "interrupted"
    except Exception as exc:
        # Sampling/validation failures used to leave MFuzz (and its separately
        # sessioned honggfuzz child) alive while status.json remained
        # "running". Stop the owning MFuzz process cleanly and persist a state
        # the supervisor can retry.
        if completed_process is not None and completed_process.poll() is None:
            try:
                os.killpg(completed_process.pid, signal.SIGINT)
                completed_process.wait(timeout=30)
            except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                try:
                    os.killpg(completed_process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    completed_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        failure = {
            "status": "failed",
            "returncode": completed_process.returncode if completed_process is not None else 2,
            "completed_seconds": completed_seconds,
            "finished_unix": int(time.time()),
            "error": f"{type(exc).__name__}: {exc}",
        }
        atomic_json(status_path, failure)
        return "failed"
    finally:
        release_runtime_lock(runtime_lock_fd)
        lock_path.unlink(missing_ok=True)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("action", choices=("plan", "validate", "run"))
    result.add_argument("--subjects", type=Path, default=DEFAULT_SUBJECTS)
    result.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    result.add_argument("--experiments", nargs="+")
    result.add_argument("--output", type=Path, default=DEFAULT_RESULTS)
    result.add_argument("--mfuzz", type=Path, default=ROOT / "mfuzz" / "build" / "mfuzz")
    result.add_argument("--run-id", help="run exactly one expanded campaign")
    result.add_argument("--force", action="store_true")
    result.add_argument("--recover-foreign-lock", action="store_true",
                        help="reclaim a lock from another host after independently verifying its job is dead")
    return result


def main() -> int:
    args = parser().parse_args()
    subjects = load_json(args.subjects)
    matrix = load_json(args.matrix)
    experiment_names = args.experiments or matrix.get("execution_order", list(matrix["experiments"]))
    lock_errors = protocol_lock_errors(matrix)
    if lock_errors:
        for error in lock_errors:
            print(f"protocol lock: {error}", file=sys.stderr)
        return 2
    unknown = sorted(set(experiment_names) - set(matrix["experiments"]))
    if unknown:
        raise SystemExit(f"unknown experiments: {', '.join(unknown)}")
    runs = expand(subjects, matrix, experiment_names)
    if args.run_id:
        runs = [run for run in runs if run["run_id"] == args.run_id]
        if not runs:
            raise SystemExit(f"unknown run id: {args.run_id}")
    plan_path = write_plan(runs, args.output, args.mfuzz)
    failures = [(run["run_id"], validate_run(run, args.mfuzz, args.action != "plan")) for run in runs]
    failures = [(run_id, errors) for run_id, errors in failures if errors]
    if args.action in {"plan", "validate"}:
        print(f"planned {len(runs)} campaigns in {plan_path}")
        if failures:
            for run_id, errors in failures:
                print(f"{run_id}: {'; '.join(errors)}", file=sys.stderr)
            label = "planning warnings" if args.action == "plan" else "validation failed"
            print(f"{label} for {len(failures)} campaigns", file=sys.stderr)
            return 0 if args.action == "plan" else 2
        if args.action == "validate":
            contract_errors = validate_mfuzz_contract(args.mfuzz)
            if contract_errors:
                for error in contract_errors:
                    print(error, file=sys.stderr)
                return 2
        print("validation passed")
        return 0
    if failures:
        for run_id, errors in failures:
            print(f"{run_id}: {'; '.join(errors)}", file=sys.stderr)
        return 2
    contract_errors = validate_mfuzz_contract(args.mfuzz)
    if contract_errors:
        for error in contract_errors:
            print(error, file=sys.stderr)
        return 2
    counts: dict[str, int] = {}
    for run in runs:
        status = run_one(run, args.output, args.mfuzz, args.force, args.recover_foreign_lock)
        counts[status] = counts.get(status, 0) + 1
        print(f"{run['run_id']}: {status}")
    print(json.dumps(counts, sort_keys=True))
    return 0 if not counts.get("failed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
