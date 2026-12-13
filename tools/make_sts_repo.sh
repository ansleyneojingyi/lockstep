#!/usr/bin/env bash
# Assemble the standalone sts-resmgr repository (our 2nd hackathon entry, Low-level Software) as a LOCAL directory:
#
#   bash tools/make_sts_repo.sh                          # -> build/sts-resmgr-repo/ (its own git repo, one commit)
#   STS_REPO_URL=https://github.com/you/sts-resmgr bash tools/make_sts_repo.sh
#                                                        # ... and fill {{STS_REPO_URL}} in the codelab copy
#   bash tools/make_sts_repo.sh --no-check               # skip running the host checker on the result
#
# Layout of the result:
#   LICENSE                 Apache-2.0 (the same text as this repository's)
#   README.md               what it is, quick start, evidence, status
#   NOTICE-QNX.md           trademark + "no SDP files" notice
#   src/                    driver, protocol, bus, stsctl, servo_wave, the emulator (src/sts_emu.py), check.sh
#   codelab/qnx-servo-bus-driver.md    the codelab text (its code is ../src)
#   evidence/qnx-x86_64/    the QNX 8.0 target transcript the codelab and the Devpost text quote (+ SHA256SUMS)
#
# The emulator stays in src/ because the codelab's step 2 tells readers to `cd sts-lab/src` and run it from there.
# This script never pushes and never creates a remote. Publishing is the repo owner's step:
#   cd build/sts-resmgr-repo && git remote add origin <your new empty public repo> && git push -u origin main
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
CHECK=1
[[ "${1:-}" == "--no-check" ]] && CHECK=0
CL="$ROOT/devpost/codelab/qnx-servo-bus-driver"
EV="$ROOT/evidence/qnx/codelab-x86_64"
OUT="$ROOT/build/sts-resmgr-repo"

rm -rf "$OUT"
mkdir -p "$OUT/src" "$OUT/codelab" "$OUT/evidence/qnx-x86_64"
cp LICENSE "$OUT/LICENSE"
# sources: everything the codelab lists, never a build/ directory
( cd "$CL/src" && git ls-files --cached --others --exclude-standard . ) | while IFS= read -r f; do
  mkdir -p "$OUT/src/$(dirname "$f")"; cp -p "$CL/src/$f" "$OUT/src/$f"
done
cp "$CL/qnx-servo-bus-driver.md" "$OUT/codelab/qnx-servo-bus-driver.md"
if [[ -n "${STS_REPO_URL:-}" ]]; then
  sed -i.bak "s|{{STS_REPO_URL}}|${STS_REPO_URL}|g" "$OUT/codelab/qnx-servo-bus-driver.md" && rm -f "$OUT/codelab/qnx-servo-bus-driver.md.bak"
fi
cp "$EV/transcript.json" "$EV/SHA256SUMS" "$OUT/evidence/qnx-x86_64/"

cat > "$OUT/NOTICE-QNX.md" <<'EOF'
# QNX notice

- **QNX** and related marks are trademarks of BlackBerry Limited. sts-resmgr is an independent hackathon project
  and is not affiliated with, sponsored or endorsed by QNX or BlackBerry. **Feetech** is a trademark of its owner;
  this project is not affiliated with Feetech.
- **Nothing from the QNX Software Development Platform is in this repository**: no SDP headers or libraries, no QNX
  binaries, no images. Building `sts-rm` for QNX needs your own QNX SDP 8.0 and licence (for example the free,
  non-commercial QNX Everywhere licence).
- **No QNX performance data is published.** The committed target transcript is a functional record (commands and
  their output), with no timing.
EOF

cat > "$OUT/README.md" <<'EOF'
# sts-resmgr

**A Feetech STS serial-bus servo driver as a QNX 8.0 resource manager, with a byte-level bus emulator and a codelab.**

Low-cost robot arms such as the open-source SO-100/SO-101 move with Feetech STS servos: six of them share one
half-duplex serial line. `sts-rm` turns that bus into files on QNX 8.0:

```text
/dev/sts/servo1   cat it to read the servo; echo "goal 2600" to move it; or devctl()
/dev/sts/servo2
...
/dev/sts/bus      the driver's own counters: packets, timeouts, retries, checksum errors
```

You need no robot and no serial adapter: `src/sts_emu.py` emulates six servos byte for byte (Python 3 standard
library), on a TCP port that a host program or a QEMU guest UART connects to, with optional faults (corrupted
replies, line noise, a silent servo).

## Quick start (host only, no QNX)
```bash
cd src
make            # stsctl and the protocol unit tests, with your host C compiler
./check.sh      # 14 checks: protocol, the emulated bus, corrupted / noisy / silent servos
```

## On QNX 8.0
- **QNX version:** QNX SDP 8.0 (QNX OS 8.0), with your own free QNX Everywhere licence.
- **Target:** an x86_64 guest in QEMU built with `mkqnximage`, with the emulator on its second serial port
  (aarch64le is cross-built only).
- **Toolchain:** `qcc` from SDP 8.0 (`-Wall -Wextra -Werror`), after sourcing your SDP's `qnxsdp-env.sh`.

Follow the codelab, `codelab/qnx-servo-bus-driver.md` (steps 8 to 12): build with `make qnx QNX_ARCH=x86_64`, boot
the QEMU target, then `./sts-rm -b /dev/ser2 &`.

## Files
| Path | What it is | Runs on |
|---|---|---|
| `src/sts.c`, `src/sts.h` | packet encoder and byte-at-a-time parser, pure C | host and QNX |
| `src/bus.c`, `src/bus.h` | serial (`termios` + `readcond()`) or TCP bus, timeouts, retries | host and QNX |
| `src/sts_rm.c`, `src/sts_devctl.h` | the resource manager and its `devctl()` commands | QNX |
| `src/stsctl.c` | command-line tool (`scan`, `hexping`, `read`, `goal`) | host and QNX |
| `src/servo_wave.c` | a `devctl()` client | QNX |
| `src/sts_emu.py` | the byte-level emulator | host |
| `src/check.sh`, `src/test_sts.c`, `src/checksum_exercise.c` | the checker, unit tests and the codelab exercise | host |
| `codelab/` | the codelab text (claat markdown for qnx/codelabs) | |
| `evidence/qnx-x86_64/transcript.json` | every QNX command of the codelab and its output, captured on the target | |

## Status (honest)
- **[HOST]** `./check.sh` passes 14/14 on macOS (Apple Silicon); it is meant to pass on Linux too.
- **[QNX]** Built with `qcc -Wall -Wextra -Werror` for x86_64 and aarch64le. Run on **QNX 8.0 x86_64 in QEMU (TCG)**
  against the emulator: scan, the `/dev/sts/*` nodes, read/write/devctl, a corrupted reply retried, a silent servo
  reported as `ETIMEDOUT`, the driver killed under a client. Outputs: `evidence/qnx-x86_64/transcript.json`.
- **Not done:** no real servo or serial adapter has been tested; the aarch64 build has not been booted; no echo
  cancellation for one-wire adapters; no sync-read. This is a research/hackathon driver, not a certified product.
- The target transcript was produced by a lane script in the Lockstep repository (our other entry), which boots the
  image and types the codelab's commands; it is not part of this repository.

## Licence
Apache-2.0 (`LICENSE`). See `NOTICE-QNX.md`.
EOF

# Refuse to hand over anything that points at a local machine or at the team's notes.
if grep -rIl -e "/Users/" -e "docs/""internal" "$OUT" >/dev/null 2>&1; then
  echo "[sts-repo] FAIL: local paths or internal notes referenced in:" >&2
  grep -rIl -e "/Users/" -e "docs/""internal" "$OUT" >&2; exit 1
fi

if [[ "$CHECK" == 1 ]]; then
  ( cd "$OUT/src" && sh ./check.sh > "$ROOT/build/sts-resmgr-check.log" 2>&1 ) \
    || { echo "[sts-repo] FAIL: check.sh in the assembled repo (build/sts-resmgr-check.log)" >&2; exit 1; }
  rm -rf "$OUT/src/build"
  echo "[sts-repo] check.sh in the assembled repo: $(grep -c '^PASS ' "$ROOT/build/sts-resmgr-check.log") PASS, $(tail -1 "$ROOT/build/sts-resmgr-check.log")"
fi

# A local repository with one commit, ready for the owner to push (no remote is created).
# Commit identity: the main repository's own git config (nothing hard-coded here).
OWNER_NAME="$(git -C "$ROOT" config user.name || true)"
OWNER_EMAIL="$(git -C "$ROOT" config user.email || true)"
(
  cd "$OUT"
  git init -q -b main
  [[ -n "$OWNER_NAME" ]] && git config user.name "$OWNER_NAME"
  [[ -n "$OWNER_EMAIL" ]] && git config user.email "$OWNER_EMAIL"
  git add -A
  if git -c commit.gpgsign=false commit -q -m "sts-resmgr: Feetech STS servo-bus driver for QNX 8.0, emulator and codelab"; then
    echo "[sts-repo] $(git rev-parse --short HEAD) on branch main, $(git ls-files | wc -l | tr -d ' ') files, no remote"
  else
    echo "[sts-repo] note: git could not commit (set user.name / user.email); the files are in place, commit them yourself"
  fi
)
left="$(grep -rIl '{{STS_REPO_URL}}' "$OUT" 2>/dev/null || true)"
echo "[sts-repo] ready: $OUT"
[[ -n "$left" ]] && echo "[sts-repo] still to fill: {{STS_REPO_URL}} in ${left#$ROOT/} (re-run with STS_REPO_URL=<url>)"
exit 0
