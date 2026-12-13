"""Host demo driver (`make demo-host`, role: driver in tools/demo_host.yaml) — a human-style operator.

It talks to the running system only through the same interfaces a person would use:
  * the emulator's control side-channel (CONTRACTS §3, JSON lines on TCP :5556) to reset a seeded scenario card
    and to look at the scene (`state` -> what the robot sees, `success`),
  * one long-lived `console_cli --json` process (CONTRACTS §4 takeover path, host-shim token = permission) to
    TAKE / CMD / RESOLVE / RELEASE and to read rt-core's status.
The policy and rt-core run as separate processes; the driver never touches the bus or the policy.

Per episode (card = sim.cards.sample_card(seed, dist), seeds seed0, seed0+1, ...):
  1. TAKE (operator holds the arm), CMD the nominal home pose and wait until rt-core's command is there,
     `reset {seed, card}` on the emulator (+ `record` world poses), CMD the measured pose, RELEASE (= arm).
  2. rt-core switches HOLD(armed) -> POLICY on the policy's next valid chunk; the episode runs for
     `episode_ticks` emulator ticks (card default 400).
  3. When rt-core shows HELP (the policy's held request), the operator takes over: TAKE -> a stream of CMDs from
     sim.oracle.Oracle (scripted expert on what the robot sees), one per rt-core tick, for `--takeover-ticks`
     ticks -> RESOLVE CORRECTED (the held reply is released) -> RELEASE.
     If rt-core disarms itself (HOLD after a hard gate rejection or fault) the operator recovers the same way
     (TAKE -> oracle CMDs -> RELEASE, no RESOLVE because nothing is held), at most --max-recoveries times.
  4. Success = env.success() true on SUCCESS_SETTLE consecutive observed emulator ticks (ML-1 item 3).
After the last episode the operator TAKEs (arm held), reads the log head, and the decision log is attributed to
episodes by rt-core tick. Output: <out>/driver_result.json (merged into run.json by tools/demo_host.py) and
<out>/episodes/<n>/{card.json,world.f32}. Exit 0 only if every console op that must succeed did, no unsafe bus
writes were counted, every HELP was resolved, and (with --require-help) at least one HELP was asked and resolved.

The multi-process loop is asynchronous (wall-clock paced, as on a real robot), so outcomes may differ between
runs; nothing is timed or reported in wall-clock units. [HOST]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import canonical_json  # noqa: E402

LIVENESS = 30.0   # seconds; liveness guard for waits only, never reported


class DriverError(Exception):
    pass


def log(msg: str) -> None:
    print(f"[demo-driver] {msg}", flush=True)


class Ctl:
    """Persistent JSON-lines client for the emulator control side-channel."""

    def __init__(self, addr: str):
        host, port = addr.rsplit(":", 1)
        self.s = socket.create_connection((host, int(port)), timeout=10)
        self.f = self.s.makefile("rb")

    def req(self, obj: dict) -> dict:
        self.s.sendall((json.dumps(obj) + "\n").encode())
        line = self.f.readline()
        if not line:
            raise DriverError("emulator control channel closed")
        rep = json.loads(line)
        if not rep.get("ok"):
            raise DriverError(f"emulator {obj.get('op')}: {rep.get('error')}")
        return rep

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


class Console:
    """`console_cli --json`: one request line in, one reply line out."""

    def __init__(self, exe: str, run_dir: str):
        self.p = subprocess.Popen([exe, "--run-dir", run_dir, "--json"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.n_ops: dict[str, int] = {}
        self.n_rejected: dict[str, int] = {}

    def op(self, obj: dict, must: bool = True) -> dict:
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise DriverError("console_cli exited")
        rep = json.loads(line)
        name = obj["op"]
        if name != "status":
            self.n_ops[name] = self.n_ops.get(name, 0) + 1
            if not rep.get("ok", True):
                self.n_rejected[name] = self.n_rejected.get(name, 0) + 1
        if must and rep.get("ok") is False:
            raise DriverError(f"console {obj} rejected: {rep}")
        return rep

    def status(self) -> dict:
        return self.op({"op": "status"})

    def close(self) -> None:
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:
            self.p.kill()


def q_list(q) -> list[float]:
    return [float(v) for v in q]


def obs_np(o: dict) -> dict:
    return {k: (np.asarray(v, dtype=np.float64) if isinstance(v, list) else v) for k, v in o.items()}


class Driver:
    def __init__(self, a):
        from sim.env import HOME_Q, So101Env
        from sim.oracle import Oracle

        self.a = a
        self.out = Path(a.out)
        self.ctl = Ctl(a.ctl)
        self.con = Console(a.console, a.run_dir)
        self.home = np.asarray(HOME_Q, dtype=np.float64)
        self.kin_env = So101Env(seed=0)            # kinematic model for the oracle only (it reads obs, not this env)
        self.oracle = Oracle(self.kin_env)
        self.last_rt_tick = -1

    # ---------------------------------------------------------------- pacing helpers
    def wait_rt_tick(self) -> dict:
        """Block until rt-core has executed a new tick; returns its status."""
        t_end = time.monotonic() + LIVENESS
        while time.monotonic() < t_end:
            st = self.con.status()
            if st["tick"] > self.last_rt_tick:
                self.last_rt_tick = st["tick"]
                return st
            time.sleep(0.005)
        raise DriverError("rt-core stopped ticking")

    def wait_until(self, pred, what: str) -> dict:
        t_end = time.monotonic() + LIVENESS
        while time.monotonic() < t_end:
            st = self.wait_rt_tick()
            if pred(st):
                return st
        raise DriverError(f"timed out waiting for {what}")

    def cmd(self, q) -> dict:
        return self.con.op({"op": "cmd", "q": q_list(q)})

    # ---------------------------------------------------------------- episode
    def start_episode(self, idx: int, seed: int, card: dict) -> dict:
        ep_dir = self.out / "episodes" / f"{idx:02d}"
        ep_dir.mkdir(parents=True, exist_ok=True)
        (ep_dir / "card.json").write_text(json.dumps(card, indent=1, sort_keys=True) + "\n")
        self.con.op({"op": "take"})
        self.cmd(self.home)
        home_urad = [int(round(v * 1e6)) for v in self.home]
        self.wait_until(lambda st: max(abs(a - b) for a, b in zip(st["q_cmd_urad"], home_urad)) <= 2,
                        "operator command to reach the home pose")
        rep = self.ctl.req({"op": "reset", "seed": seed, "card": card})
        self.ctl.req({"op": "record", "path": str(ep_dir / "world.f32")})
        self.cmd(rep["obs"]["q"])                  # hold exactly where the reset put the arm
        st = self.wait_rt_tick()
        self.con.op({"op": "release"})             # arm: HOLD(armed) -> POLICY on the next valid chunk
        return {"index": idx, "seed": seed, "card": card["name"], "card_id": card["id"], "dist": card.get("split"),
                "events": [{"tick": e["tick"], "kind": e["kind"]} for e in card.get("perturbations", []) +
                           card.get("faults", [])],
                "rt_tick_start": st["tick"], "emu_tick_reset": rep["tick"], "init": rep.get("init", {}),
                "asks": [], "recoveries": [], "dir": f"episodes/{idx:02d}"}

    def takeover(self, ep: dict, st: dict, why: str) -> None:
        """Operator takes over. why == "help": answers the held HELP (TAKE -> oracle CMD stream -> RESOLVE
        CORRECTED -> RELEASE). why == "gate_hold": rt-core disarmed itself (hard rejection / fault); the operator
        recovers the same way without a RESOLVE (nothing is held) and RELEASEs (re-arms)."""
        emu = self.ctl.req({"op": "success"})
        rec = {"why": why, "rt_tick": st["tick"], "emu_tick": emu["tick"], "rt_reason": st["reason"]}
        self.con.op({"op": "take"})
        self.oracle.reset()
        n_cmd = 0
        for _ in range(self.a.takeover_ticks):
            o = obs_np(self.ctl.req({"op": "state"})["obs"])
            self.cmd(self.oracle.act(o))
            n_cmd += 1
            self.wait_rt_tick()
        if why == "help":
            self.con.op({"op": "resolve", "res": "corrected"})    # must=True: raises unless rt-core accepted it
            rec["resolution"] = "CORRECTED"   # the held reply carries it to the policy; checked in the log below
        self.con.op({"op": "release"})
        rec.update({"operator_cmds": n_cmd, "oracle_phase_at_release": self.oracle.phase,
                    "emu_tick_release": self.ctl.req({"op": "success"})["tick"]})
        ep["asks" if why == "help" else "recoveries"].append(rec)
        log(f"  {why.upper()} at rt tick {rec['rt_tick']} (episode tick {rec['emu_tick']}, rt reason {rec['rt_reason']}): "
            f"operator took over for {n_cmd} CMDs" + (f", RESOLVE {rec['resolution']}" if why == "help" else "") +
            ", RELEASE")

    def run_episode(self, ep: dict, settle: int) -> dict:
        streak, last_emu, policy_seen, mode_ticks = 0, -1, None, {}
        outcome, reason = "timeout", ""
        while True:
            st = self.wait_rt_tick()
            mode_ticks[st["mode"]] = mode_ticks.get(st["mode"], 0) + 1
            if st["mode"] == "POLICY" and policy_seen is None:
                policy_seen = self.ctl.req({"op": "success"})["tick"]
            s = self.ctl.req({"op": "success"})
            if s["tick"] >= ep["episode_ticks"]:
                last_emu, reason = s["tick"], s["reason"]
                break
            if st["mode"] == "HELP" and st["help_pending"]:
                self.takeover(ep, st, "help")
                continue
            if st["mode"] == "HOLD" and not st["armed"] and policy_seen is not None:
                if len(ep["recoveries"]) >= self.a.max_recoveries:
                    outcome, reason = "held_by_gate", st["reason"]
                    break
                self.takeover(ep, st, "gate_hold")
                continue
            if s["tick"] != last_emu:
                streak = streak + 1 if s["success"] else 0
                last_emu = s["tick"]
                reason = s["reason"]
            if streak >= settle:
                outcome = "success"
                break
        ep.update({"outcome": outcome, "final_reason": reason, "emu_tick_policy_start": policy_seen,
                   "emu_tick_end": last_emu, "rt_modes_observed": mode_ticks})
        return ep

    def finish_episode(self, ep: dict) -> None:
        self.con.op({"op": "take"})
        st = self.wait_rt_tick()
        ep["rt_tick_end"] = st["tick"]
        info = self.ctl.req({"op": "stop_record"})
        ep["world_frames"] = info.get("frames")

    # ---------------------------------------------------------------- whole run
    def run(self) -> dict:
        from ml.common import SUCCESS_SETTLE
        from sim.cards import sample_card

        hello = self.ctl.req({"op": "hello"})
        st0 = self.wait_rt_tick()
        log(f"rt-core up: mode {st0['mode']} armed={st0['armed']} attached={st0['attached']} plat={st0['plat']}")
        if not st0["attached"]:
            self.wait_until(lambda s: s["attached"], "the policy to attach")
        eps = []
        for i in range(self.a.episodes):
            seed = self.a.seed0 + i
            card = sample_card(seed, self.a.dist)
            card["id"] = "sha256:" + hashlib.sha256(canonical_json(card)).hexdigest()   # CONTRACTS §7
            ep = self.start_episode(i, seed, card)
            ep["episode_ticks"] = int(card.get("sim", {}).get("episode_ticks", self.a.ticks))
            log(f"episode {i}: card {card['name']} events {[(e['kind'], e['tick']) for e in card.get('perturbations', []) + card.get('faults', [])]}")
            self.run_episode(ep, SUCCESS_SETTLE)
            self.finish_episode(ep)
            log(f"episode {i}: {ep['outcome']} ({ep['final_reason']}) asks={len(ep['asks'])} "
                f"gate-hold recoveries={len(ep['recoveries'])} "
                f"episode ticks {ep['emu_tick_end']}")
            eps.append(ep)
        head = self.con.op({"op": "loghead"})
        st = self.con.status()
        emu_stats = self.ctl.req({"op": "stats"})
        return {"hello": {"protocol": hello.get("protocol")}, "episodes": eps, "final_status": st,
                "log_head": head, "emulator_stats": {k: v for k, v in emu_stats.items() if k != "ok"},
                "console_ops": self.con.n_ops, "console_rejected": self.con.n_rejected}


def attribute_log(log_path: Path, eps: list[dict]) -> dict:
    """Attach decision-log records (HELP/TAKEOVER/RESOLVE/CLAMP/LEASE rejects) to episodes by rt-core tick."""
    recs = [json.loads(l) for l in log_path.read_text().splitlines() if l.strip()]
    kinds: dict[str, int] = {}
    for r in recs:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    for ep in eps:
        lo, hi = ep["rt_tick_start"], ep.get("rt_tick_end", 1 << 31)
        mine = [r for r in recs if lo <= r["tick"] <= hi]
        ep["log"] = {
            "records": len(mine),
            "help": [{"tick": r["tick"], "seq": r["seq"], "score_e6": r["inputs"].get("score_e6"),
                      "threshold_e6": r["inputs"].get("threshold_e6")} for r in mine if r["kind"] == "HELP"],
            "resolve": [{"tick": r["tick"], "seq": r["seq"], "released": r["decision"].get("released")}
                        for r in mine if r["kind"] == "RESOLVE"],
            "gate_rejections": [{"tick": r["tick"], "kind": r["kind"], "reason": r["reason"]} for r in mine
                                if r["decision"].get("accepted") is False],
            "first_policy_act": next((r["tick"] for r in mine if r["kind"] == "LEASE" and r["reason"] == "OK"
                                      and r["inputs"].get("event") == "ACT"), None),
        }
    return {"records": len(recs), "kinds": kinds}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ctl", default="127.0.0.1:5556")
    ap.add_argument("--console", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--log", default=None, help="rt-core decision log (default <out>/decision_log.jsonl)")
    ap.add_argument("--seed0", type=int, default=400100, help="first card seed (held-out eval range, ML-1 item 4)")
    ap.add_argument("--episodes", type=int, default=3)
    ap.add_argument("--dist", default="perturbed", choices=["nominal", "perturbed"])
    ap.add_argument("--ticks", type=int, default=400, help="episode length if the card does not set one")
    ap.add_argument("--takeover-ticks", type=int, default=40, help="operator CMD ticks per takeover (EVAL-2: 40)")
    ap.add_argument("--max-recoveries", type=int, default=2,
                    help="operator recoveries per episode after rt-core disarms itself (then the episode ends held)")
    ap.add_argument("--require-help", action="store_true", help="fail unless at least one HELP was asked+resolved")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    result = {"schema": "lockstep/demo-driver/v1", "env": "HOST", "args": {
        "seed0": a.seed0, "episodes": a.episodes, "dist": a.dist, "takeover_ticks": a.takeover_ticks,
        "max_recoveries": a.max_recoveries,
        "require_help": a.require_help}}
    failures: list[str] = []
    drv = None
    try:
        drv = Driver(a)
        result.update(drv.run())
    except DriverError as e:
        failures.append(str(e))
    finally:
        if drv is not None:
            drv.con.close()
            drv.ctl.close()
    eps = result.get("episodes", [])
    logp = Path(a.log) if a.log else out / "decision_log.jsonl"
    if logp.exists() and eps:
        result["decision_log"] = attribute_log(logp, eps)
    n_ask = sum(len(e["asks"]) for e in eps)
    n_resolved = sum(1 for e in eps for k in e["asks"] if k.get("resolution") == "CORRECTED")
    st = result.get("final_status", {})
    counters = st.get("counters", {})
    if counters.get("unsafe_writes", 0) != 0:
        failures.append(f"rt-core counted {counters['unsafe_writes']} unsafe bus writes")
    if n_ask != n_resolved:
        failures.append(f"{n_ask} HELP requests but {n_resolved} resolved")
    if eps and "decision_log" in result:
        n_help_log = sum(len(e["log"]["help"]) for e in eps)
        if n_help_log != n_ask:
            failures.append(f"driver saw {n_ask} HELP but the decision log has {n_help_log} HELP records")
    if eps and "decision_log" in result:
        released = [r["released"] for e in eps for r in e["log"]["resolve"]]
        if released.count("CORRECTED") != n_resolved or len(released) != n_resolved:
            failures.append(f"decision log RESOLVE records {released} do not match {n_resolved} CORRECTED resolutions")
    if a.require_help and n_resolved == 0:
        failures.append("no HELP was asked and resolved in this run (--require-help)")
    result["summary"] = {
        "episodes": len(eps), "success": sum(e["outcome"] == "success" for e in eps),
        "outcomes": [e["outcome"] for e in eps], "asks": n_ask, "asks_resolved_corrected": n_resolved,
        "episodes_with_ask": sum(1 for e in eps if e["asks"]),
        "gate_hold_recoveries": sum(len(e["recoveries"]) for e in eps),
        "unsafe_writes": counters.get("unsafe_writes"), "gate_rejections": counters.get("reject"),
        "act_ok": counters.get("act_ok"), "help_total": counters.get("help")}
    result["result"] = "FAIL" if failures else "PASS"
    result["failures"] = failures
    (out / "driver_result.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    log(f"summary: {json.dumps(result['summary'], sort_keys=True)}")
    for f in failures:
        log("FAIL: " + f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
