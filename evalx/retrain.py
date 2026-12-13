"""Retrain loop glue [HOST]: EVAL-verdict-keyed interventions -> ML's HG-DAgger/Sirius retrain.

Inputs written by evalx.incidents (pool "seen"): build/evalx/incidents/seen/<seed>/trace.npz in the ml.rollout
trace format, plus `verdicts.json` = [{"seed", "tick", "verdict"}] (EVAL's ghost-fork verdicts). Those two
are exactly what `python -m ml.retrain --episodes DIR --verdicts FILE` consumes; `retrain_v2` runs ML's CLI
(integrator decision on ML-1) so v2 / v2_control in ml/artifacts are regenerated from EVAL's verdicts. The control is data-matched: v1's demos + fresh oracle demos of
the same (perturbed) distribution with as many oracle-labelled ticks as there are correction ticks.
"""
from __future__ import annotations

import glob
import json
import shutil
from pathlib import Path

import numpy as np

from evalx.common import BUILD, REPO, rel, write_json


def export_dataset(eps: list[dict], out_dir=BUILD / "interventions", inc_root=BUILD / "incidents") -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.npz"):
        f.unlink()
    rows = []
    for e in eps:
        src = Path(inc_root) / e["pool"] / str(e["seed"]) / "trace.npz"
        if src.exists():
            shutil.copyfile(src, out_dir / f"perturbed_{e['seed']}.npz")
        rows += [{"seed": e["seed"], "dist": e["dist"], "tick": a["tick"], "verdict": a["verdict"]} for a in e["asks"]]
    write_json(out_dir / "verdicts.json", rows)
    return {"dir": rel(out_dir), "n_episodes": len(list(out_dir.glob("*.npz"))), "n_asks": len(rows),
            "verdicts": {v: sum(r["verdict"] == v for r in rows) for v in
                         ("JUSTIFIED", "UNNECESSARY", "TOO_LATE", "AMBIGUOUS")},
            "ml_retrain_cmd": f"python -m ml.retrain --base ml/artifacts/v1 --episodes {rel(out_dir)} "
                              f"--verdicts {rel(out_dir / 'verdicts.json')} --name v2 --control v2_control"}


def retrain_v2(data_dir=BUILD / "interventions", name="v2", control="v2_control", workers=None) -> dict:
    """Integrator decision (ML-1): regenerate ml/artifacts/{v2,v2_control} with ML's own CLI from EVAL's
    official verdicts. Returns the command and the new .lsw hashes."""
    import subprocess
    import sys
    from evalx.common import sha256_file
    data_dir = Path(data_dir)
    cmd = [sys.executable, "-m", "ml.retrain", "--base", "ml/artifacts/v1", "--episodes", rel(data_dir),
           "--verdicts", rel(data_dir / "verdicts.json"), "--name", name, "--control", control]
    if workers:
        cmd += ["--workers", str(workers)]
    env = dict(__import__("os").environ, PYTHONPATH=str(REPO))
    r = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
    (BUILD / "retrain_stdout.log").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"ml.retrain failed ({r.returncode}); see build/evalx/retrain_stdout.log")
    from evalx.common import eval_owned_artifact_jsons, scrub_abs_paths
    scrub_abs_paths(eval_owned_artifact_jsons())      # repo-relative paths only (public repo)
    art = REPO / "ml" / "artifacts"
    tl = json.loads((art / name / "train_log.json").read_text())
    return {"cmd": " ".join(["python"] + cmd[1:]), "v2_lsw_sha256": sha256_file(art / name / "policy.lsw"),
            "control_lsw_sha256": sha256_file(art / control / "policy.lsw"),
            "intervention_stats": tl.get("data", {}).get("intervention_stats")}
