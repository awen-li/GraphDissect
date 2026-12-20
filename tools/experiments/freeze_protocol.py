#!/usr/bin/env python3
"""Create or verify the content-addressed TOSEM experiment protocol lock."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOCK = ROOT / "experiments" / "protocol-lock.json"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def registered_files() -> list[Path]:
    paths: set[Path] = set()
    for pattern in (
        "experiments/*.json", "experiments/*.txt", "experiments/README.md",
        "tools/experiments/*.py", "tools/experiments/tests/*.py",
        "mfuzz/CMakeLists.txt", "mfuzz/include/*.h", "mfuzz/src/*.cpp",
        "honggfuzz/Makefile", "honggfuzz/*.c", "honggfuzz/*.h",
        "honggfuzz/libhfcommon/*.c", "honggfuzz/libhfuzz/*.c",
        "graphdissect/gdriver/gdriver/*.py", "benchmarks/__scripts__/*.sh",
    ):
        paths.update(path for path in ROOT.glob(pattern) if path.is_file() and path != DEFAULT_LOCK)
    subjects = json.loads((ROOT / "experiments" / "subjects.json").read_text())["subjects"]
    for subject in subjects:
        directory = ROOT / subject["path"]
        for name in (
            subject["executable"], "cmdspec.yaml", "callgraph_final.dot", "marked_callgraph.dot",
            "faddr_id.map", "drivers/driver_list.json",
        ):
            path = directory / name
            if path.is_file():
                paths.add(path)
        paths.update(path for path in (directory / "drivers").glob("*/*.json") if path.is_file())
        build = directory.parent / "build.sh"
        if build.is_file():
            paths.add(build)
        baseline = ROOT / "benchmarks" / "baseline" / subject["benchmark"] / subject["executable"]
        for name in (subject["executable"], "cmdspec.yaml", "callgraph_final.dot", "marked_callgraph.dot",
                     "faddr_id.map", "drivers/driver_list.json"):
            path = baseline / name
            if path.is_file():
                paths.add(path)
        paths.update(path for path in (baseline / "drivers").glob("*/*.json") if path.is_file())
    for binary in (ROOT / "mfuzz" / "build" / "mfuzz", ROOT / "honggfuzz" / "honggfuzz"):
        if binary.is_file():
            paths.add(binary)
    revision = ROOT / "GraphDissect-paper" / "sections" / "Revision" / "Revision_Plan.tex"
    if revision.is_file():
        paths.add(revision)
    sensitivity = ROOT / "experiment-inputs" / "sensitivity-r2-targeted"
    if sensitivity.is_dir():
        for path in sensitivity.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(sensitivity)
            if (path.name in {"manifest.json", "variant_manifest.json", "driver_list.json"} or
                    path.suffix == ".json" or "corpora" in relative.parts):
                paths.add(path)
    return sorted(paths)


def environment() -> dict[str, Any]:
    packages = {}
    analysis_python = ROOT / ".analysis-venv" / "bin" / "python"
    if analysis_python.is_file():
        command = [str(analysis_python), "-c", (
            "import json,importlib.metadata as m; "
            "print(json.dumps({n:m.version(n) for n in "
            "['networkx','numpy','scipy','scikit-learn','python-igraph','leidenalg']}))"
        )]
        packages = json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)
    return {
        "python": sys.version, "platform": platform.platform(), "machine": platform.machine(),
        "analysis_python": str(analysis_python) if analysis_python.is_file() else None,
        "analysis_packages": packages,
    }


def build_lock() -> dict[str, Any]:
    files = []
    for path in registered_files():
        files.append({
            "path": str(path.relative_to(ROOT)), "size_bytes": path.stat().st_size,
            "sha256": digest(path), "executable": os.access(path, os.X_OK),
        })
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
            capture_output=True, text=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        revision = ""
    return {
        "schema_version": 1, "protocol_id": "tosem-r2-targeted-review",
        "repository_head_at_freeze": revision, "files": files, "environment": environment(),
    }


def verify(lock_path: Path) -> list[str]:
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    errors = []
    for entry in lock["files"]:
        path = ROOT / entry["path"]
        if not path.is_file():
            errors.append(f"missing {entry['path']}")
        elif path.stat().st_size != int(entry["size_bytes"]):
            errors.append(f"size changed: {entry['path']}")
        elif digest(path) != entry["sha256"]:
            errors.append(f"content changed: {entry['path']}")
        elif bool(os.access(path, os.X_OK)) != bool(entry["executable"]):
            errors.append(f"executable bit changed: {entry['path']}")
    current = {str(path.relative_to(ROOT)) for path in registered_files()}
    locked = {entry["path"] for entry in lock["files"]}
    for path in sorted(current - locked):
        errors.append(f"new registered protocol file: {path}")
    expected_environment = lock.get("environment", {})
    observed_environment = environment()
    if expected_environment.get("analysis_packages") != observed_environment.get("analysis_packages"):
        errors.append("analysis package versions differ from the protocol lock")
    if expected_environment.get("analysis_python") != observed_environment.get("analysis_python"):
        errors.append("analysis interpreter differs from the protocol lock")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "verify"))
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.action == "freeze":
        if args.lock.exists() and not args.force:
            raise SystemExit(f"refusing to replace protocol lock without --force: {args.lock}")
        value = build_lock()
        args.lock.parent.mkdir(parents=True, exist_ok=True)
        args.lock.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"froze {len(value['files'])} files in {args.lock}")
        return 0
    if not args.lock.is_file():
        raise SystemExit(f"protocol lock does not exist: {args.lock}")
    errors = verify(args.lock)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 2
    print(f"verified {len(load_json(args.lock)['files'])} protocol files")
    return 0


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
