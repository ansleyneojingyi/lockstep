"""Pose-replay renderer: draws recorded world poses with MuJoCo's offscreen renderer.

We never re-simulate. Recorded body poses (§9) are written straight into an MjData's kinematic
outputs (xpos/xquat/xmat and every geom's world frame), which is exactly what mjv_updateScene
reads. The ghost arm is a second MjData whose dynamic geoms are appended with mjv_addGeoms and
recoloured translucent ice blue.
"""
from __future__ import annotations

from dataclasses import dataclass

import mujoco
import numpy as np

from render import style


def quat_to_mat(q: np.ndarray) -> np.ndarray:
    """wxyz quaternions [...,4] -> rotation matrices [...,3,3]."""
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    w, x, y, z = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    R = np.empty(q.shape[:-1] + (3, 3))
    R[..., 0, 0] = 1 - 2 * (y * y + z * z)
    R[..., 0, 1] = 2 * (x * y - w * z)
    R[..., 0, 2] = 2 * (x * z + w * y)
    R[..., 1, 0] = 2 * (x * y + w * z)
    R[..., 1, 1] = 1 - 2 * (x * x + z * z)
    R[..., 1, 2] = 2 * (y * z - w * x)
    R[..., 2, 0] = 2 * (x * z - w * y)
    R[..., 2, 1] = 2 * (y * z + w * x)
    R[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return R


class PoseBinder:
    """Maps recorded body poses onto a model's MjData kinematic fields."""

    def __init__(self, model: mujoco.MjModel, body_names: list[str]):
        self.m = model
        self.body_ids = np.array([mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, n) for n in body_names])
        self.missing = [n for n, i in zip(body_names, self.body_ids) if i < 0]
        self.cols = np.nonzero(self.body_ids >= 0)[0]
        self.ids = self.body_ids[self.cols]
        self.g_body = model.geom_bodyid.copy()
        self.g_pos = model.geom_pos.copy()
        self.g_R = quat_to_mat(model.geom_quat.copy())
        self.s_body = model.site_bodyid.copy()
        self.s_pos = model.site_pos.copy()
        self.s_R = quat_to_mat(model.site_quat.copy())

    def new_data(self) -> mujoco.MjData:
        d = mujoco.MjData(self.m)
        mujoco.mj_forward(self.m, d)
        return d

    def apply(self, d: mujoco.MjData, poses: np.ndarray) -> None:
        """poses: [n_bodies, 7] in recorded body order."""
        p = poses[self.cols]
        d.xpos[self.ids] = p[:, :3]
        d.xquat[self.ids] = p[:, 3:]
        d.xmat[self.ids] = quat_to_mat(p[:, 3:]).reshape(-1, 9)
        Rb = d.xmat[self.g_body].reshape(-1, 3, 3)
        d.geom_xpos[:] = d.xpos[self.g_body] + np.einsum("nij,nj->ni", Rb, self.g_pos)
        d.geom_xmat[:] = (Rb @ self.g_R).reshape(-1, 9)
        if self.m.nsite:
            Rs = d.xmat[self.s_body].reshape(-1, 3, 3)
            d.site_xpos[:] = d.xpos[self.s_body] + np.einsum("nij,nj->ni", Rs, self.s_pos)
            d.site_xmat[:] = (Rs @ self.s_R).reshape(-1, 9)

    def point(self, poses: np.ndarray, body: str, site: str | None = None) -> np.ndarray:
        """World position of a site (or body origin) for one frame of poses."""
        if site is not None:
            sid = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_SITE, site)
            if sid >= 0:
                b = self.s_body[sid]
                col = np.nonzero(self.body_ids == b)[0]
                if col.size:
                    pose = poses[col[0]]
                    return pose[:3] + quat_to_mat(pose[3:]) @ self.s_pos[sid]
        col = np.nonzero(self.body_ids == mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, body))[0]
        if not col.size:
            raise KeyError(f"body {body!r} not in recording")
        return poses[col[0], :3].copy()


@dataclass
class CameraSpec:
    lookat: tuple[float, float, float]
    distance: float
    azimuth: float = 135.0
    elevation: float = -22.0

    def to_mjv(self) -> mujoco.MjvCamera:
        c = mujoco.MjvCamera()
        c.type = mujoco.mjtCamera.mjCAMERA_FREE
        c.lookat[:] = self.lookat
        c.distance = self.distance
        c.azimuth = self.azimuth
        c.elevation = self.elevation
        return c


def auto_camera(*pose_sets: np.ndarray, azimuth: float = 135.0, elevation: float = -22.0) -> CameraSpec:
    pts = np.concatenate([p[:, :, :3].reshape(-1, 3) for p in pose_sets if p is not None], axis=0)
    lo, hi = np.percentile(pts, 2, axis=0), np.percentile(pts, 98, axis=0)
    center = (lo + hi) / 2
    extent = float(np.linalg.norm(hi - lo))
    return CameraSpec(tuple(center.tolist()), max(0.35, 1.35 * extent), azimuth, elevation)


_GEOM_FIELDS = [f for f in dir(mujoco.MjvGeom()) if not f.startswith("_")]


def _copy_geom(dst: mujoco.MjvGeom, src: mujoco.MjvGeom) -> None:
    for f in _GEOM_FIELDS:
        v = getattr(src, f)
        if isinstance(v, np.ndarray):
            getattr(dst, f)[...] = v
        else:
            setattr(dst, f, v)


class ReplayRenderer:
    """Renders frames of (real, ghost) recorded poses.

    recolor: dynamic geoms of the solid arm take style.SOLID (cube-like free bodies keep a
    distinct colour) so that amber stays reserved for HELP.
    """

    def __init__(self, model: mujoco.MjModel, body_names: list[str], width: int = 960, height: int = 720,
                 camera: CameraSpec | None = None, recolor: bool = True, free_body_names: tuple[str, ...] = ()):
        self.m = model
        self.binder = PoseBinder(model, body_names)
        self.d_real = self.binder.new_data()
        self.d_ghost = self.binder.new_data()
        self.r = mujoco.Renderer(model, height, width)
        self.width, self.height = width, height
        self.camera = camera
        self.opt = mujoco.MjvOption()
        self.opt.sitegroup[:] = 0  # sites are frames, not geometry
        self.pert = mujoco.MjvPerturb()
        self.recolor = recolor
        # bodies with a free joint (the cube, objects) get the CUBE colour
        free = set(free_body_names)
        for j in range(model.njnt):
            if model.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE:
                free.add(model.body(model.jnt_bodyid[j]).name)
        self.free_body_ids = {mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, n) for n in free}

    def close(self) -> None:
        self.r.close()

    # -- scene construction -------------------------------------------------------------------
    def _paint_solid(self, scn: mujoco.MjvScene, start: int, end: int) -> None:
        if not self.recolor:
            return
        solid = np.array(style.hex_rgba(style.SOLID), dtype=np.float32)
        cube = np.array(style.hex_rgba(style.CUBE), dtype=np.float32)
        for i in range(start, end):
            g = scn.geoms[i]
            if g.objtype != mujoco.mjtObj.mjOBJ_GEOM or g.category == mujoco.mjtCatBit.mjCAT_DECOR:
                continue
            body = self.m.geom_bodyid[g.objid]
            if body == 0:  # world-body geoms (floor, table) keep the stage colours
                continue
            dark = float(np.mean(g.rgba[:3])) < 0.25  # keep servo housings dark for legibility
            if body in self.free_body_ids:
                g.rgba[:] = cube
            elif self.m.body_mocapid[body] >= 0:
                g.rgba[:] = np.array(style.hex_rgba(style.TARGET, 0.45), dtype=np.float32)
            elif not dark:
                g.rgba[:] = solid
            g.matid = -1

    def _add_ghost(self, scn: mujoco.MjvScene, real: np.ndarray, ghost: np.ndarray,
                   rgba: tuple[float, float, float, float], hide_coincident: bool = True) -> None:
        self.binder.apply(self.d_ghost, ghost)
        start = scn.ngeom
        mujoco.mjv_addGeoms(self.m, self.d_ghost, self.opt, self.pert, mujoco.mjtCatBit.mjCAT_DYNAMIC, scn)
        col = np.array(rgba, dtype=np.float32)
        # bodies whose ghost pose equals the real pose would just tint the solid arm: hide them
        same = set()
        if hide_coincident:
            dp = np.linalg.norm(real[:, :3] - ghost[:, :3], axis=1)
            dq = 1 - np.abs(np.sum(real[:, 3:] * ghost[:, 3:], axis=1))
            for c, b in zip(self.binder.cols, self.binder.ids):
                if dp[c] < 2e-3 and dq[c] < 1e-5:
                    same.add(int(b))
        for i in range(start, scn.ngeom):
            g = scn.geoms[i]
            g.rgba[:] = col
            g.matid = -1
            g.emission = 0.35
            g.specular = 0.2
            g.castshadow = 0
        if same:  # drop coincident ghost geoms by compacting the scene's geom array
            j = start
            for i in range(start, scn.ngeom):
                g = scn.geoms[i]
                if g.objtype == mujoco.mjtObj.mjOBJ_GEOM and int(self.m.geom_bodyid[g.objid]) in same:
                    continue
                if j != i:
                    _copy_geom(scn.geoms[j], g)
                j += 1
            scn.ngeom = j

    def _add_polyline(self, scn: mujoco.MjvScene, pts: np.ndarray, rgba, width: float) -> None:
        if len(pts) < 2:
            return
        n = len(pts) - 1
        for k in range(n):
            if scn.ngeom >= scn.maxgeom:
                return
            a = 0.25 + 0.75 * (k + 1) / n  # fade the tail
            g = scn.geoms[scn.ngeom]
            mujoco.mjv_initGeom(g, mujoco.mjtGeom.mjGEOM_CAPSULE, np.zeros(3), np.zeros(3), np.eye(3).ravel(),
                                np.array([rgba[0], rgba[1], rgba[2], rgba[3] * a], dtype=np.float32))
            mujoco.mjv_connector(g, mujoco.mjtGeom.mjGEOM_CAPSULE, width, pts[k], pts[k + 1])
            g.category = mujoco.mjtCatBit.mjCAT_DECOR
            g.castshadow = 0
            scn.ngeom += 1

    def _add_sphere(self, scn: mujoco.MjvScene, p: np.ndarray, radius: float, rgba) -> None:
        if scn.ngeom >= scn.maxgeom:
            return
        g = scn.geoms[scn.ngeom]
        mujoco.mjv_initGeom(g, mujoco.mjtGeom.mjGEOM_SPHERE, np.array([radius, 0, 0]), np.asarray(p, float),
                            np.eye(3).ravel(), np.array(rgba, dtype=np.float32))
        g.category = mujoco.mjtCatBit.mjCAT_DECOR
        g.castshadow = 0
        scn.ngeom += 1

    def render(self, real: np.ndarray, ghost: np.ndarray | None = None, *, ghost_only: bool = False,
               trail_real: np.ndarray | None = None, trail_ghost: np.ndarray | None = None,
               help_marker: np.ndarray | None = None, fork_marker: np.ndarray | None = None) -> np.ndarray:
        """Render one frame. real/ghost are [n_bodies,7]. Returns HxWx3 uint8.

        ghost_only: draw the ghost poses as the main (solid-but-ice) arm, for split view's right pane.
        """
        cam = self.camera.to_mjv() if self.camera else -1
        main = ghost if ghost_only else real
        self.binder.apply(self.d_real, main)
        self.r.update_scene(self.d_real, camera=cam, scene_option=self.opt)
        scn = self.r.scene
        if ghost_only:
            # recolour the whole dynamic arm ice (opaque-ish) so the right pane reads as "the ghost"
            ice = np.array(style.hex_rgba(style.GHOST, 0.85), dtype=np.float32)
            cube = np.array(style.hex_rgba(style.CUBE, 0.85), dtype=np.float32)
            for i in range(scn.ngeom):
                g = scn.geoms[i]
                if g.category == mujoco.mjtCatBit.mjCAT_DYNAMIC and g.objtype == mujoco.mjtObj.mjOBJ_GEOM:
                    body = self.m.geom_bodyid[g.objid]
                    g.rgba[:] = cube if body in self.free_body_ids else ice
                    g.matid = -1
        else:
            self._paint_solid(scn, 0, scn.ngeom)
            if ghost is not None:
                self._add_ghost(scn, real, ghost, style.hex_rgba(style.GHOST, style.GHOST_ALPHA))
        if trail_ghost is not None:
            self._add_polyline(scn, trail_ghost, style.hex_rgba(style.GHOST, 0.9), 0.0035)
        if trail_real is not None:
            self._add_polyline(scn, trail_real, style.hex_rgba(style.SOLID, 0.9), 0.0035)
        if fork_marker is not None:
            self._add_sphere(scn, fork_marker, 0.012, style.hex_rgba(style.GHOST, 0.95))
        if help_marker is not None:
            self._add_sphere(scn, help_marker, 0.028, style.hex_rgba(style.HELP, 0.45))
        return self.r.render().copy()
