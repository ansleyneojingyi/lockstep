"""Paired comparison of models on the same EVAL seeds (reads <model>/metrics.json written by ml.report).

For each distribution: success k/n with Wilson CI per model, and for each pair (base vs other) the discordant
counts b (base fail, other success) and c (base success, other fail) with the exact two-sided McNemar p-value.
CLI: python -m ml.compare --base v1 --others v2,v2_control,v2_hgdagger_only -> ml/artifacts/compare_<base>.json
"""
from __future__ import annotations

import argparse
import json
from math import comb

from ml.common import ARTIFACTS, cmdline, rate_obj, write_json


def mcnemar_exact(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="v1")
    ap.add_argument("--others", default="v2,v2_control")
    a = ap.parse_args(argv)
    names = [a.base] + [o for o in a.others.split(",") if o]
    ms = {n: json.loads((ARTIFACTS / n / "metrics.json").read_text()) for n in names}
    out = {"env": "HOST", "base": a.base, "dists": {}, "cmd": cmdline()}
    for dist in ("nominal", "perturbed"):
        per = {n: {r["seed"]: r["success"] for r in ms[n]["eval"][dist]["per_episode"]} for n in names}
        seeds = sorted(set.intersection(*[set(p) for p in per.values()]))
        d = {"n_common_seeds": len(seeds), "models": {}, "pairs": {}}
        for n in names:
            d["models"][n] = {**rate_obj(sum(per[n][s] for s in seeds), len(seeds)),
                              "lsw_sha256": ms[n]["lsw_sha256"]}
        for n in names[1:]:
            b = sum((not per[a.base][s]) and per[n][s] for s in seeds)
            c = sum(per[a.base][s] and (not per[n][s]) for s in seeds)
            d["pairs"][f"{a.base}_vs_{n}"] = {"b": b, "c": c, "p_exact": mcnemar_exact(b, c)}
        out["dists"][dist] = d
        print(dist, {n: f"{v['k']}/{v['n']}" for n, v in d["models"].items()}, d["pairs"])
    write_json(ARTIFACTS / f"compare_{a.base}.json", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
