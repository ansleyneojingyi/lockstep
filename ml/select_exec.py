"""Choose the execution mode (temporal-ensembling weight m, or latest-chunk-only) on VALIDATION seeds and write
ml/artifacts/<model>/rollout.json (used by calibrate/report/retrain). ACT's w_i = exp(-m*i), i=0 oldest:
m>0 favours older predictions (smoother), m<0 favours the newest (more reactive).

CLI: python -m ml.select_exec --model ml/artifacts/v1 --n 200
"""
from __future__ import annotations

import argparse
from pathlib import Path

from ml.common import ARTIFACTS, SEED_VAL, cmdline, env_info, write_json
from ml.rollout import RolloutConfig, evaluate

CANDIDATES = [("te", 0.01), ("te", 0.1), ("te", 0.5), ("te", -0.5), ("latest", 0.0)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=str(ARTIFACTS / "v1"))
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)
    md = Path(a.model)
    rows = []
    for mode, m in CANDIDATES:
        row = {"te_mode": mode, "te_m": m}
        for dist in ("nominal", "perturbed"):
            ev = evaluate(md / "policy.lsw", dist, a.n, SEED_VAL, RolloutConfig(te_m=m, te_mode=mode), a.workers)
            row[dist] = ev["success"]
        row["k_total"] = row["nominal"]["k"] + row["perturbed"]["k"]
        rows.append(row)
        print(mode, m, row["nominal"]["rate"], row["perturbed"]["rate"], flush=True)
    best = max(rows, key=lambda r: (r["k_total"], -abs(r["te_m"] - 0.01)))
    out = {"te_mode": best["te_mode"], "te_m": best["te_m"], "selected_on": f"val seeds {SEED_VAL}.. n={a.n} per dist",
           "rule": "max total successes (nominal+perturbed); ties -> closest to ACT default m=0.01",
           "candidates": rows, "cmd": cmdline(), **env_info()}
    write_json(md / "rollout.json", out)
    print("selected", best["te_mode"], best["te_m"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
