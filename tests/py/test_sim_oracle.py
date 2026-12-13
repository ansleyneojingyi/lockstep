"""Oracle smoke tests: nominal success, recovery from a mid-transport drop, recovery from arbitrary states."""
import numpy as np

from sim.cards import sample_card
from sim.env import So101Env
from sim.oracle import DONE, Oracle, run_episode


def test_nominal_smoke():
    env = So101Env(seed=0)
    orc = Oracle(env)
    res = [run_episode(env, orc, s, sample_card(s, "nominal")) for s in range(1000, 1020)]
    assert sum(r["success"] for r in res) >= 19, [r for r in res if not r["success"]]


def test_perturbed_smoke():
    env = So101Env(seed=0)
    orc = Oracle(env)
    res = [run_episode(env, orc, s, sample_card(s, "perturbed")) for s in range(2000, 2020)]
    assert sum(r["success"] for r in res) >= 17, [r for r in res if not r["success"]]


def test_regrasp_after_forced_drop():
    """Open the gripper mid-transport (as if a human forced a release); the oracle must re-grasp."""
    env = So101Env(seed=21)
    orc = Oracle(env)
    obs = env.obs()
    dropped = False
    for _ in range(400):
        a = orc.act(obs)
        if orc.phase == "transport" and not dropped and env.true_state()["cube_pos"][2] > 0.04:
            for _ in range(10):  # 0.5 s of "open" overriding the expert
                a2 = a.copy()
                a2[5] = 1.2
                obs = env.step(a2)
            dropped = True
            continue
        obs = env.step(a)
        ok, _ = env.success()
        if ok and orc.phase == DONE:
            break
    assert dropped
    assert orc.regrasps >= 1
    assert env.success()[0], env.success()


def test_recovers_from_random_arbitrary_states():
    """Start from a random joint configuration with a fresh oracle (no memory) -> still completes."""
    rng = np.random.default_rng(0)
    wins = 0
    for s in range(10):
        env = So101Env(seed=300 + s)
        lo, hi = env.m.jnt_range[:6, 0], env.m.jnt_range[:6, 1]
        q = env.obs()["q"] + rng.uniform(-0.6, 0.6, 6)
        q = np.clip(q, lo * 0.8, hi * 0.8)
        for _ in range(20):  # drive the arm to the random pose
            env.step(q)
        orc = Oracle(env)
        obs = env.obs()
        for _ in range(350):
            obs = env.step(orc.act(obs))
            if env.success()[0] and orc.phase == DONE:
                wins += 1
                break
    assert wins >= 9


def test_dart_noise_labels():
    env = So101Env(seed=1)
    orc = Oracle(env, noise_std=0.02, noise_seed=5)
    obs = env.obs()
    ex, lab = orc.act_with_label(obs)
    assert not np.allclose(ex, lab)
    assert np.std(ex - lab) < 0.1


def test_fresh_oracle_takes_over_with_cube_in_hand():
    """Hand-back mid-transport to an oracle with no memory: it must carry on, not drop and regrasp."""
    env = So101Env(seed=8)
    orc = Oracle(env)
    obs = env.obs()
    for _ in range(200):
        obs = env.step(orc.act(obs))
        if orc.phase == "transport" and env.true_state()["cube_pos"][2] > 0.04:
            break
    assert orc.phase == "transport"
    fresh = Oracle(env)
    fresh.grip_cmd = 0.9  # it does not know the gripper is closed
    for _ in range(200):
        obs = env.step(fresh.act(obs))
        if env.success()[0] and fresh.phase == DONE:
            break
    assert env.success()[0] and fresh.regrasps == 0, (env.success(), fresh.phase_log)
