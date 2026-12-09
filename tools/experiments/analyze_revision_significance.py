#!/usr/bin/env python3
"""Exact executable-level sign tests of audited revision coverage medians.

No fuzzing is launched. Outputs are stored in the code repository artifact.
"""
import argparse
import csv
from fractions import Fraction
import hashlib
import json
from math import comb
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
SPECS = [
    ('temporal_mfuzz_vs_single', 24, 'MFuzz/single', ('temporal', 'mfuzz'), ('temporal', 'single'), 7),
    ('temporal_mfuzz_vs_single', 72, 'MFuzz/single', ('temporal', 'mfuzz'), ('temporal', 'single'), 7),
    ('queue_independent_vs_shared', 24, 'Isolated/shared', ('queue', 'independent'), ('temporal', 'mfuzz'), 8),
    ('scheduling_random_vs_fixed', 24, 'Random/fixed', ('scheduling', 'random'), ('temporal', 'mfuzz'), 8),
    ('scheduling_progress_vs_fixed', 24, 'Progress/fixed', ('scheduling', 'progress'), ('temporal', 'mfuzz'), 8),
]


def read_csv(path):
    with path.open(newline='') as handle:
        return list(csv.DictReader(handle))


def sign_pvalue(positive, negative):
    """Two-sided exact Binomial(n, 0.5) p-value; ties omitted."""
    n = positive + negative
    if n == 0:
        return Fraction(1)
    return min(Fraction(1), Fraction(2 * sum(comb(n, k) for k in
                                            range(min(positive, negative) + 1)), 2**n))


def holm(pvalues):
    adjusted = [Fraction(1)] * len(pvalues)
    running = Fraction(0)
    for rank, index in enumerate(sorted(range(len(pvalues)), key=pvalues.__getitem__)):
        running = max(running, min(Fraction(1), (len(pvalues) - rank) * pvalues[index]))
        adjusted[index] = running
    return adjusted


def write_csv(path, rows):
    with path.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def generate(source, output):
    comparisons = read_csv(source / 'comparisons.csv')
    coverage = read_csv(source / 'coverage_trials.csv')
    groups = {}
    for row in coverage:
        key = (row['executable'], row['experiment'], row['condition'], int(row['elapsed_seconds']))
        trials = groups.setdefault(key, {})
        trial = int(row['trial'])
        if trial in trials:
            raise ValueError(f'Duplicate trial checkpoint: {key}, {trial}')
        trials[trial] = row
    results, details, raw = [], [], []
    for comparison, hours, label, candidate, reference, expected_n in SPECS:
        seconds = hours * 3600
        for metric in ('cg_nodes', 'cfg_edges'):
            rows = [r for r in comparisons if r['comparison'] == comparison
                    and int(r['elapsed_seconds']) == seconds and r['metric'] == metric]
            subjects = {r['executable'] for r in rows}
            if len(rows) != expected_n or len(subjects) != expected_n:
                raise ValueError(f'Unexpected subject count: {comparison}, {hours}, {metric}')
            if comparison.startswith('temporal') and 'ffmpeg' in subjects:
                raise ValueError('Incomplete FFmpeg baseline must be excluded')
            eligible = {
                exe for exe, experiment, condition, checkpoint in groups
                if (experiment, condition) == reference and checkpoint == seconds
                and set(groups.get((exe, *reference, seconds), {})) == {1, 2, 3}
                and set(groups.get((exe, *candidate, seconds), {})) == {1, 2, 3}
            }
            # The temporal analysis requires complete 72-hour groups even at 24h.
            if comparison.startswith('temporal'):
                eligible = {exe for exe in eligible
                            if set(groups.get((exe, *reference, 259200), {})) == {1, 2, 3}
                            and set(groups.get((exe, *candidate, 259200), {})) == {1, 2, 3}}
            if subjects != eligible:
                raise ValueError('Comparison membership differs from complete-trial eligibility')
            differences, effects = [], []
            for row in sorted(rows, key=lambda r: r['executable']):
                exe = row['executable']
                medians = []
                for role, condition in [('candidate', candidate), ('reference', reference)]:
                    trials = groups[(exe, *condition, seconds)]
                    if set(trials) != {1, 2, 3} or int(row['n_trials']) != 3:
                        raise ValueError(f'Incomplete trial group: {exe}, {condition}')
                    value = median(int(t[metric]) for t in trials.values())
                    if value != float(row[role + '_median']):
                        raise ValueError('Audited median disagrees with trial observations')
                    medians.append(value)
                difference = medians[0] - medians[1]
                effect = 100 * difference / medians[1]
                if difference != float(row['difference']) or abs(effect - float(row['percent'])) > 1e-9:
                    raise ValueError('Audited difference or relative effect disagrees with trials')
                differences.append(difference)
                effects.append(effect)
                details.append(dict(comparison=comparison, hours=hours, metric=metric,
                    executable=exe, candidate_median=medians[0], reference_median=medians[1],
                    difference=difference, percent=effect))
            positive = sum(d > 0 for d in differences)
            negative = sum(d < 0 for d in differences)
            ties = sum(d == 0 for d in differences)
            p = sign_pvalue(positive, negative)
            raw.append(p)
            results.append(dict(comparison=comparison, label=label, hours=hours, metric=metric,
                n_executables=len(rows), positive=positive, ties=ties, negative=negative,
                n_nonzero=positive + negative, median_percent=median(effects),
                p_raw=float(p), p_raw_fraction=str(p)))
    for row, p in zip(results, holm(raw)):
        row.update(p_holm=float(p), p_holm_fraction=str(p), reject_holm_005=p <= Fraction(1, 20))
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / 'sign_tests.csv', results)
    write_csv(output / 'executable_differences.csv', details)
    tex = [r'% Generated by tools/experiments/analyze_revision_significance.py.',
           r'\begin{center}\footnotesize', r'\setlength{\tabcolsep}{4pt}',
           r'\begin{tabular}{lrlrrrrrr}', r'\hline',
           r'Comparison & h & Metric & $n$ & $+ / = / -$ & Effect (\%) & $m$ & $p$ & $p_{\rm Holm}$ \\', r'\hline']
    for row in results:
        tex.append(' & '.join([row['label'], str(row['hours']),
            'Nodes' if row['metric'] == 'cg_nodes' else 'CFG edges', str(row['n_executables']),
            f"{row['positive']} / {row['ties']} / {row['negative']}", f"{row['median_percent']:+.2f}",
            str(row['n_nonzero']), f"{row['p_raw']:.6f}", f"{row['p_holm']:.6f}"]) + r' \\')
    tex += [r'\hline\end{tabular}\end{center}', '']
    (output / 'sign_tests.tex').write_text('\n'.join(tex))
    audit = dict(method='two-sided exact sign test on differences of three-trial condition medians',
        null='Independent executable signs, each positive with probability 0.5 conditional on a nonzero difference',
        ties='Excluded from binomial n; retained in tables; all ties => p=1',
        correction='Holm across all ten endpoint/metric tests; alpha=0.05',
        family_size=len(results), timing='Exploratory post-hoc analysis, not preregistered',
        scope='Selected complete executable groups; no probability-sample or population-wide claim',
        excluded='Incomplete FFmpeg temporal groups; no imputation; no hourly or driver-pair tests',
        estimand='Direction of observed condition-median differences, not effect magnitude or equivalence',
        source_sha256={name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                       for name in ('comparisons.csv', 'coverage_trials.csv')},
        method_references=[
            'https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.binomtest.html',
            'https://www.statsmodels.org/stable/generated/statsmodels.stats.multitest.multipletests.html'])
    (output / 'audit.json').write_text(json.dumps(audit, indent=2) + '\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'GraphDissect-paper/sections/Revision/data/reviewer1')
    parser.add_argument('--output', type=Path, default=ROOT / 'reviewer2-artifact/statistics')
    args = parser.parse_args()
    generate(args.source, args.output)
