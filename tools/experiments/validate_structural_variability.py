#!/usr/bin/env python3
"""Independently check C5 graph extraction, summaries, and exact tests."""
import ast
from collections import defaultdict, deque
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean

import networkx as nx
from scipy.stats import binomtest

import analyze_graph_sensitivity as production
import analyze_structural_variability as analysis

ROOT, OUT = analysis.ROOT, analysis.OUT


def close(a, b):
    assert math.isclose(float(a), float(b), abs_tol=1e-11, rel_tol=1e-10), (a,b)


def components(nodes, edges):
    neighbors = {v: set() for v in nodes}
    for u, v in edges:
        neighbors[u].add(v)
        neighbors[v].add(u)
    unseen, sizes = set(nodes), []
    while unseen:
        first = unseen.pop()
        queue, size = deque([first]), 0
        while queue:
            node = queue.popleft()
            size += 1
            new = neighbors[node] & unseen
            unseen.difference_update(new)
            queue.extend(new)
        sizes.append(size)
    return len(sizes), max(sizes)/len(nodes) if sizes else 0


def main():
    driver_rows = analysis.read_csv(OUT/'drivers.csv')
    expected = {(r['executable'], r['variant'], int(r['trial']), int(r['driver_id'])): r
                for r in driver_rows}
    legacy_path = ROOT/'graphdissect/gdist/analyzers/rq3_modularity.py'
    tree = ast.parse(legacy_path.read_text())
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in ['_safe_log', '_entropy_from_sizes', '_compute_modularity_undirected']]
    # Evaluate the retained metric functions without importing the native graph loader.
    namespace = dict(math=math, List=list, Tuple=tuple)
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(legacy_path), 'exec'), namespace)
    checked, modularities, hashes = 0, 0, []
    for row in analysis.read_csv(ROOT/'reviewer2-artifact/graph_sources.csv'):
        path = ROOT/row['path']
        if '/mfuzz/' not in str(path):
            continue
        assert analysis.digest(path) == row['sha256']
        exe, trial = path.parts[-4], int(path.parent.name.split('-')[-1])
        commands = json.loads((path.parent/'resolved_driver_commands.json').read_text())['drivers']
        ids = sorted(int(d['driver_id']) for d in commands)
        g, _, _ = production.parse_marked(path)
        views, _, _ = analysis.parse(path, set(ids))
        for variant in analysis.VARIANTS:
            for driver in ids:
                bit = 1 << (driver-1)
                nodes = {n for n, data in g.nodes(data=True) if int(data['mask'],2)&bit}
                edges = {(u,v) for u,v,data in g.edges(data=True) if u!=v and u in nodes and v in nodes
                         and (variant=='static_induced' or int(data['mask'],2)&bit)}
                assert views[variant][driver] == (nodes, edges)
                count, ratio = components(nodes, edges)
                result = expected[exe,variant,trial,driver]
                close(result['nodes'], len(nodes))
                close(result['edges'], len(edges))
                close(result['wcc'], count)
                close(result['lcc'], ratio)
                checked += 1
            if trial==1:
                driver = min(ids, key=lambda d: len(views[variant][d][0]))
                nodes, edges = views[variant][driver]
                dg = nx.DiGraph()
                dg.add_nodes_from(sorted(nodes))
                dg.add_edges_from(sorted(edges))
                q = namespace['_compute_modularity_undirected'](nx, dg.to_undirected())[0]
                close(q, expected[exe,variant,trial,driver]['modularity'])
                modularities += 1
        hashes.append(dict(path=row['path'], sha256=row['sha256']))
        print('Checked graph extraction:', exe, trial, flush=True)
    # Recompute contrasts from independent grouping of exported observations.
    grouped = defaultdict(list)
    for r in driver_rows:
        grouped[r['executable'],r['variant']].append(r)
    pair_rows = analysis.read_csv(OUT/'pairs.csv')
    repeats = analysis.read_csv(OUT/'repeated.csv')
    for r in analysis.read_csv(OUT/'contrasts.csv'):
        key, metric = (r['executable'],r['variant']), r['metric']
        if metric in analysis.METRICS[:3]:
            group = grouped[key]
            between = [abs(float(a[metric])-float(b[metric])) for a,b in combinations(group,2)
                       if a['trial']==b['trial']]
            repeated = [abs(float(a[metric])-float(b[metric])) for a,b in combinations(group,2)
                        if a['driver_id']==b['driver_id']]
        else:
            col = metric.replace('distance','iou')
            between = [1-float(x[col]) for x in pair_rows if (x['executable'],x['variant'])==key]
            repeated = [1-float(x[col]) for x in repeats if (x['executable'],x['variant'])==key]
        close(r['between_driver'], mean(between))
        close(r['repeated_driver'], mean(repeated))
        close(r['difference'], mean(between)-mean(repeated))
    for filename in ['driver_variation.csv','pair_variation.csv','trial_summary_variation.csv']:
        for r in analysis.read_csv(OUT/filename):
            xs = [float(r[f'trial_{i}']) for i in [1,2,3]]
            var = sum((x-sum(xs)/3)**2 for x in xs)/2
            close(r['variance'],var)
            close(r['sd'],var**.5)
    tests = analysis.read_csv(OUT/'sign_tests.csv')
    raw = []
    for r in tests:
        contrasts = [float(x['difference']) for x in analysis.read_csv(OUT/'contrasts.csv')
                     if x['variant']=='static_induced' and x['metric']==r['metric']]
        assert len(contrasts)==8
        assert int(r['positive'])==sum(x>1e-12 for x in contrasts)
        assert int(r['negative'])==sum(x< -1e-12 for x in contrasts)
        assert int(r['ties'])==sum(abs(x)<=1e-12 for x in contrasts)
        n = int(r['positive'])+int(r['negative'])
        p = binomtest(int(r['positive']),n).pvalue if n else 1.0
        close(r['p_raw'],p)
        raw.append(p)
    order = sorted(range(len(raw)),key=lambda i:raw[i])
    for rank,index in enumerate(order):
        adjusted = min(1, max((len(raw)-j)*raw[order[j]] for j in range(rank+1)))
        close(tests[index]['p_holm_5'], adjusted)
    report = dict(graphs=len(hashes), driver_graphs_checked=checked,
                  legacy_modularity_checks=modularities, contrast_checks=80,
                  scipy_sign_tests=5, holm_checks=5,
                  checks='independent parser, BFS components, legacy modularity, exported contrasts and variances',
                  validator_sha256=analysis.digest(Path(__file__)),
                  legacy_modularity_sha256=analysis.digest(legacy_path))
    (OUT/'validation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
