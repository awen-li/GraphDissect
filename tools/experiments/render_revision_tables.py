#!/usr/bin/env python3
"""Typeset retained measurements without rerunning experiments or analysis."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reviewer2-artifact'


def integer(value):
    return f'{int(float(value)):,}'


def render_sensitivity(summaries, destination=OUT):
    for family in ('driver_seed', 'driver_portfolio'):
        corpus = family == 'driver_seed'
        columns = 'lrrrrlll' if corpus else 'lrrrlll'
        header = r'Executable & ' + (
            r'\shortstack{Driver\\ID} & \shortstack{Corpus\\size} & ' if corpus else
            r'\shortstack{Portfolio\\size $k$} & ')
        header += (r'\shortstack{Median\\nodes} & \shortstack{Median\\CFG edges} & '
                   r'\shortstack{Protocol\\cohort} & \shortstack{Node trials\\(1/2/3)} & '
                   r'\shortstack{CFG-edge trials\\(1/2/3)} \\')
        lines = [r'\centering\footnotesize', r'\setlength{\tabcolsep}{3pt}',
                 r'\begin{tabular}{'+columns+'}', r'\toprule', header, r'\midrule']
        rows = [r for r in summaries if r['experiment'] == family]
        rows.sort(key=lambda r: (r['executable'], int(r['driver_ids']) if corpus else
                                int(r['portfolio_size']), int(r['corpus_size']) if corpus else 0))
        for row in rows:
            cells = [r'\texttt{'+row['executable']+'}']
            cells += [str(row['driver_ids']), str(row['corpus_size'])] if corpus else [str(row['portfolio_size'])]
            cells += [integer(row['nodes_median']), integer(row['edges_median']),
                      'A' if row['lock'].startswith('6ea89704') else 'B']
            cells += ['/'.join(integer(v) for v in row[key].split('/'))
                      for key in ('nodes_trials', 'edges_trials')]
            lines.append(' & '.join(cells)+r' \\')
        lines += [r'\bottomrule', r'\end{tabular}']
        (destination/(family+'_table.tex')).write_text('\n'.join(lines)+'\n')


def render_structural(rows, destination=OUT/'structural-variability'):
    lines = [r'\begin{table}[!htbp]', r'\centering\footnotesize',
             r'\setlength{\tabcolsep}{4pt}', r'\renewcommand{\arraystretch}{0.95}',
             r'\caption{Repeated structural measurements on the static-induced graph. '
             r'Each trial value averages drivers (LCC, WCC, $Q$) or within-trial driver '
             r'pairs (IoU). SD is the sample standard deviation across three trial '
             r'values, not a confidence interval.}', r'\label{tab:r2-structural-trials}',
             r'\begin{tabular}{llrrrr}', r'\toprule',
             r'Executable & Metric & Trial 1 & Trial 2 & Trial 3 & SD \\', r'\midrule']
    metrics = [('lcc','LCC'), ('wcc','WCC'), ('modularity','$Q$'),
               ('node_iou','Node IoU'), ('edge_iou','Static call-edge IoU')]
    selected = {(r['executable'],r['metric']):r for r in rows if r['variant']=='static_induced'}
    for exe in sorted({k[0] for k in selected}):
        for metric,label in metrics:
            row = selected[exe,metric]
            cells = [r'\texttt{'+exe+'}',label]+[f'{float(row[k]):.6f}' for k in ('trial_1','trial_2','trial_3','sd')]
            lines.append(' & '.join(cells)+r' \\')
    lines += [r'\bottomrule', r'\end{tabular}', r'\end{table}']
    (destination/'structural_trials.tex').write_text('\n'.join(lines)+'\n')


if __name__ == '__main__':
    with (OUT/'sensitivity_summary.csv').open() as stream:
        render_sensitivity(list(csv.DictReader(stream)))
    with (OUT/'structural-variability/trial_summary_variation.csv').open() as stream:
        render_structural(list(csv.DictReader(stream)))
    print('Rendered corpus, portfolio, and structural tables from retained CSVs.')
