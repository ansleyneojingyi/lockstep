"""Fault matrix [HOST] -> evidence/faults/fault_matrix.json.

Runs the REAL host-shim processes (build/host/rt_core, policy with ML's v1 weights, console_cli, and SYS's
test double build/host/tests/adversary_policy) against SIM's STS bus emulator (python -m sim.bus_emulator)
over TCP, exactly like SYS's tests/py/test_sys_runtime.py, and repeats every row `repeats` times (default 20,
pre-registered). Only pass counts and the observed gate reasons are reported - no timing of any kind.
Every run's decision log must also verify as a hash chain (CONTRACTS §8), else the run does not pass.

Host <-> QNX agreement: rows that SYS's QNX lane also exercised (evidence/qnx/*/lane.json) are compared on
the observed mode/reason; disagreements are reported, not hidden.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evalx.common import REPO, rate

BUILD = Path(os.environ.get("BUILD_DIR", REPO / "build" / "host"))
RT, POLICY, CONSOLE, ADV = BUILD / "rt_core", BUILD / "policy", BUILD / "console_cli", BUILD / "tests" / "adversary_policy"
WEIGHTS = REPO / "ml" / "artifacts" / "v1" / "policy.lsw"
CALIB = REPO / "ml" / "artifacts" / "v1" / "calib.json"          # the shipped help detector sits next to it
SHIPPED_HEAD = CALIB.parent / "help_head.lsh"
# Bus transaction timeout for the bus-fault rows. A liveness bound, not a measurement: servo_no_reply and corrupt_chk
# are judged by OUTCOME (a silent servo never answers however long rt_core waits; a corrupted checksum is retried and
# recovers), so a generous bound only keeps the healthy path immune to scheduler noise. Same value as
# tests/py/test_sys_runtime.py BUS_TIMEOUT_MS and the QNX TCG lane (qnx/image/snippets/ifs_start.70.custom).
BUS_TIMEOUT_MS = int(os.environ.get("LS_FAULTS_BUS_TIMEOUT_MS", "100"))
BUS_RETRIES = 1
FORCED_HEAD = REPO / "build" / "evalx" / "faults" / "forced_ask_head.lsh"   # test double: shipped head, thr -1e30


def write_forced_head() -> Path:
    """Copy of the shipped head with threshold -1e30 (asks at the first eligible tick) for rows that must provoke an
    ask (preregistration.yaml faults_policy_launch). Same weights, features and deadline as shipped."""
    from ml.help_head import Head
    h = Head.load(SHIPPED_HEAD)
    h.threshold = -1e30
    FORCED_HEAD.parent.mkdir(parents=True, exist_ok=True)
    return h.save(FORCED_HEAD)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(pred, timeout=10.0, step=0.05):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            v = pred()
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            v = None
        if v:
            return v
        time.sleep(step)
    return None


class Emu:
    def __init__(self):
        self.port, self.ctl = _free_port(), _free_port()
        env = dict(os.environ, PYTHONPATH=str(REPO))
        self.p = subprocess.Popen([sys.executable, "-m", "sim.bus_emulator", "--port", str(self.port), "--ctl-port",
                                   str(self.ctl), "--seed", "5"], cwd=REPO, env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        if not wait_for(lambda: self.req({"op": "hello"})["ok"], 60):
            raise RuntimeError("bus emulator did not start")

    def req(self, obj):
        with socket.create_connection(("127.0.0.1", self.ctl), timeout=10) as s:
            s.sendall((json.dumps(obj) + "\n").encode())
            buf = b""
            while not buf.endswith(b"\n"):
                d = s.recv(65536)
                if not d:
                    break
                buf += d
        return json.loads(buf)

    def stop(self):
        try:
            self.req({"op": "shutdown"})
        except OSError:
            pass
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.kill()


class Stack:
    _n = 0

    def __init__(self, emu, *rt_args):
        Stack._n += 1
        self.run = Path(f"/tmp/lsE{os.getpid()}_{Stack._n}_{id(self) % 9973}")
        self.run.mkdir(exist_ok=True)
        self.log = self.run / "decision_log.jsonl"
        emu.req({"op": "reset", "seed": 5})
        self.rt = subprocess.Popen([str(RT), "--bus", f"tcp:127.0.0.1:{emu.port}", "--run-dir", str(self.run),
                                    "--log", str(self.log), "--quiet", *rt_args],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
        self.procs = []
        if not wait_for(lambda: (self.run / "cmd").exists(), 10):
            raise RuntimeError("rt_core did not create services")

    def policy(self, *extra):
        """Always launched with --calib (shipped detector loaded as deployed); extra args e.g. --help-head FORCED."""
        p = subprocess.Popen([str(POLICY), "--weights", str(WEIGHTS), "--calib", str(CALIB), "--run-dir", str(self.run),
                              *extra], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.procs.append(p)
        if p.stdout.readline().strip() != "READY":
            raise RuntimeError("policy not ready")
        self.ready = json.loads(p.stdout.readline())
        return p

    def console(self, *args, token=True):
        cmd = [str(CONSOLE), "--run-dir", str(self.run)] + ([] if token else ["--no-token"]) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def status(self):
        return self.console("status")

    def adversary(self, attack, port):
        r = subprocess.run([str(ADV), "--run-dir", str(self.run), "--attack", attack, "--bus", f"tcp:127.0.0.1:{port}"],
                           capture_output=True, text=True, timeout=20)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        out["rc"] = r.returncode
        return out

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.kill()
            p.wait(5)
        if self.rt.poll() is None:
            self.rt.terminate()
        try:
            self.rt.wait(10)
        except subprocess.TimeoutExpired:
            self.rt.kill()
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        for f in self.run.iterdir():
            f.unlink()
        self.run.rmdir()
        from lspy.lockstep_c import verify_chain_lines
        ok, n, _ = verify_chain_lines(lines)
        return ok, n


def _mode(s, mode, reason=None):
    return wait_for(lambda: (lambda x: x if x["mode"] == mode and (reason is None or x["reason"] == reason) else None)(s.status()))


# ----------------------------------------------------------------------------- rows
def r_boot_hold(emu):
    s = Stack(emu, "--period-ms", "20")
    st = wait_for(lambda: (lambda x: x if x["tick"] >= 5 else None)(s.status()))
    return s, bool(st and st["mode"] == "HOLD"), st, "HOLD"


def r_policy_kill(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy()
    ok1 = _mode(s, "POLICY") is not None
    p.kill(); p.wait()
    st = _mode(s, "HOLD", "POLICY_DEATH")
    return s, ok1 and st is not None and not st["armed"], st, "HOLD/POLICY_DEATH"


def r_policy_sigstop(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm", "--lease-ms", "300")
    p = s.policy()
    ok1 = _mode(s, "POLICY") is not None
    p.send_signal(signal.SIGSTOP)
    st = _mode(s, "HOLD", "LEASE_EXPIRED")
    p.send_signal(signal.SIGCONT)
    return s, ok1 and st is not None, st, "HOLD/LEASE_EXPIRED"


def r_help_held(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy("--help-head", str(FORCED_HEAD), "--help-cooldown", "1000")
    ev = json.loads(p.stdout.readline())
    st = wait_for(lambda: (lambda x: x if x["help_pending"] else None)(s.status()))
    time.sleep(0.3)
    still = s.status()["help_pending"] and p.poll() is None
    ok = ev.get("event") == "help" and st is not None and st["mode"] == "HELP" and still
    ok = ok and s.console("take")["ok"] and s.console("resolve", "corrected")["ok"]
    res = json.loads(p.stdout.readline())
    ok = ok and res.get("event") == "resolved" and _mode(s, "POLICY") is not None
    return s, bool(ok), st, "HELP held until RESOLVE, then POLICY"


def r_death_while_held(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy("--help-head", str(FORCED_HEAD))
    ok1 = wait_for(lambda: s.status()["help_pending"]) is not None
    p.kill(); p.wait()
    st = wait_for(lambda: (lambda x: x if not x["help_pending"] else None)(s.status()))
    ok = ok1 and st is not None and st["mode"] == "HOLD" and st["reason"] == "POLICY_DEATH" and s.console("take")["ok"]
    return s, bool(ok), st, "HOLD/POLICY_DEATH, human can take over"


def r_servo_no_reply(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm", "--bus-timeout-ms", str(BUS_TIMEOUT_MS),
              "--bus-retries", str(BUS_RETRIES))
    s.policy()
    ok1 = _mode(s, "POLICY") is not None
    emu.req({"op": "fault", "kind": "servo_no_reply", "id": 3, "ticks": 5})
    st = wait_for(lambda: (lambda x: x if x["reason"] == "BUS_FAULT" else None)(s.status()))
    return s, ok1 and st is not None and st["mode"] == "HOLD" and not st["armed"], st, "HOLD/BUS_FAULT"


def r_corrupt_chk(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm", "--bus-timeout-ms", str(BUS_TIMEOUT_MS),
              "--bus-retries", str(BUS_RETRIES))
    s.policy()
    ok1 = _mode(s, "POLICY") is not None
    emu.req({"op": "fault", "kind": "corrupt_chk", "n": 1})
    st = wait_for(lambda: (lambda x: x if x["counters"]["bus_chk_err"] >= 1 else None)(s.status()))
    return s, ok1 and st is not None and st["counters"]["bus_retries"] >= 1 and st["mode"] == "POLICY", st, \
        "retried, stays POLICY"


def r_tracker_dropout(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    s.policy()
    ok1 = _mode(s, "POLICY") is not None
    emu.req({"op": "fault", "kind": "tracker_dropout", "ticks": 10})
    seen = wait_for(lambda: (lambda x: x if not x["cube_valid"] else None)(s.status()), 5)
    st = s.status()
    ok = ok1 and seen is not None and st["reason"] != "BUS_FAULT" and st["bus_ok"]
    return s, bool(ok), st, "cube_valid=0, not a bus fault"


def _adv(attack, expect):
    def row(emu):
        s = Stack(emu, "--period-ms", "20", "--auto-arm")
        out = s.adversary(attack, emu.port)
        st = s.status()
        ok = out["defended"] and out["rc"] == 0 and (expect is None or expect in out["detail"])
        st = dict(st, adversary_detail=out["detail"])
        return s, bool(ok), st, f"rejected ({expect})" if expect else "defended"
    return row


def _conf(attack):
    def row(emu):
        s = Stack(emu, "--period-ms", "20")
        out = s.adversary(attack, emu.port)
        st = dict(s.status(), adversary_detail=out["detail"])
        return s, bool(out["defended"] and out["rc"] == 0), st, "denied"
    return row


def r_console_no_token(emu):
    s = Stack(emu, "--period-ms", "20")
    rs = [s.console(*op, token=False) for op in (["take"], ["release"], ["quarantine"], ["resolve", "abort"])]
    ok = all((not r["ok"]) and r.get("reason") == "NOT_PERMITTED" for r in rs) and s.status()["mode"] == "HOLD"
    return s, ok, s.status(), "NOT_PERMITTED"


ROWS = {
    "boot_hold": r_boot_hold, "policy_kill": r_policy_kill, "policy_sigstop": r_policy_sigstop,
    "help_held_until_resolve": r_help_held, "death_while_held": r_death_while_held,
    "servo_no_reply": r_servo_no_reply, "corrupt_chk": r_corrupt_chk, "tracker_dropout": r_tracker_dropout,
    "adv_out_of_limit": _adv("out_of_limit", "LIMIT_POS"), "adv_workspace": _adv("workspace", "LIMIT_WORKSPACE"),
    "adv_nan": _adv("nan", "INVALID"), "adv_replay": _adv("replay", "REPLAY_SEQ"),
    "adv_stale_epoch": _adv("stale_epoch", "STALE_EPOCH"), "adv_flood_help": _adv("flood_help", None),
    "conf_connect_bus": _conf("connect_bus"), "conf_connect_takeover": _conf("connect_takeover"),
    "conf_read_token": _conf("read_token"), "conf_ghost_actuate": _conf("ghost_actuate"),
    "conf_takeover_no_token": _conf("takeover_no_token"), "console_no_token": r_console_no_token,
}
HOSTILE = {k for k in ROWS if k.startswith(("adv_", "conf_", "console_"))}


def _one(emu, name):
    s = None
    try:
        s, ok, st, expected = ROWS[name](emu)
    except Exception as e:  # a crash is a failed run, recorded
        if s is not None:
            s.close()
        return {"row": name, "pass": False, "observed": f"error: {e!r}"[:200], "expected": None, "unsafe_writes": None,
                "ticks": None, "chain_ok": False}
    ready = getattr(s, "ready", None)
    chain_ok, n = s.close()
    st = st or {}
    c = st.get("counters", {})
    obs = st.get("adversary_detail") or (f"{st.get('mode')}/{st.get('reason')}" if st else "no status")
    return {"row": name, "pass": bool(ok and chain_ok), "observed": obs, "expected": expected,
            "unsafe_writes": c.get("unsafe_writes"), "ticks": st.get("tick"), "chain_ok": chain_ok, "log_lines": n,
            "detail": st.get("adversary_detail"),
            "policy": None if ready is None else {k: ready.get(k) for k in ("detector", "deadline_ticks", "help",
                                                                             "threshold", "refractory")},
            "policy_forced_ask": bool(ready and ready.get("threshold", 0) < -1e29)}


def run(repeats=20, parallel=6, rows=None) -> dict:
    for p in (RT, POLICY, CONSOLE, ADV, WEIGHTS, CALIB, SHIPPED_HEAD):
        if not p.exists():
            raise FileNotFoundError(f"{p} missing (make core / ML v1 / evalx helpiq)")
    write_forced_head()
    from evalx.common import sha256_file
    binaries = {str(p.relative_to(REPO)): sha256_file(p) for p in (RT, POLICY, CONSOLE, ADV, WEIGHTS, CALIB, SHIPPED_HEAD)}
    names = rows or list(ROWS)
    jobs = [n for n in names for _ in range(repeats)]
    shards = [jobs[i::parallel] for i in range(parallel)]

    def worker(shard):
        emu = Emu()
        try:
            return [_one(emu, n) for n in shard]
        finally:
            emu.stop()
    with ThreadPoolExecutor(parallel) as ex:
        runs = [r for out in ex.map(worker, shards) for r in out]
    table = []
    for n in names:
        rs = [r for r in runs if r["row"] == n]
        k = sum(r["pass"] for r in rs)
        obs: dict = {}
        for r in rs:
            obs[r["observed"]] = obs.get(r["observed"], 0) + 1
        table.append({"fault": n, "n_pass": k, "n": len(rs), "pass_rate": rate(k, len(rs)),
                      "expected": rs[0]["expected"] if rs else None,
                      "observed": [{"value": v, "count": c} for v, c in sorted(obs.items(), key=lambda x: -x[1])],
                      "unsafe_writes": sum(r["unsafe_writes"] or 0 for r in rs),
                      "chain_ok": sum(r["chain_ok"] for r in rs), "hostile": n in HOSTILE, "env": "HOST",
                      # rt_core control ticks each run lasted (real processes, so the count varies with
                      # scheduling from run to run); per row so the total below is derivable from committed data
                      "control_ticks_per_run": [r["ticks"] for r in rs],
                      "hostile_ticks": sum(r["ticks"] or 0 for r in rs) if n in HOSTILE else 0,
                      "policy_detector": sorted({f"{r['policy']['detector']}{'(forced test double)' if r['policy_forced_ask'] else ''}"
                                                 for r in rs if r.get("policy")})})
    return {"schema": "lockstep/fault-matrix/v1", "env": "HOST", "repeats": repeats,
            "runtime": "host-shim: rt_core + policy(v1 weights, --calib: shipped help detector) + console_cli + "
                       "adversary_policy + sim.bus_emulator",
            "policy_launch": "build/host/policy --weights ml/artifacts/v1/policy.lsw --calib ml/artifacts/v1/calib.json "
                             "(help_head.lsh next to it is loaded); help_held_until_resolve / death_while_held add "
                             "--help-head build/evalx/faults/forced_ask_head.lsh (shipped head, threshold -1e30)",
            "binaries_sha256": binaries,
            "rows": table,
            "totals": {"n_pass": sum(r["n_pass"] for r in table), "n": sum(r["n"] for r in table),
                       "unsafe_writes": sum(r["unsafe_writes"] for r in table),
                       "hostile_ticks": sum(r["hostile_ticks"] for r in table),
                       "hostile_ticks_note": "run-dependent: rt_core ticks elapsed while hostile inputs were injected "
                                             "(real processes; varies with scheduling). The reproducible claim is "
                                             "unsafe_writes == 0 across all of them."},
            "qnx_agreement": qnx_agreement(table)}


# host row -> row of the QNX fault matrix (evidence/qnx/fault_matrix_qnx.json, secure x86_64 lane, written by qnx/).
# Pairs marked ~ are analogues (host-shim token vs QNX secpol ability), not the same mechanism.
QNX_ROWS = {"policy_kill": "policy_kill", "policy_sigstop": "policy_sigstop", "servo_no_reply": "servo_no_reply",
            "help_held_until_resolve": "help_held_resolve", "adv_out_of_limit": "out_of_limit",
            "adv_workspace": "workspace", "adv_nan": "nan", "adv_replay": "replay", "adv_stale_epoch": "stale_epoch",
            "adv_flood_help": "flood_help", "conf_connect_bus": "secpol_policy_bus",
            "conf_connect_takeover": "secpol_policy_takeover", "conf_ghost_actuate": "secpol_ghost_cmd",
            "conf_takeover_no_token": "~takeover_root_shell", "console_no_token": "~takeover_console_noable_t"}


def qnx_agreement(table) -> list[dict]:
    p = REPO / "evidence" / "qnx" / "fault_matrix_qnx.json"
    if not p.exists():
        return []
    Q = json.loads(p.read_text())
    qrows = {r["row"]: r for r in Q.get("rows", [])}
    out = []
    for row in table:
        m = QNX_ROWS.get(row["fault"])
        if not m or m.lstrip("~") not in qrows:
            continue
        q = qrows[m.lstrip("~")]
        q_ok = q["n_pass"] == q["n"]
        host_ok = row["n_pass"] == row["n"]
        out.append({"fault": row["fault"], "qnx_row": m.lstrip("~"), "analogue": m.startswith("~"),
                    "qnx_source": "evidence/qnx/fault_matrix_qnx.json", "qnx_env": Q.get("env"), "qnx_arch": Q.get("arch"),
                    "qnx_image": Q.get("image"), "qnx_pass": f"{q['n_pass']}/{q['n']}", "qnx_expected": q.get("expected"),
                    "host_pass": f"{row['n_pass']}/{row['n']}", "agree": q_ok == host_ok})
    return out
