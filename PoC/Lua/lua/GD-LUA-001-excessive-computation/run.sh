#!/usr/bin/env bash
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../../../" && pwd)
INPUT="$SCRIPT_DIR/input"
BINARY="${LUA_BINARY:-$ROOT/benchmarks/lua/lua/drivers/4_e_print_1/lua}"
REPORT="${1:-$SCRIPT_DIR/report.txt}"
TIMEOUT_SECONDS="${TIMEOUT_SECONDS:-180}"
RUN_DIR=$(mktemp -d "$ROOT/.work-tmp/lua-poc.XXXXXX")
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
  echo "PoC: GD-LUA-001-excessive-computation"
  echo "Target: Lua driver 4_e_print_1"
  echo "Input: $INPUT"
  echo "SHA-256: $(sha256sum "$INPUT" | awk '{print $1}')"
  echo "Command: $BINARY -e print(1) $INPUT"
  echo "Timeout criterion: process remains active after $TIMEOUT_SECONDS seconds"
  echo
} > "$REPORT"

if [[ ! -x "$BINARY" ]]; then
  echo "Result: NOT RUN (binary not found: $BINARY)" >> "$REPORT"
  exit 0
fi

START_MS=$(date +%s%3N)
"$BINARY" -e 'print(1)' "$INPUT" >"$OUTPUT" 2>&1 &
PID=$!
sleep 2

{
  echo "Process after 2 seconds:"
  ps -p "$PID" -o pid=,stat=,etime=,cmd= 2>/dev/null || true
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
  echo "Process exited before GDB inspection" >> "$REPORT"
fi

DEADLINE=$((SECONDS + TIMEOUT_SECONDS))
while kill -0 "$PID" 2>/dev/null && (( SECONDS < DEADLINE )); do
  sleep 1
done

END_MS=$(date +%s%3N)
OUTPUT_BYTES=$(stat -c %s "$OUTPUT")
if kill -0 "$PID" 2>/dev/null; then
  kill -KILL "$PID" 2>/dev/null || true
  wait "$PID" 2>/dev/null || true
  echo "Process after $TIMEOUT_SECONDS seconds: still running" >> "$REPORT"
  echo "Output bytes: $OUTPUT_BYTES" >> "$REPORT"
  echo "Result: REPRODUCED deterministic excessive-computation timeout (GDB status $GDB_STATUS; elapsed $((END_MS-START_MS)) ms)" >> "$REPORT"
else
  wait "$PID" 2>/dev/null
  RUN_STATUS=$?
  echo "Process exited before $TIMEOUT_SECONDS seconds with status $RUN_STATUS" >> "$REPORT"
  echo "Output bytes: $OUTPUT_BYTES" >> "$REPORT"
  echo "Result: NOT CONFIRMED at this timeout threshold" >> "$REPORT"
fi

{
  echo
  echo "Classification: resource-exhaustion/excessive-computation path; not a memory-safety crash."
  echo "Input behavior: derived from testes/big.lua and requests lim = 94^18 + 1000 loop iterations."
  echo "Output prefix (first 10 lines):"
  sed -n '1,10p' "$OUTPUT"
} >> "$REPORT"

echo "Report: $REPORT"
