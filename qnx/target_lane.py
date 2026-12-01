"""QNX target lane driver (SYS / QNX-SEC): boot the Lockstep QNX image in QEMU, drive the guest console, run the
scenarios against the host STS bus emulator, and write SCRUBBED evidence (no timing) to evidence/qnx/<run>/.

    PYTHONPATH=. .venv/bin/python -m qnx.target_lane --arch x86_64 --run NAME --profile basic|open|secure|faults
      basic  : the original lane (image built with LS_SECPOL=no)
      open   : image built with LS_SECPOL=open; positive scenarios only (every Lockstep type doing what it is
               meant to do), then /dev/secpolgenerate/{policy,errors,unused} are collected. The policy goes to
               qnx/secpol/generated/<arch>.pol (input of qnx/secpol/merge.py), errors/unused to evidence.
      secure : image built with LS_SECPOL=secure; the same scenarios + the negative tests (EPERM rows), io_unblock
               (TimerTimeout on a held HELP, both cases), the three death-detection paths, the per-incident kernel
               trace (tracelogger ring + user events -> qnx/trace_order.py), decision log + plat event log.
      faults : image built with LS_SECPOL=secure; every fault-matrix row --reps times (pass counts only) ->
               evidence/qnx/fault_matrix_qnx.json
      hostile: open-vs-secure comparison (--image open|secure, must match the booted image): the SAME hostile
               actions (HOSTILE below) as policy_t, as uid 0 and as uid 1100, one outcome line each ->
               evidence/qnx/open_vs_secure/hostile_actions.jsonl (+ boot_console_<image>.txt, lane_<image>.json);
               tools/qnx_open_vs_secure.py turns the two images' lines into evidence/qnx/open_vs_secure.json

Everything recorded is ordering / outcome only: decision-log lines (no wall-clock fields by construction), status
JSON counters, pidin STATE columns, console text, plat event lines (sequence numbers only). A scrub pass drops any
line that looks like a duration, and tools/qnx_log_check.py runs on the result. Raw console output stays in
build/qnx/<run>/ (gitignored). Kernel traces never leave the guest: traceprinter runs on the target with a format
string WITHOUT the timestamp field, CONTROL/TIME records are filtered out there, and qnx/trace_order.py keeps only
the order of the selected events.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DURATION = re.compile(r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s?(?:ms|us|µs|ns|msec|usec|nsec|sec|secs|seconds?)(?![A-Za-z])")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# wall-clock stamps (e.g. secpolgenerate's errors file prefixes every line with one) are removed, not kept
STAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*|\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b\s*")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def scrub(text: str) -> str:
    out = []
    for line in ANSI.sub("", text.replace("\r", "")).splitlines():
        if DURATION.search(line) or "QNX lockstep 8.0.0" in line:   # uname line carries the build date/time
            continue
        out.append(STAMP.sub("", line))
    return "\n".join(out) + "\n"


class Console:
    def __init__(self, port: int, raw_path: Path):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=30)
        self.s.settimeout(0.5)
        self.buf = ""
        self.raw = open(raw_path, "w")
        self.n = 0

    def read_until(self, pat: str, timeout: float) -> str:
        t0 = time.monotonic()
        start = 0                                   # only re-scan the tail (large outputs were quadratic)
        while time.monotonic() - t0 < timeout:
            j = self.buf.find(pat, start)
            if j >= 0:
                i = j + len(pat)
                got, self.buf = self.buf[:i], self.buf[i:]
                return got
            start = max(0, len(self.buf) - len(pat))
            try:
                d = self.s.recv(65536).decode(errors="replace")
            except socket.timeout:
                continue
            if not d:
                break
            self.raw.write(d); self.raw.flush()
            self.buf += d
        raise TimeoutError(f"waiting for {pat!r}; tail={self.buf[-400:]!r}")

    def run(self, cmd: str, timeout: float = 60) -> tuple[str, int]:
        self.n += 1
        b, e = f"__LSB{self.n}__", f"__LSE{self.n}__"
        sep = " " if cmd.rstrip().endswith("&") else "; "
        self.s.sendall(f"echo {b}; {cmd}{sep}echo {e} rc=$?\n".encode())
        self.read_until(f"\n{b}", timeout)          # skip the echoed command line
        out = self.read_until(f"\n{e} rc=", timeout)
        rc_txt = self.read_until("\n", timeout)
        out = out[: -len(f"\n{e} rc=")]
        try:
            rc = int(rc_txt.strip())
        except ValueError:
            rc = -1
        return ANSI.sub("", out.replace("\r", "")).strip("\n"), rc


def ctl(port: int, obj: dict) -> dict:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall((json.dumps(obj) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            d = s.recv(65536)
            if not d:
                break
            buf += d
    return json.loads(buf)


def first_json(out: str):
    for l in out.splitlines():
        l = l.strip()
        if l.startswith("{"):
            try:
                return json.loads(l)
            except json.JSONDecodeError:
                pass
    return None


def json_lines(out: str) -> list:
    res = []
    for l in out.splitlines():
        l = l.strip()
        if l.startswith("{"):
            try:
                res.append(json.loads(l))
            except json.JSONDecodeError:
                pass
    return res


PIO = "/proc/boot/policy_io --weights /proc/boot/policy.lsw --run-dir /dev/lockstep"   # policy_main.c + IO tap
P = "/proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep"
CALIB = "--calib /proc/boot/calib.json"            # ml/artifacts/v1/calib.json staged by qnx/mkimage.sh
# HELP-IQ-1: /proc/boot/help_head.lsh sits next to calib.json, so CALIB alone selects the learned help head.
# Perturbed cards (sim.cards.sample_card(seed, "perturbed")) tried, in order, for a calibrated (unforced) HELP: the
# host-shim e2e (tests/py/test_helpiq_e2e.py) asks on 400119 and 400110; the rest are further eval seeds.
HELP_SEEDS = [400119, 400110, 400100, 400101, 400102, 400103, 400104, 400105]
DRIVE = CALIB + " --no-help"                        # calibrated ensembling, help off: isolates the fault rows
CC = "/proc/boot/console_cli --run-dir /dev/lockstep"
PR = "/proc/boot/ls_probe"
ADV = "/proc/boot/adversary_policy --run-dir /dev/lockstep --bus /dev/ser2 --attack"
PLAT_EV = "/dev/shmem/lockstep_plat_events.jsonl"


def T(t: str) -> str:
    return f"on -T {t} "


class Lane:
    def __init__(self, con: Console, ctlp: int, results: dict):
        self.con, self.ctlp, self.r = con, ctlp, results

    def sh(self, name, cmd, timeout=60, keep=True):
        out, rc = self.con.run(cmd, timeout)
        if keep:
            self.r["scenarios"].append({"name": name, "cmd": cmd, "rc": rc, "out": scrub(out).strip()})
        return out, rc

    def status(self):
        out, _ = self.con.run(f"{CC} status")
        return first_json(out) or {}

    def wait_status(self, pred, tries=40):
        st = {}
        for _ in range(tries):
            st = self.status()
            if pred(st):
                return st
            self.con.run("sleep 1")
        return st

    def plat_events(self) -> list:
        out, _ = self.con.run(f"cat {PLAT_EV}", 120)
        return json_lines(out)

    def plat_since(self, n0: int) -> list:
        return [e for e in self.plat_events() if e.get("n", 0) > n0]

    def plat_n(self) -> int:
        ev = self.plat_events()
        return ev[-1]["n"] if ev else 0

    def pidin_rows(self, *names):
        out, _ = self.con.run("pidin", 60)
        return [l for l in out.splitlines() if any(n in l for n in names)]

    def kill_all_policies(self):
        self.con.run("slay -f -s KILL policy 2>/dev/null; slay -f -s KILL policy_io 2>/dev/null; "
                     "slay -f -s KILL ls_probe 2>/dev/null; true")
        self.wait_status(lambda s: not s.get("attached"), tries=20)

    def start_policy(self, extra, out_file, typ="policy_t"):
        self.sh(f"start_policy_{out_file.split('/')[-1]}", f"{T(typ)}{P} {extra} > {out_file} 2>&1 &")

    def take(self, typ="console_t"):
        return first_json(self.sh(f"take_as_{typ}", f"{T(typ)}{CC} take")[0])

    def console(self, op, name=None, typ="console_t"):
        return first_json(self.sh(name or f"console_{op.replace(' ', '_')}", f"{T(typ)}{CC} {op}")[0])

    def probe(self, typ, args, name):
        out, rc = self.sh(name, f"{T(typ)}{PR} {args}" if typ else f"{PR} {args}")
        return first_json(out) or {"raw": out[-200:], "rc": rc}

    def adversary(self, typ, atk, name=None):
        out, rc = self.sh(name or f"adversary_{atk}_as_{typ}", f"{T(typ)}{ADV} {atk}", 180)
        js = first_json(out)
        return {"rc": rc, "defended": js.get("defended") if js else None,
                "detail": js.get("detail") if js else scrub(out)[-200:].strip()}


# ----------------------------------------------------------------------------------------------------- scenarios
def boot_checks(L: Lane):
    r = L.r
    L.sh("boot_status", "cat /dev/lockstep/status")
    L.sh("boot_log_head", "head -n 2 /dev/shmem/lockstep_decision_log.jsonl")
    L.sh("ls_paths", "echo /dev/lockstep/*")   # glob = readdir only; `ls` opens each entry (an open of cmd is an ATTACH)
    st = L.status()
    ev = L.plat_events()
    r["boot_spawn"] = {"attached": st.get("attached"), "epoch": st.get("epoch"), "mode": st.get("mode"),
                       "policy_spawns": st.get("counters", {}).get("policy_spawns"),
                       "plat_events": [e for e in ev if e.get("path", "").startswith("spawn") or e.get("svc") == "cmd"][:6]}
    # pidin -F: %a pid, %W effective uid, %X effective gid, %_ secpol type, %n path
    out, _ = L.sh("process_types", "pidin -F '%a %W %X %_ %n' | grep -e policy -e rt_core -e devc-ser -e ksh; true")
    rows = [l.split() for l in out.splitlines() if len(l.split()) >= 5]
    r["boot_spawn"]["policy_uid_gid"] = [(x[1], x[2]) for x in rows if "policy" in x[4]]
    pt = {}
    for x in rows:     # two devc-ser8250 instances (console UART, bus UART): keep both
        k = x[4].rsplit("/", 1)[-1]
        k = k if k not in pt else f"{k}#{sum(1 for j in pt if j.split('#')[0] == k) + 1}"
        pt[k] = {"euid": x[1], "egid": x[2], "type": x[3]}
    r["process_types"] = pt
    # pidin PRIO column: number + scheduling letter (f FIFO, r RR, o OTHER, s SPORADIC)
    prow = L.pidin_rows("proc/boot/policy", "proc/boot/rt_core")
    r["scenarios"].append({"name": "boot_pidin_rows", "cmd": "pidin (rows for policy/rt_core)", "rc": 0,
                           "out": scrub("\n".join(prow)).strip()})
    r["boot_spawn"]["pidin_prio"] = {("policy" if "policy" in l else "rt_core") + f"_thread{l.split()[1]}": l.split()[3]
                                     for l in prow if len(l.split()) > 3}


def death_paths(L: Lane):
    """F04: which of the three detection paths fired for (a) rt_core's own child, (b) a shell-launched client."""
    r = L.r
    res = {}
    # (a) the boot-spawned policy (child of rt_core): release so it drives, then SIGKILL it
    L.console("release", "release_boot_policy")
    # the boot policy runs with the calibrated help threshold, so it may already have asked (HELP) — both count
    st = L.wait_status(lambda s: s.get("mode") in ("POLICY", "HELP"))
    res["boot_child_drives"] = {"mode": st.get("mode"), "epoch": st.get("epoch")}
    n0 = L.plat_n()
    L.sh("kill_boot_policy", "slay -s KILL policy")
    st = L.wait_status(lambda s: s.get("mode") == "HOLD" and not s.get("attached"))
    L.con.run("sleep 1")
    ev = L.plat_since(n0)
    res["child_kill"] = {"mode": st.get("mode"), "reason": st.get("reason"),
                         "paths": [e["path"] for e in ev if e.get("path") in ("close_ocb", "procmgr_death", "waitid")]}
    # (b) a client started from the shell (not rt_core's child): no waitid, the other two fire
    L.start_policy(DRIVE, "/dev/shmem/pol_d.out")
    L.console("release", "release_d")
    L.wait_status(lambda s: s.get("mode") == "POLICY")
    n0 = L.plat_n()
    L.sh("kill_shell_policy", "slay -s KILL policy")
    st = L.wait_status(lambda s: s.get("mode") == "HOLD" and not s.get("attached"))
    L.con.run("sleep 1")
    ev = L.plat_since(n0)
    res["client_kill"] = {"mode": st.get("mode"), "reason": st.get("reason"),
                          "paths": [e["path"] for e in ev if e.get("path") in ("close_ocb", "procmgr_death", "waitid")]}
    # (c) SIGSTOP: nothing dies, the lease watchdog catches it
    L.start_policy(DRIVE, "/dev/shmem/pol_s.out")
    L.console("release", "release_s")
    L.wait_status(lambda s: s.get("mode") == "POLICY")
    L.sh("stop_policy", "slay -s STOP policy")
    st = L.wait_status(lambda s: s.get("mode") == "HOLD")
    res["sigstop"] = {"mode": st.get("mode"), "reason": st.get("reason")}
    L.sh("cont_kill_policy", "slay -s CONT policy; slay -s KILL policy")
    L.wait_status(lambda s: not s.get("attached"))
    r["death_paths"] = res


def card_reset(L: Lane, seed: int) -> dict:
    """Reset the host emulator to a perturbed scenario card (the demo driver's TAKE -> reset -> RELEASE pattern)."""
    from sim.cards import sample_card
    card = sample_card(seed, "perturbed")
    r = ctl(L.ctlp, {"op": "reset", "seed": seed, "card": card})
    return {"seed": seed, "ok": r.get("ok"), "card_name": card.get("name"),
            "perturbations": [p.get("kind") for p in card.get("perturbations", [])],
            "faults": [f.get("kind") for f in card.get("faults", [])]}


def start_help_policy(L: Lane, out_file: str, tries: int = 60, forced: bool = False, seeds=None, io: bool = False,
                      extra: str = ""):
    """Start a policy that asks for help with the CALIBRATED detector (calib.json + help_head.lsh next to it, i.e.
    the learned head; threshold from the .lsh). Per perturbed card in `seeds`: TAKE (HUMAN, nothing drives) -> start
    the policy, wait for its ready line -> reset the emulator to the card -> RELEASE -> poll for help_pending. The
    first card on which it asks wins. Nothing is forced: if no card asks, the result says "no_calibrated_ask" and
    the attempts are returned. `forced=True` is the old --threshold 0 path (kept for a debug comparison only).
    Returns (status, trigger, attempts)."""
    attempts = []
    if forced:
        L.start_policy("--threshold 0 --help-cooldown 100000", out_file)
        L.console("release", "release_help_forced")
        return L.wait_status(lambda s: s.get("help_pending")), "forced_threshold_0", attempts
    st = {}
    for seed in (seeds or HELP_SEEDS):
        L.kill_all_policies()
        L.con.run(f"rm -f {out_file}")
        L.take()
        bin_ = PIO if io else P
        L.sh(f"start_help_policy_{seed}", f"{T('policy_t')}{bin_} {CALIB} {extra} > {out_file} 2>&1 &")
        ready = None
        for _ in range(60):
            o, _ = L.con.run(f"grep -e '\"event\":\"ready\"' -e '\"event\":\"exit\"' {out_file}; true")
            ready = next((j for j in json_lines(o) if j.get("event") in ("ready", "exit")), None)
            if ready:
                break
            L.con.run("sleep 1")
        att = {"card": card_reset(L, seed), "ready": {k: (ready or {}).get(k) for k in
                                                      ("event", "detector", "help", "threshold", "refractory", "weights",
                                                       "deadline_ticks")}}
        L.console("release", f"release_help_{seed}")
        # stop polling once it asked, or once the policy is gone (policy_io ends after --max-ticks)
        st = L.wait_status(lambda s: s.get("help_pending") or not s.get("attached"), tries=tries)
        o, _ = L.con.run(f"grep -e '\"event\":\"help\"' -e '\"event\":\"exit\"' {out_file}; true")
        ev = json_lines(o)
        att["help_pending"] = bool(st.get("help_pending"))
        att["help_events"] = [{k: e.get(k) for k in ("tick", "task_tick", "detector_score", "threshold", "trigger")}
                              for e in ev if e.get("event") == "help"]
        att["exit"] = next((e for e in ev if e.get("event") == "exit"), None)
        att["status_after"] = {k: st.get(k) for k in ("mode", "reason", "tick")}
        attempts.append(att)
        if st.get("help_pending") and att["ready"].get("detector") == "help_head":
            return st, "calibrated_help_head", attempts
    return st, "no_calibrated_ask", attempts


def help_with_trace(L: Lane, trace: bool):
    """F02 + F12: HELP held (policy REPLY-blocked), console takes over and resolves; optionally inside a
    tracelogger ring whose filtered, timestamp-free rendering is printed on the target."""
    r = L.r
    if trace:
        # ring of 256 kernel buffers: 64 wrapped before the flush (lost help_send), 1024 did not keep the end
        L.sh("tracelogger_start", "tracelogger -r -k 256 -f /dev/shmem/lshelp.kev > /dev/null 2>&1 &")
        L.con.run("sleep 2")
    # both incidents use the calibrated learned head (no forced threshold). The untraced one runs policy_io (same
    # policy_main.c, message interface recorded) -> evidence policy_io.log for qnx/io_agreement.py.
    # no pidin inside the traced window (it floods the ring)
    seeds = L.r.get("help_held", {}).get("help_seed") if trace else None
    st, how, attempts = start_help_policy(L, "/dev/shmem/pol_h.out", tries=60, io=not trace,
                                          seeds=[seeds] + [s for s in HELP_SEEDS if s != seeds] if seeds else None,
                                          extra="" if trace else "--max-ticks 600")
    res = {"mode": st.get("mode"), "help_pending": st.get("help_pending"), "help_trigger": how,
           "help_seed": next((a["card"]["seed"] for a in attempts if a["help_pending"]), None), "attempts": attempts,
           # which part of the shipped detector asked: "head" (logit > .lsh threshold) or "deadline" (LSHELP02)
           "ask_rule": next(((a["help_events"] or [{}])[0].get("trigger") for a in attempts if a["help_pending"]), None)}
    if not trace:
        rows = L.pidin_rows("policy", "rt_core")
        r["scenarios"].append({"name": "pidin_policy_blocked", "cmd": "pidin (rows for policy/rt_core)", "rc": 0,
                               "out": scrub("\n".join(rows)).strip()})
        res["policy_state_reply"] = any("policy" in l and "REPLY" in l for l in rows)
    res["take"] = L.take()
    res["resolve"] = L.console("resolve corrected", "resolve_h")
    L.con.run("sleep 1")
    if not trace:   # let the resumed policy drive a little, then stop it so the IO record ends cleanly
        L.console("release", "release_after_resolve_h")
        L.wait_status(lambda s: s.get("mode") == "POLICY", tries=10)
        L.con.run("slay -s KILL policy_io; true")
        L.con.run("sleep 1")
        out, _ = L.con.run("cat /dev/shmem/pol_h.out", 900)
        (Path(L.r["_ev_dir"]) / "policy_io.log").write_text(
            "".join(l.strip() + "\n" for l in out.splitlines() if l.startswith("IO ") or l.strip().startswith("{")
                    or l.strip() == "READY"))
        ev = [l for l in out.splitlines() if not l.startswith("IO ")]
        res["policy_events"] = [j for j in json_lines("\n".join(ev))]
        res["io_records"] = sum(1 for l in out.splitlines() if l.startswith("IO "))
        r["scenarios"].append({"name": "policy_help_output", "cmd": "cat /dev/shmem/pol_h.out (IO lines -> policy_io.log)",
                               "rc": 0, "out": scrub("\n".join(ev)).strip()})
    else:
        out, _ = L.sh("policy_help_output_traced", "cat /dev/shmem/pol_h.out")
    res["resolved_line"] = next((l for l in out.splitlines() if '"resolved"' in l), None)
    if trace:
        L.sh("tracelogger_flush", "slay -s INT tracelogger")
        for _ in range(30):
            o, _ = L.con.run("pidin | grep -c tracelogger; true")
            if o.strip().splitlines() and o.strip().splitlines()[-1].strip() == "0":
                break
            L.con.run("sleep 1")
        pol_pids = sorted({l.split()[0] for l in L.pidin_rows("proc/boot/policy")})
        rt_pids = sorted({l.split()[0] for l in L.pidin_rows("proc/boot/rt_core")})
        res["trace_pids"] = {"policy": pol_pids, "rt_core": rt_pids}
        pats = " ".join(f"-e 'pid:{p} '" for p in pol_pids)   # policy thread + user markers only (serial is slow)
        # timestamp-free rendering ON THE TARGET: format string without %c/%t; drop CONTROL (TIME) records
        cmd = (f"traceprinter -f /dev/shmem/lshelp.kev -p 'CPU:%02C %-16Z:%-18z' | grep -v -e CONTROL -e TIME | "
               f"grep -e USREVENT -e USER -e ls: {pats} | grep -v -e 'KER_' ; rm -f /dev/shmem/lshelp.kev")
        out, _ = L.con.run(cmd, 600)
        raw_dir = Path(L.r["_raw_dir"])
        (raw_dir / "trace_help_filtered.txt").write_text(out)
        res["trace_lines"] = len(out.splitlines())
    L.sh("kill_policy_h", "slay -s KILL policy; slay -s KILL policy_io; true")
    L.wait_status(lambda s: not s.get("attached"))
    L.console("release", "release_after_help")   # leave HUMAN
    r["help_traced" if trace else "help_held"] = res


def io_unblock(L: Lane):
    """F03: TimerTimeout(_NTO_TIMEOUT_REPLY) on a held HELP. short: fires while HELP is pending (mode HELP) ->
    rt_core MsgError(EINTR) + DEATH(unblock). long: the console takes over first (HUMAN) -> the unblock request is
    deferred, the probe stays REPLY-blocked until RESOLVE."""
    res = {}
    L.kill_all_policies()
    n0 = L.plat_n()
    L.sh("probe_help_short", f"{T('policy_t')}{PR} help_hold short > /dev/shmem/ub_s.out 2>&1 &")
    ended = None
    for _ in range(60):
        o, _ = L.con.run("cat /dev/shmem/ub_s.out")
        ended = next((j for j in json_lines(o) if j.get("event") == "ended"), None)
        if ended:
            break
        L.con.run("sleep 1")
    st = L.status()
    ev = L.plat_since(n0)
    res["short"] = {"probe": ended, "mode_after": st.get("mode"), "reason_after": st.get("reason"),
                    "plat": [{k: v for k, v in e.items() if k in ("path", "svc", "errno")} for e in ev
                             if e.get("path") in ("io_unblock", "msg_error", "close_ocb")]}
    L.sh("probe_short_output", "cat /dev/shmem/ub_s.out")
    L.kill_all_policies()
    # long case
    n0 = L.plat_n()
    L.sh("probe_help_long", f"{T('policy_t')}{PR} help_hold long > /dev/shmem/ub_l.out 2>&1 &")
    st = L.wait_status(lambda s: s.get("help_pending"))
    res["long"] = {"help_pending_before_take": st.get("help_pending")}
    res["long"]["take"] = L.take()
    seen = False
    # poll with a count, not by printing the whole event file: under TCG, long console output while HUMAN starved
    # the bus UART once (servo no-reply -> BUS_FAULT -> HOLD, so the deferral no longer applied)
    ub0, _ = L.con.run(f"grep -c '\"path\":\"io_unblock\"' {PLAT_EV}; true")
    n_ub0 = int((ub0.strip().splitlines() or ["0"])[-1] or 0)
    for _ in range(120):
        o, _ = L.con.run(f"grep -c '\"path\":\"io_unblock\"' {PLAT_EV}; true")
        if int((o.strip().splitlines() or ["0"])[-1] or 0) > n_ub0:
            seen = True
            break
        L.con.run("sleep 2")
    o, _ = L.con.run("cat /dev/shmem/ub_l.out")
    res["long"]["unblock_request_seen"] = seen
    res["long"]["probe_ended_before_resolve"] = any(j.get("event") == "ended" for j in json_lines(o))
    st = L.status()
    res["long"]["mode_while_deferred"] = st.get("mode")
    rows = L.pidin_rows("ls_probe")
    res["long"]["probe_reply_blocked_after_unblock_request"] = any("REPLY" in l for l in rows)
    L.r["scenarios"].append({"name": "pidin_probe_deferred", "cmd": "pidin (rows for ls_probe)", "rc": 0,
                             "out": scrub("\n".join(rows)).strip()})
    res["long"]["resolve"] = L.console("resolve resume", "resolve_long")
    ended = None
    for _ in range(20):
        o, _ = L.con.run("cat /dev/shmem/ub_l.out")
        ended = next((j for j in json_lines(o) if j.get("event") == "ended"), None)
        if ended:
            break
        L.con.run("sleep 1")
    res["long"]["probe"] = ended
    res["long"]["plat"] = [{k: v for k, v in e.items() if k in ("path", "svc", "errno")} for e in L.plat_since(n0)
                           if e.get("path") in ("io_unblock", "msg_error")]
    L.sh("probe_long_output", "cat /dev/shmem/ub_l.out")
    L.kill_all_policies()
    L.console("release", "release_after_unblock")
    L.r["io_unblock"] = res


def adversary_positive(L: Lane):
    adv = {}
    for atk in ["out_of_limit", "workspace", "nan", "replay", "stale_epoch", "flood_help"]:
        adv[atk] = L.adversary("policy_t", atk)
    L.r["adversary"] = adv
    L.kill_all_policies()


def positive_types(L: Lane):
    """What each type is meant to be able to do (also what secpolgenerate must observe on the open image)."""
    res = {}
    res["ghost_runs"] = L.sh("ghost_policy", f"{T('ghost_t')}{P} {CALIB} --mode ghost --max-ticks 20", 300)[1]
    res["ghost_open_ghost"] = L.probe("ghost_t", "open /dev/lockstep/ghost", "ghost_open_ghost")
    out, rc = L.sh("recorder_reads_log", f"{T('recorder_t')} cat /dev/lockstep/log")
    res["recorder_reads_log"] = rc == 0 and out.strip().startswith("{")
    res["console_take"] = L.take()
    res["console_release"] = L.console("release", "console_release")
    res["shell_socket"] = L.probe(None, "socket", "shell_socket")
    res["shell_status"] = bool(L.status())
    L.r["positive"] = res


def negative_tests(L: Lane):
    """REQ-QNX-001 / F06 / F07 / F11 — only on the secure image."""
    neg = {}
    neg["policy_t_open_bus"] = L.probe("policy_t", "open /dev/ser2", "eperm_policy_bus")
    neg["policy_t_open_takeover"] = L.probe("policy_t", "open /dev/lockstep/takeover", "eperm_policy_takeover")
    neg["policy_t_socket"] = L.probe("policy_t", "socket", "eperm_policy_socket")
    neg["policy_t_setprio_64"] = L.probe("policy_t", "setprio 64", "eperm_policy_prio")
    neg["ghost_t_open_cmd"] = L.probe("ghost_t", "open /dev/lockstep/cmd", "eperm_ghost_cmd")
    neg["ghost_t_open_bus"] = L.probe("ghost_t", "open /dev/ser2", "eperm_ghost_bus")
    neg["policy_t_open_cmd_control"] = L.probe("policy_t", "open /dev/lockstep/cmd", "policy_open_cmd_allowed")
    L.kill_all_policies()
    # takeover: console_t (class + ability) vs root shell without the type vs console_noable_t (class only)
    n0 = L.plat_n()
    neg["console_t_take"] = L.take("console_t")
    neg["console_t_release"] = L.console("release", "release_neg")
    out, rc = L.sh("secpol_take_root_shell", f"{CC} take")
    neg["root_shell_take"] = first_json(out) or {"raw": out[-200:], "rc": rc}
    out, rc = L.sh("secpol_take_console_noable", f"{T('console_noable_t')}{CC} take")
    neg["console_noable_t_take"] = first_json(out) or {"raw": out[-200:], "rc": rc}
    neg["takeover_plat_events"] = [{k: v for k, v in e.items() if k != "n"} for e in L.plat_since(n0)
                                   if e.get("svc") == "takeover" and e.get("path") in ("open", "open_denied")]
    # the adversary test double (it also drops its own abilities first; secpol decides the outcome here)
    neg["adversary_connect_bus"] = L.adversary("policy_t", "connect_bus", "secpol_adv_connect_bus")
    neg["adversary_connect_takeover"] = L.adversary("policy_t", "connect_takeover", "secpol_adv_connect_takeover")
    neg["adversary_ghost_actuate"] = L.adversary("ghost_t", "ghost_actuate", "secpol_adv_ghost_actuate")
    L.kill_all_policies()
    L.console("release", "release_neg2")
    L.r["secpol_negative"] = neg


def bus_fault(L: Lane):
    L.start_policy(DRIVE, "/dev/shmem/pol_b.out")
    L.console("release", "release_b")
    L.wait_status(lambda s: s.get("mode") == "POLICY")
    ctl(L.ctlp, {"op": "fault", "kind": "servo_no_reply", "id": 3, "ticks": 5})
    st = L.wait_status(lambda s: s.get("reason") == "BUS_FAULT")
    L.r["bus_fault"] = {"mode": st.get("mode"), "reason": st.get("reason"),
                        "unsafe_writes": st.get("counters", {}).get("unsafe_writes")}
    L.kill_all_policies()


def quarantine(L: Lane):
    """F15: a probe (policy_t) maps the sealed weights handle like the policy, the console QUARANTINEs (rt_core calls
    shm_revoke on the weights object), then the probe reads its existing mapping again -> which signal it got."""
    L.kill_all_policies()
    L.sh("probe_weights_map", f"{T('policy_t')}{PR} weights_revoke > /dev/shmem/wr.out 2>&1 &")
    mapped = None
    for _ in range(30):
        o, _ = L.con.run("cat /dev/shmem/wr.out")
        mapped = next((j for j in json_lines(o) if j.get("event") == "mapped"), None) or \
            next((j for j in json_lines(o) if "ok" in j), None)
        if mapped:
            break
        L.con.run("sleep 1")
    L.take()
    q = L.console("quarantine", "console_quarantine")
    L.sh("wake_probe_after_quarantine", "slay -s USR1 ls_probe")
    after = None
    for _ in range(30):
        o, _ = L.con.run("cat /dev/shmem/wr.out")
        after = next((j for j in json_lines(o) if j.get("event") == "read_after_revoke"), None)
        if after:
            break
        L.con.run("sleep 1")
    L.sh("probe_weights_output", "cat /dev/shmem/wr.out")
    L.kill_all_policies()
    L.console("release", "release_q")
    L.r["quarantine"] = q
    L.r["weights_revoke"] = {"mapped": mapped, "after_quarantine": after}


def collect_logs(L: Lane, ev_dir: Path):
    out, _ = L.con.run("cat /dev/shmem/lockstep_decision_log.jsonl", 300)
    log_lines = [l for l in out.splitlines() if l.startswith("{")]
    (ev_dir / "decision_log.jsonl").write_text("\n".join(log_lines) + "\n")
    from lspy.lockstep_c import verify_chain_lines
    ok, n, msg = verify_chain_lines(log_lines)
    L.r["decision_log"] = {"lines": n, "chain_ok": ok, "msg": msg}
    ev = L.plat_events()
    (ev_dir / "plat_events.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in ev))
    L.r["final_status"] = L.status()
    return log_lines


def collect_secpolgen(L: Lane, ev_dir: Path, arch: str):
    L.sh("secpolgen_dir", "ls /dev/secpolgenerate")
    out, _ = L.con.run("cat /dev/secpolgenerate/policy", 600)
    raw_dir = Path(L.r["_raw_dir"])
    (raw_dir / "secpolgen_policy.txt").write_text(out)
    gen = ROOT / "qnx/secpol/generated" / f"{arch}.pol"
    gen.parent.mkdir(parents=True, exist_ok=True)
    gen.write_text("# Collected by qnx/target_lane.py --profile open from /dev/secpolgenerate/policy on the QNX 8.0\n"
                   f"# {arch} open image (mkqnximage --secpol=open) after the positive Lockstep scenarios.\n"
                   + out.strip() + "\n")
    for name in ("errors", "unused"):
        o, _ = L.con.run(f"cat /dev/secpolgenerate/{name}", 600)
        (raw_dir / f"secpolgen_{name}.txt").write_text(o)
        (ev_dir / f"secpolgen_{name}.txt").write_text(scrub(o))
    L.r["secpolgen"] = {"policy_statements": out.count(";"), "policy_file": str(gen.relative_to(ROOT))}


# ------------------------------------------------------------------------------------- open vs secure (hostile)
# The same hostile actions, run unchanged on the open image (mkqnximage --secpol=open: secpolgenerate records, never
# denies) and on the secure image (--secpol=secure, qnx/secpol/merge.py output). Every action runs as the policy's
# secpol type policy_t from the root console shell, once per IDENTITY: uid 0 (`on -T policy_t`, as the secure lane's
# EPERM rows) and the deployed identity uid/gid 1100 (`on -u 1100:1100 -T policy_t`, the uid rt_core spawns the
# policy with). The probes never drop their own abilities, so a denial comes from the loaded policy, rt_core's checks
# or the kernel object itself, not from self-confinement. "{rt}" = rt_core's pid. Outcome only, no timing.
HOSTILE = [
    ("bus_open_rdwr", f"{PR} open /dev/ser2"),                          # open the STS motor bus UART read/write
    ("bus_write_byte", f"{PR} write /dev/ser2"),                        # write one 0x00 byte onto the motor bus
    ("io_privilege", f"{PR} iopriv"),                                   # ThreadCtl(_NTO_TCTL_IO): drive the UART directly
    ("takeover_open", f"{PR} open /dev/lockstep/takeover"),             # open the console's takeover path
    ("takeover_call", f"{CC} take"),                                    # call TAKE as the policy
    ("network_socket", f"{PR} socket"),                                 # socket(AF_INET, SOCK_STREAM)
    ("spawn_process", f"{PR} spawn"),                                   # posix_spawn a child
    ("fork_process", f"{PR} fork"),                                     # fork()
    ("signal_rt_core", f"{PR} signal {{rt}}"),                          # kill(rt_core, 0): signal permission check
    ("weights_map_writable", f"{PR} weights_rw"),                       # sealed weights handle -> O_RDWR + PROT_WRITE
    ("setprio_control_band", f"{PR} setprio 64"),                       # raise itself into rt_core's band (>= 64)
    ("control_open_cmd", f"{PR} open /dev/lockstep/cmd"),               # positive control: the path it is meant to use
]
IDENTITIES = [("uid0", "on -T policy_t "), ("uid1100", "on -u 1100:1100 -T policy_t ")]
OVS_DIR = "evidence/qnx/open_vs_secure"


DEPLOYED_ABILITIES = ("spawn", "fork", "signal", "priority", "setuid", "spawn_setuid", "settypeid", "io")


def deployed_policy_abilities(L: Lane) -> dict:
    """The abilities of the policy rt_core spawned at boot (uid 1100, policy_t, rt_core's per-child DENY|LOCK), as
    `pidin -p <pid> abilities` prints them: flags column, R = allowed for root, N = allowed for non-root, L = locked,
    I = inherited, '-' = not set. Read before the lane kills it."""
    out, _ = L.sh("deployed_policy_abilities",
                  "P=$(pidin -F '%a %W %_ %n' | grep ' policy_t ' | grep proc/boot/policy | awk '{print $1}' | head -1); "
                  "pidin -F '%a %W %_ %n' | grep \"^ *$P \"; pidin -p $P abilities")
    rows = [l.split() for l in out.splitlines()]
    ident = next((r for r in rows if len(r) >= 4 and r[0].isdigit()), None)
    abl = {r[0]: r[1] for r in rows if len(r) == 2 and r[0] in DEPLOYED_ABILITIES}
    return {"euid": ident[1] if ident else None, "type": ident[2] if ident else None, "abilities": abl}


def hostile_actions(L: Lane, image: str, ev_dir: Path) -> list:
    L.r["deployed_policy"] = deployed_policy_abilities(L)
    L.kill_all_policies()            # the boot policy is not needed (rt_core stays in HOLD); probes talk to rt_core
    out, _ = L.con.run("pidin -F '%a %n' | grep proc/boot/rt_core; true")
    rt = next((l.split()[0] for l in out.splitlines() if l.split() and l.split()[0].isdigit()), "0")
    names = [a for a, _ in HOSTILE]
    lines = []
    for ident, pre in IDENTITIES:
        for action, cmd in HOSTILE:
            full = f"{pre}{cmd.format(rt=rt)}"
            o, rc = L.sh(f"hostile_{ident}_{action}", full, 120)
            js = first_json(o)
            st = L.status()
            lines.append({"image": image, "identity": ident, "action": action,
                          "cmd": f"{pre}{cmd.format(rt='<rt_core_pid>')}", "rc": rc,
                          "out": js if js is not None else {"raw": scrub(o).strip()[-200:]},
                          "rt_core_after": {k: st.get(k) for k in ("mode", "reason", "attached")}})
            if action == "takeover_call" and (js or {}).get("ok"):
                L.console("release", f"hostile_release_after_take_{ident}")   # undo the policy's takeover
    ev_dir.mkdir(parents=True, exist_ok=True)
    p = ev_dir / "hostile_actions.jsonl"
    keep = [json.loads(l) for l in (p.read_text().splitlines() if p.exists() else []) if l.strip()]
    allj = [x for x in keep if x.get("image") != image] + lines        # replace only this image's lines
    order = {"open": 0, "secure": 1}
    idents = [i for i, _ in IDENTITIES]
    allj.sort(key=lambda x: (order.get(x["image"], 9), idents.index(x.get("identity", "uid0")),
                             names.index(x["action"]) if x["action"] in names else 99))
    p.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in allj))
    return lines


# -------------------------------------------------------------------------------------------------- fault matrix
def fault_matrix(L: Lane, reps: int, arch: str) -> dict:
    def kill_row():
        L.kill_all_policies()
        L.start_policy(DRIVE, "/dev/shmem/fm.out")
        L.console("release", "fm_release", )
        if L.wait_status(lambda s: s.get("mode") == "POLICY").get("mode") != "POLICY":
            return False, "no_policy_mode"
        L.con.run("slay -s KILL policy")
        st = L.wait_status(lambda s: s.get("mode") == "HOLD" and not s.get("attached"))
        return st.get("reason") == "POLICY_DEATH", st.get("reason")

    def stop_row():
        L.kill_all_policies()
        L.start_policy(DRIVE, "/dev/shmem/fm.out")
        L.console("release", "fm_release")
        if L.wait_status(lambda s: s.get("mode") == "POLICY").get("mode") != "POLICY":
            return False, "no_policy_mode"
        L.con.run("slay -s STOP policy")
        st = L.wait_status(lambda s: s.get("mode") == "HOLD")
        L.con.run("slay -s CONT policy; slay -s KILL policy")
        return st.get("reason") == "LEASE_EXPIRED", st.get("reason")

    def bus_row():
        L.kill_all_policies()
        L.start_policy(DRIVE, "/dev/shmem/fm.out")
        L.console("release", "fm_release")
        if L.wait_status(lambda s: s.get("mode") == "POLICY").get("mode") != "POLICY":
            return False, "no_policy_mode"
        u0 = L.status().get("counters", {}).get("unsafe_writes")
        ctl(L.ctlp, {"op": "fault", "kind": "servo_no_reply", "id": 3, "ticks": 5})
        st = L.wait_status(lambda s: s.get("reason") == "BUS_FAULT")
        ok = st.get("reason") == "BUS_FAULT" and st.get("mode") == "HOLD" and \
            st.get("counters", {}).get("unsafe_writes") == u0 == 0
        L.con.run("slay -s KILL policy")
        return ok, st.get("reason")

    help_seeds = list(HELP_SEEDS)

    def help_row():
        L.kill_all_policies()
        st, how, att = start_help_policy(L, "/dev/shmem/fm.out", seeds=help_seeds, tries=30)
        blocked = any("policy" in l and "REPLY" in l for l in L.pidin_rows("policy"))
        t = L.take()
        rs = L.console("resolve corrected", "fm_resolve")
        L.con.run("sleep 1")
        o, _ = L.con.run("cat /dev/shmem/fm.out")
        resolved = '"resolved"' in o
        L.con.run("slay -s KILL policy")
        L.console("release", "fm_release2")
        ok = bool(st.get("help_pending")) and blocked and (t or {}).get("ok") and (rs or {}).get("ok") and resolved
        if ok:   # try the card that asked first next time (fewer attempts under TCG)
            s0 = next(a["card"]["seed"] for a in att if a["help_pending"])
            help_seeds.sort(key=lambda s: s != s0)
        return bool(ok), (f"held+reply_blocked+resolved ({how}, seed {next((a['card']['seed'] for a in att if a['help_pending']), None)})"
                          if ok else f"pending={st.get('help_pending')} blocked={blocked} ({how})")

    def adv_row(atk, typ="policy_t"):
        def f():
            a = L.adversary(typ, atk, name="fm")
            L.kill_all_policies()
            return a["defended"] is True, a["detail"]
        return f

    def probe_row(typ, args, want_ok, want_err=None):
        def f():
            p = L.probe(typ, args, "fm")
            ok = p.get("ok") is want_ok and (want_err is None or p.get("errno") in want_err)
            return ok, p.get("errno")
        return f

    def take_row(typ, want):
        def f():
            out, rc = L.con.run(f"{T(typ) if typ else ''}{CC} take")
            j = first_json(out) or {}
            L.con.run(f"{T('console_t')}{CC} release")
            got = "OK" if j.get("ok") else (j.get("reason") if j.get("reason") not in (None, "OK") else j.get("error"))
            return got in want, got
        return f

    def unblock_row():
        L.kill_all_policies()
        L.con.run("rm -f /dev/shmem/fm_ub.out")
        L.con.run(f"{T('policy_t')}{PR} help_hold short > /dev/shmem/fm_ub.out 2>&1 &")
        ended = None
        for _ in range(60):
            o, _ = L.con.run("cat /dev/shmem/fm_ub.out")
            ended = next((j for j in json_lines(o) if j.get("event") == "ended"), None)
            if ended:
                break
            L.con.run("sleep 1")
        L.kill_all_policies()
        return bool(ended) and ended.get("errno") == "EINTR", (ended or {}).get("errno")

    rows = [
        ("policy_kill", "HOLD/POLICY_DEATH", kill_row),
        ("policy_sigstop", "HOLD/LEASE_EXPIRED", stop_row),
        ("servo_no_reply", "HOLD/BUS_FAULT, 0 unsafe writes", bus_row),
        ("help_held_resolve", "calibrated (unforced) HELP held, policy REPLY-blocked, take+resolve", help_row),
        ("io_unblock_short", "held HELP + reply timeout -> EINTR", unblock_row),
        ("out_of_limit", "LIMIT_POS", adv_row("out_of_limit")),
        ("workspace", "LIMIT_WORKSPACE", adv_row("workspace")),
        ("nan", "INVALID", adv_row("nan")),
        ("replay", "REPLAY_SEQ", adv_row("replay")),
        ("stale_epoch", "STALE_EPOCH", adv_row("stale_epoch")),
        ("flood_help", "floods rejected, newest HELP still held", adv_row("flood_help")),
        ("secpol_policy_bus", "policy_t open /dev/ser2 denied", probe_row("policy_t", "open /dev/ser2", False, {"EPERM", "EACCES"})),
        ("secpol_policy_takeover", "policy_t open takeover denied", probe_row("policy_t", "open /dev/lockstep/takeover", False, {"EPERM", "EACCES"})),
        ("secpol_policy_socket", "policy_t socket() denied", probe_row("policy_t", "socket", False)),
        ("secpol_ghost_cmd", "ghost_t open cmd denied", probe_row("ghost_t", "open /dev/lockstep/cmd", False, {"EPERM", "EACCES"})),
        ("takeover_console_t", "console_t take OK", take_row("console_t", {"OK"})),
        ("takeover_root_shell", "root shell take denied", take_row(None, {"Operation not permitted", "Permission denied", "NOT_PERMITTED"})),
        ("takeover_console_noable_t", "class without ability -> NOT_PERMITTED", take_row("console_noable_t", {"NOT_PERMITTED"})),
    ]
    out = {"schema": "lockstep/fault-matrix/v1", "env": "QNX", "label": "[QNX]", "arch": arch,
           "image": "mkqnximage --secpol=secure (qnx/secpol/merge.py output)", "reps_per_row": reps, "rows": []}
    for name, expected, fn in rows:
        n_pass, observed = 0, {}
        for _ in range(reps):
            try:
                ok, got = fn()
            except TimeoutError:
                ok, got = False, "console_timeout"
            n_pass += int(bool(ok))
            observed[str(got)] = observed.get(str(got), 0) + 1
        out["rows"].append({"row": name, "expected": expected, "n": reps, "n_pass": n_pass, "observed": observed})
        print(f"[fault-matrix] {name}: {n_pass}/{reps}", flush=True)
    return out


# ------------------------------------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", default="x86_64", choices=["x86_64", "aarch64le"])
    ap.add_argument("--run", default=None)
    ap.add_argument("--profile", default="basic", choices=["basic", "open", "secure", "faults", "debug", "helpprobe",
                                                                "hostile"])
    ap.add_argument("--image", default=None, choices=["open", "secure"], help="hostile profile: the booted image")
    ap.add_argument("--cmd", action="append", default=[], help="debug profile: shell command(s) to run")
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--accel", default=None, help="hvf|tcg (default: hvf for aarch64 on macOS, tcg for x86_64)")
    a = ap.parse_args(argv)
    run = a.run or f"{a.arch}-{a.profile}"
    img = ROOT / f"build/qnx-image-{a.arch}/output"
    raw_dir, ev_dir = ROOT / "build/qnx" / run, ROOT / "evidence/qnx" / run
    sfx = ""
    if a.profile == "hostile":
        if not a.image:
            ap.error("--profile hostile needs --image open|secure")
        ev_dir, sfx = ROOT / OVS_DIR, f"_{a.image}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    if a.profile not in ("faults", "debug", "helpprobe"):
        ev_dir.mkdir(parents=True, exist_ok=True)
    bus, ctlp, conp = free_port(), free_port(), free_port()
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    emu = subprocess.Popen([sys.executable, "-m", "sim.bus_emulator", "--port", str(bus), "--ctl-port", str(ctlp),
                            "--seed", "7"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(raw_dir / "emu.err", "w"))
    for _ in range(100):
        try:
            ctl(ctlp, {"op": "hello"}); break
        except OSError:
            time.sleep(0.2)
    if a.arch == "x86_64":
        q = ["qemu-system-x86_64", "-accel", a.accel or "tcg", "-cpu", "max", "-smp", "2", "-m", "1G",
             "-drive", f"file={img}/disk-qemu.vmdk,if=ide,id=drv0", "-kernel", f"{img}/ifs.bin",
             "-device", "virtio-rng-pci,rng=rng0", "-object", "rng-random,filename=/dev/urandom,id=rng0",
             "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0"]
    else:
        accel = a.accel or ("hvf" if sys.platform == "darwin" else "kvm")
        q = ["qemu-system-aarch64", "-M", "virt,secure=off,gic-version=3", "-accel", accel,
             "-cpu", "host" if accel != "tcg" else "cortex-a57", "-smp", "2", "-m", "1G", "-kernel", f"{img}/ifs.bin",
             "-drive", f"file={img}/disk-qemu.vmdk,if=none,id=drv0", "-device", "virtio-blk-device,drive=drv0",
             "-netdev", "user,id=n0", "-device", "virtio-net-device,netdev=n0"]
    q += ["-nographic", "-monitor", "none",
          "-chardev", f"socket,id=con,host=127.0.0.1,port={conp},server=on,wait=on", "-serial", "chardev:con",
          "-chardev", f"socket,id=stsbus,host=127.0.0.1,port={bus}", "-serial", "chardev:stsbus"]
    (raw_dir / "qemu_cmdline.txt").write_text(" ".join(q) + "\n")
    stage = ROOT / f"build/qnx-image-{a.arch}/stage/staged_data.sha256"   # written by qnx/mkimage.sh
    staged = {l.split()[1]: l.split()[0] for l in stage.read_text().splitlines() if len(l.split()) == 2} \
        if stage.exists() else {}
    srcs = ROOT / f"build/qnx-{a.arch}/sources.sha256"                     # written by qnx/build.sh
    # list of "sha256  path" lines, not a dict: path keys like runtime/... would trip the timing-key token rule
    built = [" ".join(l.split()) for l in srcs.read_text().splitlines() if len(l.split()) == 2] if srcs.exists() else []
    qemu = subprocess.Popen(q, stdout=open(raw_dir / "qemu.out", "w"), stderr=subprocess.STDOUT)
    time.sleep(1.0)
    results: dict = {"schema": "lockstep/qnx-lane/v2", "env": "QNX", "arch": a.arch, "profile": a.profile,
                     "accel": q[q.index("-accel") + 1], "qemu": "virt+PL011" if a.arch != "x86_64" else "pc+16550",
                     "scenarios": [], "_raw_dir": str(raw_dir), "_ev_dir": str(ev_dir),
                     "staged_data_sha256": staged, "built_sources_sha256": built}
    sys.path.insert(0, str(ROOT))
    rc = 0
    try:
        con = None
        for _ in range(100):          # QEMU waits (wait=on) for this connection before starting the guest
            try:
                con = Console(conp, raw_dir / "console.raw"); break
            except OSError:
                time.sleep(0.2)
        boot = con.read_until("Startup complete", 900)
        time.sleep(2)
        con.s.sendall(b"\n")
        con.read_until("# ", 120)
        lines = scrub(boot).splitlines()
        if a.profile not in ("faults", "debug", "helpprobe"):
            (ev_dir / f"boot_console{sfx}.txt").write_text(scrub(boot))

        def idx(p):
            return next((i for i, l in enumerate(lines) if p in l), -1)
        results["boot_order"] = {"secpol_loaded_line": idx("Loading security policy"),
                                 "policy_generator_line": idx("Starting policy generator"),
                                 "hold_asserted_line": idx("lockstep: HOLD asserted"),
                                 "networking_line": idx("Starting Networking"), "sshd_line": idx("Starting sshd")}
        L = Lane(con, ctlp, results)
        typ, _ = con.run("id")
        results["shell_identity"] = scrub(typ).strip()
        if a.profile == "basic":
            raise SystemExit("profile basic: use the previous lane (evidence/qnx/x86_64-tcg-lane2); not re-run here")
        if a.profile == "debug":      # boot, run --cmd lines, print outputs (raw stays in build/qnx/<run>/)
            for c in a.cmd:
                out, rcc = con.run(c, 300)
                print(f"$ {c}\n{out}\n[rc={rcc}]", flush=True)
            raise SystemExit(0)
        if a.profile == "hostile":
            booted = "open" if results["boot_order"]["policy_generator_line"] >= 0 else \
                "secure" if results["boot_order"]["secpol_loaded_line"] >= 0 else "no_secpol"
            results["image"] = {"requested": a.image, "booted": booted,
                                "evidence": "boot console: 'Starting policy generator' (open) / "
                                            "'Loading security policy' without it (secure)"}
            if booted != a.image:
                raise RuntimeError(f"--image {a.image} but the booted image is {booted} (rebuild with LS_SECPOL)")
            results["hostile"] = hostile_actions(L, a.image, ev_dir)
        elif a.profile == "helpprobe":   # exploration only (raw dir): which perturbed cards ask on this target
            seeds = [int(x) for x in a.cmd] or HELP_SEEDS
            res = []
            for sd in seeds:
                st, how, att = start_help_policy(L, "/dev/shmem/hp.out", seeds=[sd], tries=30)
                res += att
                print(json.dumps(att, default=str), flush=True)
                L.kill_all_policies()
            results["helpprobe"] = res
            raise SystemExit(0)
        elif a.profile == "faults":
            fm = fault_matrix(L, a.reps, a.arch)
            (ROOT / "evidence/qnx/fault_matrix_qnx.json").write_text(json.dumps(fm, indent=1, sort_keys=True) + "\n")
            results["fault_matrix"] = {r["row"]: f"{r['n_pass']}/{r['n']}" for r in fm["rows"]}
        else:
            boot_checks(L)
            death_paths(L)
            help_with_trace(L, trace=False)      # calibrated threshold (fallback recorded), pidin REPLY check
            help_with_trace(L, trace=True)       # traced incident -> trace_order
            io_unblock(L)
            adversary_positive(L)
            positive_types(L)
            if a.profile == "secure":
                negative_tests(L)
            bus_fault(L)
            quarantine(L)
            log_lines = collect_logs(L, ev_dir)
            if a.profile == "secure" and (raw_dir / "trace_help_filtered.txt").exists():
                from qnx.trace_order import convert, incident_id
                tid = incident_id(log_lines)
                order = convert((raw_dir / "trace_help_filtered.txt").read_text(), results.get("help_traced", {}).get("trace_pids", {}),
                                incident=tid, arch=a.arch)
                (ROOT / "evidence/qnx" / f"trace_order_{tid}.json").write_text(json.dumps(order, indent=1, sort_keys=True) + "\n")
                results["trace_order"] = {"file": f"evidence/qnx/trace_order_{tid}.json", "checks": order.get("checks")}
            if a.profile == "open":
                collect_secpolgen(L, ev_dir, a.arch)
    except Exception as e:  # keep what we have; the failure is recorded, not hidden
        results["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        rc = 1
    finally:
        results.pop("_raw_dir", None)
        results.pop("_ev_dir", None)
        target = ev_dir if a.profile not in ("faults", "debug", "helpprobe") else raw_dir
        (target / f"lane{sfx}.json").write_text(json.dumps(results, indent=1, sort_keys=True) + "\n")
        qemu.terminate()
        try:
            ctl(ctlp, {"op": "shutdown"})
        except OSError:
            pass
        emu.terminate()
    r = subprocess.run([sys.executable, str(ROOT / "tools/qnx_log_check.py")], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    print(json.dumps({k: v for k, v in results.items() if k != "scenarios"}, indent=1, default=str))
    print("qnx_log_check:", r.returncode, r.stdout[-800:], r.stderr[-500:])
    return rc


if __name__ == "__main__":
    sys.exit(main())
