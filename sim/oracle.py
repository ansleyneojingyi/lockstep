"""Scripted expert for SO-101 pick-and-place (CONTRACTS §6: `Oracle(env).act(obs) -> joint targets`).

* Observation-only: uses q, cube pose (+valid flag) and target from `obs`; kinematics from the env's
  MuJoCo model on a private MjData (FK + Jacobians). It does not read hidden simulator state.
* IK: weighted damped-least-squares (Buss 2004; Wampler 1986) on 5 arm joints for TCP position +
  full gripper orientation (pointing down, jaw axis aligned to a cube face), using mj_jacSite.
* Phases: approach -> descend -> grasp -> lift -> transport -> place -> release -> retreat -> done,
  with guards that re-classify the situation every tick, so it re-grasps after a slip/drop, resumes
  transport if it starts with the cube in hand, re-approaches if the cube was pushed, and holds still
  while the tracker is invalid. Works from arbitrary states (e.g. after a human takeover).
* DART (Laskey et al. 2017, arXiv:1703.09327): optional Gaussian noise on the *executed* joint targets;
  `act_with_label` returns (executed, clean expert label) for data collection.

Measure: PYTHONPATH=. .venv/bin/python -m sim.oracle --n 200 --dist nominal
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time

import mujoco
import numpy as np

NJ = 6
ARM = 5
GRIP_OPEN = 0.9
GRIP_CLOSED = -0.17
FIXED_JAW_INNER_X = -0.0098  # inner face of the fixed jaw in the gripper body frame (from so101.xml)
JAW_CLEARANCE = 0.003
MIN_TCP_Z = 0.0185  # jaw tips are ~16 mm below the TCP site; keep them off the table
Z_CARRY = 0.07  # pointing-down workspace of the SO-101 is shallow (see docs/research/SIM.md)
Z_CARRY_NEAR = 0.05
V_FAST = 0.30  # m/s
V_SLOW = 0.12
MAX_JOINT_STEP = 0.12  # rad per tick, joint-space fallback
DT = 0.05

APPROACH, DESCEND, GRASP, LIFT, TRANSPORT, PLACE, RELEASE, RETREAT, DONE, WAIT = (
    "approach", "descend", "grasp", "lift", "transport", "place", "release", "retreat", "done", "wait")


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def quat_to_mat(q) -> np.ndarray:
    m = np.zeros(9)
    mujoco.mju_quat2Mat(m, np.asarray(q, dtype=np.float64))
    return m.reshape(3, 3)


def cube_face_yaw(quat) -> float:
    """Yaw (mod pi/2, in [-pi/4, pi/4)) of the cube's horizontal face normals, any face down."""
    R = quat_to_mat(quat)
    up = int(np.argmax(np.abs(R[2, :])))
    other = [i for i in range(3) if i != up][0]
    ax = R[:, other]
    yaw = math.atan2(ax[1], ax[0])
    return (yaw + math.pi / 4) % (math.pi / 2) - math.pi / 4


class Oracle:
    def __init__(self, env, noise_std: float = 0.0, noise_seed: int = 0, lam: float = 0.03,
                 rot_weight: float = 0.35):
        self.env = env
        self.m = env.m
        self.dk = mujoco.MjData(self.m)
        self.site = self.m.site("tcp").id
        self.gbody = self.m.body("gripper").id
        self.lo = self.m.jnt_range[:NJ, 0] + 0.01
        self.hi = self.m.jnt_range[:NJ, 1] - 0.01
        self.lam = lam
        self.rot_weight = rot_weight
        self.noise_std = float(noise_std)
        self.noise_rng = np.random.Generator(np.random.PCG64(int(noise_seed)))
        self._jacp = np.zeros((3, self.m.nv))
        self._jacr = np.zeros((3, self.m.nv))
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        self.phase = APPROACH
        self.phase_ticks = 0
        self.psi = None
        self.cube_pos = None
        self.cube_quat = None
        self.half_est = None
        self.grasp_z0 = None
        self.lost = 0
        self.regrasps = 0
        self.hold_q = None
        self.grip_cmd = GRIP_OPEN
        self.release_tcp = None
        self.q_cmd = None
        self.stall = 0
        self.prev_tcp = None
        self.last_clean = None
        self.phase_log: list[tuple[int, str]] = []

    def state(self) -> dict:
        s = {k: copy.deepcopy(v) for k, v in self.__dict__.items()
             if k not in ("env", "m", "dk", "_jacp", "_jacr", "noise_rng")}
        s["noise_rng"] = self.noise_rng.bit_generator.state
        return s

    def set_state(self, s: dict) -> None:
        s = copy.deepcopy(s)
        self.noise_rng.bit_generator.state = s.pop("noise_rng")
        self.__dict__.update(s)

    def _set_phase(self, p: str, tick: int) -> None:
        if p != self.phase:
            self.phase = p
            self.phase_ticks = 0
            self.stall = 0
            if p == APPROACH:
                self.release_tcp = None
            self.phase_log.append((tick, p))

    # ------------------------------------------------------------------ kinematics
    def fk(self, q) -> tuple[np.ndarray, np.ndarray]:
        d = self.dk
        d.qpos[:NJ] = q
        mujoco.mj_kinematics(self.m, d)
        mujoco.mj_comPos(self.m, d)
        return d.site_xpos[self.site].copy(), d.xmat[self.gbody].reshape(3, 3).copy()

    @staticmethod
    def target_rot(psi: float) -> np.ndarray:
        c, s = math.cos(psi), math.sin(psi)
        return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])  # columns x_g, y_g, z_g(up)

    def ik(self, p_des, psi: float, q_seed, iters: int = 40,
           rot_weight: float | None = None) -> tuple[np.ndarray, float]:
        q = np.clip(np.asarray(q_seed, dtype=np.float64).copy(), self.lo, self.hi)
        Rd = self.target_rot(psi)
        rw = self.rot_weight if rot_weight is None else rot_weight
        w = np.array([1, 1, 1, rw, rw, rw])
        err_n = 1e9
        for _ in range(iters):
            p, R = self.fk(q)
            ep = p_des - p
            er = 0.5 * (np.cross(R[:, 0], Rd[:, 0]) + np.cross(R[:, 1], Rd[:, 1]) + np.cross(R[:, 2], Rd[:, 2]))
            e = np.concatenate([ep, er]) * w
            err_n = float(np.linalg.norm(ep))
            if err_n < 2e-4 and np.linalg.norm(er) < 2e-3:
                break
            mujoco.mj_jacSite(self.m, self.dk, self._jacp, self._jacr, self.site)
            J = np.vstack([self._jacp[:, :ARM], self._jacr[:, :ARM]]) * w[:, None]
            dq = J.T @ np.linalg.solve(J @ J.T + (self.lam ** 2) * np.eye(6), e)
            n = np.max(np.abs(dq))
            if n > 0.25:
                dq *= 0.25 / n
            q[:ARM] = np.clip(q[:ARM] + dq, self.lo[:ARM], self.hi[:ARM])
        return q, err_n

    def natural_yaw(self, xy) -> float:
        """Jaw-axis yaw when the arm points down at azimuth of xy with wrist_roll = 0."""
        from sim.env import HOME_Q
        q = HOME_Q.copy()
        q[0] = -math.atan2(xy[1], xy[0])
        q[4] = 0.0
        _, R = self.fk(q)
        return math.atan2(R[1, 0], R[0, 0])

    def choose_psi(self, cube_xy, cube_quat) -> float:
        base = cube_face_yaw(cube_quat)
        nat = self.natural_yaw(cube_xy)
        cands = [base + k * math.pi / 2 for k in range(-4, 5)]
        return min(cands, key=lambda c: abs(_wrap(c - nat)))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _z_carry(c, target) -> float:
        """Carry height: the pointing-down workspace shrinks close to the base (docs/research/SIM.md)."""
        r = min(float(np.linalg.norm(c[:2])), float(np.linalg.norm(target[:2])))
        return Z_CARRY if r >= 0.17 else Z_CARRY_NEAR

    def _grasp_offset(self, half: float) -> float:
        return FIXED_JAW_INNER_X + half + JAW_CLEARANCE

    def _tcp_for_cube(self, c, psi, half) -> np.ndarray:
        x_g = self.target_rot(psi)[:, 0]
        p = np.asarray(c, dtype=float) - self._grasp_offset(half) * x_g
        p[2] = max(c[2], MIN_TCP_Z)
        return p

    @staticmethod
    def _toward(cur, goal, vmax) -> np.ndarray:
        """Rate-limited waypoint, interpolated in cylindrical coordinates about the base axis so long
        moves sweep around the arm's base instead of cutting through the unreachable region near it."""
        r0, r1 = math.hypot(cur[0], cur[1]), math.hypot(goal[0], goal[1])
        t0, t1 = math.atan2(cur[1], cur[0]), math.atan2(goal[1], goal[0])
        dt = _wrap(t1 - t0)
        dr, dz = r1 - r0, goal[2] - cur[2]
        L = math.sqrt(dr * dr + (0.5 * (r0 + r1) * dt) ** 2 + dz * dz)
        lim = vmax * DT
        if L <= lim or L < 1e-9:
            return np.asarray(goal, dtype=float).copy()
        f = lim / L
        r, th = r0 + f * dr, t0 + f * dt
        return np.array([r * math.cos(th), r * math.sin(th), cur[2] + f * dz])

    def _in_hand(self, q, tcp, R) -> bool:
        if self.cube_pos is None:
            return False
        rel = R.T @ (self.cube_pos - tcp)
        half = self.half_est or 0.014
        ok_geom = (abs(rel[1]) < 0.015 and -0.035 < rel[2] < 0.02
                   and FIXED_JAW_INNER_X - 0.004 < rel[0] - half < FIXED_JAW_INNER_X + 0.012)
        grip = q[5]
        closing = self.grip_cmd < 0.0 or grip < 0.5  # fresh oracle (takeover hand-back): trust the joint
        return bool(ok_geom and -0.05 < grip < 0.75 and closing)

    # ------------------------------------------------------------------ policy
    def act_with_label(self, obs) -> tuple[np.ndarray, np.ndarray]:
        clean = self._act(obs)
        self.last_clean = clean
        if self.noise_std > 0:
            noisy = clean + self.noise_rng.normal(0.0, self.noise_std, NJ)
            return noisy, clean
        return clean.copy(), clean

    def act(self, obs) -> np.ndarray:
        return self.act_with_label(obs)[0]

    def _act(self, obs) -> np.ndarray:
        q = np.asarray(obs["q"], dtype=np.float64)
        tick = int(obs.get("tick", 0))
        target = np.asarray(obs["target"], dtype=np.float64)
        if int(obs.get("cube_valid", 1)):
            self.cube_pos = np.asarray(obs["cube_pos"], dtype=np.float64).copy()
            self.cube_quat = np.asarray(obs["cube_quat"], dtype=np.float64).copy()
        tcp, R = self.fk(q)
        self.phase_ticks += 1

        if self.cube_pos is None:  # never seen the cube: hold still
            return np.concatenate([q[:ARM], [self.grip_cmd]])

        c = self.cube_pos
        resting = c[2] < 0.022 and abs(c[2] - (self.half_est or c[2])) < 0.004
        if self.half_est is None or (resting and not self._in_hand(q, tcp, R) and c[2] > 0.008):
            if c[2] < 0.022:
                self.half_est = float(np.clip(c[2], 0.008, 0.02))
        half = self.half_est or 0.014
        in_hand = self._in_hand(q, tcp, R)
        on_target = (np.linalg.norm(c[:2] - target[:2]) < 0.02 and c[2] < half + 0.008)
        if not int(obs.get("cube_valid", 1)) and self.phase not in (RELEASE, RETREAT, DONE):
            # tracker blind: freeze arm, keep gripper command (do not drop a held cube)
            if self.hold_q is None:
                self.hold_q = np.concatenate([q[:ARM], [self.grip_cmd]])
            return self.hold_q.copy()
        self.hold_q = None

        # ---- global re-classification (recovery from arbitrary states)
        if self.phase in (APPROACH, DESCEND, DONE, RETREAT) and in_hand and c[2] > half + 0.015:
            self._set_phase(TRANSPORT, tick)
        if self.phase in (DONE, RETREAT) and not on_target and not in_hand:
            self._set_phase(APPROACH, tick)
        if self.phase in (APPROACH,) and on_target and not in_hand:
            self._set_phase(RETREAT, tick)
        if self.phase in (TRANSPORT, PLACE):
            self.lost = self.lost + 1 if not in_hand else 0
            if self.lost >= 2:
                self.lost = 0
                self.regrasps += 1
                self._set_phase(APPROACH, tick)

        if self.psi is None or self.phase == APPROACH:
            psi_new = self.choose_psi(c[:2], self.cube_quat)
            if self.psi is None or abs(_wrap(psi_new - self.psi)) > 0.05:
                self.psi = psi_new
        psi = self.psi
        grip = self.grip_cmd
        p = self.phase
        goal = tcp.copy()
        v = V_FAST
        rot_w = None

        if p == APPROACH:
            grip = GRIP_OPEN
            g = self._tcp_for_cube(c, psi, half)
            z_safe = min(max(c[2] + 0.07, 0.08), 0.09)
            above = np.array([g[0], g[1], z_safe])
            far_xy = np.linalg.norm(tcp[:2] - above[:2]) > 0.02
            if far_xy and tcp[2] < z_safe - 0.025:
                goal = np.array([tcp[0], tcp[1], z_safe])  # lift first, never sweep low
            else:
                goal = above
            yaw_now = math.atan2(R[1, 0], R[0, 0])
            if (np.linalg.norm(tcp - above) < 0.012 and q[5] > GRIP_OPEN - 0.2
                    and abs(_wrap(yaw_now - psi)) < 0.08):
                self._set_phase(DESCEND, tick)
        elif p == DESCEND:
            grip = GRIP_OPEN
            g = self._tcp_for_cube(c, psi, half)
            if np.linalg.norm(tcp[:2] - g[:2]) > 0.015:  # cube moved under us
                self._set_phase(APPROACH, tick)
            goal, v = g, V_SLOW
            if np.linalg.norm(tcp - g) < 0.004 or self.phase_ticks > 40:
                self.grasp_z0 = float(c[2])
                self._set_phase(GRASP, tick)
        elif p == GRASP:
            grip = GRIP_CLOSED
            goal = self._tcp_for_cube(c, psi, half) if self.phase_ticks < 3 else tcp
            if self.phase_ticks >= 8:
                self._set_phase(LIFT, tick)
        elif p == LIFT:
            grip = GRIP_CLOSED
            zc = self._z_carry(c, target)
            goal, v = np.array([tcp[0], tcp[1], zc]), V_SLOW
            self.lost = self.lost + 1 if not in_hand else 0
            if tcp[2] > (self.grasp_z0 or 0.0) + 0.03 and self.lost >= 3:
                self.lost = 0
                self.regrasps += 1
                self._set_phase(APPROACH, tick)
            elif in_hand and (abs(tcp[2] - zc) < 0.012 or (self.stall >= 4 and tcp[2] > zc - 0.03)):
                self._set_phase(TRANSPORT, tick)
        elif p == TRANSPORT:
            grip = GRIP_CLOSED
            zc = self._z_carry(c, target)
            off = tcp - c
            goal = np.array([target[0] + off[0], target[1] + off[1], zc])
            exy = float(np.linalg.norm(goal[:2] - tcp[:2]))
            if exy < 0.006 or (exy < 0.03 and self.stall >= 4):
                self._set_phase(PLACE, tick)
        elif p == PLACE:
            grip = GRIP_CLOSED
            off = tcp - c
            goal = np.array([target[0] + off[0], target[1] + off[1], off[2] + half + 0.003])
            v = V_SLOW
            exy = float(np.linalg.norm(goal[:2] - tcp[:2]))
            if (c[2] < half + 0.005 and (exy < 0.008 or self.stall >= 4)) or self.phase_ticks > 40:
                self.release_tcp = tcp.copy()
                self._set_phase(RELEASE, tick)
        elif p == RELEASE:
            grip = GRIP_OPEN
            if self.release_tcp is None:
                self.release_tcp = tcp.copy()
            goal = self.release_tcp.copy()
            if self.phase_ticks >= 3:  # back the fixed jaw off the cube face before lifting
                goal = goal - 0.006 * self.target_rot(psi)[:, 0]
            if self.phase_ticks >= 7:
                self._set_phase(RETREAT, tick)
        elif p in (RETREAT, DONE):
            grip = GRIP_OPEN
            base = self.release_tcp if self.release_tcp is not None else tcp
            goal = np.array([base[0], base[1], c[2] + 0.07])
            rot_w = 0.05
            if p == RETREAT and tcp[2] - c[2] > 0.058:
                self._set_phase(DONE, tick)
            if p == DONE:
                goal = tcp

        self.grip_cmd = grip
        self.stall = self.stall + 1 if (self.prev_tcp is not None
                                        and np.linalg.norm(tcp - self.prev_tcp) < 0.001) else 0
        self.prev_tcp = tcp.copy()
        wp = self._toward(tcp, goal, v)
        qs, err = self.ik(wp, psi, q, rot_weight=rot_w)
        if err > 0.002:
            # escape local minima / stretched singular configs: also seed from the last commanded
            # solution and from the ready pose turned toward the waypoint; keep the best.
            from sim.env import HOME_Q
            seeds = []
            if self.q_cmd is not None:
                seeds.append(self.q_cmd)
            home = HOME_Q.copy()
            home[0] = -math.atan2(wp[1], wp[0])
            seeds.append(home)
            for sd in seeds:
                q2, err2 = self.ik(wp, psi, sd, iters=80, rot_weight=rot_w)
                if err2 < err - 0.001:
                    qs, err = q2, err2
        if err > 0.005:
            # waypoint outside the pointing-down workspace (e.g. after a takeover left the arm stretched
            # out): solve for the final goal instead and move there rate-limited in joint space.
            from sim.env import HOME_Q
            home = HOME_Q.copy()
            home[0] = -math.atan2(goal[1], goal[0])
            best = min((self.ik(goal, psi, sd, iters=120, rot_weight=rot_w) for sd in (q, home)),
                       key=lambda r: r[1])
            if best[1] < err:
                step = np.clip(best[0][:ARM] - q[:ARM], -MAX_JOINT_STEP, MAX_JOINT_STEP)
                qs = q.copy()
                qs[:ARM] = q[:ARM] + step
        self.q_cmd = qs.copy()
        out = qs.copy()
        out[5] = grip
        return out


# ---------------------------------------------------------------------- evaluation
def run_episode(env, oracle, seed: int, card: dict | None = None, max_ticks: int | None = None):
    obs = env.reset(seed=seed, card=card)
    oracle.reset()
    T = max_ticks or env.episode_ticks
    ok, reason = env.success()
    first_success = None
    for _ in range(T):
        a = oracle.act(obs)
        obs = env.step(a)
        ok, reason = env.success()
        if ok and oracle.phase == DONE:
            first_success = env.tick
            break
    return {"seed": seed, "success": bool(ok), "reason": reason, "ticks": env.tick,
            "success_tick": first_success, "regrasps": oracle.regrasps, "final_phase": oracle.phase}


def evaluate(n: int, dist: str = "nominal", seed0: int = 0, noise_std: float = 0.0,
             verbose: bool = False) -> dict:
    from sim.cards import sample_card
    from sim.env import So101Env

    env = So101Env(seed=seed0)
    orc = Oracle(env, noise_std=noise_std, noise_seed=seed0)
    rows = []
    t0 = time.time()
    for i in range(n):
        s = seed0 + i
        card = sample_card(s, dist)
        orc.noise_rng = np.random.Generator(np.random.PCG64(s))
        r = run_episode(env, orc, s, card)
        r["perturbations"] = [e["kind"] for e in card.get("perturbations", []) + card.get("faults", [])]
        rows.append(r)
        if verbose and not r["success"]:
            print("FAIL", json.dumps(r))
    k = sum(r["success"] for r in rows)
    reasons: dict[str, int] = {}
    for r in rows:
        if not r["success"]:
            key = r["reason"].split("(")[0]
            reasons[key] = reasons.get(key, 0) + 1
    succ_ticks = [r["success_tick"] for r in rows if r["success_tick"]]
    return {"env": "HOST", "dist": dist, "n": n, "k": k, "rate": k / n, "seed0": seed0,
            "noise_std": noise_std, "failure_reasons": reasons,
            "median_ticks_to_success": float(np.median(succ_ticks)) if succ_ticks else None,
            "mean_regrasps": float(np.mean([r["regrasps"] for r in rows])),
            "wall_s": round(time.time() - t0, 1), "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--dist", default="nominal", choices=["nominal", "perturbed"])
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--noise", type=float, default=0.0, help="DART noise std on executed joint targets (rad)")
    ap.add_argument("--out", default=None, help="write JSON report here")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args(argv)
    res = evaluate(a.n, a.dist, a.seed0, a.noise, a.v)
    summary = {k: v for k, v in res.items() if k != "rows"}
    print(json.dumps(summary, indent=1))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(res, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
