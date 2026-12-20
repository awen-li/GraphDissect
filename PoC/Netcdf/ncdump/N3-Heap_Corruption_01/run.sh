#!/usr/bin/env bash
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../../../" && pwd)
exec "$ROOT/PoC/run_original_poc.sh" "$SCRIPT_DIR/report.txt" "$SCRIPT_DIR/input" \
  "$ROOT/benchmarks/baseline/netcdf/ncdump/drivers/1_c/ncdump" "$ROOT/benchmarks/baseline/netcdf/ncdump" -b f __INPUT__
