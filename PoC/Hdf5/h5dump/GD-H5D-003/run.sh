#!/usr/bin/env bash
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../../../" && pwd)
INPUT="$SCRIPT_DIR/input"
BINARY="$ROOT/benchmarks/hdf5/h5dump/drivers/8_m_3g/h5dump"
REPORT="${1:-$SCRIPT_DIR/report.txt}"

{
  echo "PoC: GD-H5D-003"
  echo "Target: HDF5 h5dump -m %.3g"
  echo "Input: $INPUT"
  echo "SHA-256: $(sha256sum "$INPUT" | awk '{print $1}')"
  echo "Command: $BINARY -m %.3g $INPUT"
  echo
  echo "GDB report:"
} > "$REPORT"

set +e
timeout 30s gdb -q -batch \
  -ex 'set pagination off' -ex run -ex 'bt 25' -ex quit \
  --args "$BINARY" -m '%.3g' "$INPUT" >> "$REPORT" 2>&1
RUN_STATUS=$?

if grep -q 'Could not trace the inferior process' "$REPORT"; then
  {
    echo
    echo "GDB could not attach on this host; direct execution follows."
    echo
    echo "Direct execution report:"
  } >> "$REPORT"
  timeout 30s "$BINARY" -m '%.3g' "$INPUT" >> "$REPORT" 2>&1
  RUN_STATUS=$?
fi

if grep -Eq 'Program received signal SIGSEGV|UndefinedBehaviorSanitizer:.*SEGV|SUMMARY:UndefinedBehaviorSanitizer: SEGV' "$REPORT"; then
  echo "Result: REPRODUCED SIGSEGV" >> "$REPORT"
else
  echo "Result: NOT CONFIRMED (runner status $RUN_STATUS)" >> "$REPORT"
fi

echo "Report: $REPORT"
