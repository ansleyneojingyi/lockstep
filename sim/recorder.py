"""Per-tick world-pose recording (CONTRACTS §9) and the evidence/bodies.json body-list helper.

File format (`real.f32` / `ghost.f32`): raw little-endian float32, shape [frames, n_bodies, 7],
row = (x, y, z, qw, qx, qy, qz) in the world frame, one frame per 20 Hz control tick (frame 0 = state
when recording started / at reset). No header: frames = filesize / (n_bodies * 7 * 4).
The body order is RENDER_BODIES (sim/scene.py) and is described by evidence/bodies.json.

Usage: PYTHONPATH=. .venv/bin/python -m sim.recorder --bodies evidence/bodies.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

BODIES_SCHEMA = "lockstep/bodies/v1"


class PoseRecorder:
    def __init__(self, path: str | os.PathLike, n_bodies: int):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.n_bodies = int(n_bodies)
        self._f = open(self.path, "wb")
        self.frames = 0

    def write(self, poses: np.ndarray) -> None:
        a = np.asarray(poses, dtype="<f4")
        if a.shape != (self.n_bodies, 7):
            raise ValueError(f"pose frame shape {a.shape} != ({self.n_bodies}, 7)")
        self._f.write(a.tobytes(order="C"))
        self.frames += 1

    def close(self) -> dict:
        self._f.flush()
        self._f.close()
        return {"path": str(self.path), "frames": self.frames, "n_bodies": self.n_bodies}


def load_poses(path: str | os.PathLike, n_bodies: int) -> np.ndarray:
    a = np.fromfile(path, dtype="<f4")
    if a.size % (n_bodies * 7):
        raise ValueError(f"{path}: size {a.size} not a multiple of n_bodies*7")
    return a.reshape(-1, n_bodies, 7)


def bodies_description(model=None) -> dict:
    """Stable body list + per-body visual geoms (local frame) so a renderer can rebuild the scene."""
    import mujoco

    from sim.scene import DT_CTRL, RENDER_BODIES, load_model

    m = model if model is not None else load_model()
    gtypes = {int(v): k.replace("mjGEOM_", "").lower() for k, v in mujoco.mjtGeom.__members__.items()}
    out = []
    for idx, name in enumerate(RENDER_BODIES):
        b = m.body(name).id
        geoms = []
        for g in range(m.ngeom):
            if m.geom_bodyid[g] != b:
                continue
            visual = m.geom_contype[g] == 0 and m.geom_conaffinity[g] == 0
            if not visual and name not in ("cube",):
                continue  # renderer only needs visual geoms (+ the cube, whose geom is also visual)
            ent = {"name": m.geom(g).name or None, "type": gtypes.get(int(m.geom_type[g]), "?"),
                   "size": [float(x) for x in m.geom_size[g]],
                   "pos": [float(x) for x in m.geom_pos[g]], "quat": [float(x) for x in m.geom_quat[g]],
                   "rgba": [float(x) for x in (m.mat_rgba[m.geom_matid[g]] if m.geom_matid[g] >= 0
                                               else m.geom_rgba[g])]}
            if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
                mid = int(m.geom_dataid[g])
                ent["mesh"] = m.mesh(mid).name
                ent["mesh_file"] = f"third_party/menagerie/robotstudio_so101/assets/{m.mesh(mid).name}.stl"
                # MuJoCo re-centres meshes; renderers must apply this offset to the raw STL vertices.
                ent["mesh_pos"] = [float(x) for x in m.mesh_pos[mid]]
                ent["mesh_quat"] = [float(x) for x in m.mesh_quat[mid]]
            geoms.append(ent)
        out.append({"index": idx, "name": name, "geoms": geoms})
    return {
        "schema": BODIES_SCHEMA,
        "layout": "float32 little-endian [frames][n_bodies][7] = x,y,z,qw,qx,qy,qz (world frame)",
        "rate_hz": round(1.0 / DT_CTRL),
        "n_bodies": len(RENDER_BODIES),
        "bodies": out,
        "note": "cube size is randomised per episode (cube_geom size here is the model default; it is "
                "available per episode from the control channel `state.init.cube_half`). Mesh vertices: "
                "v_geom = R(mesh_quat)^T (v_stl - mesh_pos) (verified against mjModel.mesh_vert), then "
                "v_body = geom_pos + R(geom_quat) v_geom, then world = body pose from the .f32 frame.",
    }


def write_bodies_json(path: str | os.PathLike) -> dict:
    desc = bodies_description()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(desc, indent=1) + "\n")
    return desc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bodies", default="evidence/bodies.json")
    a = ap.parse_args()
    d = write_bodies_json(a.bodies)
    print(f"wrote {a.bodies}: {d['n_bodies']} bodies")


if __name__ == "__main__":
    main()
