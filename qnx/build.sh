#!/usr/bin/env bash
# Cross-compile Lockstep (core + runtime) for QNX 8.0 with qcc. Needs the QNX SDP 8.0 (docs/QNX_BUILD.md).
#   QNX_SDP=~/qnx800 bash qnx/build.sh            # native: host tools for macOS are not shipped by QNX,
#   LS_QNX_DOCKER=1  bash qnx/build.sh            # so on macOS this re-runs itself inside the docker-mac image
# Output: build/qnx-<arch>/{rt_core,policy,console_cli}  (never committed; licence guard rejects QNX ELFs)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
QNX_SDP="${QNX_SDP:-$HOME/qnx800}"
ARCH="${QNX_ARCH:-aarch64le}"
case "$ARCH" in aarch64le) VARIANT=gcc_ntoaarch64le ;; x86_64) VARIANT=gcc_ntox86_64 ;; *) echo "bad QNX_ARCH" >&2; exit 2 ;; esac

if [ -z "${QNX_HOST:-}" ]; then
  if [ -f "$QNX_SDP/qnxsdp-env.sh" ] && [ "$(uname -s)" = "Linux" ]; then
    # shellcheck disable=SC1091
    source "$QNX_SDP/qnxsdp-env.sh" >/dev/null
  elif [ "$(uname -s)" = "Darwin" ]; then
    exec bash "$ROOT/qnx/docker_build.sh" build
  else
    echo "ERROR: QNX SDP not found at $QNX_SDP (see docs/SETUP_QNX.md). Nothing was built." >&2; exit 2
  fi
fi
command -v qcc >/dev/null || { echo "ERROR: qcc not on PATH after sourcing qnxsdp-env.sh" >&2; exit 2; }

OUT="$ROOT/build/qnx-$ARCH"
mkdir -p "$OUT"
CFLAGS=(-V"$VARIANT" -std=gnu11 -O2 -g -Wall -Wextra -Werror -ffp-contract=off -D_QNX_SOURCE -I"$ROOT/core" -I"$ROOT/runtime")
# core sources = the SRCS list of core/Makefile (single source of truth; core/ gains files over time)
read -r -a CORE_NAMES <<< "$(sed -n 's/^SRCS[[:space:]]*:=[[:space:]]*//p' "$ROOT/core/Makefile")"
[ "${#CORE_NAMES[@]}" -gt 0 ] || { echo "ERROR: cannot read SRCS from core/Makefile" >&2; exit 2; }
CORE=(); for n in "${CORE_NAMES[@]}"; do CORE+=("$ROOT/core/$n"); done
PLAT=("$ROOT/runtime/plat_qnx.c" "$ROOT/runtime/plat_bus.c")
OBJ="$OUT/obj"; mkdir -p "$OBJ"
cc1() { echo "qcc $1"; qcc "${CFLAGS[@]}" -c "$1" -o "$OBJ/$(basename "$1" .c).o"; }   # one TU per call
for f in "${CORE[@]}" "${PLAT[@]}" "$ROOT"/runtime/{rt_core_main,policy_main,console_cli,sts_link}.c; do cc1 "$f"; done
qcc "${CFLAGS[@]}" -I"$ROOT/tests/c" -c "$ROOT/tests/c/adversary_policy.c" -o "$OBJ/adversary_policy.o"
COREO=(); for n in "${CORE_NAMES[@]}"; do COREO+=("$OBJ/${n%.c}.o"); done
COREO+=("$OBJ/plat_qnx.o" "$OBJ/plat_bus.o")
qcc -V"$VARIANT" -o "$OUT/rt_core" "$OBJ/rt_core_main.o" "$OBJ/sts_link.o" "${COREO[@]}" -lsecpol -lsocket
qcc -V"$VARIANT" -o "$OUT/policy" "$OBJ/policy_main.o" "${COREO[@]}" -lsecpol -lsocket
qcc -V"$VARIANT" -o "$OUT/console_cli" "$OBJ/console_cli.o" "${COREO[@]}" -lsecpol -lsocket
qcc -V"$VARIANT" -o "$OUT/adversary_policy" "$OBJ/adversary_policy.o" "${COREO[@]}" -lsecpol -lsocket
# QNX-only target probe (secure-image lane): open/socket/setprio/help_hold under a chosen secpol type
cc1 "$ROOT/qnx/probe/ls_probe.c"
qcc -V"$VARIANT" -o "$OUT/ls_probe" "$OBJ/ls_probe.o" "${COREO[@]}" -lsecpol -lsocket
# policy_io: runtime/policy_main.c UNCHANGED, every ls_plat_send routed through qnx/probe/ls_io_tap.c, which prints the
# policy's message inputs/outputs as raw bytes (no timing) for the host<->QNX agreement check (qnx/io_agreement.py)
echo "qcc policy_main.c (-Dls_plat_send=ls_tap_send)"
qcc "${CFLAGS[@]}" -Dls_plat_send=ls_tap_send -c "$ROOT/runtime/policy_main.c" -o "$OBJ/policy_io_main.o"
cc1 "$ROOT/qnx/probe/ls_io_tap.c"
qcc -V"$VARIANT" -o "$OUT/policy_io" "$OBJ/policy_io_main.o" "$OBJ/ls_io_tap.o" "${COREO[@]}" -lsecpol -lsocket
# provenance: the exact sources compiled (qnx/io_agreement.py checks the host replay builds the same ones)
( cd "$ROOT" && sha256sum runtime/policy_main.c $(printf 'core/%s ' "${CORE_NAMES[@]}") core/*.h > "$OUT/sources.sha256" )
echo "built: $(ls "$OUT")"
