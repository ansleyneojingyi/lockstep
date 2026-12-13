"""Pick-and-place scene built programmatically (MjSpec) on top of Menagerie robotstudio_so101/so101.xml.

Adds: a table (top surface at z=0, the arm base stands on it), a free cube, a mocap target marker
(non-colliding disc showing the target region), an overview camera and lights. Simulation timestep is
forced to 0.002 s (CONTRACTS §1: 25 substeps per 20 Hz control tick). Each position actuator is put in
its own actuator group i so a servo's torque can be disabled individually via `m.opt.disableactuator`.

Usage: PYTHONPATH=. .venv/bin/python -m sim.scene --xml out.xml   (dump the compiled scene as MJCF)
"""
from __future__ import annotations

import argparse
from functools import lru_cache

import mujoco
import numpy as np

from sim.fetch_assets import MODEL_DIR, assets_present, fetch

TIMESTEP = 0.002
N_SUBSTEPS = 25
DT_CTRL = TIMESTEP * N_SUBSTEPS  # 0.05 s

JOINT_NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
TABLE_HALF = (0.40, 0.45, 0.02)
TABLE_POS = (0.20, 0.0, -0.02)  # top surface at z = 0
TARGET_RADIUS = 0.035
CUBE_DEFAULT_HALF = 0.015
CUBE_DEFAULT_MASS = 0.05
CUBE_FRICTION = (1.0, 0.005, 0.0001)
# Stable body list for rendering / world_poses (CONTRACTS §9). Order is part of the contract.
RENDER_BODIES = (
    "base", "shoulder", "upper_arm", "lower_arm", "wrist", "gripper", "camera_mount",
    "moving_jaw_so101_v1", "cube", "target",
)


def build_spec() -> mujoco.MjSpec:
    if not assets_present():
        fetch()
    spec = mujoco.MjSpec.from_file(str(MODEL_DIR / "so101.xml"))
    spec.meshdir = str(MODEL_DIR / "assets")
    spec.option.timestep = TIMESTEP
    for i, act in enumerate(spec.actuators):
        act.group = i

    spec.visual.headlight.diffuse = [0.6, 0.6, 0.6]
    spec.visual.headlight.ambient = [0.3, 0.3, 0.3]
    wb = spec.worldbody
    wb.add_light(name="key", pos=[0.3, -0.3, 1.2], dir=[-0.2, 0.2, -1.0], diffuse=[0.6, 0.6, 0.6])
    wb.add_geom(name="floor", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[2, 2, 0.05], pos=[0, 0, -0.75],
                rgba=[0.25, 0.3, 0.35, 1], contype=0, conaffinity=0)
    wb.add_geom(name="table", type=mujoco.mjtGeom.mjGEOM_BOX, size=list(TABLE_HALF), pos=list(TABLE_POS),
                rgba=[0.55, 0.42, 0.30, 1], friction=[1.0, 0.005, 0.0001])
    wb.add_camera(name="overview", pos=[0.75, -0.55, 0.55], xyaxes=[0.6, 0.8, 0, -0.35, 0.26, 0.9])

    cube = wb.add_body(name="cube", pos=[0.2, 0.0, CUBE_DEFAULT_HALF])
    cube.add_freejoint(name="cube_free")
    cube.add_geom(name="cube_geom", type=mujoco.mjtGeom.mjGEOM_BOX, size=[CUBE_DEFAULT_HALF] * 3,
                  mass=CUBE_DEFAULT_MASS, rgba=[0.85, 0.15, 0.12, 1], friction=list(CUBE_FRICTION),
                  condim=4)

    target = wb.add_body(name="target", mocap=True, pos=[0.2, -0.15, 0.0])
    target.add_geom(name="target_geom", type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[TARGET_RADIUS, 0.0008, 0],
                    pos=[0, 0, 0.0008], rgba=[0.1, 0.8, 0.3, 0.6], contype=0, conaffinity=0)
    # TCP site: centre of the grasp region between the jaws (gripper body frame), used by the oracle.
    grip = spec.body("gripper")
    grip.add_site(name="tcp", pos=[0.0, 0.0, -0.085], size=[0.004, 0, 0], rgba=[0, 0.6, 1, 1], group=3)
    return spec


@lru_cache(maxsize=1)
def scene_xml() -> str:
    return build_spec().to_xml()


def load_model() -> mujoco.MjModel:
    spec = build_spec()
    m = spec.compile()
    assert abs(m.opt.timestep - TIMESTEP) < 1e-12
    return m


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", default=None)
    a = ap.parse_args()
    m = load_model()
    print(f"nq={m.nq} nv={m.nv} nu={m.nu} nbody={m.nbody} timestep={m.opt.timestep}")
    for i in range(m.nu):
        print(m.actuator(i).name, "kp", m.actuator_gainprm[i, 0], "kv", -m.actuator_biasprm[i, 2],
              "forcerange", m.actuator_forcerange[i], "group", m.actuator_group[i])
    if a.xml:
        with open(a.xml, "w") as f:
            f.write(scene_xml())
        print("wrote", a.xml)
    _ = np  # keep import for downstream users


if __name__ == "__main__":
    main()
