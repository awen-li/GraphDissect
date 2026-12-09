#!/usr/bin/env python3
"""Run preregistered backbone and community robustness analyses per trial."""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from pathlib import Path
import re
import statistics
from typing import Any, Iterable

import networkx as nx
from scipy.stats import spearmanr
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score


ROOT = Path(__file__).resolve().parents[2]
SVF_NODE = re.compile(r"^\s*(Node0x[0-9A-Fa-f]+).*?\\\{fun: (.*?):\d+:\d+\\\}")
SVF_EDGE = re.compile(r"^\s*(Node0x[0-9A-Fa-f]+)(?::s\d+)? -> (Node0x[0-9A-Fa-f]+)\[color=([^\]]+)\]")
MARKED_NODE = re.compile(r'^\s*("[^"]+"|[^\s\[]+)\s+\[.*?HitNum=(\d+)')
MARKED_EDGE = re.compile(r'^\s*("[^"]+"|[^\s]+) -> ("[^"]+"|[^\s\[]+)\[.*?HitNum=(\d+)')


def clean_name(value: str) -> str:
    return value.strip().strip('"')


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def parse_marked(path: Path) -> tuple[nx.DiGraph, set[str], set[tuple[str, str]]]:
    graph = nx.DiGraph()
    covered = set()
    dynamic_edges = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        edge = MARKED_EDGE.match(line)
        if edge:
            source, target, hits = clean_name(edge.group(1)), clean_name(edge.group(2)), int(edge.group(3))
            mask_match = re.search(r"mask=([01]+)", line)
            graph.add_edge(source, target, hit_count=hits, mask=mask_match.group(1) if mask_match else "0")
            if hits > 0:
                dynamic_edges.add((source, target))
                covered.update((source, target))
            continue
        node = MARKED_NODE.match(line)
        if node and " -> " not in line:
            name, hits = clean_name(node.group(1)), int(node.group(2))
            mask_match = re.search(r"mask=([01]+)", line)
            graph.add_node(name, hit_count=hits, mask=mask_match.group(1) if mask_match else "0")
            if hits > 0:
                covered.add(name)
    return graph, covered, dynamic_edges


def parse_svf(path: Path) -> tuple[set[str], set[tuple[str, str]], set[tuple[str, str]]]:
    aliases: dict[str, str] = {}
    raw_edges = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        node = SVF_NODE.match(line)
        if node:
            aliases[node.group(1)] = node.group(2)
        edge = SVF_EDGE.match(line)
        if edge:
            raw_edges.append(edge.groups())
    all_edges = set()
    direct_edges = set()
    for source, target, color in raw_edges:
        if source not in aliases or target not in aliases or aliases[source] == aliases[target]:
            continue
        pair = (aliases[source], aliases[target])
        all_edges.add(pair)
        if color.strip() == "black":
            direct_edges.add(pair)
    return set(aliases.values()), all_edges, direct_edges


def entry_pruned(graph: nx.DiGraph) -> tuple[nx.DiGraph, str]:
    roots = [name for name in graph if name == "main" or name.endswith("Main")]
    method = "named_entry"
    if not roots:
        roots = [name for name, degree in graph.in_degree() if degree == 0]
        method = "zero_indegree_fallback"
    reachable = set(roots)
    for root in roots:
        reachable.update(nx.descendants(graph, root))
    return graph.subgraph(reachable).copy(), method


def graph_variants(marked_path: Path, static_path: Path) -> tuple[dict[str, nx.DiGraph], set[str], dict[str, Any]]:
    marked, covered, dynamic_edges = parse_marked(marked_path)
    _, _, direct_edges = parse_svf(static_path)
    full = marked.copy()
    pruned, entry_method = entry_pruned(full)
    direct = nx.DiGraph()
    direct.add_nodes_from(full.nodes)
    direct.add_edges_from(edge for edge in direct_edges if edge[0] in full and edge[1] in full)
    dynamic = nx.DiGraph()
    dynamic.add_nodes_from(node for node in covered if node in full)
    dynamic.add_edges_from(dynamic_edges)
    return {
        "static_full": full, "entry_reachable": pruned,
        "direct_only": direct, "dynamic_union": dynamic,
    }, covered, {"entry_root_method": entry_method, "direct_edge_color": "black"}


def partition(graph: nx.Graph, algorithm: str, resolution: float, seed: int) -> list[set[str]]:
    if graph.number_of_nodes() == 0:
        return []
    if graph.number_of_edges() == 0:
        return [{str(node)} for node in graph.nodes]
    if algorithm == "louvain":
        return [set(group) for group in nx.community.louvain_communities(
            graph, resolution=resolution, seed=seed
        )]
    if algorithm == "label_propagation":
        return [set(group) for group in nx.community.asyn_lpa_communities(graph, seed=seed)]
    if algorithm == "greedy_modularity":
        return [set(group) for group in nx.community.greedy_modularity_communities(
            graph, resolution=resolution
        )]
    if algorithm == "leiden":
        try:
            import igraph as ig
            import leidenalg
        except ImportError as exc:
            raise RuntimeError(
                "Leiden was preregistered but python-igraph/leidenalg is unavailable; "
                "install experiments/requirements-analysis.txt before release"
            ) from exc
        nodes = list(graph.nodes)
        index = {node: position for position, node in enumerate(nodes)}
        igraph = ig.Graph(n=len(nodes), edges=[(index[u], index[v]) for u, v in graph.edges])
        result = leidenalg.find_partition(
            igraph, leidenalg.RBConfigurationVertexPartition,
            resolution_parameter=resolution, seed=seed,
        )
        return [{nodes[position] for position in group} for group in result]
    raise ValueError(f"unsupported community algorithm: {algorithm}")


def region_metrics(graph: nx.DiGraph, covered: set[str], regions: list[set[str]]) -> dict[str, Any]:
    coverages = [len(region & covered) / len(region) for region in regions if region]
    if not coverages:
        coverages = [0.0]
    zero = sum(value == 0 for value in coverages) / len(coverages)
    low = sum(value <= 0.2 for value in coverages) / len(coverages)
    weak = sum(value <= 0.5 for value in coverages) / len(coverages)
    if low >= 0.5:
        category = "backbone_dominated"
    elif weak >= 0.5 or low >= 0.2:
        category = "substantial_residual_tail"
    else:
        category = "localized_residual_pockets"
    return {
        "backbone_nodes": graph.number_of_nodes(), "backbone_edges": graph.number_of_edges(),
        "covered_nodes": len(set(graph) & covered), "region_count": len(regions),
        "median_region_coverage": statistics.median(coverages),
        "mean_region_coverage": sum(coverages) / len(coverages),
        "frac_rc_eq_0": zero, "frac_rc_le_0_2": low, "frac_rc_le_0_5": weak,
        "category_assignment": category,
    }


def completed_runs(results: Path) -> Iterable[tuple[Path, dict[str, Any]]]:
    for status_path in sorted(results.glob("runs/*/*/*/*/trial-*/status.json")):
        if load_json(status_path).get("status") != "complete":
            continue
        run_dir = status_path.parent
        provenance = run_dir / "provenance.json"
        graph = run_dir / "final_marked_callgraph.dot"
        if provenance.is_file() and graph.is_file():
            yield run_dir, load_json(provenance)


def labels(nodes: list[str], regions: list[set[str]]) -> list[int]:
    membership = {node: group for group, region in enumerate(regions) for node in region}
    return [membership.get(node, -1) for node in nodes]


def mask_ids(mask: str) -> set[int]:
    return {index for index, bit in enumerate(reversed(mask), start=1) if bit == "1"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--analysis", type=Path, default=ROOT / "experiments" / "analysis.json")
    parser.add_argument("--subjects", type=Path)
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--algorithms", nargs="+")
    args = parser.parse_args()
    config = load_json(args.analysis)
    output = args.output or args.results / "analysis" / "graph_sensitivity"
    algorithms = args.algorithms or config["community_sensitivity"]["algorithms"]
    resolutions = [float(value) for value in config["community_sensitivity"]["resolutions"]]
    seeds = [int(value) for value in config["community_sensitivity"]["random_seeds"]]
    allowed_run_ids = None
    selected_experiments = None
    if args.subjects or args.matrix:
        if not (args.subjects and args.matrix):
            raise SystemExit("--subjects and --matrix must be supplied together")
        from run_campaigns import expand
        subjects = load_json(args.subjects)
        matrix = load_json(args.matrix)
        selected_experiments = matrix.get("graph_analysis_experiments", list(matrix["experiments"]))
        allowed_run_ids = {run["run_id"] for run in expand(subjects, matrix, selected_experiments)}

    backbone_rows = []
    community_rows = []
    driver_rows = []
    overlap_rows = []
    for run_dir, provenance in completed_runs(args.results):
        if allowed_run_ids is not None and provenance["run_id"] not in allowed_run_ids:
            continue
        source = Path(provenance["shared_benchmark_directory"])
        static_path = source / "callgraph_final.dot"
        variants, covered, notes = graph_variants(run_dir / "final_marked_callgraph.dot", static_path)
        identity = {
            "run_id": provenance["run_id"], "experiment": provenance["experiment"],
            "benchmark": provenance["subject"]["benchmark"],
            "executable": provenance["subject"]["executable"],
            "condition": provenance["condition"]["name"], "trial": provenance["trial"],
        }
        for variant_name, graph in variants.items():
            regions = partition(graph.to_undirected(), "louvain", 1.0, seeds[0])
            backbone_rows.append(identity | {"backbone": variant_name, **region_metrics(graph, covered, regions), **notes})

        full_graph = variants["static_full"]
        all_driver_ids = sorted({
            driver_id for _, attributes in full_graph.nodes(data=True)
            for driver_id in mask_ids(str(attributes.get("mask", "0")))
        })
        driver_nodes: dict[int, set[str]] = {}
        for driver_id in all_driver_ids:
            nodes = {node for node, attributes in full_graph.nodes(data=True)
                     if driver_id in mask_ids(str(attributes.get("mask", "0")))}
            edges = {(source, target) for source, target, attributes in full_graph.edges(data=True)
                     if driver_id in mask_ids(str(attributes.get("mask", "0")))}
            driver_nodes[driver_id] = nodes
            subgraph = nx.DiGraph()
            subgraph.add_nodes_from(nodes)
            subgraph.add_edges_from(edge for edge in edges if edge[0] in nodes and edge[1] in nodes)
            weak = list(nx.weakly_connected_components(subgraph)) if nodes else []
            communities = partition(subgraph.to_undirected(), "louvain", 1.0, seeds[0])
            modularity = (nx.community.modularity(subgraph.to_undirected(), communities)
                          if subgraph.number_of_edges() and communities else 0.0)
            private = sum(
                mask_ids(str(attributes.get("mask", "0"))) == {driver_id}
                for _, attributes in full_graph.nodes(data=True)
            )
            driver_rows.append(identity | {
                "driver_id": driver_id, "covered_nodes": len(nodes), "covered_edges": len(edges),
                "private_nodes": private, "private_node_fraction": private / len(nodes) if nodes else 0.0,
                "wcc_count": len(weak), "lcc_ratio": max(map(len, weak)) / len(nodes) if weak else 0.0,
                "modularity": modularity, "community_count": len(communities),
            })
        for left, right in itertools.combinations(all_driver_ids, 2):
            union = driver_nodes[left] | driver_nodes[right]
            overlap_rows.append(identity | {
                "driver_a": left, "driver_b": right,
                "intersection_nodes": len(driver_nodes[left] & driver_nodes[right]),
                "union_nodes": len(union),
                "node_iou": len(driver_nodes[left] & driver_nodes[right]) / len(union) if union else 0.0,
            })

        graph = variants["static_full"]
        undirected = graph.to_undirected()
        reference = partition(undirected, "louvain", 1.0, seeds[0])
        ordered_nodes = sorted(graph.nodes)
        reference_labels = labels(ordered_nodes, reference)
        for algorithm in algorithms:
            for resolution in resolutions:
                for seed in seeds:
                    regions = partition(undirected, algorithm, resolution, seed)
                    assigned = labels(ordered_nodes, regions)
                    metrics = region_metrics(graph, covered, regions)
                    modularity = (nx.community.modularity(undirected, regions, resolution=resolution)
                                  if undirected.number_of_edges() and regions else 0.0)
                    community_rows.append(identity | {
                        "algorithm": algorithm, "resolution": resolution, "random_seed": seed,
                        "modularity": modularity, "community_count": len(regions),
                        "adjusted_rand_index_vs_reference": adjusted_rand_score(reference_labels, assigned),
                        "normalized_mutual_information_vs_reference": normalized_mutual_info_score(reference_labels, assigned),
                        **{key: metrics[key] for key in (
                            "frac_rc_eq_0", "frac_rc_le_0_2", "frac_rc_le_0_5", "category_assignment"
                        )},
                    })

    if not backbone_rows:
        raise SystemExit("no completed campaign graphs found")
    backbone_fields = list(backbone_rows[0])
    community_fields = list(community_rows[0]) if community_rows else []
    write_csv(output / "backbone_metrics.csv", backbone_rows, backbone_fields)
    write_csv(output / "community_metrics.csv", community_rows, community_fields)
    write_csv(output / "structural_driver_metrics.csv", driver_rows,
              list(driver_rows[0]) if driver_rows else ["run_id"])
    write_csv(output / "structural_overlap_metrics.csv", overlap_rows,
              list(overlap_rows[0]) if overlap_rows else ["run_id"])
    category_rows = []
    by_run: dict[str, list[dict[str, Any]]] = {}
    for row in backbone_rows:
        by_run.setdefault(str(row["run_id"]), []).append(row)
    for run_id, rows in sorted(by_run.items()):
        reference = next(row for row in rows if row["backbone"] == "static_full")
        for row in rows:
            category_rows.append({
                "run_id": run_id, "experiment": row["experiment"],
                "benchmark": row["benchmark"], "executable": row["executable"],
                "condition": row["condition"], "trial": row["trial"],
                "backbone": row["backbone"],
                "static_full_category": reference["category_assignment"],
                "variant_category": row["category_assignment"],
                "category_stable": row["category_assignment"] == reference["category_assignment"],
            })
    write_csv(output / "backbone_category_stability.csv", category_rows, list(category_rows[0]))

    ranks = []
    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for row in backbone_rows:
        groups.setdefault((row["experiment"], row["condition"], int(row["trial"])), []).append(row)
    for key, rows in sorted(groups.items()):
        full = {f"{r['benchmark']}/{r['executable']}": float(r["mean_region_coverage"])
                for r in rows if r["backbone"] == "static_full"}
        for variant in config["backbone_sensitivity"]["variants"]:
            name = variant["name"]
            observed = {f"{r['benchmark']}/{r['executable']}": float(r["mean_region_coverage"])
                        for r in rows if r["backbone"] == name}
            common = sorted(set(full) & set(observed))
            coefficient = float(spearmanr(
                [full[item] for item in common], [observed[item] for item in common]
            ).statistic) if len(common) >= 2 else math.nan
            ranks.append({
                "experiment": key[0], "condition": key[1], "trial": key[2],
                "backbone": name, "n_executables": len(common), "spearman_rho": coefficient,
            })
    write_csv(output / "backbone_rank_correlations.csv", ranks, list(ranks[0]))
    manifest = {
        "analysis_config": str(args.analysis.resolve()), "completed_runs": len({row["run_id"] for row in backbone_rows}),
        "algorithms": algorithms, "outputs": sorted(path.name for path in output.glob("*.csv")),
        "semantics": {
            "dynamic_union": "call-graph edges with recorded HitNum > 0; observation-bounded, not ground truth",
            "direct_only": "SVF call-graph edges marked color=black; red uncertain/indirect targets removed",
            "entry_reachable": "descendants of validated main-like entry; zero-indegree fallback is recorded",
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
