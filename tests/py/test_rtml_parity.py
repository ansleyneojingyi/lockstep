"""RT-ML: closed-loop BIT-EXACT parity between ml/rollout.py (Python shadow runner, its own run_episode) and the
C ensembling/help code that runtime/policy_main.c executes (core/temporal_ens.c via lspy).

For each seed the Python runner drives a MuJoCo episode; a proxy env records every float64 action it executes.
Then a C-driven episode on the same seed/card computes each action with ls_te_add/ls_te_action/ls_te_plan (fed the
float32 mean chunk as policy_main does) and each ask with ls_help_push/decide, and steps the env with it.
Because the loop is closed, any 1-ulp difference would change all later states. We require identical
float64 actions on every tick, identical windowed scores and identical ask ticks.
Model: ml/artifacts/v1 (policy.lsw, calib.json threshold/window/refractory, te_m)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from lspy import lockstep_c as lc
from ml.common import SUCCESS_SETTLE
from ml.rollout import Backend, RolloutConfig, run_episode

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
pytestmark = pytest.mark.skipif(not (ART / "policy.lsw").exists(), reason="ml/artifacts/v1 missing")

# 36 seeds (held-out eval range, ML-1 item 4): shadow mode on nominal + perturbed, oracle takeover on perturbed
CASES = ([(s, "nominal", "none") for s in range(400000, 400006)] +
         [(s, "perturbed", "none") for s in range(400100, 400110)] +
         [(s, "perturbed", "oracle") for s in range(400200, 400220)])


class RecEnv:
    """Proxy around So101Env that records the exact actions passed to step()."""

    def __init__(self, env):
        self._env, self.actions = env, []

    def step(self, a):
        self.actions.append(np.array(a, dtype=np.float64, copy=True))
        return self._env.step(a)

    def __getattr__(self, k):
        return getattr(self._env, k)


def _c_episode(env, mlp, seed, card, cfg: RolloutConfig, oracle):
    """C ensembler + C help decision; orchestration (oracle takeover, success) as in ml/rollout.py."""
    obs = env.reset(seed=int(seed), card=card)
    T = env.episode_ticks
    te = lc.TemporalEnsemblerC(m=cfg.te_m, mode=cfg.te_mode)
    hd = lc.HelpDeciderC(cfg.threshold, cfg.window, cfg.refractory)
    mode, take_left, streak = "policy", 0, 0
    actions, sws, asks = [], [], []
    while env.tick < T:
        t = env.tick
        sw = float("nan")
        if mode == "policy":
            x = lc.obs_to_input(obs)                       # C ls_mlp_obs_to_input, as policy_main
            _, mean, score = mlp.forward(x)                # C ls_mlp_forward
            te.add(t, np.asarray(mean, np.float32))        # ls_te_add(float*)
            a = te.action(t)
            plan0 = te.plan(t)[0]                          # policy_main sends the plan; row 0 must be a
            assert a.tobytes() == plan0.tobytes()
            ask, sw = hd.step(t, np.float32(score), as_float32=True)
            if ask:
                asks.append(t)
                if cfg.takeover == "oracle":
                    oracle.reset()
                    mode, take_left = "oracle", cfg.takeover_ticks
                    hd.set_refr_until(t + cfg.takeover_ticks + cfg.refractory)
        if mode == "oracle":
            a, _ = oracle.act_with_label(obs)
            take_left -= 1
        sws.append(sw)
        actions.append(np.array(a, np.float64, copy=True))
        obs = env.step(a)
        if mode == "oracle" and take_left <= 0:
            mode = "policy"
            te.reset()
            hd.reset_scores()
        ok, _ = env.success()
        streak = streak + 1 if ok else 0
        if streak >= SUCCESS_SETTLE:
            break
    return actions, np.array(sws), asks


def test_closed_loop_bit_exact_parity():
    from sim.cards import sample_card
    from sim.env import So101Env
    from sim.oracle import Oracle

    cal = json.loads((ART / "calib.json").read_text())
    thr, window, refr, te_m = cal["threshold"], cal["window"], cal["refractory"], cal["te_m"]
    assert te_m == -0.5 and window == 3
    be = Backend(ART / "policy.lsw", "c")
    mlp = lc.Mlp(ART / "policy.lsw")
    env = So101Env(seed=0)
    oracle = Oracle(env)
    n_ticks = n_policy = n_asks = n_takeover_eps = 0
    rows = []
    for seed, dist, takeover in CASES:
        card = sample_card(seed, dist)
        cfg = RolloutConfig(te_m=te_m, te_mode="te", threshold=thr, window=window, refractory=refr,
                            takeover=takeover, takeover_ticks=20)
        renv = RecEnv(env)
        res = run_episode(renv, be, seed, card, cfg, oracle=oracle)
        py_actions, py_sw = renv.actions, res["trace"]["SW"]
        py_asks = [a["tick"] for a in res["asks"]]
        c_actions, c_sw, c_asks = _c_episode(env, mlp, seed, card, cfg, oracle)
        assert len(py_actions) == len(c_actions), (seed, len(py_actions), len(c_actions))
        for k, (pa, ca) in enumerate(zip(py_actions, c_actions)):
            assert pa.tobytes() == ca.tobytes(), f"seed {seed} tick {k}: {pa} vs {ca}"
        assert np.asarray(py_sw, np.float64).tobytes() == c_sw.tobytes(), seed
        assert py_asks == c_asks, (seed, py_asks, c_asks)
        n_ticks += len(c_actions)
        n_policy += int(np.isfinite(c_sw).sum())
        n_asks += len(c_asks)
        n_takeover_eps += int(takeover == "oracle" and len(c_asks) > 0)
        rows.append((seed, dist, takeover, len(c_actions), len(c_asks), res["success"]))
    for r in rows:
        print("seed=%d dist=%s takeover=%s ticks=%d asks=%d success=%s" % r)
    print(f"PARITY seeds={len(CASES)} ticks={n_ticks} policy_ticks={n_policy} asks={n_asks} "
          f"takeover_episodes_with_ask={n_takeover_eps}: actions, windowed scores and ask ticks bit-identical")
    assert len(CASES) >= 20 and n_ticks >= 2000 and n_asks > 0 and n_takeover_eps > 0
