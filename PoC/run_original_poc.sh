#!/usr/bin/env bash
set -u

REPORT=$1
INPUT=$2
BINARY=$3
WORKDIR=$4
shift 4

RUN_DIR=$(mktemp -d "${TMPDIR:-/tmp}/graphdissect-original-poc.XXXXXX")
OUTPUT="$RUN_DIR/out.h5"
trap 'rm -rf -- "$RUN_DIR"' EXIT

ARGS=()
for arg in "$@"; do
  case "$arg" in
    __INPUT__) ARGS+=("$INPUT") ;;
    __OUTPUT__) ARGS+=("$OUTPUT") ;;
    *) ARGS+=("$arg") ;;
  esac
done

mkdir -p "$(dirname "$REPORT")"
{
  echo "Input: $INPUT"
  echo "SHA-256: $(sha256sum "$INPUT" | awk '{print $1}')"
  printf 'Command: %q' "$BINARY"
  printf ' %q' "${ARGS[@]}"
  echo
  echo "Working directory: $WORKDIR"
  echo
  echo "GDB report:"
} > "$REPORT"

if [[ ! -x "$BINARY" ]]; then
  echo "Result: NOT RUN (binary not found: $BINARY)" >> "$REPORT"
  echo "Report: $REPORT"
  exit 0
fi

set +e
timeout 30s gdb -q -batch \
  -ex 'set pagination off' -ex "cd $WORKDIR" -ex run -ex 'bt 25' -ex quit \
  --args "$BINARY" "${ARGS[@]}" >> "$REPORT" 2>&1
RUN_STATUS=$?

if grep -q 'Could not trace the inferior process' "$REPORT"; then
  {
    echo
    echo "GDB could not attach on this host; direct execution follows."
    echo
    echo "Direct execution report:"
  } >> "$REPORT"
  (cd "$WORKDIR" && timeout 30s "$BINARY" "${ARGS[@]}" >> "$REPORT" 2>&1)
  RUN_STATUS=$?
fi

if grep -Eq 'Program received signal|UndefinedBehaviorSanitizer:|SUMMARY:UndefinedBehaviorSanitizer:' "$REPORT"; then
  echo "Result: REPRODUCED recorded failure (runner status $RUN_STATUS)" >> "$REPORT"
else
  echo "Result: NOT CONFIRMED (runner status $RUN_STATUS)" >> "$REPORT"
fi

echo "Report: $REPORT"
