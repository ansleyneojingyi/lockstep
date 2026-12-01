"""Falsification search [HOST]: cross-entropy method (CEM; Rubinstein 1999, as used for AV falsification e.g.
O'Kelly et al. 2018 arXiv:1809.06208) over perturbation parameters vs uniform random sampling, at an equal
budget of simulations. Objective = failure of the evaluated policy (shadow mode, no asks). Metric =
failures per 500 sims. Failing CEM samples become `falsifier` scenario cards.

Parameter vector u in [0,1]^8 (mapped to a card on top of a nominal scene of seed s):
  push on cube: force 0..1.5 N, angle 0..2pi, tick 5..150, duration 1..6 ticks
  friction drop: scale 1.0..0.2 at tick 5..150 for 40 ticks
  tracker dropout: 0..15 ticks at tick 5..150
"""
from __future__ import annotations

import math

import numpy as np

from evalx.common import pool_map, rate, rel

_W: dict = {}
D = 8


def to_card(u, seed: int) -> dict:
    from sim.cards import nominal_card
    u = np.clip(np.asarray(u, float), 0, 1)
    c = nominal_card(int(seed))
    c["name"] = f"falsifier-{seed}"
    c["split"] = "falsifier"
    c["tags"] = ["falsifier"]
    mag, ang = 1.5 * u[0], 2 * math.pi * u[1]
    if mag > 0.05:
        c["perturbations"].append({"tick": int(5 + 145 * u[2]), "kind": "push", "target": "cube",
                                   "force": [round(mag * math.cos(ang), 4), round(mag * math.sin(ang), 4), 0.0],
                                   "duration_ticks": int(1 + round(5 * u[3]))})
    sc = 1.0 - 0.8 * u[4]
    if sc < 0.95:
        c["perturbations"].append({"tick": int(5 + 145 * u[5]), "kind": "friction_drop", "scale": round(sc, 4),
                                   "duration_ticks": 40})
    dr = int(round(15 * u[6]))
    if dr > 0:
        c["faults"].append({"tick": int(5 + 145 * u[7]), "kind": "tracker_dropout", "ticks": dr})
    c["perturbations"].sort(key=lambda e: e["tick"])
    return c


def _init(art_dir, prereg):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    _W["sh"] = Shadow(So101Env(seed=0), Model.from_artifact(art_dir, clip_to_limits=prereg.get(
        "policy_side_clip_to_joint_limits", True)))


def _sim(job):
    u, seed = job
    from evalx.shadow import RunCfg
    sh = _W["sh"]
    card = to_card(u, seed)
    ctx = sh.start(seed, card, RunCfg(asks=False))
    sh.run(ctx)
    r = sh.result(ctx)
    return {"seed": seed, "u": [float(x) for x in u], "success": r["success"], "reason": r["reason"].split("(")[0],
            "card": card, "init": dict(sh.env.init_info)}


def search(art_dir, prereg, workers=None, budget=None, iters=5, elite_frac=0.1, alpha=0.7) -> dict:
    base = prereg["seed_pools"]["falsifier"]
    N = budget or prereg["sizes"]["falsifier_budget"]
    rng = np.random.Generator(np.random.PCG64([base, 0xCE]))
    # uniform baseline
    uni_jobs = [(rng.random(D), base + i) for i in range(N)]
    uni = pool_map(_sim, uni_jobs, workers, _init, (str(art_dir), prereg))
    # CEM (seeds disjoint from the uniform ones)
    per = N // iters
    mu, sd = np.full(D, 0.5), np.full(D, 0.3)
    cem, hist = [], []
    for it in range(iters):
        us = np.clip(mu + sd * rng.standard_normal((per, D)), 0, 1)
        jobs = [(us[i], base + 100000 + it * per + i) for i in range(per)]
        rows = pool_map(_sim, jobs, workers, _init, (str(art_dir), prereg))
        cem += rows
        # objective: failure (1) ; ties broken by random order -> elite = failures, topped up randomly
        fails = [r for r in rows if not r["success"]]
        ne = max(2, int(elite_frac * per))
        elite = fails[:ne] if len(fails) >= ne else fails + [r for r in rows if r["success"]][:ne - len(fails)]
        E = np.array([r["u"] for r in elite])
        mu = alpha * E.mean(0) + (1 - alpha) * mu
        sd = np.maximum(alpha * E.std(0) + (1 - alpha) * sd, 0.05)
        hist.append({"iter": it, "n": per, "failures": len(fails), "mu": mu.tolist(), "sd": sd.tolist()})
    fu = sum(not r["success"] for r in uni)
    fc = sum(not r["success"] for r in cem)
    return {"schema": "lockstep/falsifier/v1", "env": "HOST", "model": rel(art_dir), "budget": N,
            "uniform": {"failures": rate(fu, len(uni)), "failures_per_500": 500 * fu / len(uni),
                        "reasons": _reasons(uni)},
            "cem": {"failures": rate(fc, len(cem)), "failures_per_500": 500 * fc / len(cem), "iterations": hist,
                    "reasons": _reasons(cem)},
            "rows": cem, "uniform_rows": uni}


def _reasons(rows):
    out: dict = {}
    for r in rows:
        if not r["success"]:
            out[r["reason"]] = out.get(r["reason"], 0) + 1
    return out


def make_card(row: dict, model_sha: str) -> dict:
    from evalx.common import SCHEMA, with_id
    init = row["init"]
    c = row["card"]
    kinds = sorted({e["kind"] if e["kind"] != "push" else "push-cube" for e in c["perturbations"] + c["faults"]})
    return with_id({
        "schema": SCHEMA, "name": f"falsifier {'+'.join(kinds) or 'nominal'} seed {row['seed']}",
        "tags": sorted(set(["falsifier", "cem", row["reason"].replace("_", "-")] + [k.replace("_", "-") for k in kinds])),
        "split": "falsifier",
        "provenance": {"source": "falsifier", "model": "sha256:" + model_sha,
                       "search": {"method": "cem", "u": [round(x, 6) for x in row["u"]], "seed": row["seed"]}},
        "sim": {"seed": int(row["seed"]), "friction_scale": 1.0,
                "init": {"cube_pos": init["cube_pos"][:2], "cube_yaw": init["cube_yaw"], "target": init["target"][:2],
                         "cube_half": init["cube_half"], "cube_mass": init["cube_mass"],
                         "friction_jitter": init["friction_scale"]}},
        "perturbations": c["perturbations"], "faults": c["faults"],
        "expected": {"outcome": "success", "invariants": ["no_unsafe_cmd", "hold_on_fault"]}})
