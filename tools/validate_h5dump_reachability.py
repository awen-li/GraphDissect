#!/usr/bin/env python3
"""Validate retained h5dump reachability results without executing a target."""
from collections import Counter, defaultdict, deque
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

import networkx as nx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/experiments'))
import analyze_graph_sensitivity as production


def rows(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def marked(path):
    """Independent line parser; reject unrecognized HitNum-bearing records."""
    nodes, edges = {}, {}
    for line in path.read_text().splitlines():
        if 'HitNum=' not in line:
            continue
        prefix, attributes = line.split('[', 1)
        hits = int(re.search(r'HitNum=(\d+)', attributes)[1])
        parts = [part.strip().strip('"') for part in prefix.split('->')]
        if len(parts) == 1:
            assert parts[0] not in nodes
            nodes[parts[0]] = hits
        else:
            assert len(parts) == 2 and tuple(parts) not in edges
            edges[tuple(parts)] = hits
    assert all(u in nodes and v in nodes for u, v in edges)
    return nodes, {e: h for e, h in edges.items() if e[0] != e[1]}


def static(path):
    aliases, pending = {}, []
    for line in path.read_text().splitlines():
        if '\\{fun: ' in line:
            alias = line.strip().split()[0]
            name = line.split('\\{fun: ', 1)[1].split(':', 1)[0]
            assert alias not in aliases
            aliases[alias] = name
        elif ' -> ' in line:
            left, right = line.split(' -> ', 1)
            pending.append((left.strip().split(':')[0], right.split('[')[0].strip()))
    assert all(u in aliases and v in aliases for u, v in pending)
    return set(aliases.values()), {(aliases[u], aliases[v]) for u, v in pending if aliases[u] != aliases[v]}


def reachable(nodes, edges):
    assert 'main' in nodes
    adjacency = defaultdict(set)
    for u, v in edges:
        adjacency[u].add(v)
    visited, queue = {'main'}, deque(['main'])
    while queue:
        for node in adjacency[queue.popleft()]:
            if node not in visited:
                visited.add(node)
                queue.append(node)
    return visited


def write_csv(path, records):
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def main():
    out = ROOT / 'reviewer2-artifact/h5dump-validation'
    fingerprints = {r['path']: r['sha256'] for r in rows(ROOT / 'reviewer2-artifact/graph_sources.csv')}
    checked = {}

    def verify(path):
        relative = str(path.relative_to(ROOT))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == fingerprints[relative], relative
        checked[relative] = digest

    sp = ROOT / 'benchmarks/hdf5/h5dump/callgraph_final.dot'
    verify(sp)
    sn, se = static(sp)
    pn, pe, _ = production.parse_svf(sp)
    assert sn == pn and se == pe
    sr = reachable(sn, se)
    reference = {(int(r['trial']), r['variant']): r for r in
                 rows(ROOT / 'reviewer2-artifact/graph_backbone.csv') if r['executable'] == 'h5dump'}
    summary, omissions, partitions, topology = [], [], {}, None
    for trial in (1, 2, 3):
        directory = ROOT / f'experiment-results-r2/runs/temporal/hdf5/h5dump/mfuzz/trial-{trial:02d}'
        assert json.loads((directory / 'status.json').read_text())['status'] == 'complete'
        path = directory / 'final_marked_callgraph.dot'
        verify(path)
        nodes, edges = marked(path)
        covered = {n for n, hits in nodes.items() if hits > 0}
        graph, pc, _ = production.parse_marked(path)
        graph.remove_edges_from(list(nx.selfloop_edges(graph)))
        assert set(graph) == set(nodes) and set(graph.edges) == set(edges) and covered == pc
        assert set(edges) == {(u, v) for u, v in se if u in nodes and v in nodes}
        reach = reachable(nodes, edges)
        assert reach == {'main'} | nx.descendants(graph, 'main')
        assert covered - reach == covered - sr
        endpoint = [r for r in rows(directory / 'coverage.csv') if int(r['elapsed_seconds']) == 259200]
        assert len(endpoint) == 1 and len(covered) == int(endpoint[0]['cg_nodes'])
        if topology is None:
            topology = (set(nodes), set(edges))
        assert topology == (set(nodes), set(edges))
        for name, view in [('static_full', graph), ('main_reachable', graph.subgraph(reach).copy())]:
            if name not in partitions:
                partitions[name] = nx.community.louvain_communities(view.to_undirected(),
                    weight=None, resolution=1.0, seed=20260416)
            groups = partitions[name]
            zero = [group for group in groups if not group & covered]
            assert set().union(*groups) == set(view) and sum(map(len, groups)) == len(view)
            actual = dict(backbone_nodes=len(view), backbone_edges=view.number_of_edges(),
                covered_nodes=len(set(view) & covered), region_count=len(groups),
                covered_nodes_omitted=len(covered - set(view)),
                frac_rc_eq_0=len(zero)/len(groups), covered_fraction=len(set(view) & covered)/len(view))
            for field, value in actual.items():
                assert abs(value - float(reference[trial, name][field])) < 1e-12, (trial, name, field)
            summary.append(dict(trial=trial, variant=name, **actual, zero_regions=len(zero),
                zero_singletons=sum(len(g) == 1 for g in zero),
                zero_region_nodes=sum(map(len, zero)),
                singleton_regions=sum(len(g) == 1 for g in groups),
                uncovered_nodes=len(view)-actual['covered_nodes']))
        for node in sorted(covered - reach):
            omissions.append(dict(trial=trial, function=node, node_hits=nodes[node],
                static_in_degree=sum(v == node for u, v in se),
                marked_in_degree=graph.in_degree(node), raw_static_reachable=node in sr))
    source_evidence = []
    for filename, needle in [('H5VLnative.c', 'H5VL__native_file_open,'),
                              ('H5VLcallback.c', '(cls->file_cls.open)(name'),
                              ('H5FDsec2.c', 'H5FD__sec2_read,'),
                              ('H5FDint.c', '(file->cls->read)(file, type, dxpl_id, addr +')]:
        path = ROOT / 'benchmarks/hdf5/hdf5/src' / filename
        matches = [dict(line=i, text=line.strip()) for i, line in enumerate(path.read_text().splitlines(), 1)
                   if needle in line]
        assert matches
        source_evidence.append(dict(path=str(path.relative_to(ROOT)),
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(), matches=matches,
            scope='Current local source corroborates callback registration/dispatch; not a historical source-lock claim'))
    audit = dict(networkx=nx.__version__, source_hashes_match=True, independent_parsers_match=True,
        independent_bfs_matches=True, all_three_exports_reproduced=True,
        covered_counts_match_72h_checkpoints=True, marked_is_induced_static_subgraph=True,
        omitted_covered_sets_identical_under_raw_static=True,
        raw_static_nodes=len(sn), raw_static_edges=len(se), raw_main_reachable_nodes=len(sr),
        graph_sha256=checked, callback_source_evidence=source_evidence,
        interpretation='Zero completely uncovered regions does not mean zero uncovered functions. '
          'Repartitioning and equal region weights change the denominator. Covered callback entry '
          'functions lacking incoming static edges show why main-only pruning cannot establish infeasibility.',
        limits='Reproduces analysis of retained graphs, not new execution coverage or a proof of every missing edge cause.')
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / 'summary.csv', summary)
    write_csv(out / 'omitted_covered_functions.csv', omissions)
    (out / 'audit.json').write_text(json.dumps(audit, indent=2) + '\n')
    print(json.dumps(summary, indent=2))
    print('PASS: source hashes, independent parsing/BFS, recorded metrics, and 72h node counts.')


if __name__ == '__main__':
    main()
