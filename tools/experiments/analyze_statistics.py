#!/usr/bin/env python3
"""Produce run-level uncertainty, paired tests, growth, allocation, and queue tables."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import random
import statistics
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
METRICS = ("cg_nodes", "cfg_edges")


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def percentile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def bootstrap_ci(values: list[float], seed: int, iterations: int = 10000) -> tuple[float, float]:
    generator = random.Random(seed)
    medians = [statistics.median(generator.choices(values, k=len(values))) for _ in range(iterations)]
    return percentile(medians, 0.025), percentile(medians, 0.975)


def exact_sign_flip_pvalue(differences: list[float], seed: int, max_exact: int = 20,
                           permutations: int = 100000) -> tuple[float, str, int]:
    values = [value for value in differences if value != 0]
    if not values:
        return 1.0, "all_zero", 1
    observed = abs(sum(values) / len(values))
    if len(values) <= max_exact:
        extreme = 0
        total = 2 ** len(values)
        for bits in range(total):
            statistic = abs(sum(value if bits & (1 << index) else -value
                                for index, value in enumerate(values)) / len(values))
            extreme += statistic >= observed - 1e-12
        return extreme / total, "exact_sign_flip", total
    generator = random.Random(seed)
    extreme = 1
    for _ in range(permutations):
        statistic = abs(sum(value if generator.getrandbits(1) else -value for value in values) / len(values))
        extreme += statistic >= observed - 1e-12
    return extreme / (permutations + 1), "monte_carlo_sign_flip", permutations


def holm(rows: list[dict[str, Any]], family_fields: tuple[str, ...]) -> None:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(row[field] for field in family_fields), []).append(row)
    for group in groups.values():
        ordered = sorted(group, key=lambda row: float(row["p_value_raw"]))
        running = 0.0
        count = len(ordered)
        for index, row in enumerate(ordered):
            adjusted = min(1.0, (count - index) * float(row["p_value_raw"]))
            running = max(running, adjusted)
            row["p_value_holm"] = running


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--matrix", type=Path, default=ROOT / "experiments" / "experiments.json")
    parser.add_argument("--subjects", type=Path, default=ROOT / "experiments" / "subjects.json")
    parser.add_argument("--eligibility", type=Path, default=ROOT / "experiments" / "sensitivity-eligibility.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    matrix = load(args.matrix)
    from run_campaigns import expand
    allowed_run_ids = {run["run_id"] for run in expand(load(args.subjects), matrix, matrix["experiments"])}
    eligibility = load(args.eligibility)
    compatibility = {
        (item["benchmark"], item["executable"]): "format_homogeneous" if item["eligible"] else "format_heterogeneous"
        for item in eligibility["subjects"]
    }
    output = args.output or args.results / "analysis" / "statistics"
    coverage_rows = []
    interval_rows = []
    allocation_rows = []
    queue_rows = []
    sensitivity_by_run: dict[str, dict[str, Any]] = {}
    for status_path in sorted(args.results.glob("runs/*/*/*/*/trial-*/status.json")):
        if load(status_path).get("status") != "complete":
            continue
        run_dir = status_path.parent
        provenance = load(run_dir / "provenance.json")
        if provenance["run_id"] not in allowed_run_ids:
            continue
        experiment = provenance["experiment"]
        if experiment not in matrix["experiments"]:
            continue
        identity = {
            "run_id": provenance["run_id"], "experiment": experiment,
            "benchmark": provenance["subject"]["benchmark"], "executable": provenance["subject"]["executable"],
            "condition": provenance["condition"]["name"], "trial": provenance["trial"],
        }
        sensitivity_by_run[provenance["run_id"]] = provenance["condition"].get("sensitivity", {})
        observed = {int(row["elapsed_seconds"]): row for row in csv_rows(run_dir / "coverage.csv")}
        checkpoints = [int(value) for value in matrix["experiments"][experiment].get(
            "analysis_checkpoints_seconds", sorted(observed)
        )]
        previous = {metric: 0 for metric in METRICS}
        prior_checkpoint = 0
        for checkpoint in checkpoints:
            if checkpoint not in observed:
                raise ValueError(f"{run_dir}: missing registered checkpoint {checkpoint}")
            row = observed[checkpoint]
            for metric in METRICS:
                value = int(row[metric])
                coverage_rows.append(identity | {"checkpoint_seconds": checkpoint, "metric": metric, "value": value})
                interval_rows.append(identity | {
                    "interval_start_seconds": prior_checkpoint, "interval_end_seconds": checkpoint,
                    "metric": metric, "new_coverage": value - previous[metric],
                })
                previous[metric] = value
            prior_checkpoint = checkpoint

        windows_path = run_dir / "driver_windows.csv"
        if windows_path.is_file():
            by_driver: dict[str, dict[str, int]] = {}
            for row in csv_rows(windows_path):
                values = by_driver.setdefault(row["driver_id"], {"allocation": 0, "cg": 0, "cfg": 0, "windows": 0})
                values["allocation"] += int(row["allocation_seconds"])
                values["cg"] += int(row["new_cg_nodes"])
                values["cfg"] += int(row["new_cfg_edges"])
                values["windows"] += 1
            for driver_id, values in sorted(by_driver.items(), key=lambda item: int(item[0])):
                allocation_rows.append(identity | {
                    "driver_id": driver_id, "allocation_seconds": values["allocation"],
                    "allocation_fraction": values["allocation"] / int(provenance["duration_seconds"]),
                    "windows": values["windows"], "new_cg_nodes": values["cg"], "new_cfg_edges": values["cfg"],
                })

        seed_path = run_dir / "seed_provenance.csv"
        if seed_path.is_file():
            rows = csv_rows(seed_path)
            executions = sum(int(row["executions"]) for row in rows)
            cross = sum(int(row["executions"]) for row in rows if row.get("cross_driver", "0") in {"1", "true", "True"})
            queue_rows.append(identity | {
                "format_group": compatibility.get((identity["benchmark"], identity["executable"]), "unclassified"),
                "executions": executions, "cross_driver_executions": cross,
                "cross_driver_fraction": cross / executions if executions else 0.0,
            })

    if not coverage_rows:
        raise SystemExit("no completed registered runs found")
    write(output / "run_level_coverage.csv", coverage_rows, list(coverage_rows[0]))
    write(output / "interval_growth.csv", interval_rows, list(interval_rows[0]))
    write(output / "driver_allocations.csv", allocation_rows, list(allocation_rows[0]) if allocation_rows else ["run_id"])
    write(output / "seed_sharing.csv", queue_rows, list(queue_rows[0]) if queue_rows else ["run_id"])

    grouped: dict[tuple[Any, ...], list[float]] = {}
    for row in coverage_rows:
        key = tuple(row[field] for field in (
            "experiment", "benchmark", "executable", "condition", "checkpoint_seconds", "metric"
        ))
        grouped.setdefault(key, []).append(float(row["value"]))
    variance_rows = []
    for key, values in sorted(grouped.items()):
        variance_rows.append(dict(zip((
            "experiment", "benchmark", "executable", "condition", "checkpoint_seconds", "metric"
        ), key)) | {
            "n_trials": len(values), "median": statistics.median(values),
            "minimum": min(values), "maximum": max(values),
            "sample_variance": statistics.variance(values) if len(values) > 1 else 0.0,
            "sample_stddev": statistics.stdev(values) if len(values) > 1 else 0.0,
        })
    write(output / "run_level_variance.csv", variance_rows, list(variance_rows[0]))

    trial_groups: dict[tuple[Any, ...], list[float]] = {}
    for row in coverage_rows:
        key = tuple(row[field] for field in (
            "experiment", "benchmark", "executable", "condition", "checkpoint_seconds", "metric"
        ))
        trial_groups.setdefault(key, []).append(float(row["value"]))
    executable_values = {key: statistics.median(values) for key, values in trial_groups.items()}
    inference = []
    for comparison in matrix.get("comparisons", []):
        reference = comparison["reference"]
        candidate = comparison["candidate"]
        for checkpoint in comparison["checkpoints_seconds"]:
            for metric in METRICS:
                differences = []
                for key_a, value_a in executable_values.items():
                    if (key_a[0] != reference["experiment"] or key_a[3] != reference["condition"] or
                            key_a[4] != checkpoint or key_a[5] != metric):
                        continue
                    key_b = (candidate["experiment"], key_a[1], key_a[2], candidate["condition"], checkpoint, metric)
                    if key_b in executable_values:
                        differences.append(executable_values[key_b] - value_a)
                if not differences:
                    continue
                low, high = bootstrap_ci(differences, 20260416 + len(inference))
                p_value, method, permutations = exact_sign_flip_pvalue(
                    differences, 20260416 + len(inference)
                )
                nonzero = [value for value in differences if value != 0]
                inference.append({
                    "comparison": comparison["name"],
                    "reference": f"{reference['experiment']}/{reference['condition']}",
                    "candidate": f"{candidate['experiment']}/{candidate['condition']}",
                    "checkpoint_seconds": checkpoint, "metric": metric,
                    "n_executables": len(differences),
                    "median_candidate_minus_reference": statistics.median(differences),
                    "bootstrap_ci_low": low, "bootstrap_ci_high": high,
                    "paired_sign_effect": ((sum(value > 0 for value in nonzero) - sum(value < 0 for value in nonzero)) / len(nonzero)
                                           if nonzero else 0.0),
                    "p_value_raw": p_value, "test_method": method, "permutations": permutations,
                })
    holm(inference, ("checkpoint_seconds", "metric"))
    write(output / "paired_inference.csv", inference, list(inference[0]) if inference else ["comparison"])

    seed_groups: dict[tuple[Any, ...], list[float]] = {}
    portfolio_groups: dict[tuple[Any, ...], list[float]] = {}
    for row in coverage_rows:
        sensitivity = sensitivity_by_run.get(str(row["run_id"]), {})
        common = (row["benchmark"], row["executable"], row["checkpoint_seconds"], row["metric"])
        if sensitivity.get("study") == "driver_seed":
            key = common[:2] + (int(sensitivity["driver_id"]), int(sensitivity["corpus_size"])) + common[2:]
            seed_groups.setdefault(key, []).append(float(row["value"]))
        elif sensitivity.get("study") == "driver_portfolio":
            key = common[:2] + (int(sensitivity["portfolio_size"]),) + common[2:]
            portfolio_groups.setdefault(key, []).append(float(row["value"]))

    seed_cells = []
    cell_means: dict[tuple[Any, ...], float] = {}
    for index, (key, values) in enumerate(sorted(seed_groups.items())):
        low, high = bootstrap_ci(values, 20260416 + index)
        benchmark, executable, driver_id, corpus_size, checkpoint, metric = key
        cell_means[key] = statistics.fmean(values)
        seed_cells.append({
            "benchmark": benchmark, "executable": executable, "driver_id": driver_id,
            "corpus_size": corpus_size, "checkpoint_seconds": checkpoint, "metric": metric,
            "n_trials": len(values), "median": statistics.median(values),
            "mean": statistics.fmean(values), "minimum": min(values), "maximum": max(values),
            "bootstrap_ci_low": low, "bootstrap_ci_high": high,
        })
    write(output / "driver_seed_cells.csv", seed_cells,
          list(seed_cells[0]) if seed_cells else ["benchmark"])

    factor_rows = []
    interaction_rows = []
    contexts: dict[tuple[Any, ...], dict[tuple[int, int], float]] = {}
    for key, value in cell_means.items():
        benchmark, executable, driver_id, corpus_size, checkpoint, metric = key
        contexts.setdefault((benchmark, executable, checkpoint, metric), {})[(driver_id, corpus_size)] = value
    for (benchmark, executable, checkpoint, metric), cells in sorted(contexts.items()):
        grand = statistics.fmean(cells.values())
        drivers = sorted({key[0] for key in cells})
        sizes = sorted({key[1] for key in cells})
        driver_means = {driver: statistics.fmean(value for (item, _), value in cells.items() if item == driver)
                        for driver in drivers}
        size_means = {size: statistics.fmean(value for (_, item), value in cells.items() if item == size)
                      for size in sizes}
        for driver, value in driver_means.items():
            factor_rows.append({
                "benchmark": benchmark, "executable": executable, "checkpoint_seconds": checkpoint,
                "metric": metric, "factor": "driver_id", "level": driver,
                "marginal_mean": value, "difference_from_grand_mean": value - grand,
            })
        for size, value in size_means.items():
            factor_rows.append({
                "benchmark": benchmark, "executable": executable, "checkpoint_seconds": checkpoint,
                "metric": metric, "factor": "corpus_size", "level": size,
                "marginal_mean": value, "difference_from_grand_mean": value - grand,
            })
        for (driver, size), value in sorted(cells.items()):
            interaction_rows.append({
                "benchmark": benchmark, "executable": executable, "checkpoint_seconds": checkpoint,
                "metric": metric, "driver_id": driver, "corpus_size": size,
                "cell_mean": value,
                "additive_expected_mean": driver_means[driver] + size_means[size] - grand,
                "interaction_residual": value - driver_means[driver] - size_means[size] + grand,
            })
    write(output / "driver_seed_factor_effects.csv", factor_rows,
          list(factor_rows[0]) if factor_rows else ["benchmark"])
    write(output / "driver_seed_interactions.csv", interaction_rows,
          list(interaction_rows[0]) if interaction_rows else ["benchmark"])

    portfolio_rows = []
    portfolio_contexts: dict[tuple[Any, ...], list[tuple[int, list[float]]]] = {}
    for key, values in sorted(portfolio_groups.items()):
        benchmark, executable, size, checkpoint, metric = key
        portfolio_contexts.setdefault((benchmark, executable, checkpoint, metric), []).append((size, values))
    portfolio_index = 0
    for (benchmark, executable, checkpoint, metric), levels in sorted(portfolio_contexts.items()):
        previous_size = None
        previous_median = None
        for size, values in sorted(levels):
            low, high = bootstrap_ci(values, 20260416 + portfolio_index)
            portfolio_index += 1
            median = statistics.median(values)
            delta = "" if previous_median is None else median - previous_median
            relative = "" if previous_median in (None, 0) else (median - previous_median) / previous_median
            portfolio_rows.append({
                "benchmark": benchmark, "executable": executable, "portfolio_size": size,
                "checkpoint_seconds": checkpoint, "metric": metric, "n_trials": len(values),
                "median": median, "minimum": min(values), "maximum": max(values),
                "bootstrap_ci_low": low, "bootstrap_ci_high": high,
                "previous_portfolio_size": "" if previous_size is None else previous_size,
                "marginal_median_gain": delta, "relative_marginal_gain": relative,
            })
            previous_size, previous_median = size, median
    write(output / "driver_portfolio_effects.csv", portfolio_rows,
          list(portfolio_rows[0]) if portfolio_rows else ["benchmark"])

    queue_summary = []
    queue_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in queue_rows:
        queue_groups.setdefault((str(row["condition"]), str(row["format_group"])), []).append(row)
    for (condition, format_group), rows in sorted(queue_groups.items()):
        total = sum(int(row["executions"]) for row in rows)
        cross = sum(int(row["cross_driver_executions"]) for row in rows)
        queue_summary.append({
            "condition": condition, "format_group": format_group, "runs": len(rows),
            "executions": total, "cross_driver_executions": cross,
            "cross_driver_fraction": cross / total if total else 0.0,
        })
    write(output / "seed_sharing_summary.csv", queue_summary,
          list(queue_summary[0]) if queue_summary else ["condition"])
    manifest = {
        "statistical_unit": "executable", "trial_aggregation": "median within executable before cross-executable inference",
        "test": "two-sided paired sign-flip test on mean paired difference",
        "multiplicity": "Holm correction across registered comparisons within each checkpoint/metric family",
        "bootstrap_iterations": 10000, "completed_runs": len({row["run_id"] for row in coverage_rows}),
        "sensitivity_scope": "descriptive effects on three outcome-independently selected subjects; no universal inference",
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
