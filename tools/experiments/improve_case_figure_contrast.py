#!/usr/bin/env python3
"""Increase retained vector-figure edge opacity without regenerating graphs.

Requires qpdf. The three equal-length substitutions preserve PDF offsets and
all content streams. Only the edge stroke/arrow-fill alpha values change;
node colors, measured labels, layout, and geometry remain byte-for-byte intact.
"""
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FIGURES = ROOT / 'GraphDissect-paper/sections/graphs'
NAMES = ['ffmpeg__ffmpeg', 'libxml2__xmllint', 'lua__lua']


def inspect(path):
    return json.loads(subprocess.check_output(['qpdf', '--json', str(path)]))


def improve(path):
    before = path.read_bytes()
    document = inspect(path)
    # These retained Matplotlib PDFs put the edge-only graphics states here.
    states = document['objects']['4 0 R']
    expected = {'/A1': {'/CA': 0.14, '/ca': 1},
                '/A2': {'/CA': 0.14, '/ca': 0.14}}
    fields = [('/A1', '/CA'), ('/A2', '/CA'), ('/A2', '/ca')]
    if all(states[name][key] == 0.70 for name, key in fields):
        print(f'{path.name}: edge opacity already 0.70')
        return
    for name, values in expected.items():
        for key, value in values.items():
            assert states[name][key] == value, (path, name, key)
    match = re.search(rb'(?m)^4 0 obj\s*\n(.*?)\nendobj', before, re.S)
    assert match is not None, path
    old = match.group(1)
    assert old.count(b'0.14') == 3, path
    new = old.replace(b'0.14', b'0.70')
    after = before[:match.start(1)] + new + before[match.end(1):]
    assert len(after) == len(before)
    assert after[:match.start(1)] == before[:match.start(1)]
    assert after[match.end(1):] == before[match.end(1):]
    for name, key in fields:
        states[name][key] = 0.70
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp) / path.name
        candidate.write_bytes(after)
        subprocess.run(['qpdf', '--check', str(candidate)], check=True,
                       stdout=subprocess.DEVNULL)
        assert inspect(candidate) == document, 'Unexpected PDF-object change'
        original_text = subprocess.check_output(['pdftotext', str(path), '-'])
        assert subprocess.check_output(['pdftotext', str(candidate), '-']) == original_text
        path.write_bytes(after)
    print(f'{path.name}: changed three edge alpha values; all other bytes unchanged')


if __name__ == '__main__':
    for name in NAMES:
        improve(FIGURES / f'rq5_case__{name}__figure.pdf')
