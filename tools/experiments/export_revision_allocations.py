#!/usr/bin/env python3
"""Render recorded 24-hour driver allocations as a publication table."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "reviewer2-artifact/final-revision/driver_allocations_24h.csv"
DEST = ROOT / "reviewer2-artifact/final-revision/driver_allocations.tex"


def render():
    with SOURCE.open() as stream:
        rows = list(csv.DictReader(stream))
    groups = {}
    for row in rows:
        key = (row["executable"], row["policy"])
        groups.setdefault(key, {})[int(row["trial"])] = row
    assert len(rows) == 72 and len(groups) == 24
    lines = [
        r"\centering\small",
        r"\begin{tabular}{llrrr}",
        r"\toprule",
        r"Executable & Policy & Trial 1 & Trial 2 & Trial 3 \\",
        r"\midrule",
    ]
    policies = {"mfuzz": "Fixed", "random": "Random", "progress": "Progress"}
    for (exe, policy), trials in sorted(groups.items()):
        assert set(trials) == {1, 2, 3}
        values = []
        for trial in (1, 2, 3):
            row = trials[trial]
            assert int(row["nominal_seconds"]) == 86400
            values.append("/".join(
                f"{float(row[field])/60:g}"
                for field in ("min_seconds", "median_seconds", "max_seconds")
            ))
        lines.append(f"{exe} & {policies[policy]} & " + " & ".join(values) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    DEST.write_text(render())
    print(f"Exported 72 allocation summaries to {DEST}")
    with (SOURCE.parent / "rq2_trial_cv.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 8
    lines = [r"\begin{tabular}{lrrrrrr}", r"\toprule",
             r"Executable & Drivers & Trial 1 & Trial 2 & Trial 3 & Mean & SD \\",
             r"\midrule"]
    for row in rows:
        values = [f"{float(row[key]):.4f}" for key in
                  ("cv_1", "cv_2", "cv_3", "mean_cv", "sd_cv")]
        lines.append(row["executable"] + " & " + row["drivers"] + " & "
                     + " & ".join(values) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}", ""]
    (SOURCE.parent / "rq2_trial_cv.tex").write_text("\n".join(lines))
    print("Exported eight executable-level CV summaries.")
