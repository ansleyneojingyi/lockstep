#!/usr/bin/env bash
# Filmable live QNX demo. Boots the SECURE x86_64 Lockstep image in QEMU (TCG) and makes
# THIS terminal the QNX console. Fixed ports, so qnx/cue.py can cue scenarios from a second (host) terminal.
#
#   bash qnx/show.sh            # start emulator + QEMU + console hub, print the cue sheet, attach (boot streams live)
#   bash qnx/show.sh attach     # re-attach this terminal to the running QNX console (Ctrl-] detaches)
#   bash qnx/show.sh sheet      # print the cue sheet again
#   bash qnx/show.sh prep       # (host terminal) type the PREP lines into the QNX console
#   bash qnx/show.sh status     # what is running
#   bash qnx/show.sh stop       # stop QEMU, the hub and the emulator started by show.sh
#   bash qnx/show.sh up         # start everything in the background, no sheet, no attach (tools/live_server.py)
#
#   LS_SHOW_NOWAIT=1 bash qnx/show.sh   # do not wait for Enter before booting
#
# Image: build/qnx-image-x86_64 built with LS_SECPOL=secure (QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh).
# Emulator, QEMU and hub run in their own session: closing the terminal only detaches; `stop` ends them.
# QEMU runs with -snapshot, so the disk image is never modified. Raw console log: build/show/console.log (gitignored).
# No timing is measured or shown: the cue sheet avoids `pidin times`, tracelogger output and any time columns.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
BASE="${LS_SHOW_PORT_BASE:-47555}"
BUS=$BASE; CTL=$((BASE + 1)); CON=$((BASE + 2)); HUB=$((BASE + 3))
SHOW="$ROOT/build/show"
IMG="$ROOT/build/qnx-image-x86_64/output"
PY="$ROOT/.venv/bin/python"
mkdir -p "$SHOW"
export PYTHONPATH="$ROOT"

alive() { [ -f "$SHOW/$1.pid" ] && kill -0 "$(cat "$SHOW/$1.pid")" 2>/dev/null; }

stop_all() {
  for p in hub qemu emu; do
    if alive "$p"; then kill "$(cat "$SHOW/$p.pid")" 2>/dev/null || true; fi
    rm -f "$SHOW/$p.pid"
  done
  echo "[show] stopped (QEMU, console hub, bus emulator)"
}

PIDIN="pidin -F '%a %b %24n %J %B' | grep -e STATE -e /policy -e /rt_core"   # pid tid name STATE Blocked: no time fields
POLICY_CMD="as_policy /proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep --calib /proc/boot/calib.json &"
PREP=(
  "export PS1='qnx# '"
  "alias as_console='on -T console_t /proc/boot/console_cli --run-dir /dev/lockstep'"
  "alias as_policy='on -T policy_t'"
  "alias core_status='cat /dev/lockstep/status | tr \",\" \"\\n\" | grep -e mode -e reason -e help_pending -e attached'"
)

sheet() {
cat <<EOF

=====================================================================================================
 LOCKSTEP LIVE QNX DEMO  -  label QNX shots [QNX 8.0 . QEMU x86_64]; keep the SIMULATION badge on
=====================================================================================================
 Terminal 1 (this one) = QNX console.  Terminal 2 = HOST, in the repo folder.  Ctrl-] detaches T1.
 Never type: pidin times, pidin -f with time fields, tracelogger, traceprinter.

 BOOT  (optional spare cut) streams below this sheet. In this order you will see:
     ---> Loading security policy
     lockstep: HOLD asserted; continuing normal start-up
     ---> Starting Networking
   then "Startup complete" and the uname line. Ignore "To exit QEMU, type <ctrl>a x" (use Ctrl-]).

 PREP  (once, off camera)   HOST: bash qnx/show.sh prep
   types these into QNX for you (or type them yourself):
$(for l in "${PREP[@]}"; do echo "     $l"; done)

 SHOT 2  [QNX]
     uname -a
     echo /dev/lockstep/*
     pidin -F '%a %_ %n' | grep -e rt_core -e policy        (secpol types: rtcore_t, policy_t)

 SHOT 3  [QNX] + HOST cue   the calibrated HELP, held by the kernel
   QNX : slay -s KILL policy                                 (off camera: stops the boot-time policy)
   QNX : as_console take
   QNX : $POLICY_CMD
         -> READY + {"event":"ready",...,"detector":"help_head",...}   (press Enter for a fresh prompt)
   HOST: .venv/bin/python -m qnx.cue card 400119
   QNX : as_console release
         -> after a short while: {"event":"help",...,"trigger":"head"}  (nothing is forced; press Enter)
   QNX : core_status                                         -> "mode":"HELP"  "help_pending":true
   QNX : $PIDIN
         -> proc/boot/policy  REPLY  <pid of rt_core>        (held: rt_core has not replied)
   QNX : as_console take
   QNX : as_console cmd 0.03 -0.55 0.57 1.50 -0.03 0.29     (console steers the arm: joint targets, rad)
         (or HOST: .venv/bin/python -m qnx.cue pose  prints a cmd line that holds the arm where it is)
   QNX : as_console resolve corrected; sleep 1; core_status
         -> {"event":"resolved",...} from the policy, then "mode":"POLICY" "help_pending":false (it drives again)
   (cut here. On this card the resumed policy soon asks again by itself - the detector, not a failure; a new
    {"event":"help",...} line then appears. Shot 7a works from either state.)
   optional: $PIDIN   right after resolve -> policy RUNNING
             (a REPLY there is its normal per-tick wait for the next observation; help_pending is the authority)

 SHOT 7a [QNX]  kill the policy, the core holds (continue straight from shot 3)
     slay -s KILL policy; sleep 1; core_status               -> "mode":"HOLD"  "reason":"POLICY_DEATH"

 SHOT 7b [QNX]  our security policy denies the policy type
     as_policy /proc/boot/ls_probe open /dev/ser2             -> "errno":"EPERM"   (the servo bus)
     as_policy /proc/boot/ls_probe open /dev/lockstep/takeover -> "errno":"EPERM"
     as_policy /proc/boot/ls_probe socket                     -> "errno":"EPERM"
     /proc/boot/ls_probe socket                               -> "ok":true  (root shell, for contrast)
     /proc/boot/console_cli --run-dir /dev/lockstep take      -> "Operation not permitted" (no takeover type)

 EXTRA [QNX] + HOST  servo bus fault -> HOLD
   QNX : as_console take; as_policy /proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep --calib /proc/boot/calib.json --no-help > /dev/null 2>&1 &
   QNX : as_console release; sleep 3; core_status            -> "mode":"POLICY"
   HOST: .venv/bin/python -m qnx.cue fault servo_no_reply
   QNX : core_status                                         -> "mode":"HOLD"  "reason":"BUS_FAULT"
   QNX : slay -s KILL policy

 RETAKE shot 3 (no reboot):  slay -s KILL policy   then shot 3 from the top.
 REBOOT (to film the boot again):  Ctrl-]   bash qnx/show.sh stop   bash qnx/show.sh
=====================================================================================================
EOF
}

case "${1:-start}" in
  stop) stop_all; exit 0 ;;
  sheet) sheet; exit 0 ;;
  prep)
    for l in "${PREP[@]}"; do "$PY" -m qnx.cue type "$l" --wait 20; done
    exit 0 ;;
  attach) exec "$PY" -m qnx.cue attach ;;
  status)
    for p in emu qemu hub; do alive "$p" && echo "$p: running (pid $(cat "$SHOW/$p.pid"))" || echo "$p: not running"; done
    exit 0 ;;
  start|up) ;;
  *) echo "usage: bash qnx/show.sh [start|up|attach|sheet|prep|status|stop]" >&2; exit 2 ;;
esac

if ! alive qemu && { alive emu || alive hub; }; then stop_all; fi   # leftovers of an interrupted start
MODE="${1:-start}"
if alive qemu; then
  [ "$MODE" = up ] && { echo "[show] already running"; exit 0; }
  echo "[show] already running; attaching (bash qnx/show.sh stop to restart)"
  exec "$PY" -m qnx.cue attach
fi
[ -x "$PY" ] || { echo "ERROR: $PY missing (make setup)" >&2; exit 2; }
command -v qemu-system-x86_64 >/dev/null || { echo "ERROR: qemu-system-x86_64 not on PATH (brew install qemu)" >&2; exit 2; }
[ -f "$IMG/ifs.bin" ] || { echo "ERROR: no x86_64 image. Build: QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh" >&2; exit 2; }
grep -q "^OPT_SECPOL='secure'" "$IMG/options" 2>/dev/null || {
  echo "ERROR: $IMG is not the secure image. Build: QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh" >&2; exit 2; }
for p in $BUS $CTL $CON $HUB; do
  if nc -z 127.0.0.1 "$p" 2>/dev/null; then
    echo "ERROR: port $p is in use (an old show? bash qnx/show.sh stop; or set LS_SHOW_PORT_BASE)" >&2; exit 2
  fi
done

# a fresh console log per start; the previous one is kept as console.prev.log
[ -f "$SHOW/console.log" ] && mv "$SHOW/console.log" "$SHOW/console.prev.log"

SPAWN=("$PY" -m qnx.cue spawn)   # own session: closing this terminal does not stop QNX (bash qnx/show.sh stop does)
"${SPAWN[@]}" "$SHOW/emu.pid" "$SHOW/emu.log" -- "$PY" -m sim.bus_emulator --port "$BUS" --ctl-port "$CTL" --seed 7
for _ in $(seq 1 100); do "$PY" -m qnx.cue hello >/dev/null 2>&1 && break; sleep 0.2; done
"$PY" -m qnx.cue hello

[ "$MODE" = up ] || sheet
[ "$MODE" = up ] || echo "[show] Keep this sheet open in terminal 2:  bash qnx/show.sh sheet"
if [ "${LS_SHOW_NOWAIT:-0}" != 1 ] && [ "$MODE" != up ]; then
  printf '[show] To film the boot (optional spare cut), start recording now. Press Enter to clear the screen and boot QNX... '
  read -r _
fi
[ "$MODE" = up ] || clear 2>/dev/null || printf "\n\n"
"${SPAWN[@]}" "$SHOW/qemu.pid" "$SHOW/qemu.log" -- qemu-system-x86_64 -accel tcg -cpu max -smp 2 -m 1G -snapshot \
  -drive "file=$IMG/disk-qemu.vmdk,if=ide,id=drv0" -kernel "$IMG/ifs.bin" \
  -device virtio-rng-pci,rng=rng0 -object rng-random,filename=/dev/urandom,id=rng0 \
  -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
  -display none -monitor none \
  -chardev "socket,id=con,host=127.0.0.1,port=$CON,server=on,wait=on" -serial chardev:con \
  -chardev "socket,id=stsbus,host=127.0.0.1,port=$BUS" -serial chardev:stsbus

"${SPAWN[@]}" "$SHOW/hub.pid" "$SHOW/hub.log" -- "$PY" -m qnx.cue hub --log "$SHOW/console.log"
for _ in $(seq 1 100); do nc -z 127.0.0.1 "$HUB" 2>/dev/null && break; sleep 0.2; done

echo "[show] QNX 8.0 is booting in QEMU (x86_64, TCG)."
[ "$MODE" = up ] && exit 0   # `up`: started in the background (tools/live_server.py follows build/show/console.log)
exec "$PY" -m qnx.cue attach
