#!/usr/bin/env python3
"""Offline sensitivity on the 24 completed MFuzz graphs; does not run fuzzers."""
import concurrent.futures
import csv
import hashlib
import json
import os
from pathlib import Path
import statistics as st
import sys

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / 'GraphDissect-paper'
OUT = ROOT / 'reviewer2-artifact'
sys.path.insert(0, str(ROOT / 'tools/experiments'))
import analyze_graph_sensitivity as parser
import networkx as nx
from sklearn.metrics import adjusted_rand_score

SEEDS = list(range(20260416, 20260421))
RESOLUTIONS = [0.5, 1.0, 1.5, 2.0]


def partition(graph, algorithm='louvain', resolution=1.0, seed=20260416):
    if not graph.number_of_edges():
        return [{n} for n in graph]
    if algorithm == 'label_propagation':
        return list(nx.community.asyn_lpa_communities(graph, weight=None, seed=seed))
    return nx.community.louvain_communities(graph, weight=None, resolution=resolution, seed=seed)


def metrics(graph, covered, groups):
    result = parser.region_metrics(graph, covered, groups)
    result['covered_fraction'] = len(set(graph) & covered) / len(graph) if graph else 0
    return result


def labels(nodes, groups):
    membership = {node: i for i, group in enumerate(groups) for node in group}
    assert set(membership) == set(nodes)
    return [membership[n] for n in nodes]


def one_subject(subject):
    exe = subject['executable']
    runs = ROOT / 'experiment-results-r2/runs/temporal' / subject['benchmark'] / exe / 'mfuzz'
    trials, fingerprints = [], []
    for trial in [1, 2, 3]:
        directory = runs / f'trial-{trial:02d}'
        assert json.loads((directory / 'status.json').read_text())['status'] == 'complete'
        path = directory / 'final_marked_callgraph.dot'
        graph, covered, observed = parser.parse_marked(path)
        graph.remove_edges_from(list(nx.selfloop_edges(graph)))
        observed = {e for e in observed if e[0] != e[1]}
        trials.append((graph, covered, observed))
        fingerprints.append(dict(path=str(path.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    full = trials[0][0]
    assert 'main' in full
    assert all(set(g)==set(full) and set(g.edges)==set(full.edges) for g, _, _ in trials)
    static = ROOT / subject['path'] / 'callgraph_final.dot'
    _, _, direct_edges = parser.parse_svf(static)
    fingerprints.append(dict(path=str(static.relative_to(ROOT)), sha256=hashlib.sha256(static.read_bytes()).hexdigest()))
    reachable = {'main'} | nx.descendants(full, 'main')
    direct = nx.DiGraph()
    direct.add_nodes_from(full)
    direct.add_edges_from(e for e in full.edges if e in direct_edges)
    undirected = full.to_undirected()
    reference = partition(undirected)
    ordered = sorted(full)
    reference_labels = labels(ordered, reference)
    backbone, community = [], []
    for name, graph in [('static_full', full), ('main_reachable', full.subgraph(reachable).copy()), ('direct_only', direct)]:
        groups = reference if name == 'static_full' else partition(graph.to_undirected())
        for trial, (_, covered, _) in enumerate(trials, 1):
            backbone.append(dict(executable=exe, trial=trial, variant=name,
                covered_nodes_omitted=len(covered-set(graph)), **metrics(graph, covered, groups)))
    for trial, (_, covered, observed) in enumerate(trials, 1):
        dynamic = nx.DiGraph()
        dynamic.add_nodes_from(covered)
        dynamic.add_edges_from(observed)
        groups = partition(dynamic.to_undirected())
        backbone.append(dict(executable=exe, trial=trial, variant='observed_union',
            covered_nodes_omitted=0, **metrics(dynamic, covered, groups)))
    for algorithm in ['louvain', 'label_propagation']:
        resolutions = RESOLUTIONS if algorithm == 'louvain' else [1.0]
        for resolution in resolutions:
            for seed in SEEDS:
                groups = reference if (algorithm,resolution,seed)==('louvain',1.0,SEEDS[0]) else partition(undirected, algorithm, resolution, seed)
                ari = adjusted_rand_score(reference_labels, labels(ordered, groups))
                q = nx.community.modularity(undirected, groups, weight=None, resolution=resolution)
                for trial, (_, covered, _) in enumerate(trials, 1):
                    community.append(dict(executable=exe, trial=trial, algorithm=algorithm,
                        resolution=resolution, seed=seed, modularity=q,
                        adjusted_rand_index=ari, **metrics(full, covered, groups)))
    value = dict(backbone=backbone, community=community, sources=fingerprints)
    (OUT / ('graphs_' + exe + '.json')).write_text(json.dumps(value, indent=2) + '\n')
    return exe


def write(name, rows):
    with (OUT / name).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    subjects = json.loads((ROOT / 'experiments/subjects.json').read_text())['subjects']
    # Separate executables are independent offline jobs. No target invocations.
    with concurrent.futures.ProcessPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(one_subject, s) for s in subjects]
        for future in concurrent.futures.as_completed(futures):
            print('Completed offline graph analysis:', future.result(), flush=True)
    values = [json.loads((OUT / ('graphs_' + s['executable'] + '.json')).read_text()) for s in subjects]
    for key in ['backbone', 'community', 'sources']:
        write('graph_' + key + '.csv', [row for value in values for row in value[key]])
    manifest = dict(networkx=nx.__version__, seeds=SEEDS, resolutions=RESOLUTIONS,
        algorithms=['louvain', 'label_propagation'], completed_graphs=24,
        partition_direction='undirected projection; topology edges unweighted; self-loops removed',
        reference='Whole-backbone Louvain, resolution 1, seed 20260416; offline validation, not reproduction of original region partitioning.',
        limits=['Main-reachable is a static diagnostic and may omit callbacks or initialization.',
                'Direct-only intersects the marked backbone with SVF black edges; preserves isolated nodes.',
                'Observed-union coverage is 100% by construction; not proof that cold static regions are infeasible.',
                'Label propagation has no resolution parameter. Leiden was not run.',
                'Partition settings are sensitivity choices, not independent fuzzing replicates.'],
        generator_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (OUT / 'graph_audit.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('Graph sensitivity complete.', flush=True)


if __name__ == '__main__':
    main()
