#!/usr/bin/env bash
# Default command of docker/host.Dockerfile: the whole no-QNX host story in one run, then a summary.
#   1. make demo-host     real multi-process run (STS bus emulator <-> rt_core <-> policy) over real sockets
#   2. verify build/demo  the demo's own hash-chained logs re-check
#   3. make test          C suites + pytest
#   4. make verify        re-derive every committed evidence number (no QNX needed)
#   5. licence guard      no QNX SDP artefacts, no QNX timing
# Every step runs even if an earlier one failed; the exit code is non-zero if any failed.
set -uo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
LOG=build/docker-demo
mkdir -p "$LOG"
declare -a NAMES=() RCS=()

step() {  # step <name> <cmd...>
  local name=$1; shift
  printf '\n\033[1m==== %s\033[0m  $ %s\n' "$name" "$*"
  "$@" 2>&1 | tee "$LOG/$name.log"
  local rc=${PIPESTATUS[0]}
  NAMES+=("$name"); RCS+=("$rc")
}

step demo-host     make --no-print-directory demo-host SEED="${SEED:-1}"
step demo-verify   env PYTHONPATH=. "$PY" -m tools.verify -q build/demo
step test          make --no-print-directory test
step verify        make --no-print-directory verify
step licence-guard bash tools/licence_guard.sh

printf '\n\033[1m==== SUMMARY (Lockstep host demo in Docker; no QNX inside this image)\033[0m\n'
fail=0
for i in "${!NAMES[@]}"; do
  st=PASS; [[ ${RCS[$i]} == 0 ]] || { st="FAIL (rc=${RCS[$i]})"; fail=1; }
  printf '  %-14s %s\n' "${NAMES[$i]}" "$st"
done
echo
grep -h "per-test:" "$LOG/test.log" | sed 's/^ */  tests          /' | sed 's/  -> .*//' || true
grep -h "^\[verify\] total:" "$LOG/verify.log" | sed 's/^\[verify\] total:/  evidence       /' || true
grep -h "^\[verify\] total:" "$LOG/demo-verify.log" | sed 's/^\[verify\] total:/  demo outputs   /' || true
if [[ -f build/demo/run.json ]]; then
  "$PY" - <<'EOF' || true
import json, os
r = json.load(open("build/demo/run.json"))
line = f"result={r.get('result')}"
if os.path.exists("build/demo/driver_result.json"):
    d = json.load(open("build/demo/driver_result.json"))
    eps = d.get("episodes", [])
    asks = sum(len(e.get("asks", [])) for e in eps)
    kinds = d.get("decision_log", {}).get("kinds", {})
    line += (f", {len(eps)} episodes, {asks} held HELP asks answered by the operator, decision log "
             f"{d.get('decision_log', {}).get('records', '?')} hash-chained records "
             f"(HELP={kinds.get('HELP', 0)}, RESOLVE={kinds.get('RESOLVE', 0)})")
print("  demo (this run) " + line + "  -> build/demo/")
EOF
fi
echo
# Counts from THIS container's run (not the committed numbers the README badges show).
if [[ -f build/test-results/ledger_entry.json ]]; then
  "$PY" - <<'EOF' || true
import json
t = json.load(open("build/test-results/ledger_entry.json")).get("totals", {})
print("  tests (this run) " + ", ".join(f"{t[k]} {k}" for k in ("passed", "failed", "skipped", "error") if t.get(k)))
EOF
fi
grep -h "^\[licence-guard\] scanned" "$LOG/licence-guard.log" | sed 's/^\[licence-guard\]/  licence guard   /' || true
echo
echo "  The README badges show the COMMITTED evidence; the 'evidence' line above is this container re-checking it."
echo
echo "  [QNX] lines come from committed QNX 8.0 target logs (evidence/qnx/); this container only re-checks them."
echo "  Reproducing them needs your own QNX SDP 8.0 licence: make qnx-lanes (docs/SETUP_QNX.md)."
exit $fail
