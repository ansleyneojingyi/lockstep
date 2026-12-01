"""Shadow evaluator [HOST]: in-process So101Env + C MLP ensemble + C gate + temporal ensembling.

One control tick (20 Hz logical) of the evaluated system, mirroring the real loop as closely as an
in-process run can:

  obs(t) = env.obs()                                  (what rt-core reads over the bus)
  x      = ls_mlp_obs_to_input(obs)                   (C, lspy)          -- bit-exact with core/mlp.c
  members, mean, score = ls_mlp_forward(x)            (C, lspy)
  plan   = temporal ensembling of the chunks          (ACT, Zhao et al. 2023, arXiv:2304.13705; ml.rollout)
  s_w    = mean of the last `window` scores           (calibrated statistic, ml/artifacts/<m>/calib.json)
  if asks enabled and s_w > threshold outside refractory:  HELP (held request; no ACT this tick)
  else:  ACT{epoch, seq, base_tick=t, a=plan}         -> ls_gate_step (C)
  TICK{t, q_meas}                                     -> ls_gate_step (C) -> cmd (clamped / rate limited)
  env.step(cmd)

HELP handling ("deployed" mode): the gate enters HELP (robot held at the latched position) for a sampled
human latency L ~ U{latency_ticks} (0.5..2 s = 10..40 ticks); then the console TAKEs, the scripted oracle
(sim.oracle.Oracle, the "human") streams CMDs for `takeover_ticks`, then RESOLVE(RESUME) -> HOLD(armed)
-> POLICY on the policy's next chunk (SYS-1). The ensembler buffer is cleared on resume.

Ordering note: here the ACT for tick t is applied at tick t (synchronous). In the multi-process runtime the
policy runs asynchronously, so a chunk computed from obs(t) may first be used at tick t+1. The C policy
process (runtime/policy_main.c) also sends the raw mean chunk and asks on the raw per-tick score, whereas the
calibrated threshold is for the 3-tick windowed score with temporal ensembling (EVAL-1).

Every result produced with this module is [HOST].
"""
from __future__ import annotations

import copy
from pathlib import Path
from dataclasses import dataclass, field

import numpy as np

from evalx.common import sha256_file
from lspy import lockstep_c as lc

H, NJ = 10, 6
SUCCESS_SETTLE = 5   # same rule as ml.common.SUCCESS_SETTLE (success must hold 5 consecutive ticks)
MS_PER_TICK = 50     # logical clock fed to the gate's lease watchdog (never reported)


# ----------------------------------------------------------------------------- model
class Model:
    def __init__(self, lsw_path, te_m: float = -0.5, window: int = 3, threshold: float | None = None,
                 refractory: int = 20, name: str | None = None, clip_to_limits: bool = True, head=None):
        self.path = str(lsw_path)
        raw = open(lsw_path, "rb").read()
        self.mlp = lc.Mlp(raw)
        p = lc.parse_lsw(raw)
        self.out_std = np.asarray(p["out_std"], np.float64).reshape(H, NJ)
        self.in_mean, self.in_std = np.asarray(p["in_mean"]), np.asarray(p["in_std"])
        self.sha256 = sha256_file(lsw_path)
        self.te_m, self.window, self.threshold, self.refractory = float(te_m), int(window), threshold, int(refractory)
        self.name = name or str(lsw_path)
        # Policy-side clip of chunk targets to the MJCF joint ranges the gate enforces (EVAL-1): without it the
        # gate hard-rejects (LIMIT_POS) late chunk rows whose gripper target overshoots the closed limit.
        self.clip_to_limits = bool(clip_to_limits)
        g = lc.Gate()
        self.qmin, self.qmax = np.array(list(g.cfg.qmin)), np.array(list(g.cfg.qmax))
        # HELP-IQ learned help head (ml.help_head.Head) - when set, asks use `logit > head.threshold` exactly like
        # runtime/policy_main.c with a help_head.lsh (task tick = episode tick here: the target is set at reset).
        self.head = head

    @property
    def ask_threshold(self):
        return self.head.threshold if self.head is not None else self.threshold

    @classmethod
    def from_artifact(cls, art_dir, name=None, lsw=None, help_head=None, **kw):
        """Model + calibration from an ML artifact dir (policy.lsw, calib.json, rollout.json)."""
        import json
        from pathlib import Path
        d = Path(art_dir)
        cal = json.loads((d / "calib.json").read_text()) if (d / "calib.json").exists() else {}
        ro = json.loads((d / "rollout.json").read_text()) if (d / "rollout.json").exists() else {}
        te_m = cal.get("te_m", ro.get("te_m", -0.5))
        # help_head: None = auto (use <art>/help_head.lsh if present, as policy_main does next to --calib), False = off
        head = None
        if help_head is None or help_head is True or isinstance(help_head, (str, Path)):
            hp = Path(help_head) if isinstance(help_head, (str, Path)) else d / "help_head.lsh"
            if hp.exists():
                from ml.help_head import Head
                head = Head.load(hp)
            elif help_head is True or isinstance(help_head, (str, Path)):
                raise FileNotFoundError(hp)
        kw.setdefault("head", head)
        return cls(lsw or d / "policy.lsw", te_m=te_m, window=cal.get("window", 3), threshold=cal.get("threshold"),
                   refractory=cal.get("refractory", 20), name=name or d.name, **kw)


class TE:
    """Temporal ensembling over chunks (identical rule to ml.rollout.TemporalEnsembler)."""

    def __init__(self, m: float):
        self.m = m
        self.buf: list[tuple[int, np.ndarray]] = []

    def add(self, t, chunk):
        self.buf.append((int(t), np.asarray(chunk, np.float64)))
        self.buf = [(b, c) for b, c in self.buf if b > t - H]

    def _combine(self, preds):
        preds.sort(key=lambda p: p[0])
        w = np.exp(-self.m * np.arange(len(preds)))
        v = np.stack([p[1] for p in preds])
        return (w[:, None] * v).sum(0) / w.sum()

    def plan(self, t, upto=None):
        out = np.full((H, NJ), np.nan)
        for k in range(H):
            tau = t + k
            preds = [(b, c[tau - b]) for b, c in self.buf if (upto is None or b <= upto) and 0 <= tau - b < H]
            if preds:
                out[k] = self._combine(preds)
        return out


# ----------------------------------------------------------------------------- gate clone
class Gate(lc.Gate):
    def clone_state(self) -> bytes:
        return bytes(self.state)

    def load_state(self, b: bytes) -> None:
        self.state = lc.GateState.from_buffer_copy(b)


# ----------------------------------------------------------------------------- config / state
@dataclass
class RunCfg:
    asks: bool = False                  # False = shadow mode (scores logged, never acted on)
    help: bool = True                   # deployed: on an ask, hold + oracle takeover; False: ask is logged only
    latency_ticks: tuple = (10, 40)     # sampled human latency, inclusive (0.5..2 s @20 Hz)
    takeover_ticks: int = 40
    max_asks: int | None = None
    max_ticks: int | None = None


@dataclass
class Ctx:
    seed: int
    T: int
    te: TE
    phase: str = "policy"               # policy | held | human
    seq: int = 0
    epoch: int = 0
    scores: list = field(default_factory=list)
    refr_until: int = -1
    held_left: int = 0
    take_left: int = 0
    asks: list = field(default_factory=list)
    asks_enabled: bool = True
    force_ask: bool = False
    streak: int = 0
    success_tick: int | None = None
    done: bool = False
    success: bool = False
    lat_rng: object = None
    hard_rejects: dict = field(default_factory=dict)
    oracle_cmd_rejects: int = 0
    takeovers: list = field(default_factory=list)
    deadline_fired: bool = False        # LSHELP02 hybrid head: the deadline asks once per task (= episode here)
    gate_done: bool = False             # LSHELP03 AND gate: ask or NEEDS_RESET already decided for this task
    gate_max: float = float("-inf")     # LSHELP03 AND gate: max logit over the open window (event field)
    needs_reset: list = field(default_factory=list)   # LSHELP03 AND gate: vetoed asks (NEEDS_RESET incidents)


class Recorder:
    """Optional per-tick recording: ml.rollout-compatible trace, world poses, hash-chained gate log."""

    TRACE_KEYS = ("X", "CHUNK", "SCORE", "TIDE", "A_EXEC", "SRC", "LAB", "TICK", "Q", "CUBE", "CUBE_VALID",
                  "TARGET", "SW", "MODE")

    def __init__(self, trace=True, poses=False, log=False):
        self.trace = {k: [] for k in self.TRACE_KEYS} if trace else None
        self.poses = [] if poses else None
        self.log = [] if log else None
        self._prev = bytes(32)

    def chain(self, tick: int, kind: str, mode: str, reason: str, inputs: dict, decision: dict):
        if self.log is None:
            return
        line = {"seq": len(self.log), "tick": int(tick), "kind": kind, "mode": mode, "reason": reason,
                "inputs": inputs, "decision": decision}
        h = lc.chain_hash(self._prev, lc.canonical(line))
        line["prev"] = self._prev.hex()
        line["h"] = h.hex()
        self._prev = h
        self.log.append(lc.canonical(line))

    @property
    def head(self) -> str:
        return self._prev.hex()


def _urad(v) -> list[int]:
    return [int(round(float(x) * 1e6)) for x in v]


# ----------------------------------------------------------------------------- runner
class Shadow:
    """Drives one env with one model through the C gate. Not thread-safe; one per worker process."""

    def __init__(self, env, model: Model, oracle=None):
        self.env = env
        self.model = model
        if oracle is None:
            from sim.oracle import Oracle
            oracle = Oracle(env)
        self.oracle = oracle
        self.gate: Gate | None = None
        self.cfg = RunCfg()

    # ---------------------------------------------------------------- lifecycle
    def start(self, seed: int, card: dict | None, cfg: RunCfg, rec: Recorder | None = None) -> Ctx:
        self.cfg = cfg
        self.env.reset(seed=int(seed), card=card)
        self.gate = Gate(auto_arm=1)
        out = self.gate.step("ATTACH")
        T = cfg.max_ticks or self.env.episode_ticks
        ctx = Ctx(seed=int(seed), T=int(T), te=TE(self.model.te_m), epoch=out["epoch"],
                  lat_rng=np.random.Generator(np.random.PCG64([int(seed), 0x1A7E])))
        ctx.asks_enabled = bool(cfg.asks)
        self._log(rec, 0, out, {"event": "ATTACH"})
        if rec is not None and rec.poses is not None:
            rec.poses.append(self.env.world_poses())
        return ctx

    def snapshot(self, ctx: Ctx):
        return (self.env.snapshot(), self.gate.clone_state(), self.oracle.state(), copy.deepcopy(ctx))

    def restore(self, snap) -> Ctx:
        es, gs, os_, ctx = snap
        self.env.restore(es)
        self.gate.load_state(gs)
        self.oracle.set_state(os_)
        return copy.deepcopy(ctx)

    def reseed_noise(self, key) -> None:
        """Fork diversity: reseed the env RNG (tracker noise stream) with an explicit key."""
        self.env.rng = np.random.Generator(np.random.PCG64([int(k) for k in key]))

    # ---------------------------------------------------------------- one tick
    def _log(self, rec, tick, out, inputs):
        if rec is None or rec.log is None or not out["log"]:
            return
        for kind in out["log"]:
            kind = "MODE" if kind == "REJECT" else kind
            rec.chain(tick, kind, out["mode"], out["decision_reason"] if out["decision_reason"] != "OK" else out["reason"],
                      inputs, {"from": out["prev_mode"], "to": out["mode"], "status": int(out["status"]),
                               "epoch": int(out["epoch"])})

    def _gate(self, ctx, rec, kind, at, inputs, **kw):
        out = self.gate.step(kind, now_ms=int(at) * MS_PER_TICK, **kw)
        if out["status"] != 0 and out["reason"] not in ("MODE", "LEASE_EXPIRED"):
            ctx.hard_rejects[out["reason"]] = ctx.hard_rejects.get(out["reason"], 0) + 1
        self._log(rec, at, out, inputs)
        return out

    def ask_now(self, ctx: Ctx, t: int, sw: float, score: float, rec=None, forced=False) -> bool:
        ctx.seq += 1
        thr = float(self.model.ask_threshold or 0)
        out = self._gate(ctx, rec, "HELP", t, {"event": "HELP", "seq": ctx.seq, "score_e6": int(round(score * 1e6)),
                                               "threshold_e6": int(round(thr * 1e6))},
                         seq=ctx.seq, epoch=ctx.epoch, score=float(score), threshold=thr)
        if out["mode"] != "HELP":
            return False
        lo, hi = self.cfg.latency_ticks
        lat = int(ctx.lat_rng.integers(lo, hi + 1))
        ctx.asks.append({"tick": int(t), "score": float(score), "score_w": float(sw), "latency_ticks": lat,
                         "forced": bool(forced)})
        ctx.phase = "held"
        ctx.held_left = lat
        if self.cfg.max_asks is not None and len(ctx.asks) >= self.cfg.max_asks:
            ctx.asks_enabled = False
        return True

    def step(self, ctx: Ctx, rec: Recorder | None = None) -> bool:
        """Advance one tick. Returns True when the episode is over."""
        env, gate = self.env, self.gate
        if ctx.done:
            return True
        obs = env.obs()
        t = int(obs["tick"])
        x = lc.obs_to_input(obs)
        src, lab, score, sw, tide, mean = 2, np.full(NJ, np.nan), float("nan"), float("nan"), float("nan"), None
        if ctx.phase == "policy":
            members, mean, score = self.model.mlp.forward(x)
            mean64 = np.asarray(mean, np.float64)
            if rec is not None and rec.trace is not None:
                prev = ctx.te.plan(t, upto=t - 1)
                ok = ~np.isnan(prev[:, 0])
                if ok.any():
                    d = (prev[ok] - mean64[ok]) / self.model.out_std[ok]
                    tide = float(np.mean(d * d))
            ctx.te.add(t, mean64)
            ctx.scores.append(float(score))
            sw = float(np.mean(ctx.scores[-self.model.window:]))
            asked = False
            dl = False
            hd = self.model.head
            if hd is not None and hd.is_and:   # LSHELP03 "deadline AND recoverable" (core/help_head.c ls_hh_and_decide)
                ask_score = float(hd.score_one(x, t, sw))
                trig = False
                if ctx.asks_enabled and t >= ctx.refr_until and not ctx.gate_done:
                    if hd.gate_open(t):
                        ctx.gate_max = max(ctx.gate_max, ask_score)
                        if ask_score > hd.threshold:
                            trig, ctx.gate_done = True, True
                    elif hd.gate_closed_after(t):
                        ctx.gate_done = True
                        ctx.needs_reset.append({"tick": t, "task_tick": t, "detector_score": ask_score,
                                                "window_max_score": ctx.gate_max, "predicted_verdict": "TOO_LATE"})
            elif hd is not None:   # HELP-IQ head: logit over [x, task tick, sw] (core/help_head.c)
                ask_score = float(self.model.head.score_one(x, t, sw))
                trig = ask_score > self.model.head.threshold
                # hybrid "deadline OR head" (runtime/policy_main.c, ls_hh_deadline_due): once per task
                dl = self.model.head.deadline >= 0 and t >= self.model.head.deadline and not ctx.deadline_fired
                trig = trig or dl
            else:
                ask_score = float(score)
                trig = self.model.threshold is not None and sw > self.model.threshold
            want = ctx.force_ask or (ctx.asks_enabled and trig and t >= ctx.refr_until)
            if want and not ctx.force_ask and hd is not None and not hd.is_and and dl:
                ctx.deadline_fired = True
            if want and self.cfg.help:
                forced = ctx.force_ask
                ctx.force_ask = False
                asked = self.ask_now(ctx, t, sw, ask_score, rec, forced=forced)
            elif want:  # ask logged only (shadow-with-asks): counts, no hold
                ctx.asks.append({"tick": t, "score": ask_score, "score_w": sw, "latency_ticks": 0, "forced": False})
                ctx.refr_until = t + self.model.refractory
            if not asked:
                plan = ctx.te.plan(t)
                if self.model.clip_to_limits:
                    plan = np.clip(plan, self.model.qmin, self.model.qmax)
                ctx.seq += 1
                self._gate(ctx, rec, "ACT", t, {"event": "ACT", "seq": ctx.seq, "base_tick": t},
                           seq=ctx.seq, epoch=ctx.epoch, base_tick=t, a=plan.astype(np.float32))
                src = 0
        if ctx.phase == "held":
            if ctx.held_left <= 0:
                self._gate(ctx, rec, "TAKEOVER", t, {"event": "TAKEOVER", "op": 1}, op="TAKE")
                self.oracle.reset()
                ctx.phase = "human"
                ctx.take_left = self.cfg.takeover_ticks
                ctx.takeovers.append({"start": t, "end": None, "ask_index": len(ctx.asks) - 1})
            else:
                ctx.held_left -= 1
        if ctx.phase == "human":
            a, lab = self.oracle.act_with_label(obs)
            out = self._gate(ctx, rec, "TAKEOVER", t, {"event": "TAKEOVER", "op": 2}, op="CMD",
                             a=np.asarray(a, np.float32))
            if out["status"] != 0:
                ctx.oracle_cmd_rejects += 1
            ctx.take_left -= 1
            src = 1
        out = self._gate(ctx, rec, "TICK", t, {"event": "TICK", "q_urad": _urad(obs["q"])},
                         tick=t, q_meas=np.asarray(obs["q"], np.float32), bus_ok=True)
        cmd = np.asarray(out["cmd"], np.float64)
        if rec is not None and rec.trace is not None:
            tr = rec.trace
            tr["X"].append(x)
            tr["CHUNK"].append(np.asarray(mean, np.float32) if mean is not None else np.full((H, NJ), np.nan, np.float32))
            tr["SCORE"].append(score)
            tr["TIDE"].append(tide)
            tr["A_EXEC"].append(cmd.astype(np.float32))
            tr["SRC"].append(src)
            tr["LAB"].append(np.asarray(lab, np.float32))
            tr["TICK"].append(t)
            tr["Q"].append(np.asarray(obs["q"], np.float32))
            tr["CUBE"].append(np.asarray(obs["cube_pos"], np.float32))
            tr["CUBE_VALID"].append(int(obs["cube_valid"]))
            tr["TARGET"].append(np.asarray(obs["target"], np.float32))
            tr["SW"].append(sw)
            tr["MODE"].append(lc.MODES.index(out["mode"]))
        env.step(cmd)
        if rec is not None and rec.poses is not None:
            rec.poses.append(env.world_poses())
        if ctx.phase == "human" and ctx.take_left <= 0:
            self._gate(ctx, rec, "TAKEOVER", t + 1, {"event": "RESOLVE", "resolution": 1}, op="RESOLVE", arg="RESUME")
            ctx.phase = "policy"
            ctx.te = TE(self.model.te_m)
            ctx.scores = []
            ctx.refr_until = env.tick + self.model.refractory
            ctx.takeovers[-1]["end"] = env.tick
        ok, _ = env.success()
        if ok:
            ctx.streak += 1
            if ctx.streak == 1:
                ctx.success_tick = env.tick
        else:
            ctx.streak, ctx.success_tick = 0, None
        if ctx.streak >= SUCCESS_SETTLE:
            ctx.done, ctx.success = True, True
        elif env.tick >= ctx.T:
            ctx.done = True
        return ctx.done

    def run(self, ctx: Ctx, rec: Recorder | None = None, ckpt_every: int | None = None, until: int | None = None):
        """Run to the end (or until tick `until`). Returns list of (tick, snapshot) checkpoints."""
        ckpts = []
        while not ctx.done:
            if until is not None and self.env.tick >= until:
                break
            if ckpt_every and self.env.tick > 0 and self.env.tick % ckpt_every == 0 and ctx.phase == "policy":
                ckpts.append((self.env.tick, self.snapshot(ctx)))
            self.step(ctx, rec)
        return ckpts

    def result(self, ctx: Ctx) -> dict:
        ok, reason = self.env.success()
        return {"seed": ctx.seed, "success": bool(ctx.success), "reason": "success" if ctx.success else reason,
                "ticks": int(self.env.tick), "success_tick": ctx.success_tick if ctx.success else None,
                "n_asks": len(ctx.asks), "asks": ctx.asks, "takeovers": ctx.takeovers,
                "needs_reset": list(ctx.needs_reset),
                "hard_rejects": dict(ctx.hard_rejects), "oracle_cmd_rejects": ctx.oracle_cmd_rejects,
                "events": [{"tick": e["tick"], "kind": e["kind"]} for e in self.env.event_log]}


def trace_arrays(rec: Recorder) -> dict:
    return {k: np.asarray(v) for k, v in rec.trace.items()}
