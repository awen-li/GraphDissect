#!/usr/bin/env python3
"""Generate compact tables from the retained offline sensitivity exports."""
import csv
from pathlib import Path
import statistics as st

OUT = Path(__file__).resolve().parents[1] / 'reviewer2-artifact'
b = list(csv.DictReader((OUT / 'graph_backbone.csv').open()))
c = list(csv.DictReader((OUT / 'graph_community.csv').open()))
assert len(b) == 96 and len(c) == 600

def bounds(rows, field, scale=1, places=2):
    x = [float(r[field])*scale for r in rows]
    a, z = min(x), max(x)
    return f'{a:.{places}f}' if a == z else f'{a:.{places}f}--{z:.{places}f}'

lines = [r'\centering\small', r'\begin{tabular}{lrrrr}', r'\toprule',
         r'Executable & Full static & Main-reachable & Direct-only & Covered nodes omitted \\', r'\midrule']
for exe in sorted({r['executable'] for r in b}):
    groups = [[r for r in b if r['executable'] == exe and r['variant'] == v]
              for v in ['static_full', 'main_reachable', 'direct_only']]
    cells = [bounds(g, 'frac_rc_eq_0', 100) for g in groups]
    lines.append(' & '.join([exe]+cells+[bounds(groups[1], 'covered_nodes_omitted', places=0)])+r' \\')
lines += [r'\bottomrule', r'\end{tabular}']
(OUT/'backbone_table.tex').write_text('\n'.join(lines)+'\n')

lines = [r'\centering\small', r'\begin{tabular}{lrrrr}', r'\toprule',
         r'Executable & Regions & Uncovered (\%) & RC $\leq0.2$ (\%) & ARI \\', r'\midrule']
for exe in sorted({r['executable'] for r in c}):
    rows = [r for r in c if r['executable'] == exe]
    cells = [bounds(rows,'region_count',places=0), bounds(rows,'frac_rc_eq_0',100),
             bounds(rows,'frac_rc_le_0_2',100),bounds(rows,'adjusted_rand_index',places=3)]
    lines.append(' & '.join([exe]+cells)+r' \\')
lines += [r'\bottomrule', r'\end{tabular}']
(OUT/'community_table.tex').write_text('\n'.join(lines)+'\n')
print('Generated 8-subject backbone and community tables (96 and 600 measurements).')
