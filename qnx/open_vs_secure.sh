#!/usr/bin/env bash
# Open image vs secure image (QNX 8.0 x86_64 guest, QEMU TCG): run the SAME hostile actions as policy_t on the
# open image (mkqnximage --secpol=open, secpolgenerate: records, never denies) and on the secure image
# (--secpol=secure, qnx/secpol/merge.py), then tabulate the outcome per action and image.
#   bash qnx/open_vs_secure.sh       (make qnx-open-vs-secure; also part of make qnx-lanes)
# Writes evidence/qnx/open_vs_secure/{hostile_actions.jsonl,boot_console_<image>.txt,lane_<image>.json} and
# evidence/qnx/open_vs_secure.json (tools/qnx_open_vs_secure.py), refreshes evidence/qnx/summary_qnx.json.
# Outcomes only (allowed/denied + errno/status), no timing. Leaves the SECURE image in build/qnx-image-x86_64/.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export QNX_ARCH=x86_64
PY=(env PYTHONPATH="$ROOT" "$ROOT/.venv/bin/python")
bash qnx/build.sh
LS_SECPOL=open bash qnx/mkimage.sh
"${PY[@]}" -m qnx.target_lane --arch x86_64 --run x86_64-tcg-ovs-open --profile hostile --image open
LS_SECPOL=secure bash qnx/mkimage.sh
"${PY[@]}" -m qnx.target_lane --arch x86_64 --run x86_64-tcg-ovs-secure --profile hostile --image secure
"${PY[@]}" -m tools.qnx_open_vs_secure
"${PY[@]}" -m qnx.feature_evidence --lane evidence/qnx/x86_64-tcg-secure >/dev/null   # summary_qnx.json items
"${PY[@]}" -m tools.sha256sums write evidence/qnx
# the licence guard runs after this script (make qnx-open-vs-secure; qnx/lanes.sh at its end)
