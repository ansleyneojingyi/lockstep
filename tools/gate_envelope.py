"""[HOST] In-process audit of the gate envelope against a trained policy (RTML-1 item 4).

Runs the policy exactly as runtime/policy_main.c does (C MLP, C ACT temporal ensembling with calib.json te_m,
every sent plan row saturated to the MJCF range) in the in-process sim over scenario cards, and checks every
sent row with the C gate's `ls_gate_check_target` + the within-chunk continuity rule, for two configurations:

  legacy : the hand-picked box/continuity limit in core/gate.c before core/gen_limits.py
           (x[-0.15,0.50] y[-0.45,0.45] z[-0.005,0.55] m, 0.6 rad/tick) -- kept here only as the "before" row
  current: ls_gate_default_cfg of the built library (data-derived core/so101_limits.h)

Counts are per episode (an episode counts once if any sent row is rejected). The sim is stepped with the
policy's executed action regardless of the gate (counterfactual "what the gate would have said"), so both
configurations see identical trajectories. Optionally the oracle's targets are audited the same way.

    PYTHONPATH=. .venv/bin/python -m tools.gate_envelope [--seed0 400000 --n 30] [--oracle] [--out build/gate_envelope.json]
"""
from __future__ import annotations

import argparse
import ctypes as C
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lspy import lockstep_c as lc  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
LEGACY = {"ws_min": [-0.15, -0.45, -0.005], "ws_max": [0.50, 0.45, 0.55], "vreject_tick": [0.6] * 6}


def _cfgs() -> dict:
    L = lc.lib()
    cur = lc.GateCfg()
    L.ls_gate_default_cfg(C.byref(cur))
    leg = lc.GateCfg()
    L.ls_gate_default_cfg(C.byref(leg))
    leg.ws_min[:], leg.ws_max[:], leg.vreject_tick[:] = LEGACY["ws_min"], LEGACY["ws_max"], LEGACY["vreject_tick"]
    return {"legacy": leg, "current": cur}


def _describe(c) -> dict:
    return {"ws_min": [round(v, 6) for v in c.ws_min], "ws_max": [round(v, 6) for v in c.ws_max],
            "vreject_tick": [round(v, 6) for v in c.vreject_tick], "vmax_tick": [round(v, 6) for v in c.vmax_tick]}


def audit(art: Path, seed0: int, n: int, who: str = "policy") -> dict:
    from ml.common import SUCCESS_SETTLE
    from sim.cards import sample_card
    from sim.env import So101Env
    from sim.oracle import Oracle

    L = lc.lib()
    cfgs = _cfgs()
    cal = json.loads((art / "calib.json").read_text())
    mlp = lc.Mlp(art / "policy.lsw")
    env = So101Env(seed=0)
    orc = Oracle(env)
    lo, hi = np.array(cfgs["current"].qmin[:]), np.array(cfgs["current"].qmax[:])
    res = {"who": who, "model": str(art.relative_to(REPO)), "seed0": seed0, "n_per_dist": n,
           "configs": {k: _describe(c) for k, c in cfgs.items()}, "dists": {}}
    for dist in ("nominal", "perturbed"):
        cnt = {k: {"eps_any_row_rejected": 0, "eps_row0_rejected": 0, "eps_continuity_rejected": 0,
                   "reasons": {}, "rejected_episodes": []} for k in cfgs}
        n_rows = 0
        for s in range(seed0, seed0 + n):
            obs = env.reset(seed=s, card=sample_card(s, dist))
            orc.reset()
            te = lc.TemporalEnsemblerC(m=cal["te_m"], mode="te")
            streak = 0
            flags = {k: [False, False, False] for k in cfgs}
            first = {k: None for k in cfgs}
            while env.tick < env.episode_ticks:
                t = env.tick
                if who == "policy":
                    _, mean, _ = mlp.forward(lc.obs_to_input(obs))
                    te.add(t, np.asarray(mean, np.float32))
                    plan = np.clip(te.plan(t), lo, hi).astype(np.float32)
                    act = te.action(t)
                else:
                    act = orc.act(obs)
                    plan = np.clip(act, lo, hi)[None].astype(np.float32)
                n_rows += len(plan)
                d = np.abs(np.diff(plan.astype(np.float64), axis=0))
                for k, c in cfgs.items():
                    for h, row in enumerate(plan):
                        r = L.ls_gate_check_target(C.byref(c), (C.c_float * 6)(*map(float, row)))
                        if r:
                            if first[k] is None:
                                first[k] = {"tick": t, "row": h, "reason": lc.REASONS[r],
                                            "ee": [round(float(v), 4) for v in lc.fk_ee(row)]}
                            flags[k][0] = True
                            flags[k][1] |= h == 0
                            cnt[k]["reasons"][lc.REASONS[r]] = cnt[k]["reasons"].get(lc.REASONS[r], 0) + 1
                    if len(d) and (d > np.array(c.vreject_tick[:])).any():
                        flags[k][2] = True
                obs = env.step(act)
                ok, why = env.success()
                streak = streak + 1 if ok else 0
                if streak >= SUCCESS_SETTLE:
                    break
            for k in cfgs:
                if flags[k][0] or flags[k][2]:
                    cnt[k]["rejected_episodes"].append({"seed": s, "success": streak >= SUCCESS_SETTLE,
                                                        "first_reject": first[k], "continuity": flags[k][2]})
                cnt[k]["eps_any_row_rejected"] += flags[k][0]
                cnt[k]["eps_row0_rejected"] += flags[k][1]
                cnt[k]["eps_continuity_rejected"] += flags[k][2]
        res["dists"][dist] = {"episodes": n, "rows_checked": n_rows, **cnt}
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=str(REPO / "ml" / "artifacts" / "v1"))
    ap.add_argument("--seed0", type=int, default=400000)
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--oracle", action="store_true", help="also audit the oracle's targets")
    ap.add_argument("--out", default=str(REPO / "build" / "gate_envelope.json"))
    a = ap.parse_args(argv)
    out = {"env": "HOST", "policy": audit(Path(a.model).resolve(), a.seed0, a.n, "policy")}
    if a.oracle:
        out["oracle"] = audit(Path(a.model).resolve(), a.seed0, a.n, "oracle")
    for who in [k for k in ("policy", "oracle") if k in out]:
        for dist, r in out[who]["dists"].items():
            for k in ("legacy", "current"):
                c = r[k]
                print(f"[HOST] {who:6s} {dist:9s} {k:7s}: episodes with a rejected sent row {c['eps_any_row_rejected']}/"
                      f"{r['episodes']}, executed row 0 rejected {c['eps_row0_rejected']}/{r['episodes']}, "
                      f"continuity (LIMIT_VEL) {c['eps_continuity_rejected']}/{r['episodes']}  reasons={c['reasons']}")
                for e in c["rejected_episodes"]:
                    print(f"         seed {e['seed']} episode_success={e['success']} first_reject={e['first_reject']} "
                          f"continuity={e['continuity']}")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
