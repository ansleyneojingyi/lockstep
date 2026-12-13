"""Synthetic scenario-card generator for the sim's own distributions (CONTRACTS §7 shape).

`nominal`  : randomised cube pose/yaw/size/mass/friction and target (inside So101Env.reset), no events.
`perturbed`: nominal + 1..3 random events drawn from {push on cube, push on gripper, mid-episode friction
             drop, cube nudge, tracker dropout, tracker latency}. Event ticks are spread over the episode
             so some hit the approach, some the grasp and some the transport.
All draws come from an explicit seed. EVAL owns `cards/` and the JSON schema; this only builds dicts.
"""
from __future__ import annotations

import numpy as np

SCHEMA = "lockstep/scenario-card/v1"


def nominal_card(seed: int) -> dict:
    return {"schema": SCHEMA, "name": f"nominal-{seed}", "tags": ["synthetic"], "split": "nominal",
            "provenance": {"source": "synthetic"}, "sim": {"seed": int(seed)},
            "perturbations": [], "faults": []}


def perturbed_card(seed: int) -> dict:
    rng = np.random.Generator(np.random.PCG64([int(seed), 0x5EED]))
    card = nominal_card(seed)
    card["name"] = f"perturbed-{seed}"
    card["split"] = "perturbed"
    kinds = ["push_cube", "push_gripper", "friction_drop", "cube_nudge", "tracker_dropout", "tracker_latency"]
    n_ev = int(rng.integers(1, 4))
    for kind in rng.choice(kinds, size=n_ev, replace=False):
        tick = int(rng.integers(5, 120))
        ang = rng.uniform(0, 2 * np.pi)
        if kind == "push_cube":
            mag = rng.uniform(0.3, 1.0)
            card["perturbations"].append({"tick": tick, "kind": "push", "target": "cube",
                                          "force": [float(mag * np.cos(ang)), float(mag * np.sin(ang)), 0.0],
                                          "duration_ticks": int(rng.integers(2, 5))})
        elif kind == "push_gripper":
            mag = rng.uniform(1.0, 3.0)
            card["perturbations"].append({"tick": tick, "kind": "push", "target": "gripper",
                                          "force": [float(mag * np.cos(ang)), float(mag * np.sin(ang)),
                                                    float(rng.uniform(-1.0, 1.0))],
                                          "duration_ticks": int(rng.integers(2, 6))})
        elif kind == "friction_drop":
            card["perturbations"].append({"tick": tick, "kind": "friction_drop",
                                          "scale": float(rng.uniform(0.3, 0.6)),
                                          "duration_ticks": int(rng.integers(20, 60))})
        elif kind == "cube_nudge":
            sp = rng.uniform(0.1, 0.3)
            card["perturbations"].append({"tick": tick, "kind": "cube_nudge",
                                          "velocity": [float(sp * np.cos(ang)), float(sp * np.sin(ang)), 0.0]})
        elif kind == "tracker_dropout":
            card["faults"].append({"tick": tick, "kind": "tracker_dropout", "ticks": int(rng.integers(3, 12))})
        elif kind == "tracker_latency":
            card["faults"].append({"tick": tick, "kind": "tracker_latency", "k": int(rng.integers(1, 4)),
                                   "ticks": int(rng.integers(10, 40))})
    card["perturbations"].sort(key=lambda e: e["tick"])
    card["faults"].sort(key=lambda e: e["tick"])
    return card


def sample_card(seed: int, dist: str = "nominal") -> dict:
    if dist == "nominal":
        return nominal_card(seed)
    if dist == "perturbed":
        return perturbed_card(seed)
    raise ValueError(dist)
