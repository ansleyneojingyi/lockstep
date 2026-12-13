"""So101Env: MuJoCo SO-101 pick-and-place plant (CONTRACTS §1, §6).

* 20 Hz logical control: one `step(goal_q)` == 25 x mj_step at 0.002 s.
* Deterministic: all randomness comes from one numpy PCG64 generator seeded explicitly.
* Cards (CONTRACTS §7): `card["sim"]` = {seed, init{cube_pos, cube_yaw, target, q0, cube_half, cube_mass},
  friction_scale}; `card["perturbations"]` / `card["faults"]` = scheduled events `{"tick": t, "kind": ...}`.
  An event scheduled at tick t affects the observation at tick t and the physics interval [t, t+1).
* Snapshot = mj_getState(mjSTATE_INTEGRATION) + the (copy-on-write) record of model parameters this env
  modifies + all Python-side state (RNG, tick, event schedule, active faults/perturbations, tracker history).
  restore(snapshot) followed by the same goals reproduces the trajectory bit-for-bit (tests/py/test_sim_env.py).

Perturbation kinds:  push {target: "cube"|"gripper", force:[3] N, duration_ticks}
                     friction_drop {scale, duration_ticks?}   (scales cube + gripper-pad friction)
                     cube_nudge {velocity:[3] m/s, dpos:[3] m}
Fault kinds:         tracker_dropout {ticks}  (valid=0, stale pose; bus: no reply to READ 0x20)
                     tracker_invalid {ticks}  (valid=0, zeroed pose; bus: reply with valid=0)
                     tracker_latency {k, ticks} (pose from k ticks ago, valid=1)
                     servo_no_reply {id 1..6, ticks} (in-process: stale q for that joint; bus: no reply)
                     drop_bytes {n}  /  corrupt_chk {n}   (byte-level, consumed by sim.bus_emulator)
                     friction_scale {scale}  (persistent; alias of friction_drop without duration)
"""
from __future__ import annotations

import copy
import math
from collections import deque
from typing import Any

import mujoco
import numpy as np

from sim import scene
from sim.scene import DT_CTRL, JOINT_NAMES, N_SUBSTEPS, RENDER_BODIES, TARGET_RADIUS

NJ = 6
STATE_SPEC = int(mujoco.mjtState.mjSTATE_INTEGRATION)
# Ready pose: TCP at (0.17, 0, 0.08) m pointing straight down, gripper slightly open
# (solved once with sim.oracle.Oracle.ik, rounded to 1 mrad).
HOME_Q = np.array([-0.001, -0.544, 0.592, 1.522, -0.007, 0.3])
DEFAULT_EPISODE_TICKS = 400
TRACKER_POS_SIGMA = 0.0003  # m, Gaussian noise on the pose tracker
HISTORY_LEN = 64

# Nominal randomisation ranges (documented in docs/research/SIM.md)
CUBE_R_RANGE = (0.15, 0.25)
CUBE_AZ_RANGE = (-0.75, 0.75)
CUBE_HALF_RANGE = (0.012, 0.016)
CUBE_MASS_RANGE = (0.02, 0.08)
FRICTION_JITTER = (0.8, 1.2)
MIN_CUBE_TARGET_DIST = 0.10

# Model fields touched by reset/perturbations or recomputed by mj_setConst (part of the snapshot).
_MODEL_FIELDS = ("geom_friction", "geom_size", "geom_rbound", "geom_aabb", "body_mass", "body_inertia",
                 "body_subtreemass", "body_invweight0", "dof_invweight0", "actuator_acc0",
                 "actuator_length0", "tendon_invweight0", "tendon_length0", "bvh_aabb", "dof_M0",
                 "dof_length", "cam_poscom0", "light_poscom0")
_STAT_FIELDS = ("meaninertia", "meanmass", "meansize", "extent", "center")

_BASE_MODEL: mujoco.MjModel | None = None


def _base_model() -> mujoco.MjModel:
    global _BASE_MODEL
    if _BASE_MODEL is None:
        _BASE_MODEL = scene.load_model()
    return _BASE_MODEL


def yaw_quat(yaw: float) -> np.ndarray:
    return np.array([math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)])


class So101Env:
    """SO-101 pick-and-place plant. See module docstring."""

    joint_names = JOINT_NAMES

    def __init__(self, seed: int, card: dict | None = None, render: bool = False):
        self.m = copy.deepcopy(_base_model())
        self.d = mujoco.MjData(self.m)
        self.render = render
        m = self.m
        self.cube_body = m.body("cube").id
        self.cube_geom = m.geom("cube_geom").id
        self.target_body = m.body("target").id
        self.target_mocap = int(m.body_mocapid[self.target_body])
        self.cube_qadr = int(m.jnt_qposadr[m.joint("cube_free").id])
        self.cube_dadr = int(m.jnt_dofadr[m.joint("cube_free").id])
        self.gripper_body = m.body("gripper").id
        self.tcp_site = m.site("tcp").id
        self.table_geom = m.geom("table").id
        self.pad_geoms = np.array([g for g in range(m.ngeom)
                                   if m.geom_priority[g] == 1 and m.geom_contype[g] != 0
                                   and m.body_rootid[m.geom_bodyid[g]] == m.body("base").id], dtype=int)
        self.arm_bodies = set(range(m.body("base").id, m.nbody)) - {self.cube_body, self.target_body}
        self.render_body_ids = np.array([m.body(n).id for n in RENDER_BODIES], dtype=int)
        self.ctrlrange = m.actuator_ctrlrange.copy()
        self.force_max = np.abs(m.actuator_forcerange[:, 1]).copy()
        self._base_friction = m.geom_friction.copy()
        self._state_buf = np.zeros(mujoco.mj_stateSize(m, STATE_SPEC))
        self._recorder = None
        self.reset(seed=seed, card=card)

    # ------------------------------------------------------------------ reset / card
    def reset(self, seed: int | None = None, card: dict | None = None) -> dict:
        if card is not None:
            self.card = copy.deepcopy(card)
        elif not hasattr(self, "card"):
            self.card = {}
        simc = self.card.get("sim", {}) if self.card else {}
        if seed is None:
            seed = int(simc.get("seed", getattr(self, "seed", 0)))
        self.seed = int(seed)
        self.rng = np.random.Generator(np.random.PCG64(self.seed))
        init = dict(simc.get("init", {}))
        rng = self.rng

        # --- sample nominal randomisation (always draw, so a card override does not shift the stream)
        r, az = rng.uniform(*CUBE_R_RANGE), rng.uniform(*CUBE_AZ_RANGE)
        cube_xy = np.array([r * math.cos(az), r * math.sin(az)])
        for _ in range(100):
            r2, az2 = rng.uniform(*CUBE_R_RANGE), rng.uniform(*CUBE_AZ_RANGE)
            tgt_xy = np.array([r2 * math.cos(az2), r2 * math.sin(az2)])
            if np.linalg.norm(tgt_xy - cube_xy) >= MIN_CUBE_TARGET_DIST:
                break
        yaw = rng.uniform(-math.pi, math.pi)
        half = rng.uniform(*CUBE_HALF_RANGE)
        mass = rng.uniform(*CUBE_MASS_RANGE)
        fjit = rng.uniform(*FRICTION_JITTER)
        q0 = HOME_Q + rng.uniform(-0.05, 0.05, NJ)

        cube_xy = np.asarray(init.get("cube_pos", cube_xy), dtype=float)[:2]
        tgt_xy = np.asarray(init.get("target", tgt_xy), dtype=float)[:2]
        yaw = float(init.get("cube_yaw", yaw))
        half = float(init.get("cube_half", half))
        mass = float(init.get("cube_mass", mass))
        q0 = np.asarray(init.get("q0", q0), dtype=float)
        fscale = float(simc.get("friction_scale", 1.0)) * float(init.get("friction_jitter", fjit))
        self.episode_ticks = int(simc.get("episode_ticks", DEFAULT_EPISODE_TICKS))
        self.tracker_sigma = float(simc.get("tracker_sigma", TRACKER_POS_SIGMA))
        self.init_info = {"cube_pos": [float(cube_xy[0]), float(cube_xy[1]), half], "cube_yaw": yaw,
                          "target": [float(tgt_xy[0]), float(tgt_xy[1]), 0.0], "cube_half": half,
                          "cube_mass": mass, "friction_scale": fscale, "q0": q0.tolist()}

        # --- model parameters (cube geometry/mass, friction), then constants
        m = self.m
        m.geom_friction[:] = self._base_friction
        g, b = self.cube_geom, self.cube_body
        m.geom_size[g] = [half, half, half]
        m.geom_rbound[g] = math.sqrt(3.0) * half
        m.geom_aabb[g] = [0, 0, 0, half, half, half]
        m.body_mass[b] = mass
        m.body_inertia[b] = [mass * (2 * half) ** 2 / 6.0] * 3
        m.opt.disableactuator = 0
        mujoco.mj_resetData(m, self.d)
        mujoco.mj_setConst(m, self.d)
        self.friction_base_scale = fscale
        self.friction_mult = 1.0
        self._apply_friction()
        self.cube_half = half

        # --- state
        d = self.d
        mujoco.mj_resetData(m, d)
        d.qpos[:NJ] = q0
        d.ctrl[:] = np.clip(q0, self.ctrlrange[:, 0], self.ctrlrange[:, 1])
        d.qpos[self.cube_qadr:self.cube_qadr + 3] = [cube_xy[0], cube_xy[1], half + 0.0005]
        d.qpos[self.cube_qadr + 3:self.cube_qadr + 7] = yaw_quat(yaw)
        d.mocap_pos[self.target_mocap] = [tgt_xy[0], tgt_xy[1], 0.0]
        d.mocap_quat[self.target_mocap] = [1, 0, 0, 0]
        mujoco.mj_forward(m, d)
        self.target = np.array([tgt_xy[0], tgt_xy[1], 0.0])

        self.tick = 0
        self.torque = np.ones(NJ, dtype=bool)
        self.pending: list[dict] = []
        for ev in list(self.card.get("perturbations", []) or []) + list(self.card.get("faults", []) or []):
            self.pending.append(copy.deepcopy(ev))
        self.pending.sort(key=lambda e: int(e.get("tick", 0)))
        self.active_perturb: list[dict] = []
        self.faults: dict[str, Any] = {"tracker_dropout": -1, "tracker_invalid": -1,
                                       "tracker_latency": None, "servo_no_reply": {},
                                       "drop_bytes": 0, "corrupt_chk": 0}
        self.event_log: list[dict] = []
        self.history: deque = deque(maxlen=HISTORY_LEN)
        self.q_reported = d.qpos[:NJ].copy()
        self.tracker = {"pos": np.zeros(3), "quat": np.array([1.0, 0, 0, 0]), "valid": 0, "seq": 0}
        self._activate_due()
        self._update_sensors()
        self._model_rec = self._capture_model()
        if self._recorder is not None:
            self._recorder.write(self.world_poses())
        return self.obs()

    # ------------------------------------------------------------------ model-param record
    def _capture_model(self) -> dict:
        m = self.m
        rec = {f: getattr(m, f).copy() for f in _MODEL_FIELDS}
        rec["stat"] = {f: copy.deepcopy(np.array(getattr(m.stat, f))) for f in _STAT_FIELDS}
        rec["disableactuator"] = int(m.opt.disableactuator)
        return rec

    def _apply_model(self, rec: dict) -> None:
        m = self.m
        for f in _MODEL_FIELDS:
            getattr(m, f)[:] = rec[f]
        for f in _STAT_FIELDS:
            v = rec["stat"][f]
            setattr(m.stat, f, v if v.shape else float(v))
        m.opt.disableactuator = rec["disableactuator"]

    def _model_changed(self) -> None:
        self._model_rec = self._capture_model()

    def _apply_friction(self) -> None:
        m = self.m
        s = self.friction_base_scale * self.friction_mult
        for g in [self.cube_geom, *self.pad_geoms.tolist()]:
            m.geom_friction[g] = self._base_friction[g] * s

    # ------------------------------------------------------------------ events
    def _activate_due(self) -> None:
        while self.pending and int(self.pending[0].get("tick", 0)) <= self.tick:
            ev = self.pending.pop(0)
            self._activate(ev)

    def _activate(self, ev: dict) -> None:
        kind = ev["kind"]
        t = self.tick
        self.event_log.append({"tick": t, "kind": kind, "detail": {k: v for k, v in ev.items()
                                                                     if k not in ("kind", "tick")}})
        f = self.faults
        if kind == "tracker_dropout":
            f["tracker_dropout"] = t + int(ev.get("ticks", 1))
        elif kind == "tracker_invalid":
            f["tracker_invalid"] = t + int(ev.get("ticks", 1))
        elif kind == "tracker_latency":
            f["tracker_latency"] = (int(ev.get("k", 1)), t + int(ev.get("ticks", 1)))
        elif kind == "servo_no_reply":
            sid = int(ev.get("id", 1))
            if not 1 <= sid <= NJ:
                raise ValueError(f"servo id {sid} out of range")
            f["servo_no_reply"][sid] = t + int(ev.get("ticks", 1))
        elif kind == "drop_bytes":
            f["drop_bytes"] += int(ev.get("n", 1))
        elif kind == "corrupt_chk":
            f["corrupt_chk"] += int(ev.get("n", 1))
        elif kind in ("friction_drop", "friction_scale"):
            self.friction_mult = float(ev.get("scale", 0.3))
            self._apply_friction()
            dur = ev.get("duration_ticks")
            if dur is not None and kind == "friction_drop":
                self.active_perturb.append({"kind": "friction_restore", "end": t + int(dur)})
            self._model_changed()
        elif kind == "push":
            tgt = ev.get("target", "cube")
            if tgt not in ("cube", "gripper"):
                raise ValueError("push target must be cube|gripper")
            self.active_perturb.append({"kind": "push", "target": tgt,
                                        "force": [float(x) for x in ev.get("force", [0, 0, 0])],
                                        "end": t + int(ev.get("duration_ticks", 1))})
        elif kind == "cube_nudge":
            d = self.d
            dpos = np.asarray(ev.get("dpos", [0, 0, 0]), dtype=float)
            vel = np.asarray(ev.get("velocity", [0, 0, 0]), dtype=float)
            d.qpos[self.cube_qadr:self.cube_qadr + 3] += dpos
            d.qvel[self.cube_dadr:self.cube_dadr + 3] += vel
        else:
            raise ValueError(f"unknown event kind {kind!r}")

    def _schedule(self, kind: str, kw: dict) -> None:
        ev = {"kind": kind, **kw}
        tick = kw.get("tick")
        if tick is None or int(tick) <= self.tick:
            ev["tick"] = self.tick
            self._activate(ev)
            if kind in ("tracker_dropout", "tracker_invalid", "tracker_latency", "servo_no_reply"):
                self._update_sensors(redraw=False)
        else:
            self.pending.append(ev)
            self.pending.sort(key=lambda e: int(e.get("tick", 0)))

    def apply_fault(self, kind: str, **kw) -> None:
        if kind == "push":
            raise ValueError("push is a perturbation")
        self._schedule(kind, kw)

    def apply_perturbation(self, kind: str, **kw) -> None:
        self._schedule(kind, kw)

    def set_torque(self, enabled) -> None:
        """Torque enable per servo (bool[6]). Disabled => actuator group disabled => passive joint.
        On re-enable the goal is set to the present position (no lurch)."""
        en = np.asarray(enabled, dtype=bool).reshape(NJ)
        for i in range(NJ):
            if en[i] and not self.torque[i]:
                self.d.ctrl[i] = float(np.clip(self.d.qpos[i], *self.ctrlrange[i]))
        self.torque = en.copy()
        mask = 0
        for i in range(NJ):
            if not en[i]:
                mask |= 1 << int(self.m.actuator_group[i])
        self.m.opt.disableactuator = mask
        self._model_changed()

    # ------------------------------------------------------------------ stepping
    def _apply_xfrc(self) -> None:
        d = self.d
        d.xfrc_applied[:] = 0.0
        for p in self.active_perturb:
            if p["kind"] == "push":
                body = self.cube_body if p["target"] == "cube" else self.gripper_body
                d.xfrc_applied[body, :3] += p["force"]

    def step(self, goal_q) -> dict:
        goal = np.asarray(goal_q, dtype=np.float64).reshape(NJ)
        if not np.all(np.isfinite(goal)):
            raise ValueError("non-finite goal")
        d, m = self.d, self.m
        for i in range(NJ):
            if self.torque[i]:
                d.ctrl[i] = min(max(goal[i], self.ctrlrange[i, 0]), self.ctrlrange[i, 1])
        self._apply_xfrc()
        for _ in range(N_SUBSTEPS):
            mujoco.mj_step(m, d)
        self.tick += 1
        # expire perturbations
        keep = []
        for p in self.active_perturb:
            if p["end"] <= self.tick:
                if p["kind"] == "friction_restore":
                    self.friction_mult = 1.0
                    self._apply_friction()
                    self._model_changed()
                continue
            keep.append(p)
        self.active_perturb = keep
        self._apply_xfrc()
        self._activate_due()
        self._update_sensors()
        if self._recorder is not None:
            self._recorder.write(self.world_poses())
        return self.obs()

    def _true_cube(self) -> tuple[np.ndarray, np.ndarray]:
        a = self.cube_qadr
        return self.d.qpos[a:a + 3].copy(), self.d.qpos[a + 3:a + 7].copy()

    def _update_sensors(self, redraw: bool = True) -> None:
        t = self.tick
        f = self.faults
        if redraw:
            pos, quat = self._true_cube()
            self.history.append((pos, quat))
            self._noise = self.rng.normal(0.0, 1.0, 3) * self.tracker_sigma
            for sid, until in list(f["servo_no_reply"].items()):
                if until <= t:
                    del f["servo_no_reply"][sid]
            q = self.d.qpos[:NJ].copy()
            for sid in f["servo_no_reply"]:
                q[sid - 1] = self.q_reported[sid - 1]
            self.q_reported = q
        lat = f["tracker_latency"]
        if lat is not None and lat[1] <= t:
            f["tracker_latency"] = lat = None
        k = min(lat[0], len(self.history) - 1) if lat is not None else 0
        pos, quat = self.history[-1 - k]
        pos = pos + self._noise
        tr = self.tracker
        if f["tracker_invalid"] > t:
            self.tracker = {"pos": np.zeros(3), "quat": np.array([1.0, 0, 0, 0]), "valid": 0,
                            "seq": t & 0xFF}
        elif f["tracker_dropout"] > t:
            self.tracker = {"pos": tr["pos"].copy(), "quat": tr["quat"].copy(), "valid": 0,
                            "seq": tr["seq"]}
        else:
            self.tracker = {"pos": pos, "quat": quat / np.linalg.norm(quat), "valid": 1, "seq": t & 0xFF}

    # ------------------------------------------------------------------ observation
    def obs(self) -> dict:
        tr = self.tracker
        return {
            "tick": self.tick,
            "q": self.q_reported.copy(),
            "qd": self.d.qvel[:NJ].copy(),
            "cube_pos": tr["pos"].copy(),
            "cube_quat": tr["quat"].copy(),
            "cube_valid": int(tr["valid"]),
            "target": self.target.copy(),
        }

    def tracker_dropped(self) -> bool:
        """True while a tracker_dropout fault is active (bus emulator: no reply to READ 0x20)."""
        return self.faults["tracker_dropout"] > self.tick

    def servo_silent(self, sid: int) -> bool:
        return self.faults["servo_no_reply"].get(sid, -1) > self.tick

    def actuator_force(self) -> np.ndarray:
        return self.d.actuator_force[:NJ].copy()

    def true_state(self) -> dict:
        pos, quat = self._true_cube()
        mujoco.mj_kinematics(self.m, self.d)
        return {"tick": self.tick, "qpos": self.d.qpos.copy(), "qvel": self.d.qvel.copy(),
                "ctrl": self.d.ctrl.copy(), "cube_pos": pos, "cube_quat": quat, "target": self.target.copy(),
                "tcp": self.d.site_xpos[self.tcp_site].copy(), "torque": self.torque.copy()}

    # ------------------------------------------------------------------ success
    def _cube_gripper_contact(self) -> bool:
        d, m = self.d, self.m
        for i in range(d.ncon):
            c = d.contact[i]
            g1, g2 = int(c.geom[0]), int(c.geom[1])
            if self.cube_geom in (g1, g2):
                other = g2 if g1 == self.cube_geom else g1
                if int(m.geom_bodyid[other]) in self.arm_bodies:
                    return True
        return False

    def success(self) -> tuple[bool, str]:
        pos, quat = self._true_cube()
        mujoco.mj_kinematics(self.m, self.d)
        tcp = self.d.site_xpos[self.tcp_site]
        h = self.cube_half
        dist = float(np.linalg.norm(pos[:2] - self.target[:2]))
        if pos[2] < -0.05:
            return False, "cube_fell_off_table"
        if dist > TARGET_RADIUS:
            return False, f"cube_not_in_target(dist={dist:.4f}m)"
        if pos[2] > h * 1.8 + 0.004:
            return False, f"cube_not_on_table(z={pos[2]:.4f}m)"
        if self._cube_gripper_contact():
            return False, "cube_still_grasped"
        if float(np.linalg.norm(self.d.qvel[self.cube_dadr:self.cube_dadr + 3])) > 0.05:
            return False, "cube_moving"
        if tcp[2] - pos[2] < 0.05:
            return False, f"arm_not_retreated(tcp_dz={tcp[2] - pos[2]:.4f}m)"
        return True, "success"

    # ------------------------------------------------------------------ snapshot / restore
    def snapshot(self) -> dict:
        mujoco.mj_getState(self.m, self.d, self._state_buf, STATE_SPEC)
        return {
            "mj_state": self._state_buf.copy(),
            "model": self._model_rec,  # immutable record, replaced (not mutated) on change
            "py": copy.deepcopy({
                "seed": self.seed, "card": self.card, "tick": self.tick,
                "rng": self.rng.bit_generator.state, "torque": self.torque, "pending": self.pending,
                "active_perturb": self.active_perturb, "faults": self.faults,
                "event_log": self.event_log, "history": list(self.history), "q_reported": self.q_reported,
                "tracker": self.tracker, "noise": self._noise, "target": self.target,
                "friction_base_scale": self.friction_base_scale, "friction_mult": self.friction_mult,
                "cube_half": self.cube_half, "episode_ticks": self.episode_ticks,
                "tracker_sigma": self.tracker_sigma, "init_info": self.init_info,
            }),
        }

    def restore(self, snap: dict) -> None:
        self._apply_model(snap["model"])
        self._model_rec = snap["model"]
        mujoco.mj_setState(self.m, self.d, snap["mj_state"], STATE_SPEC)
        p = copy.deepcopy(snap["py"])
        self.seed, self.card, self.tick = p["seed"], p["card"], p["tick"]
        self.rng = np.random.Generator(np.random.PCG64(0))
        self.rng.bit_generator.state = p["rng"]
        self.torque, self.pending, self.active_perturb = p["torque"], p["pending"], p["active_perturb"]
        self.faults, self.event_log = p["faults"], p["event_log"]
        self.history = deque(p["history"], maxlen=HISTORY_LEN)
        self.q_reported, self.tracker, self._noise = p["q_reported"], p["tracker"], p["noise"]
        self.target = p["target"]
        self.friction_base_scale, self.friction_mult = p["friction_base_scale"], p["friction_mult"]
        self.cube_half, self.episode_ticks = p["cube_half"], p["episode_ticks"]
        self.tracker_sigma, self.init_info = p["tracker_sigma"], p["init_info"]
        mujoco.mj_kinematics(self.m, self.d)  # refresh positions for rendering; does not touch warmstart

    # ------------------------------------------------------------------ rendering / recording
    def world_poses(self) -> np.ndarray:
        """[n_bodies, 7] (pos xyz, quat wxyz) for RENDER_BODIES (stable order, CONTRACTS §9)."""
        mujoco.mj_kinematics(self.m, self.d)
        ids = self.render_body_ids
        return np.concatenate([self.d.xpos[ids], self.d.xquat[ids]], axis=1)

    def start_record(self, path: str) -> None:
        from sim.recorder import PoseRecorder
        self.stop_record()
        self._recorder = PoseRecorder(path, n_bodies=len(RENDER_BODIES))
        self._recorder.write(self.world_poses())

    def stop_record(self) -> dict | None:
        if self._recorder is None:
            return None
        info = self._recorder.close()
        self._recorder = None
        return info


__all__ = ["So101Env", "HOME_Q", "DT_CTRL", "NJ"]
