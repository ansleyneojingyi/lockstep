"""Unit conversions between MuJoCo joint space and the Feetech STS wire format (CONTRACTS §1, §2).

Position: ticks 0..4095, 2048 == joint zero of the MuJoCo model, 4096 ticks == 2*pi rad.
The gripper uses the same linear mapping onto its joint (range -0.1745..1.7453 rad -> ticks 1934..3186).
Speed:  i16 ticks/s, sign-magnitude with sign bit 15 (STS series encoding, see LeRobot tables @d0bb6ba).
Load:   i16 per-mille (0.1 %) of max actuator force, sign-magnitude with sign bit 10.
Pose tracker positions: micrometres (i32); quaternion components scaled by 32767 (i16).
"""
from __future__ import annotations

import math

import numpy as np

TICKS_PER_REV = 4096
TICK_ZERO = 2048
TICKS_PER_RAD = TICKS_PER_REV / (2.0 * math.pi)  # == LS_TICKS_PER_RAD in core/sts_proto.h
RAD_PER_TICK = 1.0 / TICKS_PER_RAD
TICK_MIN, TICK_MAX = 0, 4095

SPEED_SIGN_BIT = 15
LOAD_SIGN_BIT = 10
QUAT_SCALE = 32767
UM_PER_M = 1_000_000


def rad_to_ticks(q):
    """rad -> integer ticks (rounded half to even via np.rint on float64, as core/sts_proto.c (SYS-3), clamped to 0..4095)."""
    t = np.rint(np.asarray(q, dtype=np.float64) * TICKS_PER_RAD) + TICK_ZERO
    t = np.clip(t, TICK_MIN, TICK_MAX).astype(np.int64)
    return int(t) if t.ndim == 0 else t


def ticks_to_rad(t):
    r = (np.asarray(t, dtype=np.float64) - TICK_ZERO) * RAD_PER_TICK
    return float(r) if r.ndim == 0 else r


def radps_to_ticksps(qd):
    v = np.rint(np.asarray(qd, dtype=np.float64) * TICKS_PER_RAD).astype(np.int64)
    v = np.clip(v, -32767, 32767)
    return int(v) if v.ndim == 0 else v


def ticksps_to_radps(v):
    r = np.asarray(v, dtype=np.float64) * RAD_PER_TICK
    return float(r) if r.ndim == 0 else r


# ---- sign-magnitude (Feetech "scs_toscs"/"scs_tohost") ----
def sm_encode(value: int, sign_bit: int) -> int:
    """Signed int -> unsigned sign-magnitude word with the sign at `sign_bit`."""
    value = int(value)
    mag_max = (1 << sign_bit) - 1
    mag = min(abs(value), mag_max)
    return (mag | (1 << sign_bit)) if value < 0 else mag


def sm_decode(word: int, sign_bit: int) -> int:
    word = int(word)
    mag = word & ((1 << sign_bit) - 1)
    return -mag if word & (1 << sign_bit) else mag


def load_permille(force: float, force_max: float) -> int:
    """Actuator force -> signed per-mille of max (clamped to +-1000)."""
    if force_max <= 0:
        return 0
    v = int(round(1000.0 * float(force) / float(force_max)))
    return max(-1000, min(1000, v))


def m_to_um(x):
    v = np.rint(np.asarray(x, dtype=np.float64) * UM_PER_M).astype(np.int64)
    v = np.clip(v, -(2**31), 2**31 - 1)
    return int(v) if v.ndim == 0 else v


def um_to_m(v):
    r = np.asarray(v, dtype=np.float64) / UM_PER_M
    return float(r) if r.ndim == 0 else r


def quat_to_i16(qwxyz):
    q = np.asarray(qwxyz, dtype=np.float64)
    n = np.linalg.norm(q)
    if n > 0:
        q = q / n
    if q[0] < 0:  # canonical hemisphere (w >= 0)
        q = -q
    return np.clip(np.rint(q * QUAT_SCALE), -32767, 32767).astype(np.int64)


def i16_to_quat(v):
    q = np.asarray(v, dtype=np.float64) / QUAT_SCALE
    n = np.linalg.norm(q)
    return q / n if n > 0 else q
