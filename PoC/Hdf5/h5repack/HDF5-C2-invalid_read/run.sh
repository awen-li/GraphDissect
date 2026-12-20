#!/usr/bin/env bash
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../../../" && pwd)
exec "$ROOT/PoC/run_original_poc.sh" "$SCRIPT_DIR/report.txt" "$SCRIPT_DIR/input" \
  "$ROOT/benchmarks/hdf5/h5repack/drivers/16_l_CONTI/h5repack" "$ROOT/benchmarks/hdf5/h5repack" -l CONTI __INPUT__ __OUTPUT__
