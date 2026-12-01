"""HELP-IQ stage [HOST]: train learned help heads, score every help detector under the corrected counterfactual
first-ask protocol (evalx.helpeval) on cal (selection) and test (report), export the selected head.

  python -m evalx.helpiq [--model ml/artifacts/v1] [--workers N] [--no-collect] [--n-boot N]

Steps (all pre-registered in evalx/preregistration.yaml `help_iq`):
  1. traces: build/evalx/helpdata/<m>_{train,cal,test}.pkl (evalx.helpdata; collected if missing)
  2. heads:  risk / askvalue (+ *_notime) trained on help_train ONLY -> ml/artifacts/<m>/help_heads/<name>.lsh
  3. first-ask counterfactual evaluation of all candidates at ask-rate budgets 0.1 / 0.25 / 0.5
  4. selection on detectors_CAL: highest net_rescue_per_ask at the headline budget among non-baseline detectors
     that the C runtime can compute (ensemble or a learned head); its threshold for the headline budget is written
     into ml/artifacts/<m>/help_head.lsh (+ calib.json "help_detector" block) - whatever the test numbers say.
Output: build/evalx/helpiq_<m>.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from evalx import helpdata, helpeval
from evalx.common import BUILD, REPO, load_prereg, rel, sha256_file, write_json

HEADS = {"risk": ("risk", True), "risk_notime": ("risk", False),
         "askvalue": ("askvalue", True), "askvalue_notime": ("askvalue", False)}
RUNTIME_OK = {"ensemble", "risk", "risk_notime", "askvalue", "askvalue_notime",   # computable by policy_main.c
              *helpeval.HYBRIDS}                                                   # head + .lsh deadline (LSHELP02)
COMPLEXITY = {"ensemble": 0, **{h: 2 for h in helpeval.HYBRIDS}}                    # ties -> simpler (heads = 1)


def train_heads(art_dir, prereg, train_eps):
    from ml.help_head import train
    from lspy import lockstep_c as lc
    p = lc.parse_lsw(open(Path(art_dir) / "policy.lsw", "rb").read())
    xm, xs = np.asarray(p["in_mean"], np.float32), np.asarray(p["in_std"], np.float32)
    hp = prereg["help_iq"]["head"]
    out = {}
    d = Path(art_dir) / "help_heads"
    d.mkdir(exist_ok=True)
    for name, (kind, ut) in HEADS.items():
        h = train(train_eps, kind, xm, xs, ut, tuple(hp["hidden"]), hp["epochs"], hp["lr"], hp["weight_decay"],
                  hp["seed"])
        h.save(d / f"{name}.lsh")
        out[name] = h
    return out


def run(art_dir, prereg, workers=None, n_boot=None, collect=True):
    art_dir = Path(art_dir)
    t0 = time.time()
    eps = {}
    for split in ("train", "cal", "test"):
        p = helpdata.path_for(art_dir, split)
        if not p.exists():
            if not collect:
                raise SystemExit(f"missing {p}")
            e = helpdata.collect(art_dir, prereg, split, workers)
            p.parent.mkdir(parents=True, exist_ok=True)
            import pickle
            p.write_bytes(pickle.dumps(e))
        eps[split] = helpdata.load(art_dir, split)
    heads = train_heads(art_dir, prereg, eps["train"])
    window = prereg["detectors"]["window"]
    for split in ("cal", "test"):
        helpeval.attach_scores(eps[split], art_dir, heads, window)
    dets = prereg["help_iq"]["candidates"] + prereg.get("help_iq_hybrid", {}).get("candidates", [])
    res = helpeval.evaluate(art_dir, prereg, eps["cal"], eps["test"], dets, BUILD, workers, n_boot)
    hb = str(prereg["help_iq"]["first_ask"]["headline_budget"])
    cal_rows = {r["name"]: r for r in res["by_split"]["cal"]["by_budget"][hb]}
    cands = sorted((d for d in dets if d in RUNTIME_OK and cal_rows[d]["net_rescue_per_ask"] is not None),
                   key=lambda d: (-cal_rows[d]["net_rescue_per_ask"], COMPLEXITY.get(d, 1)))
    sel = cands[0]
    res["selection"] = {"rule": prereg["help_iq"]["selection"], "split": "cal", "budget": float(hb),
                        "ranking_cal": [(d, cal_rows[d]["net_rescue_per_ask"]) for d in cands], "selected": sel}
    # training-set summary
    tr = eps["train"]
    res["train"] = {"episodes": len(tr), "failures": int(sum(not e["success"] for e in tr)),
                    "label_positive_ticks": {k: float(np.mean(np.concatenate(
                        [helpdata.label_recoverable(e) if k == "askvalue" else
                         np.full(len(e["TICK"]), 0.0 if e["success"] else 1.0) for e in tr]))) for k in ("risk", "askvalue")}}
    res["heads"] = {n: {"file": rel(art_dir / "help_heads" / f"{n}.lsh"),
                        "sha256": sha256_file(art_dir / "help_heads" / f"{n}.lsh"), "dims": h.dims,
                        "use_time": h.use_time} for n, h in heads.items()}
    hyb = [d for d in dets if d in helpeval.HYBRIDS]
    if hyb:
        best_plain = next(d for d in cands if d not in helpeval.HYBRIDS)
        res["selection"]["hybrid_question"] = {
            "question": "does a hybrid (deadline OR head) beat every non-hybrid runtime candidate on cal at the "
                        "headline budget? (pre-registered: help_iq_hybrid)",
            "best_non_hybrid_cal": [best_plain, cal_rows[best_plain]["net_rescue_per_ask"]],
            "hybrids_cal": {d: cal_rows[d]["net_rescue_per_ask"] for d in hyb},
            "hybrid_selected": sel in helpeval.HYBRIDS}
    if sel in heads or sel in helpeval.HYBRIDS:
        if sel in helpeval.HYBRIDS:
            D, thr = res["params"][hb][sel]
            h = heads[helpeval.HYBRIDS[sel]]
            h.deadline = -1.0 if D is None else float(D)
            thr = float(thr)
        else:
            thr = float(res["params"][hb][sel])
            h = heads[sel]
        h.threshold = thr
        out = h.save(art_dir / "help_head.lsh")
        res["exported"] = {"detector": sel, "file": rel(out), "sha256": sha256_file(out), "threshold": thr,
                           "deadline_ticks": h.deadline if h.deadline >= 0 else None,
                           "format": "LSHELP02" if h.deadline >= 0 else "LSHELP01", "budget_ask_rate": float(hb)}
        cp = art_dir / "calib.json"
        cal = json.loads(cp.read_text())
        cal["help_detector"] = {"name": sel, "file": "help_head.lsh", "sha256": res["exported"]["sha256"],
                                "threshold_logit": thr, "budget_first_ask_rate": float(hb),
                                "deadline_ticks": res["exported"]["deadline_ticks"],
                                "source": "evalx.helpiq (HELP-IQ), selected on detectors_cal"}
        cp.write_text(json.dumps(cal, indent=1) + "\n")
    else:
        res["exported"] = None
    res.update({"schema": "lockstep/helpiq/v1", "env": "HOST", "model": rel(art_dir),
                "definitions": helpeval.__doc__, "seconds": time.time() - t0})
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="ml/artifacts/v1")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--n-boot", type=int, default=None)
    ap.add_argument("--no-collect", action="store_true")
    a = ap.parse_args(argv)
    pr = load_prereg()
    r = run(REPO / a.model, pr, a.workers, a.n_boot, not a.no_collect)
    from evalx.run import prereg_sha
    r["preregistration_sha256"] = prereg_sha()
    out = BUILD / f"helpiq_{Path(a.model).name}.json"
    write_json(out, r)
    hb = str(pr["help_iq"]["first_ask"]["headline_budget"])
    for split in ("cal", "test"):
        print(f"== {split} (budget {hb})")
        for row in r["by_split"][split]["by_budget"][hb]:
            print(f"  {row['name']:16s} ask {row['ask_rate']:.3f} succ {row['success_rate']:.3f} "
                  f"d {row['delta_success_vs_never']:+.3f} useful {row['useful_ask_precision'] or 0:.3f} "
                  f"net/ask {row['net_rescue_per_ask'] or 0:+.3f} resc {row['rescues']} harm {row['harms']}")
    print("selected:", r["selection"]["selected"], "->", out)


if __name__ == "__main__":
    main()
