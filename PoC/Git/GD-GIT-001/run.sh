#!/usr/bin/env bash
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd)
INPUT="$SCRIPT_DIR/input"
BINARY="$ROOT/benchmarks/git/git/drivers/1_apply/git"
REPORT="${1:-$SCRIPT_DIR/report.txt}"
WORKDIR=$(mktemp -d "${TMPDIR:-/tmp}/graphdissect-git-poc.XXXXXX")
trap 'rm -rf -- "$WORKDIR"' EXIT

git -C "$WORKDIR" init -q

{
  echo "PoC: GD-GIT-001"
  echo "Target: Git apply"
  echo "Input: $INPUT"
  echo "SHA-256: $(sha256sum "$INPUT" | awk '{print $1}')"
  echo "Command: $BINARY -c core.pager=cat -c advice.detachedHead=false -c advice.statusHints=false apply $INPUT"
  echo "Working directory: $WORKDIR"
  echo
  echo "GDB report:"
} > "$REPORT"

set +e
timeout 30s gdb -q -batch \
  -ex 'set pagination off' \
  -ex run \
  -ex 'bt 25' \
  -ex quit \
  --args "$BINARY" -c core.pager=cat -c advice.detachedHead=false \
  -c advice.statusHints=false apply "$INPUT" >> "$REPORT" 2>&1
GDB_STATUS=$?

if grep -q 'Could not trace the inferior process' "$REPORT"; then
  {
    echo
    echo "GDB could not attach on this host; direct execution follows."
    echo
    echo "Direct execution report:"
  } >> "$REPORT"
  (
    cd "$WORKDIR" || exit 125
    timeout 30s "$BINARY" -c core.pager=cat -c advice.detachedHead=false \
      -c advice.statusHints=false apply "$INPUT"
  ) >> "$REPORT" 2>&1
  RUN_STATUS=$?
else
  RUN_STATUS=$GDB_STATUS
fi

if grep -Eq 'Program received signal SIGSEGV|UndefinedBehaviorSanitizer:.*SEGV|SUMMARY:UndefinedBehaviorSanitizer: SEGV' "$REPORT"; then
  echo "Result: REPRODUCED SIGSEGV" >> "$REPORT"
else
  echo "Result: NOT CONFIRMED (runner status $RUN_STATUS)" >> "$REPORT"
fi

echo "Report: $REPORT"
