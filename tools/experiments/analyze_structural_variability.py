#!/usr/bin/env python3
"""Repeated structural measurements from retained driver-marked graphs only."""
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import csv
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import re
from statistics import mean, median, stdev, variance

import networkx as nx

from analyze_revision_significance import holm, sign_pvalue

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reviewer2-artifact/structural-variability'
METRICS = ('lcc', 'wcc', 'modularity', 'node_distance', 'edge_distance')
VARIANTS = ('static_induced', 'observed_edges')
LABELS = ('LCC', 'WCC', 'Modularity', 'Node distance', 'Call-edge distance')


def read_csv(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bits(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length()
        mask ^= bit


def parse(path, ids):
    """Independent DOT parser with explicit attribution consistency checks."""
    nodes, edges = {}, {}
    for line in path.read_text().splitlines():
        if 'HitNum=' not in line:
            continue
        prefix, attributes = line.split('[', 1)
        mask = int(re.search(r'mask=([01]+)', attributes)[1], 2)
        hit = int(re.search(r'HitNum=(\d+)', attributes)[1])
        assert bool(mask) == bool(hit), (path, prefix, mask, hit)
        assert set(bits(mask)) <= ids, (path, prefix, mask, ids)
        parts = [v.strip().strip('"') for v in prefix.split('->')]
        if len(parts) == 1:
            assert parts[0] not in nodes
            nodes[parts[0]] = (mask, hit)
        else:
            assert len(parts) == 2 and tuple(parts) not in edges
            edges[tuple(parts)] = (mask, hit)
    views = {v: {d: (set(), set()) for d in sorted(ids)} for v in VARIANTS}
    for node, (mask, _) in nodes.items():
        for d in bits(mask):
            for variant in VARIANTS:
                views[variant][d][0].add(node)
    exclusions = []
    for (u, v), (mask, _) in edges.items():
        assert u in nodes and v in nodes
        common = nodes[u][0] & nodes[v][0]
        for d in bits(mask & ~common):
            exclusions.append(dict(driver_id=d, source=u, target=v,
                                   source_attributed=bool(nodes[u][0] & (1 << (d-1))),
                                   target_attributed=bool(nodes[v][0] & (1 << (d-1)))))
        if u == v:
            continue
        for d in bits(common):
            views['static_induced'][d][1].add((u, v))
        for d in bits(mask & common):
            views['observed_edges'][d][1].add((u, v))
    return views, sum(bool(m) for m, _ in nodes.values()), exclusions


def graph_metrics(nodes, edges):
    g = nx.DiGraph()
    g.add_nodes_from(sorted(nodes))
    g.add_edges_from(sorted(edges))
    components = [len(c) for c in nx.weakly_connected_components(g)]
    lcc = max(components) / len(nodes) if components else 0.0
    if edges:
        u = g.to_undirected()
        groups = list(nx.community.greedy_modularity_communities(u, weight=None, resolution=1))
        q = nx.community.modularity(u, groups, weight=None, resolution=1)
    else:
        q = 0.0
    return dict(nodes=len(nodes), edges=len(edges), lcc=lcc,
                wcc=len(components), modularity=q)


def iou(a, b):
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def describe(values):
    assert len(values) == 3
    return dict(trial_1=values[0], trial_2=values[1], trial_3=values[2],
                mean=mean(values), median=median(values), variance=variance(values),
                sd=stdev(values), minimum=min(values), maximum=max(values))


def one_subject(executable):
    inventory = read_csv(ROOT / 'reviewer2-artifact/graph_sources.csv')
    paths = sorted((ROOT / r['path'], r['sha256']) for r in inventory
                   if f'/{executable}/mfuzz/' in r['path'])
    assert len(paths) == 3
    drivers, pairs, repeated, sources, trial_stats, edge_exclusions = [], [], [], [], [], []
    all_views, all_metrics, cache, registered = {}, {}, {}, None
    for trial, (path, expected_hash) in enumerate(paths, 1):
        directory = path.parent
        assert directory.name == f'trial-{trial:02d}'
        assert digest(path) == expected_hash
        status = json.loads((directory / 'status.json').read_text())
        assert status['status'] == 'complete'
        commands = json.loads((directory / 'resolved_driver_commands.json').read_text())['drivers']
        ids = {int(d['driver_id']) for d in commands}
        assert len(ids) == len(commands)
        assert registered is None or registered == ids
        registered = ids
        views, covered, exclusions = parse(path, ids)
        edge_exclusions.extend(dict(executable=executable, trial=trial, **r) for r in exclusions)
        endpoint = [r for r in read_csv(directory / 'coverage.csv')
                    if int(r['elapsed_seconds']) == 259200]
        assert len(endpoint) == 1 and int(endpoint[0]['cg_nodes']) == covered
        for filename in ['final_marked_callgraph.dot', 'status.json',
                         'resolved_driver_commands.json', 'coverage.csv']:
            p = directory / filename
            sources.append(dict(path=str(p.relative_to(ROOT)), sha256=digest(p)))
        all_views[trial], all_metrics[trial] = views, {}
        for variant in VARIANTS:
            all_metrics[trial][variant] = {}
            for d in sorted(ids):
                nodes, edges = views[variant][d]
                key = (frozenset(nodes), frozenset(edges))
                if key not in cache:
                    cache[key] = graph_metrics(nodes, edges)
                metrics = cache[key]
                all_metrics[trial][variant][d] = metrics
                drivers.append(dict(executable=executable, variant=variant,
                                    trial=trial, driver_id=d, **metrics))
            overlaps = []
            for a, b in combinations(sorted(ids), 2):
                av, ae = views[variant][a]
                bv, be = views[variant][b]
                row = dict(executable=executable, variant=variant, trial=trial,
                           driver_a=a, driver_b=b, node_iou=iou(av, bv), edge_iou=iou(ae, be),
                           node_union=len(av | bv), edge_union=len(ae | be))
                pairs.append(row)
                overlaps.append(row)
            stat = dict(executable=executable, variant=variant, trial=trial,
                        driver_count=len(ids), pair_count=len(overlaps),
                        empty_node_drivers=sum(not views[variant][d][0] for d in ids),
                        empty_edge_drivers=sum(not views[variant][d][1] for d in ids))
            for metric in METRICS[:3]:
                stat[metric] = mean(all_metrics[trial][variant][d][metric] for d in ids)
            for metric in ['node_iou', 'edge_iou']:
                stat[metric] = mean(r[metric] for r in overlaps)
            trial_stats.append(stat)
        print(f'  {executable} trial {trial}: {len(ids)} drivers, {len(cache)} unique graphs', flush=True)
    contrasts = []
    for variant in VARIANTS:
        between = {m: [] for m in METRICS}
        within = {m: [] for m in METRICS}
        for trial in range(1, 4):
            for a, b in combinations(sorted(registered), 2):
                for m in METRICS[:3]:
                    between[m].append(abs(all_metrics[trial][variant][a][m] -
                                          all_metrics[trial][variant][b][m]))
        for r in pairs:
            if r['variant'] == variant:
                between['node_distance'].append(1-r['node_iou'])
                between['edge_distance'].append(1-r['edge_iou'])
        for d in sorted(registered):
            for a, b in combinations(range(1, 4), 2):
                av, ae = all_views[a][variant][d]
                bv, be = all_views[b][variant][d]
                row = dict(executable=executable, variant=variant, driver_id=d,
                           trial_a=a, trial_b=b, node_iou=iou(av, bv), edge_iou=iou(ae, be),
                           node_union=len(av | bv), edge_union=len(ae | be))
                for m in METRICS[:3]:
                    row[m + '_absolute_difference'] = abs(all_metrics[a][variant][d][m] -
                                                         all_metrics[b][variant][d][m])
                    within[m].append(row[m + '_absolute_difference'])
                within['node_distance'].append(1-row['node_iou'])
                within['edge_distance'].append(1-row['edge_iou'])
                repeated.append(row)
        for m in METRICS:
            contrasts.append(dict(executable=executable, variant=variant, metric=m,
                                  between_driver=mean(between[m]), repeated_driver=mean(within[m]),
                                  difference=mean(between[m])-mean(within[m])))
    result = dict(drivers=drivers, pairs=pairs, repeated=repeated, sources=sources,
                  trial_stats=trial_stats, contrasts=contrasts, edge_exclusions=edge_exclusions)
    (OUT / f'{executable}.json').write_text(json.dumps(result, indent=2) + '\n')
    return executable


def compositions(total, parts):
    if parts == 1:
        yield (total,)
    else:
        for first in range(total + 1):
            for rest in compositions(total-first, parts-1):
                yield (first,) + rest


def bootstrap_interval(values):
    n = len(values)
    distribution = Counter()
    for counts in compositions(n, n):
        weight = math.factorial(n) // math.prod(math.factorial(c) for c in counts)
        sample = [v for v, count in zip(values, counts) for _ in range(count)]
        distribution[median(sample)] += weight
    assert sum(distribution.values()) == n**n
    cumulative, low, high = 0, None, None
    for value, count in sorted(distribution.items()):
        cumulative += count
        if low is None and cumulative * 40 >= n**n:
            low = value
        if cumulative * 40 >= 39 * n**n:
            high = value
            break
    return low, high


def variation(rows, keys, metrics):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    out = []
    for key, group in sorted(groups.items()):
        group.sort(key=lambda r: r['trial'])
        assert [r['trial'] for r in group] == [1, 2, 3]
        for metric in metrics:
            out.append(dict(zip(keys, key), metric=metric,
                            **describe([r[metric] for r in group])))
    return out


def summarize(executables):
    values = [json.loads((OUT / f'{e}.json').read_text()) for e in executables]
    combined = {key: [r for value in values for r in value.get(key, [])]
                for key in sorted(set().union(*(value.keys() for value in values)))}
    for key, rows in combined.items():
        write_csv(OUT / f'{key}.csv', rows)
    driver_sd = variation(combined['drivers'], ['executable', 'variant', 'driver_id'],
                          ['nodes', 'edges', *METRICS[:3]])
    pair_sd = variation(combined['pairs'], ['executable', 'variant', 'driver_a', 'driver_b'],
                        ['node_iou', 'edge_iou'])
    trial_sd = variation(combined['trial_stats'], ['executable', 'variant'],
                         ['lcc', 'wcc', 'modularity', 'node_iou', 'edge_iou'])
    for name, rows in [('driver_variation', driver_sd), ('pair_variation', pair_sd),
                       ('trial_summary_variation', trial_sd)]:
        write_csv(OUT / f'{name}.csv', rows)
    tests, raw = [], []
    for metric in METRICS:
        rows = [r for r in combined['contrasts'] if r['metric'] == metric
                and r['variant'] == 'static_induced']
        assert len(rows) == 8
        deltas = [r['difference'] for r in rows]
        positive = sum(d > 1e-12 for d in deltas)
        negative = sum(d < -1e-12 for d in deltas)
        p = sign_pvalue(positive, negative)
        raw.append(p)
        low, high = bootstrap_interval(deltas)
        tests.append(dict(metric=metric, executables=8, positive=positive,
                          ties=8-positive-negative, negative=negative,
                          median_between=median(r['between_driver'] for r in rows),
                          median_repeated=median(r['repeated_driver'] for r in rows),
                          median_difference=median(deltas), ci95_low=low, ci95_high=high,
                          p_raw=float(p)))
    for row, adjusted in zip(tests, holm(raw)):
        row['p_holm_5'] = float(adjusted)
    write_csv(OUT / 'sign_tests.csv', tests)
    lines = [r'\centering\footnotesize', r'\setlength{\tabcolsep}{3pt}',
             r'\begin{tabular}{lrrrrrr}', r'\toprule',
             r'Metric & $B$ & $R$ & $\Delta$ [95\% interval] & $+ / = / -$ & $p$ & $p_{\rm Holm}$ \\', r'\midrule']
    for label, row in zip(LABELS, tests):
        lines.append(f"{label} & {row['median_between']:.4f} & {row['median_repeated']:.4f} & "
                     f"{row['median_difference']:.6f} [{row['ci95_low']:.6f}, {row['ci95_high']:.6f}] & "
                     f"{row['positive']} / {row['ties']} / {row['negative']} & "
                     f"{row['p_raw']:.7f} & {row['p_holm_5']:.7f} " + r'\\')
    lines += [r'\bottomrule', r'\end{tabular}']
    (OUT / 'structural_tests.tex').write_text('\n'.join(lines)+'\n')
    lines = [r'{\footnotesize', r'\setlength{\tabcolsep}{4pt}',
             r'\begin{longtable}{llrrrr}',
             r'\caption{Repeated structural measurements on the static-induced graph. '
             r'Each trial value averages all drivers (LCC, WCC, $Q$) or all within-trial '
             r'driver pairs (IoU). SD is the sample standard deviation of the three '
             r'trial values; it is not a confidence interval.}'
             r'\label{tab:r2-structural-trials}\\',
             r'\toprule', r'Executable & Metric & Trial 1 & Trial 2 & Trial 3 & SD \\',
             r'\midrule\endfirsthead', r'\toprule',
             r'Executable & Metric & Trial 1 & Trial 2 & Trial 3 & SD \\',
             r'\midrule\endhead', r'\bottomrule\endfoot']
    for exe in executables:
        for metric, label in zip(['lcc','wcc','modularity','node_iou','edge_iou'],
                                 ['LCC', 'WCC', '$Q$', 'Node IoU', 'Call-edge IoU']):
            row = next(r for r in trial_sd if (r['executable'],r['variant'],r['metric']) ==
                       (exe,'static_induced',metric))
            cells = [exe, label] + [f"{row[key]:.6f}" for key in ['trial_1','trial_2','trial_3','sd']]
            lines.append(' & '.join(cells)+r' \\')
    lines += [r'\end{longtable}}']
    (OUT / 'structural_trials.tex').write_text('\n'.join(lines)+'\n')
    audit = dict(executables=executables, trials=24, driver_trials=len(combined['drivers'])//2,
                 within_trial_driver_pairs=len(combined['pairs'])//2,
                 same_driver_trial_pairs=len(combined['repeated'])//2,
                 networkx=nx.__version__, variants=VARIANTS,
                 primary='static_induced', test_family=list(METRICS),
                 tie_absolute_tolerance=1e-12,
                 generator_sha256=digest(Path(__file__)),
                 plan_sha256=digest(OUT/'analysis_plan.txt'),
                 empty_driver_observations=sum(r['nodes']==0 for r in combined['drivers']),
                 empty_pair_unions=sum(r['node_union']==0 or r['edge_union']==0
                                       for r in combined['pairs']+combined['repeated']),
                 excluded_driver_edge_attributions=len(combined['edge_exclusions']))
    (OUT / 'audit.json').write_text(json.dumps(audit, indent=2)+'\n')
    print(json.dumps(tests, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summarize-only', action='store_true')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--subjects', nargs='+', help='recompute selected subjects; summarize all eight')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    executables = sorted({r['executable'] for r in
                          read_csv(ROOT/'reviewer2-artifact/driver_inventory_audit.csv')})
    if not args.summarize_only:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            selected = args.subjects or executables
            assert set(selected) <= set(executables)
            jobs = [pool.submit(one_subject, e) for e in selected]
            for job in as_completed(jobs):
                print('Completed:', job.result(), flush=True)
    summarize(executables)


if __name__ == '__main__':
    main()
