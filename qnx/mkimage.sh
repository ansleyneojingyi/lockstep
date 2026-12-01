#!/usr/bin/env bash
# Build the QNX 8.0 QEMU image with Lockstep in the IFS (INSTANT-ON, qnx/image/snippets/ifs_start.custom).
#   bash qnx/mkimage.sh          # on macOS re-runs itself in the build container (qnx/docker_build.sh image)
# env: LS_SECPOL=no|open|secure (mkqnximage --secpol; default no), QNX_ARCH=aarch64le|x86_64,
#      LS_WEIGHTS=<.lsw> (default ml/artifacts/v1/policy.lsw), LS_CALIB=<calib.json> (default next to weights),
#      LS_HELP_HEAD=<.lsh> (default help_head.lsh next to the weights; staged as /proc/boot/help_head.lsh)
# Output: build/qnx-image-<arch>/output/ (gitignored; never committed).
# Policies (docs/QNX_BUILD.md §2):
#   open   -> qnx/secpol/lockstep.pol alone is the base policy; secpolgenerate records what every type uses.
#   secure -> qnx/secpol/merge.py: qnx/secpol/generated/<arch>.pol (collected from the open image) + lockstep.pol,
#             filtered (no bus/network/takeover rights for policy_t/ghost_t) -> build/.../stage/lockstep_full.pol.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
QNX_SDP="${QNX_SDP:-$HOME/qnx800}"
ARCH="${QNX_ARCH:-aarch64le}"
MODE="${LS_SECPOL:-no}"
WEIGHTS="${LS_WEIGHTS:-}"; [ -n "$WEIGHTS" ] || WEIGHTS="$ROOT/ml/artifacts/v1/policy.lsw"
CALIB="${LS_CALIB:-}"; [ -n "$CALIB" ] || CALIB="$(dirname "$WEIGHTS")/calib.json"
WORK="$ROOT/build/qnx-image-$ARCH"
STAGE="$WORK/stage"

if [ -z "${QNX_HOST:-}" ]; then
  if [ "$(uname -s)" = "Darwin" ]; then exec bash "$ROOT/qnx/docker_build.sh" image; fi
  # shellcheck disable=SC1091
  source "$QNX_SDP/qnxsdp-env.sh" >/dev/null
fi
command -v mkqnximage >/dev/null || { echo "ERROR: mkqnximage not found" >&2; exit 2; }
[ -x "$ROOT/build/qnx-$ARCH/rt_core" ] || bash "$ROOT/qnx/build.sh"
[ -f "$WEIGHTS" ] || { echo "ERROR: weights $WEIGHTS missing (ML owns ml/artifacts)" >&2; exit 2; }

mkdir -p "$STAGE" "$WORK/local/snippets"
cp "$ROOT/build/qnx-$ARCH/"{rt_core,policy,policy_io,console_cli,adversary_policy,ls_probe} "$STAGE/"
cp "$WEIGHTS" "$STAGE/policy.lsw"
if [ -f "$CALIB" ]; then cp "$CALIB" "$STAGE/calib.json"
else
  # No calibration from ML yet: the policy runs with help requests disabled (threshold < 0) — stated, not faked.
  echo '{"threshold": -1, "note": "no calib.json available at image build; help requests disabled"}' > "$STAGE/calib.json"
fi
# HELP-IQ-1: the learned help head; policy_main.c picks up <dir of --calib>/help_head.lsh, i.e. /proc/boot/help_head.lsh.
HEAD="${LS_HELP_HEAD:-$(dirname "$WEIGHTS")/help_head.lsh}"
[ -f "$HEAD" ] || { echo "ERROR: help head $HEAD missing (python -m evalx.helpiq writes it; HELP-IQ-1)" >&2; exit 2; }
cp "$HEAD" "$STAGE/help_head.lsh"
# provenance of what went into /proc/boot (sha256 of the staged data files; compared by qnx/io_agreement.py)
( cd "$STAGE" && sha256sum policy.lsw calib.json help_head.lsh > staged_data.sha256 )
# Our snippets are the only non-placeholder ones; stale copies of renamed snippets would be concatenated too.
for f in "$WORK/local/snippets/"*.custom; do
  [ -e "$f" ] || continue
  grep -q "Lockstep" "$f" && [ ! -e "$ROOT/qnx/image/snippets/$(basename "$f")" ] && mv "$f" "$WORK/$(basename "$f").stale"
done
for f in "$ROOT/qnx/image/snippets/"*.custom; do
  sed "s#__STAGE__#$STAGE#g" "$f" > "$WORK/local/snippets/$(basename "$f")"
done
SEC=(--secpol="$MODE")
case "$MODE" in
  no) SEC+=(--policy=none) ;;
  open|develop)
    cp "$ROOT/qnx/secpol/lockstep.pol" "$STAGE/lockstep.pol"
    SEC+=(--policy="$STAGE/lockstep.pol") ;;
  secure)
    GEN="$ROOT/qnx/secpol/generated/$ARCH.pol"
    [ -f "$GEN" ] || { echo "ERROR: $GEN missing: build+run the open image first (docs/QNX_BUILD.md §2)" >&2; exit 2; }
    python3 "$ROOT/qnx/secpol/merge.py" --generated "$GEN" --lockstep "$ROOT/qnx/secpol/lockstep.pol" \
      --out "$STAGE/lockstep_full.pol" --report "$STAGE/merge_report.json"
    secpolcompile -o "$STAGE/lockstep_full.bin" "$STAGE/lockstep_full.pol"   # fail early with a readable error
    SEC+=(--policy="$STAGE/lockstep_full.pol") ;;
esac
cd "$WORK"
# mkqnximage concatenates snippet groups in glob order; under a UTF-8 locale bash collation ignores the "~" and
# runs e.g. ifs_start.~30 (startup.sh) BEFORE ifs_start.60.opt_secpol (secpolpush). Force the C locale.
export LC_ALL=C LANG=C
set -x
mkqnximage --noprompt --force --type=qemu --arch="$ARCH" --hostname=lockstep --ram=1G --cpu=2 "${SEC[@]}" --build
set +x
ls -la "$WORK/output"
