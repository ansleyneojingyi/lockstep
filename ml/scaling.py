"""Data-scaling curve: train the ensemble on the first N oracle demos for N in {25,50,100,200,400} and measure
closed-loop success on VALIDATION seeds (SEED_VAL..) for nominal and perturbed, with 95% Wilson CIs.
This is the evidence used to choose v1's operating point (docs/research/ML.md §4); final v1 numbers are
measured separately on the disjoint EVAL seeds.

CLI: python -m ml.scaling --sizes 25,50,100,200,400 --n-eval 200
Writes ml/artifacts/scaling/scaling.json and scaling.png; models under ml/artifacts/scaling/n<N>/.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from ml.common import ARTIFACTS, SEED_VAL, cmdline, env_info, write_json
from ml.rollout import RolloutConfig, evaluate
from ml.train import V1_DATA, TrainConfig, ensure_v1_data, load_for_training, train


def plot(res: dict, path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 4))
    for dist, c in (("nominal", "#2b6cb0"), ("perturbed", "#c05621")):
        xs = [r["n_demos"] for r in res["rows"]]
        ys = [r[dist]["rate"] for r in res["rows"]]
        lo = [r[dist]["rate"] - r[dist]["wilson95"][0] for r in res["rows"]]
        hi = [r[dist]["wilson95"][1] - r[dist]["rate"] for r in res["rows"]]
        ax.errorbar(xs, ys, yerr=[lo, hi], marker="o", capsize=3, label=dist, color=c)
    ax.set_xscale("log", base=2)
    ax.set_xlabel("oracle demos (nominal, DART sigma=0.01)")
    ax.set_ylabel("closed-loop success (val seeds)")
    ax.set_ylim(0, 1.02)
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_title(f"[HOST] data scaling, n={res['n_eval']} per point, 95% Wilson")
    fig.tight_layout()
    fig.savefig(path, dpi=120)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", default="25,50,100,200,400")
    ap.add_argument("--n-eval", type=int, default=200)
    ap.add_argument("--steps", type=int, default=TrainConfig.steps)
    ap.add_argument("--data", default=str(V1_DATA))
    ap.add_argument("--out", default=str(ARTIFACTS / "scaling"))
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)
    ensure_v1_data()
    out = Path(a.out)
    rows = []
    t0 = time.time()
    for n in [int(s) for s in a.sizes.split(",")]:
        data, info = load_for_training(a.data, n)
        tr = train(data, TrainConfig(steps=a.steps), out / f"n{n}", info, verbose=False)
        row = {"n_demos": n, "n_samples": tr["n_samples"], "lsw_sha256": tr["lsw"]["sha256"],
               "oob_loss_final": tr["oob_loss_final"]}
        for dist in ("nominal", "perturbed"):
            ev = evaluate(out / f"n{n}" / "policy.lsw", dist, a.n_eval, SEED_VAL, RolloutConfig(record=True),
                          a.workers)
            row[dist] = ev["success"]
            row[dist + "_failure_reasons"] = ev["failure_reasons"]
        rows.append(row)
        print(n, row["nominal"], row["perturbed"], flush=True)
        res = {"env": "HOST", "seed_val0": SEED_VAL, "n_eval": a.n_eval, "steps": a.steps, "rows": rows,
               "cmd": cmdline(), "wall_s": round(time.time() - t0, 1), **env_info()}
        write_json(out / "scaling.json", res)
    plot(res, out / "scaling.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
