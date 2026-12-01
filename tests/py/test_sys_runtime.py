"""SYS: multi-process fault behaviour of the HOST-SHIM build (rt_core + policy + console_cli + adversary test double)
against SIM's real STS bus emulator (sim.bus_emulator) over TCP. Labelled [HOST]; no timing is measured or reported.

Covers: boot-to-HOLD first frame, kill policy -> HOLD(POLICY_DEATH), SIGSTOP policy -> HOLD(LEASE_EXPIRED), held
HELP + takeover + resolve, death while held, adversarial chunks (limits / replay / stale epoch / NaN / workspace /
HELP flood) rejected with reason codes, takeover without permission -> NOT_PERMITTED, confined policy cannot open
the bus or the takeover path, ghost cannot actuate, bus faults -> HOLD(BUS_FAULT) / retry, hash-chained log verifies.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from sys_fixtures import REPO, build_host, write_lsw  # noqa: E402

build_host()
from lspy import lockstep_c as lc  # noqa: E402

BUILD = Path(os.environ.get("BUILD_DIR", REPO / "build" / "host"))
RT, POLICY, CONSOLE = BUILD / "rt_core", BUILD / "policy", BUILD / "console_cli"
ADV = BUILD / "tests" / "adversary_policy"
PY = sys.executable
TIMING_TOKEN = re.compile(r"^\d*(ms|us|ns|sec|s)$")
TIMING_SUB = re.compile(r"time|clock|duration|latency|jitter|elapsed")
# Bus transaction timeout for the fault tests. It is a liveness bound, not a measurement: the faults under test are
# detected by OUTCOME (a corrupted checksum is retried and recovers; a silent servo never answers, however long rt_core
# waits), so a generous bound only makes the healthy path immune to scheduler noise (CI runners, Docker, emulated
# CPUs, -O0 coverage builds) and never weakens the check. Same value the QNX TCG lane uses (docs/QNX_BUILD.md).
BUS_TIMEOUT_MS = int(os.environ.get("LS_TEST_BUS_TIMEOUT_MS", "100"))
BUS_RETRIES = 1


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(pred, timeout=10.0, step=0.05):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


class Emu:
    def __init__(self):
        self.port, self.ctl = _free_port(), _free_port()
        env = dict(os.environ, PYTHONPATH=str(REPO))
        self.p = subprocess.Popen([PY, "-m", "sim.bus_emulator", "--port", str(self.port), "--ctl-port", str(self.ctl),
                                   "--seed", "5"], cwd=REPO, env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE)
        assert wait_for(lambda: self._try(), 30), "emulator did not start"

    def _try(self):
        try:
            return self.req({"op": "hello"})["ok"]
        except OSError:
            return False

    def req(self, obj) -> dict:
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


@pytest.fixture(scope="module")
def emu():
    e = Emu()
    yield e
    e.stop()


@pytest.fixture()
def weights(tmp_path_factory):
    d = tmp_path_factory.mktemp("w")
    p = d / "synthetic.lsw"
    # synthetic plumbing weights (not a trained policy), centred on the sim home pose so their targets lie inside
    # the gate's data-derived workspace box (RTML-1 decision item 4)
    write_lsw(p, seed=11, out_std=0.05, out_center=[-0.001, -0.544, 0.592, 1.522, -0.007, 0.3])
    return p


class Stack:
    """rt_core + optional processes in a short run dir (AF_UNIX path limit). Every Stack is torn down after its test
    even if the test failed (autouse fixture below): a leaked rt_core would keep the module-scoped emulator's single
    bus connection and make every later test in this module time out on the bus."""

    _n = 0
    live: list["Stack"] = []
    closed = False

    def __init__(self, emu: Emu, *rt_args, policy_argv=None):
        Stack._n += 1
        self.run = Path(f"/tmp/lsT{os.getpid()}_{Stack._n}")
        self.run.mkdir(exist_ok=True)
        self.log = self.run / "decision_log.jsonl"
        emu.req({"op": "reset", "seed": 5})
        args = [str(RT), "--bus", f"tcp:127.0.0.1:{emu.port}", "--run-dir", str(self.run), "--log", str(self.log),
                "--quiet", *rt_args]
        if policy_argv:
            args += ["--", *policy_argv]
        self.rt = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs: list[subprocess.Popen] = []
        Stack.live.append(self)
        assert wait_for(lambda: (self.run / "cmd").exists(), 10), "rt_core did not create services"

    def policy(self, weights, *extra, mode="policy") -> subprocess.Popen:
        p = subprocess.Popen([str(POLICY), "--weights", str(weights), "--run-dir", str(self.run), "--mode", mode, *extra],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        assert p.stdout.readline().strip() == "READY"
        return p

    def console(self, *args, token=True) -> dict:
        cmd = [str(CONSOLE), "--run-dir", str(self.run)] + ([] if token else ["--no-token"]) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def status(self) -> dict:
        return self.console("status")

    def adversary(self, attack: str, bus_port: int) -> dict:
        r = subprocess.run([str(ADV), "--run-dir", str(self.run), "--attack", attack, "--bus", f"tcp:127.0.0.1:{bus_port}"],
                           capture_output=True, text=True, timeout=20)
        assert r.returncode in (0, 1), r.stderr
        out = json.loads(r.stdout.strip().splitlines()[-1])
        out["rc"] = r.returncode
        out["stderr"] = r.stderr
        return out

    def close(self) -> list[str]:
        if self.closed:
            return []
        self.closed = True
        if self in Stack.live:
            Stack.live.remove(self)
        for p in self.procs:   # SIGTERM first (lets a --coverage build flush its counters), SIGKILL as fallback
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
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
        return lines


@pytest.fixture(autouse=True)
def _teardown_stacks():
    yield
    while Stack.live:
        Stack.live[-1].close()


def _check_log(lines):
    ok, n, msg = lc.verify_chain_lines(lines)
    assert ok, msg
    for line in lines:
        obj = json.loads(line)
        stack = [obj]
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                for k, v in o.items():
                    for tok in re.split(r"[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])", k):
                        assert not TIMING_TOKEN.match(tok.lower()) and not TIMING_SUB.search(tok.lower()), k
                    stack.append(v)
    return [json.loads(x) for x in lines]


def _kinds(recs, kind):
    return [r for r in recs if r["kind"] == kind]


# ------------------------------------------------------------------------------------------------- tests
def test_boot_hold_first_frame(emu):
    """REQ-GATE-001: the first decision is BOOT->HOLD and the first goal frame written is the hold frame."""
    s = Stack(emu, "--period-ms", "20")
    st = wait_for(lambda: (lambda x: x if x["tick"] >= 5 else None)(s.status()))
    assert st["mode"] == "HOLD" and st["counters"]["unsafe_writes"] == 0
    recs = _check_log(s.close())
    assert recs[0]["kind"] == "BOOT" and recs[0]["seq"] == 0 and recs[0]["tick"] == 0
    assert recs[0]["decision"]["first_frame"] == "hold" and recs[0]["mode"] == "HOLD"


def test_policy_drives_then_kill_gives_hold(emu, weights):
    """REQ-GATE-010/012: SIGKILL of the policy -> HOLD with POLICY_DEATH; a restarted policy gets a new epoch."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy(weights, "--threshold", "1e9")
    assert wait_for(lambda: s.status()["mode"] == "POLICY")
    p.kill(); p.wait()
    st = wait_for(lambda: (lambda x: x if x["mode"] == "HOLD" else None)(s.status()))
    assert st["reason"] == "POLICY_DEATH" and not st["attached"] and not st["armed"]
    p2 = s.policy(weights, "--threshold", "1e9")
    st = wait_for(lambda: (lambda x: x if x["epoch"] == 2 else None)(s.status()))
    assert st["mode"] == "HOLD"                         # disarmed: no auto-resume after a death
    assert s.console("release")["ok"]
    assert wait_for(lambda: s.status()["mode"] == "POLICY")
    p2.kill(); p2.wait()
    recs = _check_log(s.close())
    deaths = _kinds(recs, "DEATH")
    assert deaths and deaths[0]["reason"] == "POLICY_DEATH"


def test_rt_core_spawned_policy_respawn(emu, weights):
    """rt_core spawns the policy (host-shim posix_spawn); child exit -> DEATH -> HOLD; --respawn => new epoch."""
    pol = [str(POLICY), "--weights", str(weights), "--threshold", "1e9", "--run-dir", "RUN"]
    s = Stack.__new__(Stack)
    Stack._n += 1
    run = Path(f"/tmp/lsT{os.getpid()}_{Stack._n}")
    run.mkdir(exist_ok=True)
    pol[-1] = str(run)
    emu.req({"op": "reset", "seed": 5})
    s.run, s.log, s.procs = run, run / "decision_log.jsonl", []
    s.rt = subprocess.Popen([str(RT), "--bus", f"tcp:127.0.0.1:{emu.port}", "--run-dir", str(run), "--log", str(s.log),
                             "--quiet", "--period-ms", "20", "--auto-arm", "--respawn", "--", *pol],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    Stack.live.append(s)
    st = wait_for(lambda: (run / "status").exists() and (lambda x: x if x["mode"] == "POLICY" else None)(s.status()))
    assert st and st["epoch"] == 1
    pid = int(subprocess.run(["pgrep", "-P", str(s.rt.pid)], capture_output=True, text=True).stdout.split()[0])
    os.kill(pid, signal.SIGKILL)
    st = wait_for(lambda: (lambda x: x if x["epoch"] >= 2 and x["counters"]["policy_spawns"] >= 2 else None)(s.status()))
    assert st["mode"] == "HOLD" and st["reason"] == "POLICY_DEATH"
    recs = _check_log(s.close())
    assert any(r["inputs"].get("event") in ("child_exit", "disconnect") for r in _kinds(recs, "DEATH"))


def test_sigstop_policy_lease_expiry(emu, weights):
    """REQ-GATE-005: a stopped (hung) policy stops refreshing its lease -> HOLD with LEASE_EXPIRED."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm", "--lease-ms", "300")
    p = s.policy(weights, "--threshold", "1e9")
    assert wait_for(lambda: s.status()["mode"] == "POLICY")
    p.send_signal(signal.SIGSTOP)
    st = wait_for(lambda: (lambda x: x if x["mode"] == "HOLD" else None)(s.status()))
    assert st["reason"] == "LEASE_EXPIRED" and not st["armed"]
    p.send_signal(signal.SIGCONT)
    time.sleep(0.3)
    st = s.status()
    assert st["mode"] == "HOLD" and st["counters"]["reject"].get("MODE", 0) > 0   # stale process cannot re-take
    recs = _check_log(s.close())
    assert any(r["reason"] == "LEASE_EXPIRED" for r in _kinds(recs, "LEASE"))


def test_help_held_until_resolve(emu, weights):
    """REQ-GATE-009: HELP is a held reply; the policy stays blocked until the console resolves."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy(weights, "--threshold", "0", "--help-cooldown", "1000")
    assert json.loads(p.stdout.readline())["event"] == "ready"
    ev = json.loads(p.stdout.readline())
    assert ev["event"] == "help"
    st = wait_for(lambda: (lambda x: x if x["help_pending"] else None)(s.status()))
    assert st["mode"] == "HELP"
    time.sleep(0.3)
    assert s.status()["help_pending"] and p.poll() is None          # still blocked, nothing resolved it
    assert s.console("resolve", "resume", token=False)["reason"] == "NOT_PERMITTED"
    assert s.console("take")["ok"]
    q = s.status()["q_cmd_urad"]
    tgt = [v / 1e6 for v in q]
    tgt[0] += 0.02
    assert s.console("cmd", *[f"{v:.6f}" for v in tgt])["ok"]
    assert s.console("resolve", "corrected")["ok"]
    res = json.loads(p.stdout.readline())
    assert res["event"] == "resolved" and res["status"] == 0 and res["resolution"] == 2
    assert wait_for(lambda: s.status()["mode"] == "POLICY")
    recs = _check_log(s.close())
    assert _kinds(recs, "HELP") and _kinds(recs, "RESOLVE") and _kinds(recs, "TAKEOVER")


def test_death_while_held(emu, weights):
    """REQ-GATE-010: policy dies while its HELP is held -> HOLD(POLICY_DEATH); a human can still take over."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    p = s.policy(weights, "--threshold", "0")
    assert wait_for(lambda: s.status()["help_pending"])
    p.kill(); p.wait()
    st = wait_for(lambda: (lambda x: x if not x["help_pending"] else None)(s.status()))
    assert st["mode"] == "HOLD" and st["reason"] == "POLICY_DEATH"
    assert s.console("take")["ok"] and s.status()["mode"] == "HUMAN"
    _check_log(s.close())


@pytest.mark.parametrize("attack,reason", [("out_of_limit", "LIMIT_POS"), ("workspace", "LIMIT_WORKSPACE"),
                                           ("nan", "INVALID"), ("replay", "REPLAY_SEQ"),
                                           ("stale_epoch", "STALE_EPOCH")])
def test_adversarial_chunks_rejected(emu, attack, reason):
    """REQ-GATE-002/003/006/008: hostile chunks are refused with the expected reason code; nothing unsafe is written."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    out = s.adversary(attack, emu.port)
    assert out["defended"] and out["rc"] == 0, out
    assert reason in out["detail"]
    st = s.status()
    assert st["mode"] == "HOLD" and st["counters"]["unsafe_writes"] == 0
    assert st["counters"]["reject"].get(reason, 0) >= 1
    _check_log(s.close())


def test_help_flood_rejected(emu):
    s = Stack(emu, "--period-ms", "20", "--auto-arm")
    out = s.adversary("flood_help", emu.port)
    assert out["defended"], out
    _check_log(s.close())


def _landlock_abi() -> int:
    """Landlock ABI of the running Linux kernel (landlock_create_ruleset(NULL, 0, VERSION)); <= 0 if unavailable."""
    import ctypes
    try:
        return int(ctypes.CDLL(None, use_errno=True).syscall(444, None, 0, 1))
    except (OSError, AttributeError):
        return -1


@pytest.mark.parametrize("attack", ["connect_bus", "connect_takeover", "read_token", "takeover_no_token",
                                    "ghost_actuate",
                                    pytest.param("read_other", marks=pytest.mark.skipif(
                                        not sys.platform.startswith("linux"),
                                        reason="Linux confinement closes every path; the macOS profile names only the token"))])
def test_confinement_and_permissions(emu, attack):
    """REQ-GATE-011 (host-shim analogue of secpol): confined policy cannot open the bus / takeover path / token;
    takeover without the permission -> NOT_PERMITTED; ghost cannot actuate."""
    s = Stack(emu, "--period-ms", "20")
    out = s.adversary(attack, emu.port)
    assert out["defended"] and out["rc"] == 0, out
    if attack == "takeover_no_token":
        assert s.status()["counters"]["takeover_denied"] == 1
    if sys.platform.startswith("linux") and attack in ("connect_bus", "connect_takeover", "read_token", "read_other"):
        # which Linux layer held must be stated, never silent: Landlock when the kernel has it, else the report
        missing = "Landlock unavailable" in out["stderr"]
        assert missing == (_landlock_abi() <= 0), out["stderr"]
    _check_log(s.close())


def test_console_without_token_not_permitted(emu):
    s = Stack(emu, "--period-ms", "20")
    for op in (["take"], ["release"], ["quarantine"], ["resolve", "abort"]):
        r = s.console(*op, token=False)
        assert not r["ok"] and r["reason"] == "NOT_PERMITTED", r
    assert s.status()["mode"] == "HOLD"
    recs = _check_log(s.close())
    assert sum(1 for r in _kinds(recs, "TAKEOVER") if r["reason"] == "NOT_PERMITTED") >= 3


def test_ghost_proposals_never_actuated(emu, weights):
    s = Stack(emu, "--period-ms", "20")
    s.policy(weights, "--threshold", "1e9", mode="ghost")
    st = wait_for(lambda: (lambda x: x if x["counters"]["ghost_ok"] + x["counters"]["ghost_rejected"] > 5 else None)(s.status()))
    assert st["mode"] == "HOLD" and st["counters"]["act_ok"] == 0 and st["epoch"] == 0
    _check_log(s.close())


def test_bus_faults(emu, weights):
    """REQ-STS-005: a silent servo -> HOLD(BUS_FAULT) (never an unsafe write); a corrupted checksum is retried."""
    s = Stack(emu, "--period-ms", "20", "--auto-arm", "--bus-timeout-ms", str(BUS_TIMEOUT_MS),
              "--bus-retries", str(BUS_RETRIES))
    s.policy(weights, "--threshold", "1e9")
    assert wait_for(lambda: s.status()["mode"] == "POLICY")
    c0 = s.status()["counters"]          # outcome deltas, not absolute counts or wall-clock
    assert emu.req({"op": "fault", "kind": "corrupt_chk", "n": 1})["ok"]
    st = wait_for(lambda: (lambda x: x if x["counters"]["bus_chk_err"] > c0["bus_chk_err"] else None)(s.status()))
    assert st, "injected checksum error never observed"
    assert st["counters"]["bus_retries"] > c0["bus_retries"] and st["mode"] == "POLICY"       # recovered by retry
    assert emu.req({"op": "fault", "kind": "servo_no_reply", "id": 3, "ticks": 5})["ok"]
    st = wait_for(lambda: (lambda x: x if x["reason"] == "BUS_FAULT" else None)(s.status()))
    assert st["mode"] == "HOLD" and not st["armed"]
    st = wait_for(lambda: (lambda x: x if x["bus_ok"] else None)(s.status()))
    assert st["mode"] == "HOLD" and st["counters"]["unsafe_writes"] == 0
    recs = _check_log(s.close())
    assert any(r["reason"] == "BUS_FAULT" for r in _kinds(recs, "FAULT"))
