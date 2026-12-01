"""Host-side helper for the filmable QNX demo (qnx/show.sh). [HOST] tool; everything it shows comes from the QNX guest.

    .venv/bin/python -m qnx.cue card 400119          # reset the STS bus emulator to perturbed card 400119
    .venv/bin/python -m qnx.cue fault servo_no_reply  # inject a servo no-reply fault (servo 3, 5 ticks)
    .venv/bin/python -m qnx.cue pose                  # print an `as_console cmd ...` line = hold the arm where it is
    .venv/bin/python -m qnx.cue hello                 # is the emulator up?
    .venv/bin/python -m qnx.cue attach                # this terminal becomes the QNX console (Ctrl-] detaches)
    .venv/bin/python -m qnx.cue type 'uname -a'       # type one line into the QNX console (rehearsal / no-typo mode)
    .venv/bin/python -m qnx.cue hub                   # (started by show.sh) console multiplexer + raw log
    .venv/bin/python -m qnx.cue spawn PIDFILE LOG -- CMD...   # (show.sh) start CMD in its own session

Ports are fixed (show.sh uses the same defaults; override with LS_SHOW_PORT_BASE):
    base+0 STS bus (QEMU COM2 -> emulator)   base+1 emulator control (JSON lines)
    base+2 QEMU console (server, wait=on)    base+3 console hub (attach / type clients)

The hub owns the single QEMU console connection, appends every byte the guest prints to
build/show/console.log, sends guest output to every attached client and forwards client input to the guest.
Nothing here measures or prints timing.
"""
from __future__ import annotations

import argparse
import json
import os
import select
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = int(os.environ.get("LS_SHOW_PORT_BASE", "47555"))
BUS, CTL, CON, HUB = BASE, BASE + 1, BASE + 2, BASE + 3
SHOW_DIR = ROOT / "build/show"
DETACH = b"\x1d"   # Ctrl-]


def ctl(obj: dict, port: int = CTL) -> dict:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall((json.dumps(obj) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            d = s.recv(65536)
            if not d:
                break
            buf += d
    return json.loads(buf)


# ------------------------------------------------------------------------------------------------ scenario cues
def cue_card(seed: int) -> int:
    sys.path.insert(0, str(ROOT))
    from sim.cards import sample_card
    card = sample_card(seed, "perturbed")
    r = ctl({"op": "reset", "seed": seed, "card": card})
    pert = [p.get("kind") for p in card.get("perturbations", [])]
    faults = [f.get("kind") for f in card.get("faults", [])]
    print(f"[HOST] emulator reset to perturbed card {seed} ({card.get('name')}): ok={r.get('ok')} "
          f"perturbations={pert} faults={faults}")
    return 0 if r.get("ok") else 1


def cue_pose() -> int:
    """Print a console `cmd` line that holds the arm where it is now (joint angles from the emulator, rad)."""
    q = ctl({"op": "state"}).get("qpos") or []
    print("as_console cmd " + " ".join(f"{v:.2f}" for v in q[:6]))
    return 0


def cue_fault(kind: str, servo: int, ticks: int) -> int:
    req = {"op": "fault", "kind": kind, "ticks": ticks}
    if kind == "servo_no_reply":
        req["id"] = servo
    r = ctl(req)
    print(f"[HOST] fault {kind} injected: ok={r.get('ok')}" + ("" if r.get("ok") else f" error={r.get('error')}"))
    return 0 if r.get("ok") else 1


# ------------------------------------------------------------------------------------------------ console hub
class Hub:
    def __init__(self, con_port: int, hub_port: int, log: Path):
        self.clients: list[socket.socket] = []
        self.lock = threading.Lock()
        self.tail = bytearray()
        log.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(log, "ab")
        self.q = None
        for _ in range(300):           # QEMU (wait=on) does not start the guest until this connects
            try:
                self.q = socket.create_connection(("127.0.0.1", con_port), timeout=5)
                break
            except OSError:
                time.sleep(0.2)
        if self.q is None:
            raise SystemExit(f"hub: cannot reach the QEMU console on port {con_port}")
        self.q.settimeout(None)
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", hub_port))
        self.srv.listen(8)

    def serve(self) -> None:
        threading.Thread(target=self._accept, daemon=True).start()
        while True:
            d = self.q.recv(65536)
            if not d:
                break
            self.log.write(d); self.log.flush()
            with self.lock:
                self.tail = (self.tail + d)[-4000:]
                for c in list(self.clients):
                    try:
                        c.sendall(d)
                    except OSError:
                        self.clients.remove(c)

    def _accept(self) -> None:
        while True:
            c, _ = self.srv.accept()
            hello = b""                 # "ATTACH\n" replays the recent screen, "TYPE\n" does not
            while not hello.endswith(b"\n") and len(hello) < 16:
                d = c.recv(1)           # one byte at a time: never swallow the first typed characters
                if not d:
                    break
                hello += d
            with self.lock:
                if hello.startswith(b"ATTACH"):
                    try:
                        c.sendall(bytes(self.tail[-1500:]))
                    except OSError:
                        continue
                self.clients.append(c)
            threading.Thread(target=self._pump, args=(c,), daemon=True).start()

    def _pump(self, c: socket.socket) -> None:
        try:
            while True:
                d = c.recv(4096)
                if not d:
                    break
                # the guest 16550 has a small FIFO under TCG: feed pasted text slowly so nothing is dropped
                for i in range(0, len(d), 8):
                    self.q.sendall(d[i:i + 8])
                    if len(d) > 8:
                        time.sleep(0.01)
        except OSError:
            pass
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
        c.close()


def spawn(pidfile: str, log: str, cmd: list[str]) -> int:
    """Start `cmd` detached in its own session (closing the terminal does not end it); write its pid."""
    import subprocess
    with open(log, "w") as out, open(os.devnull) as nul:
        p = subprocess.Popen(cmd, stdin=nul, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    Path(pidfile).write_text(f"{p.pid}\n")
    return 0


def hub_connect(kind: str) -> socket.socket:
    try:
        s = socket.create_connection(("127.0.0.1", HUB), timeout=5)
    except OSError:
        raise SystemExit(f"no QNX console hub on port {HUB}: start it with `bash qnx/show.sh`")
    s.sendall(kind.encode() + b"\n")
    return s


def attach() -> int:
    import termios
    import tty
    if not sys.stdin.isatty():
        # e.g. `LS_SHOW_NOWAIT=1 bash qnx/show.sh </dev/null`: the services are up; there is no terminal to attach
        print("[show] no tty on stdin; QNX keeps running. Attach from a terminal: bash qnx/show.sh attach "
              "(console log: build/show/console.log; stop: bash qnx/show.sh stop)")
        return 0
    s = hub_connect("ATTACH")
    s.settimeout(None)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    sys.stdout.write("[attached to the QNX console; Ctrl-] detaches, QNX keeps running]\r\n"); sys.stdout.flush()
    hub_gone = False
    try:
        tty.setraw(fd)
        while True:
            r, _, _ = select.select([fd, s], [], [])
            if s in r:
                d = s.recv(65536)
                if not d:
                    hub_gone = True
                    break
                os.write(sys.stdout.fileno(), d)
            if fd in r:
                d = os.read(fd, 1024)
                if not d or DETACH in d:
                    break
                s.sendall(d)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        s.close()
    if hub_gone:
        print("\n[the QNX console closed (bash qnx/show.sh stop, or QEMU exited)]")
    else:
        print("\n[detached; QNX is still running. Re-attach: bash qnx/show.sh attach]")
    return 0


def type_line(line: str, wait: float) -> int:
    """Type `line` + Enter into the guest shell; print what the guest prints until the next shell prompt."""
    s = hub_connect("TYPE")
    s.settimeout(0.3)
    time.sleep(0.3)
    s.sendall(line.encode() + b"\r")
    buf, t0 = b"", time.monotonic()
    while time.monotonic() - t0 < wait:
        try:
            d = s.recv(65536)
        except socket.timeout:
            d = None
        if d == b"":
            break
        if d:
            buf += d
            text = buf.replace(b"\r", b"")
            # done when the echoed command line is followed by output and a fresh "# " prompt
            if line.encode()[:40] in text and text.rstrip(b" ").endswith(b"#"):
                break
    s.close()
    sys.stdout.write(buf.replace(b"\r", b"").decode(errors="replace") + "\n")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m qnx.cue", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("card"); p.add_argument("seed", type=int)
    p = sub.add_parser("fault"); p.add_argument("kind", choices=["servo_no_reply", "tracker_dropout", "drop_bytes", "corrupt_chk"])
    p.add_argument("--servo", type=int, default=3); p.add_argument("--ticks", type=int, default=5)
    sub.add_parser("hello")
    sub.add_parser("pose")
    sub.add_parser("attach")
    p = sub.add_parser("type"); p.add_argument("line"); p.add_argument("--wait", type=float, default=60)
    p = sub.add_parser("hub"); p.add_argument("--log", default=str(SHOW_DIR / "console.log"))
    p = sub.add_parser("spawn"); p.add_argument("pidfile"); p.add_argument("log"); p.add_argument("argv", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.cmd == "card":
        return cue_card(a.seed)
    if a.cmd == "fault":
        return cue_fault(a.kind, a.servo, a.ticks)
    if a.cmd == "pose":
        return cue_pose()
    if a.cmd == "hello":
        r = ctl({"op": "hello"})
        print(f"[HOST] emulator: ok={r.get('ok')} protocol={r.get('protocol')}")
        return 0
    if a.cmd == "attach":
        return attach()
    if a.cmd == "type":
        return type_line(a.line, a.wait)
    if a.cmd == "spawn":
        return spawn(a.pidfile, a.log, [x for x in a.argv if x != "--"] if a.argv[:1] == ["--"] else a.argv)
    if a.cmd == "hub":
        Hub(CON, HUB, Path(a.log)).serve()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
