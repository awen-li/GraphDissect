#!/usr/bin/env python3
"""Materialize immutable driver/corpus variants and their campaign matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
MUTABLE_NAMES = {
    "driver_runtimes", "fuzz", "final_marked_callgraph.dot", "honggfuzz_profiling.txt",
    "mfuzz_drv_switch_cost.log", "mfuzz_f_coverage.log", "HONGGFUZZ.REPORT.TXT",
}


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative_or_absolute(path: Path) -> str:
    path = path.resolve()
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def catalog(subject_dir: Path) -> dict[int, tuple[str, dict[str, Any], Path]]:
    result = {}
    listing = load(subject_dir / "drivers" / "driver_list.json")
    for item in listing["drivers"]:
        raw_id, name = next(iter(item.items()))
        profile_path = subject_dir / "drivers" / name / f"{name}.json"
        profile = load(profile_path)
        seed_dir = subject_dir / "drivers" / name / str(profile["seed_dir"])
        result[int(raw_id)] = (name, profile, seed_dir.resolve())
    return result


def unique_corpus(entries: list[Path], destination: Path) -> list[dict[str, Any]]:
    by_hash: dict[str, Path] = {}
    for directory in entries:
        for path in sorted(directory.iterdir()):
            if path.is_file():
                by_hash.setdefault(sha256(path), path.resolve())
    destination.mkdir(parents=True)
    manifest = []
    for index, (digest, source) in enumerate(sorted(by_hash.items()), start=1):
        target = destination / f"{index:05d}_{digest[:12]}_{source.name}"
        shutil.copy2(source, target)
        manifest.append({"source": str(source), "path": str(target), "sha256": digest})
    return manifest


def sample_corpora(shared: list[dict[str, Any]], root: Path, sizes: list[int],
                   replicates: int, base_seed: int, subject_key: str) -> list[dict[str, Any]]:
    samples = []
    ordered_sizes = sorted(set(sizes))
    for size in ordered_sizes:
        if size < 1 or size > len(shared):
            raise ValueError(f"{subject_key}: corpus size {size} outside 1..{len(shared)}")
    for replicate in range(1, replicates + 1):
        seed_material = f"{base_seed}\0{subject_key}\0nested-corpus\0{replicate}".encode()
        seed = int.from_bytes(hashlib.sha256(seed_material).digest()[:4], "big")
        ordered = list(shared)
        random.Random(seed).shuffle(ordered)
        for size in ordered_sizes:
            chosen = sorted(ordered[:size], key=lambda item: item["sha256"])
            directory = root / f"n{size}" / f"r{replicate:02d}"
            directory.mkdir(parents=True)
            for index, item in enumerate(chosen, start=1):
                source = Path(item["source"])
                shutil.copy2(source, directory / f"{index:05d}_{item['sha256'][:12]}_{source.name}")
            samples.append({
                "size": size, "replicate": replicate, "random_seed": seed,
                "directory": directory, "sha256": [item["sha256"] for item in chosen],
            })
    return samples


def create_variant(subject_dir: Path, destination: Path, selected: list[int],
                   seeds: dict[int, Path], metadata: dict[str, Any]) -> dict[str, Any]:
    if destination.exists():
        raise FileExistsError(f"refusing to replace sensitivity variant: {destination}")
    destination.mkdir(parents=True)
    entries = catalog(subject_dir)

    # Exact tool inputs are symlinked read-only; mutable runtime outputs are local.
    for name in (
        subject_dir.name, "cmdspec.yaml", "callgraph.dot", "callgraph_final.dot",
        "marked_callgraph.dot", "faddr_id.map", "conf", "rules", "seeds", "workdir",
    ):
        source = subject_dir / name
        if source.exists() and name not in MUTABLE_NAMES:
            os.symlink(source.resolve(), destination / name, target_is_directory=source.is_dir())
    (destination / "out").mkdir(exist_ok=True)
    drivers = destination / "drivers"
    drivers.mkdir()
    driver_list = []
    input_files = []
    for driver_id in selected:
        if driver_id not in entries:
            raise ValueError(f"{subject_dir}: unknown driver {driver_id}")
        name, profile, _ = entries[driver_id]
        driver_dir = drivers / name
        driver_dir.mkdir()
        profile_path = driver_dir / f"{name}.json"
        profile_path.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        source_driver = subject_dir / "drivers" / name / str(profile["driver"])
        os.symlink(source_driver.resolve(), driver_dir / str(profile["driver"]))
        os.symlink(seeds[driver_id].resolve(), driver_dir / str(profile["seed_dir"]), target_is_directory=True)
        driver_list.append({str(driver_id): name})
        input_files.append({
            "driver_id": driver_id, "profile_sha256": sha256(profile_path),
            "seed_directory": str(seeds[driver_id].resolve()),
        })
    (drivers / "driver_list.json").write_text(json.dumps({
        "number": len(driver_list), "drivers": driver_list,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    variant = {
        **metadata, "source_benchmark": str(subject_dir.resolve()),
        "benchmark_path": relative_or_absolute(destination), "driver_ids": selected,
        "inputs": input_files,
    }
    (destination / "variant_manifest.json").write_text(
        json.dumps(variant, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return variant


def condition(name: str, key: str, variant: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name, "subjects": [key], "benchmark_path": variant["benchmark_path"],
        "driver_count": len(variant["driver_ids"]), "schedule": "fixed_round_robin",
        "queue": "shared", "sensitivity": {
            field: value for field, value in variant.items()
            if field not in {"inputs", "source_benchmark", "benchmark_path"}
        },
    }


def nested_portfolios(ids: list[int], sizes: list[int], replicates: int,
                      base_seed: int, key: str) -> list[dict[str, Any]]:
    rows = []
    ordered_sizes = sorted(set(sizes))
    for size in ordered_sizes:
        if size < 1 or size > len(ids):
            raise ValueError(f"{key}: portfolio size {size} outside 1..{len(ids)}")
    for replicate in range(1, replicates + 1):
        material = f"{base_seed}\0{key}\0nested-portfolio\0{replicate}".encode()
        seed = int.from_bytes(hashlib.sha256(material).digest()[:4], "big")
        ordered = list(ids)
        random.Random(seed).shuffle(ordered)
        for size in ordered_sizes:
            rows.append({
                "size": size, "replicate": replicate, "random_seed": seed,
                "driver_ids": sorted(ordered[:size]),
            })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eligibility", type=Path, default=ROOT / "experiments" / "sensitivity-eligibility.json")
    parser.add_argument("--subjects", type=Path, default=ROOT / "experiments" / "subjects.json")
    parser.add_argument("--output", type=Path, default=ROOT / "experiment-inputs" / "sensitivity-r2-targeted")
    parser.add_argument("--matrix", type=Path, default=ROOT / "experiments" / "experiments.json")
    parser.add_argument("--replicates", type=int, default=1)
    parser.add_argument("--duration-seconds", type=int, default=86400)
    args = parser.parse_args()
    if args.replicates < 1 or args.duration_seconds < 1:
        raise SystemExit("replicates and duration must be positive")
    if args.output.exists():
        raise SystemExit(f"refusing to modify immutable sensitivity inputs: {args.output}")

    eligibility = load(args.eligibility)
    subjects = load(args.subjects)["subjects"]
    subject_index = {(s["benchmark"], s["executable"]): s for s in subjects}
    args.output.mkdir(parents=True)
    driver_seed_conditions = []
    portfolio_conditions = []
    generated = []
    for registered in eligibility["subjects"]:
        identity = (registered["benchmark"], registered["executable"])
        if identity not in subject_index:
            raise ValueError(f"eligibility subject is not registered: {identity}")
        subject = subject_index[identity]
        key = f"{identity[0]}/{identity[1]}"
        slug = f"{identity[0]}__{identity[1]}"
        source = (ROOT / subject["path"]).resolve()
        entries = catalog(source)
        all_ids = sorted(entries)
        subject_root = args.output / slug

        if not registered.get("selected", False):
            generated.append({"subject": key, "selected": False})
            continue

        if registered["eligible"]:
            compatible = [int(value) for value in registered["compatible_driver_ids"]]
            shared_manifest = unique_corpus(
                [entries[driver_id][2] for driver_id in compatible], subject_root / "corpora" / "shared"
            )
            samples = sample_corpora(
                shared_manifest, subject_root / "corpora" / "sampled",
                registered["corpus_sizes"], args.replicates,
                int(eligibility["base_seed"]), key,
            )
            for driver_id in compatible:
                for sample in samples:
                    label = f"n{sample['size']}_r{sample['replicate']:02d}"
                    variant = create_variant(
                        source, subject_root / "variants" / f"d{driver_id}__{label}", [driver_id],
                        {driver_id: sample["directory"]},
                        {"study": "driver_seed", "driver_id": driver_id, "corpus": "resampled",
                         "corpus_size": sample["size"], "corpus_replicate": sample["replicate"],
                         "corpus_random_seed": sample["random_seed"]},
                    )
                    driver_seed_conditions.append(condition(f"d{driver_id}_{label}", key, variant))

        for portfolio in nested_portfolios(
            all_ids, registered["portfolio_sizes"], args.replicates,
            int(eligibility["base_seed"]), key,
        ):
            label = f"k{portfolio['size']}_r{portfolio['replicate']:02d}"
            selected = portfolio["driver_ids"]
            variant = create_variant(
                source, subject_root / "variants" / f"portfolio__{label}", selected,
                {driver_id: entries[driver_id][2] for driver_id in selected},
                {"study": "driver_portfolio", "portfolio_size": portfolio["size"],
                 "portfolio_replicate": portfolio["replicate"],
                 "portfolio_random_seed": portfolio["random_seed"]},
            )
            portfolio_conditions.append(condition(label, key, variant))
        generated.append({"subject": key, "selected": True,
                          "eligible_driver_seed": registered["eligible"]})

    checkpoint_seconds = min(3600, args.duration_seconds)
    analysis_checkpoints = ([21600, 43200, 64800, 86400]
                            if args.duration_seconds == 86400 else [args.duration_seconds])
    matrix = load(args.matrix)
    matrix["schema_version"] = max(3, int(matrix.get("schema_version", 1)))
    matrix["protocol_id"] = "tosem-r2-targeted-review"
    matrix["experiments"]["driver_seed"] = {
        "duration_seconds": args.duration_seconds, "checkpoint_seconds": checkpoint_seconds,
        "analysis_checkpoints_seconds": analysis_checkpoints,
        "conditions": driver_seed_conditions,
    }
    matrix["experiments"]["driver_portfolio"] = {
        "duration_seconds": args.duration_seconds, "checkpoint_seconds": checkpoint_seconds,
        "analysis_checkpoints_seconds": analysis_checkpoints,
        "conditions": portfolio_conditions,
    }
    args.matrix.parent.mkdir(parents=True, exist_ok=True)
    args.matrix.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {
        "eligibility": str(args.eligibility.resolve()), "subjects": str(args.subjects.resolve()),
        "matrix": str(args.matrix.resolve()), "driver_seed_conditions": len(driver_seed_conditions),
        "portfolio_conditions": len(portfolio_conditions), "subjects_generated": generated,
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(args.output / "manifest.json")
    print(args.matrix)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
