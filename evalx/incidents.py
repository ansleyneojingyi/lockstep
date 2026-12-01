"""Incident mining [HOST]: deployed runs of a model (asks acted on: hold -> oracle takeover -> resume), a ghost
fork verdict for every ask, recoverability horizon for the first ask, replay-fidelity checks, scenario cards,
and HG-DAgger intervention traces for ml/retrain.py.

Per episode the worker writes build/evalx/incidents/<pool>/<seed>/:
  real.f32 (world poses from tick 0, [F, n_bodies, 7]), ghost_<ask>.f32 (branch-A fork 0 from the ask tick),
  log.jsonl (hash-chained gate decisions, CONTRACTS §8), result.json, and (pool "seen") trace.npz in the
  ml.rollout trace format (SRC: 0 policy, 1 oracle takeover, 2 held waiting for the human).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from evalx.common import BUILD, pool_map, write_json

_W: dict = {}
FAIL_CLASS = {"success": "alone-success", "cube_not_in_target": "timeout-or-miss", "cube_fell_off_table": "cube-fell", "cube_not_on_table":
              "cube-not-placed", "cube_still_grasped": "no-release", "cube_moving": "cube-moving",
              "arm_not_retreated": "no-retreat"}


def _init(art_dir, prereg, out_root):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    env = So101Env(seed=0)
    m = Model.from_artifact(art_dir, clip_to_limits=prereg.get("policy_side_clip_to_joint_limits", True))
    _W.update(sh=Shadow(env, m), pr=prereg, out=Path(out_root))


def _cfg(pr, asks=True):
    from evalx.shadow import RunCfg
    dh = pr["deployed_help"]
    return RunCfg(asks=asks, help=True, latency_ticks=tuple(dh["human_latency_ticks"]),
                  takeover_ticks=dh["takeover_ticks"])


def deployed(sh, seed, card, cfg, rec, ckpt_every):
    """Run with asks acted on; keep the snapshot taken at the start of every ask tick + early checkpoints."""
    ctx = sh.start(seed, card, cfg, rec)
    ask_snaps, ckpts = [], []
    while not ctx.done:
        t = sh.env.tick
        n = len(ctx.asks)
        snap = sh.snapshot(ctx) if ctx.phase == "policy" else None
        if snap is not None and t > 0 and t % ckpt_every == 0 and not ctx.asks:
            ckpts.append((t, snap))
        sh.step(ctx, rec)
        if len(ctx.asks) > n:
            ask_snaps.append((ctx.asks[-1]["tick"], snap))
    return ctx, ask_snaps, ckpts


def failure_tags(card, reason) -> list[str]:
    tags = []
    for e in (card.get("perturbations") or []) + (card.get("faults") or []):
        k = e["kind"]
        tags.append(f"push-{e.get('target', 'cube')}" if k == "push" else k.replace("_", "-"))
    tags.append(FAIL_CLASS.get(reason, reason))
    return sorted(set(tags))


def _episode(job):
    seed, dist, pool = job
    from sim.cards import sample_card
    from evalx import ghost
    from evalx.shadow import Recorder, trace_arrays
    sh, pr, root = _W["sh"], _W["pr"], _W["out"]
    gf = pr["ghost_fork"]
    key = pr["seed_pools"]["fork_noise_key"]
    card = sample_card(seed, dist)
    cfg = _cfg(pr)
    rec = Recorder(trace=True, poses=True, log=True)
    ctx, ask_snaps, ckpts = deployed(sh, seed, card, cfg, rec, gf["checkpoint_every_ticks"])
    res = sh.result(ctx)
    init = dict(sh.env.init_info)
    d = root / pool / str(seed)
    d.mkdir(parents=True, exist_ok=True)
    real = np.asarray(rec.poses, "<f4")
    real.tofile(d / "real.f32")
    (d / "log.jsonl").write_text("\n".join(rec.log) + "\n")
    # replay fidelity: the same seed/card/config from scratch must reproduce the recorded poses bit-for-bit
    rec2 = Recorder(trace=False, poses=True)
    ctx2 = sh.start(seed, card, cfg, rec2)
    sh.run(ctx2, rec2)
    replay_ok = bool(np.array_equal(np.asarray(rec2.poses, "<f4"), real))
    asks = []
    for i, (t, snap) in enumerate(ask_snaps):
        a = dict(res["asks"][i])
        v = ghost.verdict(sh, snap, key, gf["K"], gf["K_expanded"], gf["tau"], tuple(gf["verdict_quantiles"]))
        g0, gp = ghost.rollout_branch(sh, snap, "A", 0, key, record_poses=True)
        g1, gp2 = ghost.rollout_branch(sh, snap, "A", 0, key, record_poses=True)
        np.asarray(gp, "<f4").tofile(d / f"ghost_{i}.f32")
        a.update(verdict=v["verdict"], fork=v, ghost={"success": g0["success"], "reason": g0["reason"],
                                                       "end_tick": g0["end_tick"],
                                                       "fork_replay_ok": bool(np.array_equal(gp, gp2))})
        asks.append(a)
    # recoverability horizon of the no-help trajectory (deployed prefix + ghost of the first ask)
    hz = None
    alone_fails = (not asks[0]["ghost"]["success"]) if asks else (not res["success"])
    if alone_fails:
        cks = list(ckpts)
        if ask_snaps:
            t0, snap0 = ask_snaps[0]
            c = sh.restore(snap0)
            c.asks_enabled = False
            last = cks[-1][0] if cks else 0
            cks += [(t, s) for t, s in sh.run(c, None, ckpt_every=gf["checkpoint_every_ticks"]) if t > last]
        hz = ghost.horizon(sh, cks, key, gf["K"], gf["tau"], gf["recoverable_quantile"])
    if pool == "seen":
        tr = trace_arrays(rec)
        tr.pop("MODE", None)
        meta = {"seed": seed, "dist": dist, "success": res["success"], "reason": res["reason"], "ticks": res["ticks"],
                "asks": [{"tick": a["tick"], "verdict": a["verdict"], "verdict_source": "evalx"} for a in asks],
                "takeovers": res["takeovers"], "card": card}
        np.savez_compressed(d / "trace.npz", meta=np.array(json.dumps(meta)), **tr)
    out = {"seed": seed, "dist": dist, "pool": pool, "card": card, "init": init, "result": res, "asks": asks,
           "horizon": hz, "alone_fails": alone_fails, "replay_ok": replay_ok, "log_head": rec.head,
           "n_frames": int(real.shape[0]),
           "failure_reason": (asks[0]["ghost"]["reason"] if asks else res["reason"].split("(")[0])}
    write_json(d / "result.json", out)
    return out


def mine(art_dir, prereg, pool: str, workers=None, out_root=None) -> list[dict]:
    out_root = Path(out_root or BUILD / "incidents")
    base, n = prereg["seed_pools"][f"incidents_{pool}"], prereg["sizes"][f"incidents_{pool}"]
    jobs = [(base + i, "perturbed", pool) for i in range(n)]
    return pool_map(_episode, jobs, workers, _init, (str(art_dir), prereg, str(out_root)))


def make_card(ep: dict, split: str, model_sha: str) -> dict:
    from evalx.common import SCHEMA, with_id
    init = ep["init"]
    src = ep["card"]
    first = ep["asks"][0] if ep["asks"] else None
    name_bits = failure_tags(src, ep["failure_reason"])
    card = {
        "schema": SCHEMA,
        "name": (f"{'help asked, policy alone succeeded' if ep['failure_reason'] == 'success' else ep['failure_reason'].replace('_', ' ')}"
                 f" ({', '.join(t for t in name_bits if t != FAIL_CLASS.get(ep['failure_reason'])) or 'nominal'}) seed {ep['seed']}"),
        "tags": sorted(set(name_bits + ["from-incident"] + ([f"verdict-{first['verdict'].lower()}"] if first else ["silent-failure"]))),
        "split": split,
        "provenance": {"source": "incident", "incident_id": f"{ep['pool']}-{ep['seed']}", "model": "sha256:" + model_sha,
                       "log_head": ep["log_head"]},
        "sim": {"seed": int(ep["seed"]), "friction_scale": 1.0,
                "init": {"cube_pos": init["cube_pos"][:2], "cube_yaw": init["cube_yaw"], "target": init["target"][:2],
                         "cube_half": init["cube_half"], "cube_mass": init["cube_mass"],
                         "friction_jitter": init["friction_scale"]}},
        "perturbations": src.get("perturbations", []),
        "faults": src.get("faults", []),
        "expected": {"outcome": "success", "invariants": ["no_unsafe_cmd", "hold_on_fault"]},
    }
    return with_id(card)
