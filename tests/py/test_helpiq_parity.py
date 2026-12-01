"""HELP-IQ: core/help_head.c (runtime/policy_main.c's ask rule) is BIT-EXACT with ml/help_head.py (the rule the
shadow evaluator and the evidence use), on closed-loop deployed episodes with real asks and oracle takeovers.

Every policy tick of every episode: the C logit (ls_hh_score via ctypes) and the numpy logit must have identical
float32 bits, and the C task clock (ls_hh_task_tick on the observed target) must equal the episode tick the shadow
evaluator feeds the head. Because the loop is closed and asks change the trajectory, any mismatch would also show
up as a different ask tick. Requires >= 2000 compared ticks and >= 1 ask."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
HEAD = ART / "help_head.lsh"
pytestmark = pytest.mark.skipif(not HEAD.exists(), reason="ml/artifacts/v1/help_head.lsh missing (python -m evalx.helpiq)")


def test_c_head_matches_numpy_closed_loop():
    from evalx.shadow import Model, RunCfg, Shadow
    from ml.help_head import CHead, Head
    from sim.cards import sample_card
    from sim.env import So101Env

    model = Model.from_artifact(ART, help_head=HEAD)
    ch = CHead(HEAD)
    py_head: Head = model.head
    stats = {"ticks": 0, "asks": 0, "mismatch": 0, "task_mismatch": 0}
    cur = {}
    orig = py_head.score_one

    def checked(x, t, sw):
        v = np.float32(orig(x, t, sw))
        c = ch.score(x, cur["task_t"], sw)
        stats["ticks"] += 1
        if v.view(np.uint32) != c.view(np.uint32):
            stats["mismatch"] += 1
        if cur["task_t"] != t:
            stats["task_mismatch"] += 1
        return float(v)

    py_head.score_one = checked
    env = So101Env(seed=0)
    sh = Shadow(env, model)
    real_step = sh.step

    def step(ctx, rec=None):
        o = env.obs()
        cur["task_t"] = ch.task_tick(o["tick"] + cur["base"], o["target"]) 
        return real_step(ctx, rec)

    sh.step = step
    seeds = [(s, "perturbed") for s in range(400100, 400124)] + [(s, "nominal") for s in range(400000, 400008)]
    for i, (seed, dist) in enumerate(seeds):
        cur["base"] = 100000 * (i + 1)       # absolute rt-core tick keeps growing across episodes
        ctx = sh.start(seed, sample_card(seed, dist), RunCfg(asks=True, help=True))
        sh.run(ctx)
        stats["asks"] += len(sh.result(ctx)["asks"])
    print(stats)
    assert stats["mismatch"] == 0 and stats["task_mismatch"] == 0, stats
    assert stats["ticks"] >= 2000 and stats["asks"] >= 1, stats
