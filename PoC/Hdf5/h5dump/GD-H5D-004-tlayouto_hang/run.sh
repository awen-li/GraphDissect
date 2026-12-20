#!/usr/bin/env bash
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../../../" && pwd)
INPUT="$SCRIPT_DIR/input"
BINARY="$ROOT/benchmarks/hdf5/h5dump/drivers/2_B/h5dump"
REPORT="${1:-$SCRIPT_DIR/report.txt}"
RUN_DIR=$(mktemp -d "${TMPDIR:-/tmp}/graphdissect-h5dump-hang.XXXXXX")
OUTPUT="$RUN_DIR/stdout.txt"
PID=""

cleanup() {
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    kill -KILL "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -rf -- "$RUN_DIR"
}
trap cleanup EXIT

{
  echo "PoC: GD-H5D-004-tlayouto_hang"
  echo "Target: HDF5 h5dump -B"
  echo "Input: $INPUT"
  echo "SHA-256: $(sha256sum "$INPUT" | awk '{print $1}')"
  echo "Command: $BINARY -B $INPUT"
  echo "Timeout criterion: process remains active after 10 seconds"
  echo
} > "$REPORT"

if [[ ! -x "$BINARY" ]]; then
  echo "Result: NOT RUN (binary not found: $BINARY)" >> "$REPORT"
  exit 0
fi

set +e
START_MS=$(date +%s%3N)
"$BINARY" -B "$INPUT" >"$OUTPUT" 2>&1 &
PID=$!
sleep 2

{
  echo "Process after 2 seconds:"
  ps -p "$PID" -o pid=,stat=,etime=,cmd= 2>/dev/null || true
  echo "Output bytes after 2 seconds: $(stat -c %s "$OUTPUT")"
  echo
  echo "GDB report after 2 seconds:"
} >> "$REPORT"

if kill -0 "$PID" 2>/dev/null; then
  timeout 20s gdb -q -batch \
    -ex 'set pagination off' \
    -ex "attach $PID" \
    -ex 'thread apply all bt 25' \
    -ex detach -ex quit >> "$REPORT" 2>&1
  GDB_STATUS=$?
else
  GDB_STATUS=125
  echo "Process exited before GDB inspection (status $GDB_STATUS)" >> "$REPORT"
fi

sleep 8
END_MS=$(date +%s%3N)
OUTPUT_BYTES=$(stat -c %s "$OUTPUT")
if kill -0 "$PID" 2>/dev/null; then
  echo "Process after 10 seconds: still running" >> "$REPORT"
  echo "Output bytes after 10 seconds: $OUTPUT_BYTES" >> "$REPORT"
  echo "Result: REPRODUCED deterministic hang/timeout (GDB status $GDB_STATUS; elapsed $((END_MS-START_MS)) ms)" >> "$REPORT"
else
  wait "$PID"
  RUN_STATUS=$?
  echo "Process exited before 10 seconds with status $RUN_STATUS" >> "$REPORT"
  echo "Output bytes before exit: $OUTPUT_BYTES" >> "$REPORT"
  echo "Result: NOT CONFIRMED as a 10-second hang" >> "$REPORT"
fi

{
  echo
  echo "Output prefix (first 20 lines):"
  sed -n '1,20p' "$OUTPUT"
  echo
  echo "Output suffix (last 10 lines):"
  tail -n 10 "$OUTPUT"
} >> "$REPORT"

echo "Report: $REPORT"
