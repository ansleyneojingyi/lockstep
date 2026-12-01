"""So101Env: determinism, bit-exact snapshot/restore (incl. RNG + fault/perturbation schedule), torque, faults."""
import numpy as np
import pytest

from sim.cards import nominal_card
from sim.env import HOME_Q, So101Env
from sim.oracle import Oracle
from sim.scene import RENDER_BODIES

CARD = {
    "sim": {"seed": 7},
    "perturbations": [
        {"tick": 12, "kind": "push", "target": "cube", "force": [0.0, 0.3, 0.0], "duration_ticks": 3},
        {"tick": 45, "kind": "friction_drop", "scale": 0.4, "duration_ticks": 20},
        {"tick": 52, "kind": "push", "target": "gripper", "force": [1.0, 0.0, 0.5], "duration_ticks": 4},
        {"tick": 70, "kind": "cube_nudge", "velocity": [0.05, 0.0, 0.0]},
    ],
    "faults": [
        {"tick": 40, "kind": "tracker_latency", "k": 2, "ticks": 10},
        {"tick": 55, "kind": "tracker_dropout", "ticks": 4},
        {"tick": 60, "kind": "servo_no_reply", "id": 2, "ticks": 3},
    ],
}


def rollout(env, orc, n):
    """Returns per-tick raw bytes of (obs fields, qpos, qvel, world poses)."""
    rows = []
    obs = env.obs()
    for _ in range(n):
        obs = env.step(orc.act(obs))
        rows.append(np.concatenate([obs["q"], obs["qd"], obs["cube_pos"], obs["cube_quat"], [obs["cube_valid"]],
                                    env.d.qpos, env.d.qvel, env.world_poses().ravel()]).tobytes())
    return rows


def test_same_seed_bit_identical():
    a, b = So101Env(seed=3, card=CARD), So101Env(seed=3, card=CARD)
    ra = rollout(a, Oracle(a), 90)
    rb = rollout(b, Oracle(b), 90)
    assert ra == rb


def test_different_seed_differs():
    a, b = So101Env(seed=1), So101Env(seed=2)
    assert not np.array_equal(a.obs()["cube_pos"], b.obs()["cube_pos"])


@pytest.mark.parametrize("snap_tick", [5, 41, 50, 56])  # before/inside scheduled events, mid-fault, mid-push
def test_snapshot_restore_bit_exact(snap_tick):
    env = So101Env(seed=11, card=CARD)
    orc = Oracle(env)
    rollout(env, orc, snap_tick)
    snap, osnap = env.snapshot(), orc.state()
    ref = rollout(env, orc, 60)
    # restore in place
    env.restore(snap)
    orc.set_state(osnap)
    assert rollout(env, orc, 60) == ref
    # restore into a different env instance that was reset with other cube size/mass/friction
    env2 = So101Env(seed=999)
    orc2 = Oracle(env2)
    env2.restore(snap)
    orc2.set_state(osnap)
    assert rollout(env2, orc2, 60) == ref


def test_snapshot_includes_rng_and_schedule():
    env = So101Env(seed=5, card=CARD)
    s = env.snapshot()
    env.step(env.obs()["q"])
    st1 = env.rng.bit_generator.state
    env.restore(s)
    assert len(env.pending) == len(CARD["perturbations"]) + len(CARD["faults"])
    env.step(env.obs()["q"])
    assert env.rng.bit_generator.state == st1


def test_card_init_overrides():
    card = nominal_card(1)
    card["sim"]["init"] = {"cube_pos": [0.2, 0.05], "cube_yaw": 0.0, "target": [0.18, -0.1], "q0": HOME_Q.tolist(),
                           "cube_half": 0.015, "cube_mass": 0.05}
    env = So101Env(seed=0, card=card)
    o = env.obs()
    assert np.allclose(o["target"], [0.18, -0.1, 0.0])
    assert abs(env.true_state()["cube_pos"][0] - 0.2) < 1e-3
    assert env.m.geom_size[env.cube_geom][0] == 0.015
    assert np.allclose(o["q"], HOME_Q)


def test_tracker_faults():
    env = So101Env(seed=2)
    q = env.obs()["q"]
    env.apply_fault("tracker_dropout", ticks=3)
    o = env.obs()
    assert o["cube_valid"] == 0
    for _ in range(3):
        o = env.step(q)
    assert o["cube_valid"] == 1
    env.apply_fault("tracker_invalid", ticks=1)
    assert env.obs()["cube_valid"] == 0 and np.all(env.obs()["cube_pos"] == 0)
    env.step(q)
    # latency: push the cube and check the tracker lags by k ticks
    env.apply_fault("tracker_latency", k=3, ticks=20)
    env.apply_perturbation("cube_nudge", velocity=[0.2, 0, 0])
    true_x, seen_x = [], []
    for _ in range(8):
        o = env.step(q)
        true_x.append(env.true_state()["cube_pos"][0])
        seen_x.append(o["cube_pos"][0])
    assert abs(seen_x[6] - true_x[3]) < 0.002  # tracker noise sigma 0.3 mm


def test_servo_no_reply_freezes_reported_joint():
    env = So101Env(seed=2)
    q0 = env.obs()["q"]
    env.apply_fault("servo_no_reply", id=1, ticks=5)
    goal = q0.copy()
    goal[0] += 0.3
    for _ in range(4):
        o = env.step(goal)
    assert o["q"][0] == q0[0]
    assert env.true_state()["qpos"][0] > q0[0] + 0.2
    assert env.servo_silent(1)
    for _ in range(2):
        o = env.step(goal)
    assert not env.servo_silent(1) and o["q"][0] > q0[0] + 0.2


def test_torque_off_is_passive():
    env = So101Env(seed=4)
    q0 = env.obs()["q"]
    for _ in range(10):
        env.step(q0)
    held = env.obs()["q"]
    assert np.max(np.abs(held[:4] - q0[:4])) < 0.02
    env.set_torque([False] * 6)
    for _ in range(20):
        o = env.step(q0)
    assert np.max(np.abs(o["q"][1:4] - q0[1:4])) > 0.1  # arm sags under gravity
    env.set_torque([True] * 6)
    q_now = env.obs()["q"]
    assert np.allclose(env.d.ctrl[:6], q_now, atol=1e-12)  # enable-at-present, no lurch


def test_world_poses_shape_and_recording(tmp_path):
    from sim.recorder import load_poses
    env = So101Env(seed=1)
    wp = env.world_poses()
    assert wp.shape == (len(RENDER_BODIES), 7)
    path = tmp_path / "real.f32"
    env.start_record(str(path))
    for _ in range(5):
        env.step(env.obs()["q"])
    info = env.stop_record()
    assert info["frames"] == 6
    arr = load_poses(path, len(RENDER_BODIES))
    assert arr.shape == (6, len(RENDER_BODIES), 7) and arr.dtype == np.float32
    assert np.allclose(arr[-1], env.world_poses().astype(np.float32))


def test_success_predicate_reasons():
    env = So101Env(seed=0)
    ok, reason = env.success()
    assert not ok and reason.startswith("cube_not_in_target")
    # place the cube on the target by hand: then success requires the arm to be retreated
    a = env.cube_qadr
    env.d.qpos[a:a + 2] = env.target[:2]
    env.d.qvel[:] = 0
    import mujoco
    mujoco.mj_forward(env.m, env.d)
    ok, reason = env.success()
    assert ok, reason


def test_restore_reproduces_every_model_array():
    """Guard: the snapshot's model record must cover every model field reset() changes."""
    a = So101Env(seed=11, card=CARD)
    for _ in range(46):  # past the friction drop
        a.step(a.obs()["q"])
    s = a.snapshot()
    b = So101Env(seed=999)
    b.restore(s)
    diffs = [n for n in dir(a.m) if not n.startswith("_")
             and isinstance(getattr(a.m, n, None), np.ndarray)
             and not np.array_equal(getattr(a.m, n), getattr(b.m, n))]
    assert diffs == []
