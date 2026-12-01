"""Codelab QNX lane (BD-1 items 1-2, QNX-SEC): run steps 8-12 of devpost/codelab/qnx-servo-bus-driver on a QNX 8.0
x86_64 guest (QEMU TCG) against the codelab's own byte-level emulator (src/sts_emu.py) on the guest's second UART.

    bash qnx/mkimage_codelab.sh                                   # plain mkqnximage image + sts-rm/stsctl/servo_wave
    PYTHONPATH=. .venv/bin/python -m qnx.codelab_lane             # -> evidence/qnx/codelab-x86_64/

Boot A uses exactly the codelab's extra option `-serial tcp:127.0.0.1:PORT` (steps 8-11), then restarts the emulator
to check whether that plain option reconnects. Boot B uses `-chardev socket,...,reconnect-ms=1000` for step 12 (the
emulator is restarted with --corrupt-every 3, then --silent 3). Every command's console output is recorded
(scrubbed: no durations, no uname/date line) in transcript.json; nothing is edited by hand. No timing is measured.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from qnx.target_lane import ANSI, Console, free_port, scrub

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "devpost/codelab/qnx-servo-bus-driver/src"


class Emu:
    def __init__(self, port: int, log: Path, *extra: str):
        self.log = log
        self.p = subprocess.Popen([sys.executable, str(SRC / "sts_emu.py"), "--port", str(port), "-v", *extra],
                                  stdout=open(log, "w"), stderr=subprocess.STDOUT)
        for _ in range(100):
            if "listening" in log.read_text():
                break
            time.sleep(0.1)

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.kill()


def boot(img: Path, raw: Path, tag: str, serial2: list[str]):
    conp = free_port()
    q = ["qemu-system-x86_64", "-accel", "tcg", "-cpu", "max", "-smp", "2", "-m", "1G",
         "-drive", f"file={img}/disk-qemu.vmdk,if=ide,id=drv0", "-kernel", f"{img}/ifs.bin",
         "-device", "virtio-rng-pci,rng=rng0", "-object", "rng-random,filename=/dev/urandom,id=rng0",
         "-nographic", "-monitor", "none",
         "-chardev", f"socket,id=con,host=127.0.0.1,port={conp},server=on,wait=on", "-serial", "chardev:con", *serial2]
    qemu = subprocess.Popen(q, stdout=open(raw / f"qemu_{tag}.out", "w"), stderr=subprocess.STDOUT)
    con = None
    for _ in range(100):
        try:
            con = Console(conp, raw / f"console_{tag}.raw")
            break
        except OSError:
            time.sleep(0.2)
    con.read_until("Startup complete", 900)
    time.sleep(2)
    con.s.sendall(b"\n")
    con.read_until("# ", 120)
    return qemu, con, q


def main() -> int:
    img = ROOT / "build/qnx-image-codelab-x86_64/output"
    raw = ROOT / "build/qnx/codelab-x86_64"
    ev = ROOT / "evidence/qnx/codelab-x86_64"
    raw.mkdir(parents=True, exist_ok=True)
    ev.mkdir(parents=True, exist_ok=True)
    steps: list[dict] = []
    res = {"schema": "lockstep/qnx-codelab-lane/v1", "env": "QNX", "label": "[QNX]", "arch": "x86_64", "accel": "tcg",
           "qemu": "pc+16550 (COM2 = second -serial)", "image": "mkqnximage --type=qemu --arch=x86_64 (defaults, "
           "secpol no) + sts-rm/stsctl/servo_wave in /proc/boot (qnx/mkimage_codelab.sh)", "steps": steps}

    def run(con, step, cmd, timeout=120):
        out, rc = con.run(cmd, timeout)
        steps.append({"step": step, "cmd": cmd, "rc": rc, "out": scrub(out).strip()})
        print(f"[{step}] $ {cmd}\n{scrub(out).strip()}\n[rc={rc}]", flush=True)
        return out, rc

    try:
        _boots(img, raw, res, run)
    except Exception as e:   # keep what ran; the failure is recorded, not hidden
        res["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    res["qemu_version"] = subprocess.run(["qemu-system-x86_64", "--version"], capture_output=True,
                                         text=True).stdout.splitlines()[0]
    log = (ROOT / "build/codelab_qcc.log")
    if log.exists():
        res["qcc_build_output"] = ANSI.sub("", log.read_text()).strip()
    (ev / "transcript.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/qnx_log_check.py")], cwd=ROOT, capture_output=True, text=True)
    print("qnx_log_check:", r.returncode, r.stdout[-400:])
    return 1 if "error" in res else 0


def _boots(img, raw, res, run):
    steps = res["steps"]
    port = free_port()
    # ---------------- boot A: the codelab's option, verbatim
    emu = Emu(port, raw / "emu_a.log")
    qemu, con, q = boot(img, raw, "a", ["-serial", f"tcp:127.0.0.1:{port}"])
    res["boot_a_extra_option"] = f"-serial tcp:127.0.0.1:{port}"
    try:
        run(con, "8", "ls /dev/ser*")
        run(con, "9", "cd /tmp && cp /proc/boot/stsctl /proc/boot/sts-rm /proc/boot/servo_wave /tmp/ && ls /tmp")
        run(con, "9", "./stsctl -b /dev/ser2 scan 8")
        run(con, "9", "./stsctl -b /dev/ser2 hexping 1")
        run(con, "9", "./sts-rm -b /dev/ser2 > /tmp/sts-rm.out 2>&1 &")
        con.run("sleep 3")
        run(con, "9", "cat /tmp/sts-rm.out")
        run(con, "9", "ls -l /dev/sts")
        for c in ["cat /dev/sts/servo1", "echo goal 2600 > /dev/sts/servo1", "cat /dev/sts/servo1",
                  "cat /dev/sts/servo1", "echo torque 0 > /dev/sts/servo2", "echo goal 3000 > /dev/sts/servo2",
                  "cat /dev/sts/servo2", "cat /dev/sts/bus"]:
            run(con, "10", c)
        run(con, "10", "echo hello > /dev/sts/bus")
        run(con, "11", "./servo_wave /dev/sts/servo1")
        run(con, "11", "cat /dev/sts/bus")
        # does the plain -serial tcp: client reconnect after the emulator restarts?
        emu.stop()
        emu = Emu(port, raw / "emu_a2.log")
        time.sleep(3)
        run(con, "12-reconnect-plain", "cat /dev/sts/servo1")
        time.sleep(2)
        run(con, "12-reconnect-plain", "cat /dev/sts/servo1")
        res["plain_serial_reconnected"] = "client connected" in (raw / "emu_a2.log").read_text()
    finally:
        qemu.terminate()
        emu.stop()
    (raw / "emu_a.log").exists() and steps.append({"step": "emu_a_log_head", "cmd": "(host) sts_emu.py -v output, first lines",
                                                   "rc": 0, "out": "\n".join((raw / "emu_a.log").read_text().splitlines()[:4])})

    # ---------------- boot B: reconnecting chardev, step 12 with emulator restarts
    port = free_port()
    emu = Emu(port, raw / "emu_b.log")
    chardev = f"socket,id=sts,host=127.0.0.1,port={port},reconnect-ms=1000"
    qemu, con, q = boot(img, raw, "b", ["-chardev", chardev, "-serial", "chardev:sts"])
    res["boot_b_extra_option"] = f"-chardev {chardev} -serial chardev:sts"
    try:
        run(con, "12-setup", "cd /tmp && cp /proc/boot/stsctl /proc/boot/sts-rm /proc/boot/servo_wave /tmp/")
        run(con, "12-setup", "./sts-rm -b /dev/ser2 > /tmp/sts-rm.out 2>&1 &")
        con.run("sleep 3")
        run(con, "12-setup", "cat /tmp/sts-rm.out")
        emu.stop()
        emu = Emu(port, raw / "emu_b_corrupt.log", "--corrupt-every", "3")
        time.sleep(4)
        for c in ["echo goal 2600 > /dev/sts/servo1", "cat /dev/sts/servo1", "cat /dev/sts/servo1",
                  "cat /dev/sts/servo1", "cat /dev/sts/bus"]:
            run(con, "12.2", c)
        res["chardev_reconnect_option_reconnected"] = "client connected" in (raw / "emu_b_corrupt.log").read_text()
        emu.stop()
        emu = Emu(port, raw / "emu_b_silent.log", "--silent", "3")
        time.sleep(4)
        run(con, "12.3", "cat /dev/sts/servo3")
        run(con, "12.3", "cat /dev/sts/bus")
        # client output goes to a file: a background job's text interleaves with the console markers otherwise
        run(con, "12.4", "./servo_wave /dev/sts/servo1 > /tmp/wave.out 2>&1 & slay sts-rm; sleep 2; cat /tmp/wave.out")
        run(con, "12.4", "pidin -p sts-rm | tail -n +2 | wc -l; echo target still answering")
    finally:
        qemu.terminate()
        emu.stop()


if __name__ == "__main__":
    socket.setdefaulttimeout(None)
    sys.exit(main())
