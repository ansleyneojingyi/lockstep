"""Live QNX for `make live` [QNX]: boot the secure Lockstep image (QNX 8.0 x86_64, QEMU TCG) and run scripted scenes
on it while the site watches. Used by tools/live_server.py under /api/qnx/*. Needs your own QNX SDP 8.0 build of the
image (QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh); nothing from the SDP is in this repository.

What streams to the page, and from where:
  console   every byte the QNX guest prints (qnx/cue.py hub -> build/show/console.log), with timing removed
  event     the policy's JSON lines ({"event":"help",...}), with any timing key removed
  mode      the safety core's mode, parsed from `core_status` output typed into the guest
  blocked   a `pidin` line showing the policy thread REPLY-blocked on rt_core
  pose      the arm, read from the STS bus emulator QNX drives over the emulated serial line (op "poses")
Scenes are a fixed allowlist of the qnx/show.sh cue sheet; the page cannot type arbitrary commands.
No timing is measured or shown (tools/qnx_log_check.py rules: TEXT_TIMING lines are dropped, timing keys removed).
"""
from __future__ import annotations

import base64
import json
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from qnx import cue
from tools.common import is_timing_key
from tools.qnx_log_check import TEXT_TIMING

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "build/qnx-image-x86_64/output"
SHOW = ROOT / "build/show"
LOG = SHOW / "console.log"

PIDIN = "pidin -F '%a %b %24n %J %B' | grep -e STATE -e /policy -e /rt_core"
POLICY = "as_policy /proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep --calib /proc/boot/calib.json &"
PREP = ["export PS1='qnx# '",
        "alias as_console='on -T console_t /proc/boot/console_cli --run-dir /dev/lockstep'",
        "alias as_policy='on -T policy_t'",
        "alias core_status='cat /dev/lockstep/status | tr \",\" \"\\n\" | grep -e mode -e reason -e help_pending -e attached'"]

# Each scene: (title, what it shows, steps). Step kinds: type <line> [pause], card <seed>, wait <event> <timeout>,
# hold (type an as_console cmd that holds the arm where it is), fault <kind>.
SCENES = {
    "held_help": ("A HELP held by the kernel",
                  "The policy runs on a perturbed card; its calibrated head asks for help; rt_core does not reply, so the "
                  "policy thread stays REPLY-blocked; the console takes over, steers, and resolves.",
                  [("type", "slay -s KILL policy", 1.0), ("type", "as_console take", 1.0), ("type", POLICY, 2.0),
                   ("wait", "ready", 90), ("card", None), ("type", "as_console release", 1.0), ("wait", "help", 240),
                   ("type", "core_status", 1.5), ("type", PIDIN, 2.0), ("type", "as_console take", 1.5), ("hold",),
                   ("type", "as_console resolve corrected; sleep 1; core_status", 3.0)]),
    "policy_death": ("Kill the policy; the core holds",
                     "SIGKILL the policy process. rt_core notices the death and holds the arm.",
                     [("type", "slay -s KILL policy; sleep 1; core_status", 3.0)]),
    "secpol": ("The security policy says no",
               "As policy_t, the policy may not open the servo bus or the takeover node, or open a socket; a root shell can.",
               [("type", "as_policy /proc/boot/ls_probe open /dev/ser2", 2.0),
                ("type", "as_policy /proc/boot/ls_probe open /dev/lockstep/takeover", 2.0),
                ("type", "as_policy /proc/boot/ls_probe socket", 2.0), ("type", "/proc/boot/ls_probe socket", 2.0),
                ("type", "/proc/boot/console_cli --run-dir /dev/lockstep take", 2.0)]),
    "bus_fault": ("A servo stops answering; the core holds",
                  "The policy drives; the emulator injects a servo no-reply fault on the bus; rt_core detects it and holds.",
                  [("type", "slay -s KILL policy", 1.0), ("type", "as_console take", 1.0),
                   ("type", POLICY.replace(" &", " --no-help > /dev/null 2>&1 &"), 2.0), ("type", "as_console release; sleep 3; core_status", 5.0),
                   ("fault", "servo_no_reply"), ("type", "sleep 1; core_status", 3.0), ("type", "slay -s KILL policy", 1.0)]),
}

MODE_RE = re.compile(r'"mode"\s*:\s*"([A-Z_]+)"')
REASON_RE = re.compile(r'"reason"\s*:\s*"([A-Z_]+)"')


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def scrub_line(line: str) -> str | None:
    """Drop a console line that carries timing; strip timing keys from JSON lines. None = drop."""
    line = ANSI.sub("", line)
    if TEXT_TIMING.search(line):
        return None
    j = line.find("{")
    if j >= 0 and line.rstrip().endswith("}"):
        try:
            doc = json.loads(line[j:])
            if isinstance(doc, dict):
                doc = {k: v for k, v in doc.items() if not is_timing_key(k)}
                return line[:j] + json.dumps(doc, separators=(",", ":"))
        except json.JSONDecodeError:
            pass
    return line


class Qnx:
    def __init__(self):
        self.lock = threading.Lock()

    def alive(self, name: str) -> bool:
        p = SHOW / f"{name}.pid"
        if not p.exists():
            return False
        try:
            return subprocess.run(["kill", "-0", p.read_text().strip()], capture_output=True).returncode == 0
        except OSError:
            return False

    def status(self) -> dict:
        opts = (IMG / "options").read_text() if (IMG / "options").exists() else ""
        booted = LOG.exists() and b"Startup complete" in LOG.read_bytes()[-400000:]
        return {"image": (IMG / "ifs.bin").exists(), "secure": "OPT_SECPOL='secure'" in opts,
                "running": {n: self.alive(n) for n in ("emu", "qemu", "hub")}, "booted": booted and self.alive("qemu"),
                "scenes": {k: {"title": v[0], "what": v[1]} for k, v in SCENES.items()}, "busy": self.lock.locked()}

    # ---------------------------------------------------------------- streaming helpers
    def follow(self, offset: int, send) -> int:
        """Send console text appended since `offset`, line by line, scrubbed. Returns the new offset."""
        if not LOG.exists():
            return offset
        data = LOG.read_bytes()
        if len(data) < offset:          # a new boot rotated the log
            offset = 0
        chunk = data[offset:]
        nl = chunk.rfind(b"\n")
        if nl < 0:
            return offset
        for raw in chunk[: nl + 1].decode(errors="replace").replace("\r", "").split("\n"):
            line = scrub_line(raw)
            if line is None or not line.strip():
                continue
            send("console", {"line": line})
            j = line.find('{"event"')
            if j >= 0:
                try:
                    send("event", json.loads(line[j:]))
                except json.JSONDecodeError:
                    pass
            m = MODE_RE.search(line)
            if m and line.lstrip().startswith('"mode"'):
                send("mode", {"mode": m.group(1)})
            r = REASON_RE.search(line)
            if r and line.lstrip().startswith('"reason"'):
                send("reason", {"reason": r.group(1)})
            if "/policy" in line and " REPLY " in f" {line} ":
                send("blocked", {"line": line.strip()})
        return offset + nl + 1

    def pose(self) -> str | None:
        try:
            r = cue.ctl({"op": "poses"})
        except OSError:
            return None
        if not r.get("ok"):
            return None
        return base64.b64encode(np.asarray(r["poses"], "<f4").tobytes()).decode()

    def type(self, line: str) -> None:
        s = cue.hub_connect("TYPE")
        try:
            time.sleep(0.2)
            s.sendall(line.encode() + b"\r")
            time.sleep(0.2)
        finally:
            s.close()

    def pump(self, offset: int, seconds: float, send, until=None) -> tuple[int, bool]:
        """Stream console + poses for up to `seconds` (or until `until(event)` is seen). Returns (offset, matched)."""
        end = time.monotonic() + seconds
        hit = {"v": False}

        def tap(ev, data):
            send(ev, data)
            if until is not None and ev == "event" and until(data):
                hit["v"] = True
        while time.monotonic() < end and not hit["v"]:
            offset = self.follow(offset, tap)
            p = self.pose()
            if p:
                send("pose", {"pose": p})
            time.sleep(0.1)
        return offset, hit["v"]

    # ---------------------------------------------------------------- actions
    def boot(self, send) -> None:
        st = self.status()
        if not st["image"] or not st["secure"]:
            send("error", {"error": "no secure x86_64 image: QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh (needs your QNX SDP 8.0)"})
            return
        offset = 0
        if not st["running"]["qemu"]:
            r = subprocess.run(["bash", str(ROOT / "qnx/show.sh"), "up"], capture_output=True, text=True, cwd=ROOT,
                               env={**__import__("os").environ, "LS_SHOW_NOWAIT": "1"})
            if r.returncode != 0:
                send("error", {"error": (r.stderr or r.stdout).strip()[-400:]})
                return
        elif LOG.exists():
            offset = LOG.stat().st_size
            send("console", {"line": "[live] QNX is already running; continuing."})
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            offset = self.follow(offset, send)
            if LOG.exists() and b"Startup complete" in LOG.read_bytes()[-400000:]:
                break
            time.sleep(0.3)
        else:
            send("error", {"error": "QNX did not report 'Startup complete'"})
            return
        time.sleep(2.0)
        for line in PREP:
            self.type(line)
        offset, _ = self.pump(offset, 2.0, send)
        send("booted", {"ok": True})

    def scene(self, name: str, seed: int, send) -> None:
        if name not in SCENES:
            send("error", {"error": f"unknown scene {name!r}"})
            return
        if not self.status()["booted"]:
            send("error", {"error": "QNX is not running: boot it first"})
            return
        title, what, steps = SCENES[name]
        seen: set[str] = set()     # policy events seen in this scene (a wait is satisfied by an earlier one)
        out = send

        def send(ev, data):  # noqa: F811 - wrap to remember events
            if ev == "event" and isinstance(data, dict) and data.get("event"):
                seen.add(data["event"])
            out(ev, data)
        send("scene", {"name": name, "title": title, "what": what, "seed": seed})
        offset = LOG.stat().st_size if LOG.exists() else 0
        for st in steps:
            kind = st[0]
            if kind == "type":
                send("step", {"type": st[1]})
                self.type(st[1])
                offset, _ = self.pump(offset, st[2], send)
            elif kind == "card":
                from sim.cards import sample_card
                card = sample_card(seed, "perturbed")
                r = cue.ctl({"op": "reset", "seed": seed, "card": card})
                send("step", {"host": f"emulator reset to perturbed card {seed}", "ok": bool(r.get("ok"))})
            elif kind == "wait":
                send("step", {"wait": st[1]})
                ok = st[1] in seen
                if not ok:
                    offset, ok = self.pump(offset, st[2], send, until=lambda d, e=st[1]: d.get("event") == e)
                if not ok:
                    send("error", {"error": f"no '{st[1]}' event from the policy"})
                    return
            elif kind == "hold":
                r = cue.ctl({"op": "state"})
                q = r.get("qpos") or []          # the same joints qnx/cue.py `pose` uses
                if q:
                    line = "as_console cmd " + " ".join(f"{float(x):.2f}" for x in q[:6])
                    send("step", {"type": line})
                    self.type(line)
                    offset, _ = self.pump(offset, 2.0, send)
            elif kind == "fault":
                r = cue.ctl({"op": "fault", "kind": st[1], "servo": 3, "ticks": 5})
                send("step", {"host": f"emulator injects {st[1]} on servo 3", "ok": bool(r.get("ok"))})
                offset, _ = self.pump(offset, 1.0, send)
        offset, _ = self.pump(offset, 1.5, send)
        send("done", {"scene": name})

    def stop(self) -> dict:
        r = subprocess.run(["bash", str(ROOT / "qnx/show.sh"), "stop"], capture_output=True, text=True, cwd=ROOT)
        return {"ok": r.returncode == 0, "out": r.stdout.strip()}
