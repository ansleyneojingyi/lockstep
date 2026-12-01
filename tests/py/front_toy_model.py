"""TEST DOUBLE (tests only): a tiny MuJoCo arm + free cube used to exercise render/ before the
real SO-101 plant and incidents exist. Poses are produced by actually simulating this toy model
(never hand-written), but the model is NOT the Lockstep plant and its outputs are not results."""
from __future__ import annotations

import json
from pathlib import Path

import mujoco
import numpy as np

TOY_XML = """
<mujoco model="front_toy_arm">
  <option timestep="0.002"/>
  <asset>
    <texture type="skybox" builtin="gradient" rgb1=".3 .5 .7" rgb2="0 0 0" width="64" height="384"/>
    <texture name="grid" type="2d" builtin="checker" rgb1=".2 .3 .4" rgb2=".1 .2 .3" width="64" height="64" mark="edge" markrgb=".8 .8 .8"/>
    <material name="grid" texture="grid" texrepeat="8 8" texuniform="true"/>
  </asset>
  <worldbody>
    <light pos="0 0 2" dir="0 0 -1" directional="true"/>
    <geom name="floor" type="plane" size="0 0 0.05" material="grid"/>
    <body name="base" pos="0 0 0.02">
      <geom type="cylinder" size="0.04 0.02" rgba="1 .82 .12 1"/>
      <body name="link1" pos="0 0 0.02">
        <joint name="j1" type="hinge" axis="0 0 1" damping="0.5"/>
        <geom type="capsule" fromto="0 0 0 0 0 0.12" size="0.018" rgba="1 .82 .12 1"/>
        <body name="link2" pos="0 0 0.12">
          <joint name="j2" type="hinge" axis="0 1 0" damping="0.5"/>
          <geom type="capsule" fromto="0 0 0 0.14 0 0" size="0.015" rgba="1 .82 .12 1"/>
          <body name="gripper" pos="0.14 0 0">
            <joint name="j3" type="hinge" axis="0 1 0" damping="0.3"/>
            <geom type="box" size="0.02 0.02 0.01" pos="0.02 0 0" rgba=".1 .1 .1 1"/>
            <site name="gripperframe" pos="0.04 0 0"/>
          </body>
        </body>
      </body>
    </body>
    <body name="cube" pos="0.18 0.05 0.02">
      <freejoint/>
      <geom type="box" size="0.02 0.02 0.02" rgba="0 1 0 1"/>
    </body>
  </worldbody>
  <actuator>
    <position joint="j1" kp="8"/><position joint="j2" kp="8"/><position joint="j3" kp="3"/>
  </actuator>
</mujoco>
"""

BODIES = ["base", "link1", "link2", "gripper", "cube"]


def simulate(goal_fn, frames: int = 60, substeps: int = 25) -> np.ndarray:
    m = mujoco.MjModel.from_xml_string(TOY_XML)
    d = mujoco.MjData(m)
    ids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, b) for b in BODIES]
    out = np.zeros((frames, len(BODIES), 7))
    for f in range(frames):
        d.ctrl[:] = goal_fn(f)
        for _ in range(substeps):
            mujoco.mj_step(m, d)
        out[f, :, :3] = d.xpos[ids]
        out[f, :, 3:] = d.xquat[ids]
    return out


def write_toy_incident(root: Path, inc_id: str = "toy-0001", frames: int = 60, fork: int = 20) -> Path:
    """Simulates a 'real' and a 'ghost' rollout of the toy arm and writes them in §9 layout."""
    real = simulate(lambda f: [0.8 * min(f, 40) / 40, -0.6, 0.4], frames)
    ghost_full = simulate(lambda f: [0.8 * min(f, 40) / 40, -0.6, 0.4] if f < fork else [-0.6, 0.5, -0.8], frames)
    inc = root / "incidents" / inc_id
    inc.mkdir(parents=True, exist_ok=True)
    (root / "bodies.json").write_text(json.dumps(BODIES))
    real.astype("<f4").tofile(inc / "real.f32")
    ghost_full[fork:].astype("<f4").tofile(inc / "ghost.f32")   # ghost begins at the fork tick
    events = [{"tick": 12, "type": "HELP", "detail": {}}, {"tick": 18, "type": "TAKEOVER", "detail": {}},
              {"tick": fork, "type": "FORK", "detail": {}}, {"tick": 45, "type": "RESUME", "detail": {}}]
    (inc / "events.json").write_text(json.dumps(events))
    (inc / "verdict.json").write_text(json.dumps({"verdict": "JUSTIFIED", "reason": "TEST FIXTURE (toy model)"}))
    (inc / "card.json").write_text(json.dumps({"name": "TEST FIXTURE toy arm"}))
    return inc
