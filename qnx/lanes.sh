#!/usr/bin/env bash
# Reproduce every committed QNX lane in evidence/qnx/ (QNX 8.0 x86_64 guest, QEMU TCG). Needs the QNX SDP 8.0 in
# ~/qnx800 (docs/SETUP_QNX.md) and, on macOS, Docker Desktop (the SDP host tools are Linux binaries).
#   bash qnx/lanes.sh            # secure + faults + agreement + codelab (uses the committed generated policy)
#   LS_COLLECT=1 bash qnx/lanes.sh   # also re-collect the secpolgenerate policy from an open image first
# Includes the open-vs-secure comparison (qnx/open_vs_secure.sh: same hostile actions on both images).
# No timing is measured or written. Each lane writes scrubbed evidence and runs tools/qnx_log_check.py.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export QNX_ARCH=x86_64
PY=(env PYTHONPATH="$ROOT" "$ROOT/.venv/bin/python")
bash qnx/build.sh
if [ "${LS_COLLECT:-0}" = 1 ]; then
  LS_SECPOL=open bash qnx/mkimage.sh
  "${PY[@]}" -m qnx.target_lane --arch x86_64 --run x86_64-tcg-open --profile open   # -> qnx/secpol/generated/x86_64.pol
fi
bash qnx/open_vs_secure.sh          # open image + secure image, same hostile actions -> evidence/qnx/open_vs_secure.json
LS_SECPOL=secure bash qnx/mkimage.sh
# The secure lane writes a fresh evidence/qnx/trace_order_qnx-help-<hash>.json (the hash names that run's incident):
# drop the previous run's file so stale traces do not pile up next to it or get listed in SHA256SUMS.
rm -f evidence/qnx/trace_order_qnx-help-*.json
"${PY[@]}" -m qnx.target_lane --arch x86_64 --run x86_64-tcg-secure --profile secure
"${PY[@]}" -m qnx.target_lane --arch x86_64 --run x86_64-tcg-faults --profile faults --reps "${LANE_REPS:-20}"
"${PY[@]}" -m qnx.io_agreement --run x86_64-tcg-secure
"${PY[@]}" -m qnx.feature_evidence --lane evidence/qnx/x86_64-tcg-secure
bash qnx/mkimage_codelab.sh
"${PY[@]}" -m qnx.codelab_lane
"${PY[@]}" -m tools.sha256sums write evidence/qnx
bash tools/licence_guard.sh
