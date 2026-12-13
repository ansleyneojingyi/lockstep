"""TEST FIXTURE (tests only) — builds a complete evidence/-shaped directory for the web smoke test
and for design review screenshots, before EVAL has produced real evidence.

* Poses are REAL simulation output of the Lockstep plant (sim.env.So101Env + sim.oracle.Oracle):
  "real" = the scripted oracle carries on after the fork tick; "ghost" = restored from the same
  snapshot, the arm simply holds its joint targets. That is NOT the product's ghost semantics
  (which need the learned policy), so every label says TEST FIXTURE.
* HELP/TAKEOVER events, the verdict, and all CI / detector / fault / summary numbers are invented
  test doubles. The site shows a "Test fixture data" banner on every page when built from this.

Usage:  PYTHONPATH=. .venv/bin/python tests/py/front_fixture_evidence.py build/front_fixture
        -> build/front_fixture/evidence/...   (then web/build.sh --fixture-evidence build/front_fixture/evidence)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


def build(out: Path, seed: int = 3, fork_tick: int = 34, ticks: int = 150) -> Path:
    from sim.env import So101Env
    from sim.oracle import Oracle
    from sim.recorder import write_bodies_json

    ev = out / "evidence"
    inc = ev / "incidents" / "fixture-0001"
    inc.mkdir(parents=True, exist_ok=True)
    write_bodies_json(ev / "bodies.json")

    env = So101Env(seed=seed)
    orc = Oracle(env)
    obs = env.reset(seed=seed)
    orc.reset()
    real = [env.world_poses()]
    snap = None
    for t in range(ticks):
        if t == fork_tick:
            snap = (env.snapshot(), orc.state(), np.array(obs["q"], dtype=float))
        obs = env.step(orc.act(obs))
        real.append(env.world_poses())
    env.restore(snap[0])
    hold_q = snap[2]
    ghost = [env.world_poses()]
    for _ in range(fork_tick, ticks):
        env.step(hold_q)
        ghost.append(env.world_poses())
    np.asarray(real, "<f4").tofile(inc / "real.f32")
    np.asarray(ghost, "<f4").tofile(inc / "ghost.f32")
    events = [
        {"tick": fork_tick - 6, "type": "HELP", "detail": {"fixture": True}},
        {"tick": fork_tick, "type": "TAKEOVER", "detail": {"fixture": True}},
        {"tick": fork_tick, "type": "FORK", "detail": {"fixture": True}},
        {"tick": ticks - 20, "type": "RESUME", "detail": {"fixture": True}},
    ]
    (inc / "events.json").write_text(json.dumps(events, indent=1))
    (inc / "verdict.json").write_text(json.dumps({"verdict": "JUSTIFIED", "reason": "TEST FIXTURE: ghost is a hold, not the policy", "fixture": True}, indent=1))
    (inc / "card.json").write_text(json.dumps({"name": "TEST FIXTURE: oracle vs hold", "split": "fixture",
                                               "tags": ["fixture"], "sim": {"seed": seed}}, indent=1))

    # ---- invented test doubles for the board pages (never shown without the fixture banner) ----
    rng = np.random.default_rng(0)
    cards = []
    for i, verdict in enumerate(["fixed", "fixed", "regressed", "unchanged", "still_failing", "fixed"]):
        n = 16
        s1 = rng.random(n) < (0.2 if verdict in ("fixed", "still_failing") else 0.7)
        s2 = rng.random(n) < (0.85 if verdict == "fixed" else 0.3 if verdict == "regressed" else 0.2 if verdict == "still_failing" else 0.7)
        cards.append({"card_id": f"fixture-card-{i}", "name": f"TEST FIXTURE card {i + 1}", "split": "fixture",
                      "v1": {"k": int(s1.sum()), "n": n}, "v2": {"k": int(s2.sum()), "n": n}, "verdict": verdict,
                      "seeds": [{"seed": j, "v1": bool(a), "v2": bool(b)} for j, (a, b) in enumerate(zip(s1, s2))]})
    (ev / "ci").mkdir(exist_ok=True)
    (ev / "ci" / "v1_vs_v2.json").write_text(json.dumps({"fixture": True, "env": "HOST", "cards": cards,
                                                          "gate": {"verdict": "FAIL", "reason": "TEST FIXTURE"}}, indent=1))
    (ev / "detectors.json").write_text(json.dumps({"fixture": True, "env": "HOST", "detectors": [
        {"name": "fixture ensemble variance", "precision_at_budget": 0.61, "recall": 0.55, "lead_ticks": 9, "auroc": 0.8},
        {"name": "fixture random asking", "precision_at_budget": 0.2, "recall": 0.2, "lead_ticks": 0, "auroc": 0.5},
        {"name": "fixture fixed clock", "precision_at_budget": 0.24, "recall": 0.22, "lead_ticks": 2, "auroc": 0.52}]}, indent=1))
    (ev / "faults").mkdir(exist_ok=True)
    (ev / "faults" / "fault_matrix.json").write_text(json.dumps({"fixture": True, "rows": [
        {"fault": "fixture policy kill", "n_pass": 20, "n": 20, "expected": "POLICY_DEATH", "observed": ["POLICY_DEATH"], "env": "HOST"},
        {"fault": "fixture stale epoch", "n_pass": 19, "n": 20, "expected": "STALE_EPOCH", "observed": ["STALE_EPOCH", "LEASE_EXPIRED"], "env": "HOST"}]}, indent=1))
    (ev / "summary.json").write_text(json.dumps({"fixture": True, "headline": [
        {"id": "fx1", "label": "TEST FIXTURE precision lift over random asking", "value": 3.1, "unit": "x", "env": "HOST"},
        {"id": "fx2", "label": "TEST FIXTURE held-out incidents fixed v1 to v2", "value": "3/6", "env": "HOST"},
        {"id": "fx3", "label": "TEST FIXTURE unsafe bus writes across hostile ticks", "value": 0, "env": "HOST"}]}, indent=1))
    return ev


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build" / "front_fixture")
    ev = build(out)
    print(f"[front-fixture] wrote TEST FIXTURE evidence to {ev}")
