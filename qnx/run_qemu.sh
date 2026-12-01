#!/usr/bin/env bash
# Boot the Lockstep QNX image in QEMU and run the target lane (qnx/target_lane.py): starts sim.bus_emulator,
# boots with UART #2 -> -chardev socket to the emulator, drives the guest console, writes scrubbed evidence to
# evidence/qnx/<run>/ and runs tools/qnx_log_check.py.
#   bash qnx/run_qemu.sh [RUN_NAME]     env: QNX_ARCH=x86_64|aarch64le (default x86_64, see docs/QNX_BUILD.md),
#                                            QEMU_ACCEL=tcg|hvf|kvm
#                                            LANE_PROFILE=open|secure|faults (default secure; image must match:
#                                            open -> LS_SECPOL=open image, secure/faults -> LS_SECPOL=secure)
#                                            LANE_REPS=20 (faults profile)
# Image must exist: bash qnx/mkimage.sh (QNX_ARCH=... LS_WEIGHTS=...).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ARCH="${QNX_ARCH:-x86_64}"
RUN="${1:-$ARCH-lane-$(date +%Y%m%d-%H%M%S)}"
[ -f "$ROOT/build/qnx-image-$ARCH/output/ifs.bin" ] || { echo "ERROR: no image for $ARCH (run qnx/mkimage.sh)" >&2; exit 2; }
ACCEL_ARGS=(); [ -n "${QEMU_ACCEL:-}" ] && ACCEL_ARGS=(--accel "$QEMU_ACCEL")
cd "$ROOT"
PYTHONPATH="$ROOT" "$ROOT/.venv/bin/python" -m qnx.target_lane --arch "$ARCH" --run "$RUN" --profile "${LANE_PROFILE:-secure}" --reps "${LANE_REPS:-20}" ${ACCEL_ARGS[@]+"${ACCEL_ARGS[@]}"}
