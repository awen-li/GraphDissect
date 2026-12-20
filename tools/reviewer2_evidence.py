#!/usr/bin/env python3
"""Summarize retained R2 evidence; never launch targets or modify campaign inputs."""
import collections
import csv
import hashlib
import json
from pathlib import Path
import statistics as st
import sys

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / 'GraphDissect-paper'
OUT = ROOT / 'reviewer2-artifact'
sys.path.insert(0, str(ROOT / 'tools/experiments'))
from run_campaigns import validate_completed_artifacts
from render_revision_tables import render_sensitivity


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def csvwrite(name, rows):
    with (OUT / name).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    endpoints, fingerprints = [], []
    for family in ['driver_seed', 'driver_portfolio']:
        for directory in sorted((ROOT / 'experiment-results-r2/runs' / family).glob('*/*/*/trial-*')):
            run = read(directory / 'resolved_config.json')['run']
            status = read(directory / 'status.json')
            assert status['status'] == 'complete'
            errors = validate_completed_artifacts(run, directory)
            assert not errors, (directory, errors)
            # Read the validated campaign endpoint directly; R1 exports core policies only.
            source = directory / 'coverage.csv'
            matching = [r for r in csv.DictReader(source.open()) if int(r['elapsed_seconds']) == 86400]
            assert len(matching) == 1
            row = matching[0]
            sensitivity = run['condition']['sensitivity']
            endpoints.append(dict(run_id=run['run_id'], experiment=family,
                executable=run['subject']['executable'], condition=run['condition']['name'],
                trial=run['trial'], driver_ids=';'.join(map(str, sensitivity['driver_ids'])),
                corpus_size=sensitivity.get('corpus_size', ''),
                portfolio_size=sensitivity.get('portfolio_size', ''),
                cg_nodes=int(row['cg_nodes']), cfg_edges=int(row['cfg_edges']),
                lock=run['protocol_lock_sha256']))
            for filename in ['resolved_config.json', 'artifact_manifest.json', 'coverage.csv']:
                path = directory / filename
                fingerprints.append(dict(path=str(path.relative_to(ROOT)), sha256=sha(path)))
    assert len(endpoints) == 108
    csvwrite('sensitivity_trials.csv', endpoints)
    corpus_checks = []
    corpora = collections.defaultdict(dict)
    for path in sorted((ROOT / 'experiment-inputs/sensitivity-r2-targeted').glob('*/variants/*/variant_manifest.json')):
        manifest = read(path)
        if manifest['study'] != 'driver_seed':
            continue
        exe = Path(manifest['source_benchmark']).name
        n = manifest['corpus_size']
        seed_dir = Path(manifest['inputs'][0]['seed_directory'])
        hashes = {sha(p) for p in seed_dir.iterdir() if p.is_file()}
        assert len(hashes) == n
        corpora[exe].setdefault(n, []).append(hashes)
        corpus_checks.append(dict(executable=exe, driver_id=manifest['driver_id'],
            corpus_size=n, seed_directory=str(seed_dir.relative_to(ROOT)),
            seed_sha256=';'.join(sorted(hashes))))
        fingerprints.append(dict(path=str(path.relative_to(ROOT)), sha256=sha(path)))
    assert len(corpus_checks) == 27
    for exe, sizes in corpora.items():
        previous = set()
        for n, samples in sorted(sizes.items()):
            assert len(samples) == 3 and all(s == samples[0] for s in samples)
            assert previous <= samples[0]
            previous = samples[0]
    csvwrite('corpus_identity_checks.csv', corpus_checks)
    for name in ['tools/experiments/analyze_graph_sensitivity.py',
                 'tools/experiments/prepare_sensitivity_campaigns.py',
                 'graphdissect/gdist/analyzers/rq3_modularity.py',
                 'graphdissect/gdist/analyzers/rq5_blindspot.py',
                 'graphdissect/gdriver/gdriver/drivergen.py',
                 'experiments/sensitivity-eligibility.json']:
        fingerprints.append(dict(path=name, sha256=sha(ROOT / name)))
    csvwrite('source_fingerprints.csv', fingerprints)
    grouped = collections.defaultdict(list)
    for row in endpoints:
        grouped[row['experiment'], row['executable'], row['condition']].append(row)
    summaries = []
    for (family, exe, condition), rows in sorted(grouped.items()):
        rows.sort(key=lambda row: row['trial'])
        assert [r['trial'] for r in rows] == [1, 2, 3]
        assert len({r['lock'] for r in rows}) == 1
        first = rows[0]
        summaries.append(dict(experiment=family, executable=exe, condition=condition,
            driver_ids=first['driver_ids'], corpus_size=first['corpus_size'],
            portfolio_size=first['portfolio_size'], lock=first['lock'],
            nodes_trials='/'.join(str(r['cg_nodes']) for r in rows),
            edges_trials='/'.join(str(r['cfg_edges']) for r in rows),
            nodes_median=st.median(r['cg_nodes'] for r in rows),
            edges_median=st.median(r['cfg_edges'] for r in rows)))
    csvwrite('sensitivity_summary.csv', summaries)
    render_sensitivity(summaries, OUT)

    drivers, duplicates = [], []
    for subject in read(ROOT / 'experiments/subjects.json')['subjects']:
        directory = ROOT / subject['path']
        manifest = read(directory / 'drivers/driver_list.json')
        ids, signatures = [], collections.defaultdict(list)
        for entry in manifest['drivers']:
            identity, name = next(iter(entry.items()))
            path = directory / 'drivers' / name / (name + '.json')
            profile = read(path)
            assert int(identity) == profile['id']
            ids.append(int(identity))
            signature = (' '.join(profile['args']).split(), profile.get('output', ''))
            signatures[json.dumps(signature)].append(identity)
        assert len(set(ids)) == len(ids) == manifest['number'] == subject['driver_count']
        repeated = [v for v in signatures.values() if len(v) > 1]
        duplicates += [dict(executable=subject['executable'], driver_ids=';'.join(v)) for v in repeated]
        drivers.append(dict(executable=subject['executable'], profiles=len(ids),
                            unique_ids=True, id_profile_match=True,
                            identical_argv_output_groups=len(repeated)))
    csvwrite('driver_inventory_audit.csv', drivers)
    (OUT / 'duplicate_invocations.json').write_text(json.dumps(duplicates, indent=2) + '\n')

    crashes = []
    for path in sorted((ROOT / 'experiment-results-r2/runs').glob('*/*/*/*/trial-*/crashes.csv')):
        if read(path.parent / 'status.json')['status'] != 'complete':
            continue
        for row in csv.DictReader(path.open()):
            crashes.append(dict(source=str(path.relative_to(ROOT)), **row))
    if crashes:
        csvwrite('retained_crash_inventory.csv', crashes)
    report = dict(validated_sensitivity_trials=len(endpoints), conditions=len(summaries),
        corpus_cells_checked=len(corpus_checks), same_corpus_across_drivers=True,
        nested_corpora_verified=True,
        cohort_trial_counts=dict(collections.Counter(r['lock'] for r in endpoints)),
        driver_profiles_checked=sum(r['profiles'] for r in drivers),
        duplicate_invocation_groups=duplicates, retained_crash_records=len(crashes),
        crash_replay_statuses=dict(collections.Counter(r['replay_status'] for r in crashes)),
        limits=['Fixed nested corpora and portfolios; one sample sequence per subject.',
                'Five condition cells use a different archived protocol-lock cohort; comparisons are descriptive.',
                'Mechanical driver audit is not independent semantic classification or inter-author agreement.',
                'Revision crash inventories do not validate the original eleven reported findings.'],
        generator_sha256=sha(Path(__file__)))
    (OUT / 'audit.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
