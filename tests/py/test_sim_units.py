import math

import numpy as np

from sim import units


def test_zero_and_ranges():
    assert units.rad_to_ticks(0.0) == 2048
    assert units.ticks_to_rad(2048) == 0.0
    assert units.rad_to_ticks(math.pi / 2) == 3072
    assert units.rad_to_ticks(-math.pi / 2) == 1024
    assert units.rad_to_ticks(10.0) == 4095 and units.rad_to_ticks(-10.0) == 0
    assert abs(units.TICKS_PER_RAD - 4096 / (2 * math.pi)) < 1e-12


def test_roundtrip_error_bounded_by_half_tick():
    q = np.linspace(-3.0, 3.0, 2001)
    back = units.ticks_to_rad(units.rad_to_ticks(q))
    assert np.max(np.abs(back - q)) <= 0.5 * units.RAD_PER_TICK + 1e-12
    t = np.arange(0, 4096)
    assert np.array_equal(units.rad_to_ticks(units.ticks_to_rad(t)), t)


def test_gripper_range_maps_inside_wire_range():
    lo, hi = units.rad_to_ticks(-0.174533), units.rad_to_ticks(1.7453292)
    assert (lo, hi) == (1934, 3186)


def test_sign_magnitude():
    assert units.sm_encode(-5, 15) == 0x8005
    assert units.sm_decode(0x8005, 15) == -5
    assert units.sm_encode(-1000, 10) == 0x400 | 1000
    assert units.sm_decode(0x400 | 1000, 10) == -1000
    assert units.sm_encode(5000, 10) == 1023  # clamps magnitude
    for v in range(-1023, 1024, 7):
        assert units.sm_decode(units.sm_encode(v, 10), 10) == v


def test_load_and_pose_scaling():
    assert units.load_permille(2.94, 2.94) == 1000
    assert units.load_permille(-1.47, 2.94) == -500
    assert units.m_to_um(0.123456) == 123456
    q = units.quat_to_i16([1, 0, 0, 0])
    assert list(q) == [32767, 0, 0, 0]
    q = units.quat_to_i16([-0.5, 0.5, 0.5, 0.5])  # canonicalised to w >= 0
    assert q[0] > 0
    assert np.allclose(units.i16_to_quat(q), [0.5, -0.5, -0.5, -0.5], atol=1e-4)
