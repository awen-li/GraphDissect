#!/usr/bin/env python3
"""Index retained revision provenance without inferring historical settings."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reviewer2-artifact/final-revision/dataset_comparison.csv'


def main():
    rows = []
    for path in sorted((ROOT / 'experiment-results-r2/runs/temporal').glob('*/*/mfuzz/trial-01/provenance.json')):
        data = json.loads(path.read_text())
        versions = json.loads((path.parent / 'tool_versions.json').read_text())
        exe = data['subject']['executable']
        base = str(path.parent.relative_to(ROOT))
        factors = [
            ('Target source revision', 'Unavailable in retained historical records',
             'Exact source revision not established by binary identity alone', base+'/provenance.json'),
            ('Executable build options', 'Unavailable in retained historical records',
             'Target binary digest recorded; full compiler flags not established here', base+'/provenance.json'),
            ('Compiler and LLVM version', 'Unavailable in retained historical records',
             'Not established by per-run tool_versions.json', base+'/tool_versions.json'),
            ('SVF version and configuration', 'Unavailable in retained historical records',
             'Static graph file recorded; extraction toolchain not reconstructed', base+'/provenance.json'),
            ('Instrumentation configuration', 'Unavailable in retained historical records',
             'Recorded target and fuzzer binaries; runtime/source correspondence not reconstructed', base+'/tool_versions.json'),
            ('Static function count', 'Original inventory count; raw extraction unavailable',
             str(data['subject']['function_count'])+' (registered inventory count)', base+'/provenance.json'),
            ('Function-ID mapping', 'Unavailable in retained historical records',
             'Retained graph identifiers; no original-to-revision mapping established', base+'/final_marked_callgraph.dot'),
            ('Driver configurations', '854 reported; complete original inventory unavailable here',
             str(data['subject']['driver_count'])+' registered drivers; commands archived', base+'/resolved_driver_commands.json'),
            ('Initial seed corpora', 'Original per-trial seed manifests unavailable',
             'Input paths and digests recorded; not evidence of equality to original corpora', base+'/provenance.json'),
            ('MFuzz implementation', 'Original binary/source lock unavailable',
             'Binary SHA256 '+versions['mfuzz_sha256']+'; working tree dirty='+str(versions['repository_dirty']), base+'/tool_versions.json'),
            ('Coverage aggregation', 'Scalar means and structural unions reported; coincidence unresolved',
             'Retained trial outcomes; three-trial medians for controlled effects', base+'/coverage.csv'),
            ('Machine and OS', 'Reported Ubuntu 18.04; Threadripper 7960X; 128 GB RAM',
             'Recorded protocol Ubuntu 22.04.5; i9-13900F; approximately 64 GB RAM', 'GraphDissect-paper/sections/5-evaluation/revision_protocol.tex'),
        ]
        for factor, original, revision, evidence in factors:
            rows.append(dict(executable=exe, factor=factor, original=original,
                             revision=revision, retained_evidence=evidence,
                             comparison='No cross-dataset equivalence or causal attribution established'))
    assert len(rows) == 96
    with OUT.open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(f'Indexed 12 provenance factors for eight executables: {OUT}')


if __name__ == '__main__':
    main()
