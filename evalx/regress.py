"""Regression runner + release gate [HOST] -> evidence/ci/v1_vs_v2.json.

Every model runs the same (card, seed) pairs in shadow mode (policy alone, no asks: the regression question
is whether the policy itself now handles the scenario). Per card: 10 seeds (pre-registered pool card_seeds);
paired outcomes -> exact two-sided McNemar on discordant pairs, 95% Wilson intervals per arm, per-card
category (fixed / regressed / still_failing / unchanged) by the pre-registered thresholds. iid splits
(fresh nominal and perturbed cards) are compared the same way. Benjamini-Hochberg (q = 0.05) across all
McNemar tests. Release gate (fail-closed): INVALID on any precondition failure, FAIL on any regressed card
or BH-significant decrease, else PASS. CI requirement: a deliberately broken policy must FAIL.
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

from evalx.common import BUILD, bh, card_id, mcnemar_exact, pool_map, rate, rel, sha256_file

_W: dict = {}


def _init(models: dict, prereg):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    env = So101Env(seed=0)
    clip = prereg.get("policy_side_clip_to_joint_limits", True)
    _W["sh"] = {n: Shadow(env, Model.from_artifact(d["dir"], lsw=d.get("lsw"), clip_to_limits=d.get("clip", clip)))
                for n, d in models.items()}
    _W["pr"] = prereg


def _job(j):
    model, key, seed, card = j
    from evalx.shadow import RunCfg
    sh = _W["sh"][model]
    ctx = sh.start(seed, card, RunCfg(asks=False))
    sh.run(ctx)
    r = sh.result(ctx)
    return (model, key, seed, bool(r["success"]), r["reason"].split("(")[0], sum(r["hard_rejects"].values()))


def category(r1, r2):
    if r1 <= 0.3 and r2 >= 0.7:
        return "fixed"
    if r1 >= 0.7 and r2 <= 0.3:
        return "regressed"
    if r1 <= 0.3 and r2 <= 0.3:
        return "still_failing"
    return "unchanged"


def compare(res: dict, a: str, b: str, units: list[dict]) -> dict:
    cards, splits = [], []
    for u in units:
        o1, o2 = res[a][u["key"]], res[b][u["key"]]
        seeds = sorted(o1)
        s1 = [o1[s][0] for s in seeds]
        s2 = [o2[s][0] for s in seeds]
        bb = sum(x and not y for x, y in zip(s1, s2))   # v1 pass, v2 fail
        cc = sum(y and not x for x, y in zip(s1, s2))   # v1 fail, v2 pass
        k1, k2, n = sum(s1), sum(s2), len(seeds)
        row = {"name": u["name"], "split": u["split"], "v1": rate(k1, n), "v2": rate(k2, n),
               "mcnemar": {"b": bb, "c": cc, "p_exact": mcnemar_exact(bb, cc)},
               "seeds": [{"seed": s, "v1": x, "v2": y} for s, x, y in zip(seeds, s1, s2)]}
        if u.get("card_id"):
            row = {"card_id": u["card_id"], **row, "verdict": category(k1 / n, k2 / n), "tags": u.get("tags", [])}
            cards.append(row)
        else:
            row["direction"] = "better" if cc > bb else ("worse" if bb > cc else "same")
            splits.append(row)
    tests = [("card", i, c["mcnemar"]["p_exact"]) for i, c in enumerate(cards)] + \
            [("split", i, s["mcnemar"]["p_exact"]) for i, s in enumerate(splits)]
    rej, adj = bh([t[2] for t in tests], 0.05)
    for (kind, i, _), r, p in zip(tests, rej, adj):
        tgt = cards[i] if kind == "card" else splits[i]
        tgt["bh"] = {"p_adj": p, "significant": r}
    return {"cards": cards, "splits": splits}


def gate(cmp: dict, preconditions: list[str]) -> dict:
    try:
        if preconditions:
            return {"verdict": "INVALID", "reason": "; ".join(preconditions)}
        reg = [c["name"] for c in cmp["cards"] if c["verdict"] == "regressed"]
        worse = [x["name"] for x in cmp["cards"] + cmp["splits"]
                 if x["bh"]["significant"] and x["mcnemar"]["b"] > x["mcnemar"]["c"]]
        if reg or worse:
            return {"verdict": "FAIL", "reason": f"regressed cards: {reg or 'none'}; BH-significant decreases: {worse or 'none'}"}
        fixed = sum(c["verdict"] == "fixed" for c in cmp["cards"])
        better = [x["name"] for x in cmp["splits"] if x["bh"]["significant"] and x["mcnemar"]["c"] > x["mcnemar"]["b"]]
        return {"verdict": "PASS", "reason": f"no regressed card and no significant decrease; {fixed} card(s) fixed; "
                                             f"significant improvements: {better or 'none'}"}
    except Exception as e:  # fail-closed
        return {"verdict": "INVALID", "reason": f"gate error: {e!r}"}


def preconditions(units, models: dict, min_seeds=10) -> list[str]:
    bad = []
    for u in units:
        if u.get("card_id") and card_id(u["card"]) != u["card_id"]:
            bad.append(f"card id mismatch {u['name']}")
        if len(u["seeds"]) < min_seeds and u.get("card_id"):
            bad.append(f"{u['name']}: {len(u['seeds'])} < {min_seeds} seeds")
    for n, d in models.items():
        p = Path(d.get("lsw") or Path(d["dir"]) / "policy.lsw")
        if not p.exists():
            bad.append(f"model {n}: {p} missing")
        if not (Path(d["dir"]) / "calib.json").exists():
            bad.append(f"model {n}: calib.json missing")
    return bad


def make_broken(base_lsw, out_path, shift=0.35, joints=(1, 2)) -> Path:
    """Known-bad policy: v1 with out_mean shifted by +shift rad on the given joints for every chunk row."""
    raw = bytearray(Path(base_lsw).read_bytes())
    M, L = struct.unpack_from("<II", raw, 8)
    off = 16 + 4 * (L + 1)
    din, dout = struct.unpack_from("<II", raw, off)
    off += 8 + 4 * din * 2
    om = np.frombuffer(bytes(raw[off:off + 4 * dout]), "<f4").copy().reshape(-1, 6)
    om[:, list(joints)] += np.float32(shift)
    raw[off:off + 4 * dout] = om.astype("<f4").tobytes()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(raw))
    return out_path


def units_from(cards: list[dict], prereg) -> list[dict]:
    from sim.cards import sample_card
    pools, sizes = prereg["seed_pools"], prereg["sizes"]
    seeds = list(range(pools["card_seeds"], pools["card_seeds"] + sizes["seeds_per_card"]))
    units = [{"key": c["id"], "card_id": c["id"], "name": c["name"], "split": c["split"], "card": c,
              "seeds": seeds, "tags": c.get("tags", [])} for c in cards]
    for split, dist in (("nominal", "nominal"), ("perturbed", "perturbed")):
        base, n = pools[f"iid_{dist}"], sizes[f"iid_{dist}"]
        # one fresh card per seed: unit seeds are the card seeds (paired across models)
        units.append({"key": f"iid_{dist}", "name": f"iid {dist} (n={n} fresh cards)", "split": split,
                      "card": None, "seeds": list(range(base, base + n)), "dist": dist})
    return units


def _job_iid(j):
    model, key, seed, dist = j
    from sim.cards import sample_card
    return _job((model, key, seed, sample_card(seed, dist)))


def run_all(models: dict, units, prereg, workers=None) -> dict:
    jobs = []
    for m in models:
        for u in units:
            for s in u["seeds"]:
                jobs.append(("iid", (m, u["key"], s, u["dist"])) if u.get("dist") else ("card", (m, u["key"], s, u["card"])))
    rows = pool_map(_dispatch, jobs, workers, _init, (models, prereg), chunksize=4)
    out: dict = {m: {} for m in models}
    for m, k, s, ok, reason, rej in rows:
        out[m].setdefault(k, {})[s] = (ok, reason, rej)
    return out


def _dispatch(j):
    kind, a = j
    return _job_iid(a) if kind == "iid" else _job(a)


def model_info(d: dict) -> dict:
    p = Path(d.get("lsw") or Path(d["dir"]) / "policy.lsw")
    return {"dir": rel(d["dir"]), "lsw": rel(p), "lsw_sha256": sha256_file(p)}


def build_ci_doc(res, units, models, a, b, prereg, prereg_sha, extra_pre=()) -> dict:
    cmp = compare(res, a, b, units)
    pre = preconditions(units, {a: models[a], b: models[b]}) + list(extra_pre)
    g = gate(cmp, pre)
    return {"schema": "lockstep/ci/v1", "env": "HOST", "baseline": a, "candidate": b,
            "models": {a: model_info(models[a]), b: model_info(models[b])},
            "preregistration_sha256": prereg_sha, **cmp, "gate": g}
