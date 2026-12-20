#!/usr/bin/env python3
"""Deterministically replay campaign crashes and deduplicate root causes."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Any


FRAME = re.compile(r"#\d+\s+(?:0x[0-9a-fA-F]+\s+)?(?:in\s+)?([^\s(]+)")
HEX = re.compile(r"0x[0-9a-fA-F]+")
NUMBER = re.compile(r"\b\d+\b")


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def diagnostic_signature(returncode: int, output: str) -> tuple[str, str]:
    sanitizer = ""
    lowered = output.lower()
    for name in ("addresssanitizer", "undefinedbehaviorsanitizer", "memorysanitizer", "threadsanitizer"):
        if name in lowered:
            sanitizer = name
            break
    frames = FRAME.findall(output)
    if frames:
        detail = "|".join(frames[:8])
    else:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        detail = lines[0] if lines else f"returncode={returncode}"
        detail = NUMBER.sub("N", HEX.sub("HEX", detail))[:500]
    signal_name = f"signal:{-returncode}" if returncode < 0 else f"exit:{returncode}"
    return sanitizer, f"{signal_name}|{sanitizer}|{detail}"


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_rows(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--subjects", type=Path)
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    if args.repeats < 2 or args.timeout <= 0:
        raise SystemExit("--repeats must be at least 2 and --timeout must be positive")
    output = args.output or args.results / "analysis" / "crashes"
    allowed_run_ids = None
    if args.subjects or args.matrix:
        if not (args.subjects and args.matrix):
            raise SystemExit("--subjects and --matrix must be supplied together")
        from run_campaigns import expand
        subjects = load(args.subjects)
        matrix = load(args.matrix)
        allowed_run_ids = {run["run_id"] for run in expand(subjects, matrix, matrix["experiments"])}
    replay_rows = []
    for crash_csv in sorted(args.results.glob("runs/*/*/*/*/trial-*/crashes.csv")):
        run_dir = crash_csv.parent
        status = run_dir / "status.json"
        if not status.is_file() or load(status).get("status") != "complete":
            continue
        provenance = load(run_dir / "provenance.json")
        if allowed_run_ids is not None and provenance["run_id"] not in allowed_run_ids:
            continue
        commands = load(run_dir / "resolved_driver_commands.json")["drivers"]
        versions = load(run_dir / "tool_versions.json") if (run_dir / "tool_versions.json").is_file() else {}
        affected_version = str(versions.get("repository_head", ""))
        by_driver = {str(item["driver_id"]): item["argv"] for item in commands}
        for crash in read_rows(crash_csv):
            driver_id = crash.get("driver_id", "")
            if driver_id not in by_driver:
                if len(commands) == 1:
                    driver_id = str(commands[0]["driver_id"])
                else:
                    replay_rows.append({
                        "run_id": provenance["run_id"], "benchmark": provenance["subject"]["benchmark"],
                        "executable": provenance["subject"]["executable"], "condition": provenance["condition"]["name"],
                        "trial": provenance["trial"], "filename": crash["filename"], "driver_id": "",
                        "time_to_first_discovery_seconds": crash.get("time_to_first_discovery_seconds", ""),
                        "replay_status": "unattributed", "reproductions": 0, "attempts": 0,
                        "root_cause_hash": "", "root_cause_signature": "", "sanitizer": "",
                        "affected_version": affected_version,
                    })
                    continue
            crash_path = run_dir / "artifacts" / "crashes" / crash["filename"]
            argv = [str(crash_path) if token == "___FILE___" else token for token in by_driver[driver_id]]
            outcomes = []
            for _ in range(args.repeats):
                try:
                    completed = subprocess.run(
                        argv, cwd=provenance["shared_benchmark_directory"], capture_output=True,
                        text=True, errors="replace", timeout=args.timeout, check=False,
                    )
                    combined = completed.stderr + "\n" + completed.stdout
                    sanitizer, signature = diagnostic_signature(completed.returncode, combined)
                    reproduced = completed.returncode < 0 or bool(sanitizer)
                    outcomes.append((reproduced, False, sanitizer, signature))
                except subprocess.TimeoutExpired as exc:
                    text = ((exc.stderr or "") if isinstance(exc.stderr, str) else "")
                    outcomes.append((False, True, "", diagnostic_signature(124, text)[1]))
            failures = [item for item in outcomes if item[0]]
            timeouts = [item for item in outcomes if item[1]]
            signatures = {item[3] for item in failures}
            if len(failures) == args.repeats and len(signatures) == 1:
                replay_status = "deterministic"
            elif len(timeouts) == args.repeats:
                replay_status = "deterministic_timeout"
            elif failures:
                replay_status = "flaky"
            else:
                replay_status = "not_reproduced"
            signature = sorted(signatures)[0] if len(signatures) == 1 else ""
            replay_rows.append({
                "run_id": provenance["run_id"], "benchmark": provenance["subject"]["benchmark"],
                "executable": provenance["subject"]["executable"], "condition": provenance["condition"]["name"],
                "trial": provenance["trial"], "filename": crash["filename"], "driver_id": driver_id,
                "time_to_first_discovery_seconds": crash.get("time_to_first_discovery_seconds", ""),
                "replay_status": replay_status, "reproductions": len(failures), "attempts": args.repeats,
                "root_cause_hash": hashlib.sha256(signature.encode()).hexdigest() if signature else "",
                "root_cause_signature": signature, "sanitizer": failures[0][2] if failures else "",
                "affected_version": affected_version,
            })
    replay_fields = [
        "run_id", "benchmark", "executable", "condition", "trial", "filename", "driver_id",
        "time_to_first_discovery_seconds", "replay_status", "reproductions", "attempts",
        "root_cause_hash", "root_cause_signature", "sanitizer", "affected_version",
    ]
    write_rows(output / "crash_replays.csv", replay_rows, replay_fields)
    deterministic = [row for row in replay_rows if row["replay_status"] == "deterministic"]
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in deterministic:
        grouped.setdefault((row["benchmark"], row["executable"], row["root_cause_hash"]), []).append(row)
    bugs = []
    for bug_id, (key, rows) in enumerate(sorted(grouped.items()), start=1):
        bugs.append({
            "bug_id": f"GD-{bug_id:04d}", "benchmark": key[0], "executable": key[1],
            "root_cause_hash": key[2], "root_cause_signature": rows[0]["root_cause_signature"],
            "sanitizer": rows[0]["sanitizer"], "unique_crashes": len(rows),
            "affected_version": ";".join(sorted({str(row["affected_version"]) for row in rows if row["affected_version"]})),
            "reproducing_trials": len({row["trial"] for row in rows}),
            "discovering_policies": ";".join(sorted({row["condition"] for row in rows})),
            "discovering_drivers": ";".join(sorted({str(row["driver_id"]) for row in rows})),
            "time_to_first_discovery_seconds": min(
                int(row["time_to_first_discovery_seconds"]) for row in rows
                if str(row["time_to_first_discovery_seconds"]).isdigit()
            ) if any(str(row["time_to_first_discovery_seconds"]).isdigit() for row in rows) else "",
            "known_status": "unreviewed", "manual_root_cause_status": "pending",
            "disclosure_status": "unreviewed",
        })
    bug_fields = [
        "bug_id", "benchmark", "executable", "root_cause_hash", "root_cause_signature",
        "sanitizer", "affected_version", "unique_crashes", "reproducing_trials", "discovering_policies",
        "discovering_drivers", "time_to_first_discovery_seconds", "known_status", "disclosure_status",
        "manual_root_cause_status",
    ]
    write_rows(output / "deduplicated_bugs.csv", bugs, bug_fields)
    manifest = {
        "repeats": args.repeats, "timeout_seconds": args.timeout,
        "crashes": len(replay_rows), "deterministic_crashes": len(deterministic),
        "deduplicated_bugs": len(bugs),
        "counting_rule": "only deterministic replays with identical normalized diagnostic signatures are counted",
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
