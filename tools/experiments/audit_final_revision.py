#!/usr/bin/env python3
"""Read retained campaigns for final-revision checks; never launch fuzzing."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean, median, pstdev, stdev

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reviewer2-artifact/final-revision'


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def write(name, rows):
    with (OUT / name).open('w') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    grouped = defaultdict(list)
    for row in read(ROOT / 'reviewer2-artifact/structural-variability/drivers.csv'):
        if row['variant'] == 'static_induced':
            grouped[row['executable'], int(row['trial'])].append(int(row['nodes']))
    cvs = defaultdict(list)
    for (exe, trial), counts in sorted(grouped.items()):
        # Dividing all counts by the same union leaves their CV unchanged.
        cvs[exe].append((trial, len(counts), pstdev(counts) / mean(counts)))
    rows = []
    for exe, values in sorted(cvs.items()):
        assert [x[0] for x in values] == [1, 2, 3]
        c = [x[2] for x in values]
        rows.append(dict(executable=exe, drivers=values[0][1],
                         cv_1=c[0], cv_2=c[1], cv_3=c[2], mean_cv=mean(c), sd_cv=stdev(c)))
    write('rq2_trial_cv.csv', rows)
    allocations = []
    for family, condition in [('temporal', 'mfuzz'), ('scheduling', 'random'), ('scheduling', 'progress')]:
        for path in sorted((ROOT / 'experiment-results-r2/runs' / family).glob(f'*/*/{condition}/trial-*/driver_windows.csv')):
            windows = read(path)
            if json.loads((path.parent / 'status.json').read_text())['status'] != 'complete':
                continue
            all_ids = {int(x['driver_id']) for x in windows}
            totals = dict.fromkeys(all_ids, 0)
            for w in windows:
                start, end = int(w['start_seconds']), int(w['end_seconds'])
                if start < 86400:
                    totals[int(w['driver_id'])] += max(0, min(end, 86400)-start)
            assert sum(totals.values()) == 86400, path
            allocations.append(dict(executable=path.parts[-4], policy=condition,
                trial=int(path.parent.name[-2:]), drivers=len(totals),
                min_seconds=min(totals.values()), median_seconds=median(totals.values()),
                max_seconds=max(totals.values()), nominal_seconds=sum(totals.values())))
    assert len(allocations) == 72
    write('driver_allocations_24h.csv', allocations)
    edge_rows = []
    import re
    for source in read(ROOT / 'reviewer2-artifact/graph_sources.csv'):
        p = ROOT / source['path']
        if not p.parent.name.startswith('trial-'):
            continue
        assert hashlib.sha256(p.read_bytes()).hexdigest() == source['sha256']
        nodes, edges = {}, []
        for line in p.read_text().splitlines():
            if 'HitNum=' not in line:
                continue
            prefix, attr = line.split('[', 1)
            mask = int(re.search(r'mask=([01]+)', attr)[1], 2)
            parts = [x.strip().strip('"') for x in prefix.split('->')]
            if len(parts) == 1:
                nodes[parts[0]] = mask
            else:
                edges.append((*parts, mask))
        total = sum(m.bit_count() for _, _, m in edges)
        bad = sum((m & ~(nodes[u] & nodes[v])).bit_count() for u,v,m in edges)
        never = sum((m & ~(nodes[u] & nodes[v])).bit_count() for u,v,m in edges if not nodes[u] or not nodes[v])
        edge_rows.append(dict(executable=p.parts[-4], trial=int(p.parent.name[-2:]),
            recorded_incidences=total, excluded_incidences=bad, excluded_percent=100*bad/total if total else 0,
            excluded_with_globally_unattributed_endpoint=never))
    assert len(edge_rows) == 24 and sum(x['excluded_incidences'] for x in edge_rows) == 29381
    write('edge_attribution_summary.csv', edge_rows)
    inventories=[]
    for path in sorted((ROOT / 'benchmarks').glob('*/*/drivers/driver_list.json')):
        if path.parts[-5] == 'baseline':
            continue
        entries = json.loads(path.read_text()).get('drivers', [])
        ids, commands, missing = [], [], []
        for entry in entries:
            for driver_id, name in entry.items():
                ids.append(str(driver_id))
                spec = path.parent/name/(name+'.json')
                if not spec.is_file():
                    missing.append(str(spec.relative_to(ROOT)))
                    continue
                obj=json.loads(spec.read_text())
                commands.append(json.dumps([obj.get('driver'), obj.get('args')], sort_keys=True))
        inventories.append(dict(benchmark=path.parts[-4], executable=path.parts[-3],
            listed_drivers=len(ids), duplicate_ids=len(ids)-len(set(ids)),
            loaded_specs=len(commands), duplicate_invocations=len(commands)-len(set(commands)),
            missing_specs=';'.join(missing)))
    write('retained_driver_inventory.csv', inventories)
    summary=dict(driver_trial_observations=sum(len(x) for x in grouped.values()),
        rq2_trials=len(grouped), allocation_trials=len(allocations),
        recorded_edge_incidences=sum(x['recorded_incidences'] for x in edge_rows),
        excluded_edge_incidences=sum(x['excluded_incidences'] for x in edge_rows),
        retained_executables=len(inventories), retained_driver_specs=sum(x['loaded_specs'] for x in inventories))
    (OUT/'audit.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
