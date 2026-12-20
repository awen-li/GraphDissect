#!/usr/bin/env python3
"""Remove oversized checkpoint snapshots while preserving analysis results.

Dry-run is the default. Use ``--apply`` only after stopping all campaigns.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil

from run_campaigns import DEFAULT_RESULTS


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--apply", action="store_true", help="delete checkpoint artifact directories")
    parser.add_argument("--force-active", action="store_true",
                        help="allow deletion even when campaign lock files exist")
    args = parser.parse_args()
    targets = []
    for path in args.results.glob("runs/*/*/*/*/trial-*/checkpoints"):
        if path.is_dir():
            targets.append(path)
    for path in args.results.glob("runs/*/*/*/*/trial-*/failed-runtime"):
        if path.is_dir():
            targets.append(path)
    total = sum(sum(item.stat().st_size for item in p.rglob("*") if item.is_file()) for p in targets)
    action = "Removing" if args.apply else "Would remove"
    print(f"{action} {len(targets)} snapshot directories ({total / (1024 ** 3):.2f} GiB)")
    if args.apply:
        locks = list(args.results.glob("runs/**/.lock"))
        if locks and not args.force_active:
            raise SystemExit(
                f"refusing cleanup while {len(locks)} campaign lock(s) exist; "
                "stop campaigns or use --force-active after verifying they are stale"
            )
        for path in targets:
            shutil.rmtree(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
