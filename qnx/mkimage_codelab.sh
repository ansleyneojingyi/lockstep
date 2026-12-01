#!/usr/bin/env bash
# Build a plain QNX 8.0 QEMU image for the codelab "Drive a robot arm's servo bus from QNX 8.0" (BD-1, QNX-SEC):
# mkqnximage defaults (--secpol=no, no Lockstep) + the codelab's qcc-built sts-rm, stsctl, servo_wave in /proc/boot.
#   bash qnx/mkimage_codelab.sh        # on macOS re-runs itself in the build container
# env: QNX_ARCH=x86_64 (default) | aarch64le. Binaries: make -C devpost/codelab/qnx-servo-bus-driver/src qnx
# Output: build/qnx-image-codelab-<arch>/output/ (gitignored; never committed). Driven by qnx/codelab_lane.py.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
QNX_SDP="${QNX_SDP:-$HOME/qnx800}"
ARCH="${QNX_ARCH:-x86_64}"
SRC="$ROOT/devpost/codelab/qnx-servo-bus-driver/src"
WORK="$ROOT/build/qnx-image-codelab-$ARCH"
if [ -z "${QNX_HOST:-}" ]; then
  if [ "$(uname -s)" = "Darwin" ]; then QNX_ARCH="$ARCH" exec bash "$ROOT/qnx/docker_build.sh" run -- "bash qnx/mkimage_codelab.sh"; fi
  # shellcheck disable=SC1091
  source "$QNX_SDP/qnxsdp-env.sh" >/dev/null
fi
make -C "$SRC" qnx QNX_ARCH="$ARCH"
mkdir -p "$WORK/local/snippets"
cat > "$WORK/local/snippets/ifs_files.custom" <<EOF
# codelab binaries (qcc -Wall -Wextra -Werror, devpost/codelab/qnx-servo-bus-driver/src/Makefile 'qnx')
[perms=0555] sts-rm=$SRC/build/qnx-$ARCH/sts-rm
[perms=0555] stsctl=$SRC/build/qnx-$ARCH/stsctl
[perms=0555] servo_wave=$SRC/build/qnx-$ARCH/servo_wave
EOF
cd "$WORK"
export LC_ALL=C LANG=C
mkqnximage --noprompt --force --type=qemu --arch="$ARCH" --hostname=stslab --ram=1G --cpu=2 --build
ls -la "$WORK/output"
