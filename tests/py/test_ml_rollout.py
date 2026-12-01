"""ML: temporal ensembling math, rollout smoke test with oracle takeover, retrain sample construction."""
import numpy as np

from ml.common import H, NJ
from ml.retrain import _chunks, _segments
from ml.rollout import TemporalEnsembler


def test_temporal_ensembler_weights():
    te = TemporalEnsembler(H, m=0.5)
    c0 = np.zeros((H, NJ))
    c1 = np.ones((H, NJ))
    te.add(0, c0)
    np.testing.assert_array_equal(te.action(0), c0[0])
    te.add(1, c1)
    w = np.exp(-0.5 * np.arange(2))  # oldest first
    np.testing.assert_allclose(te.action(1), (w[0] * 0 + w[1] * 1) / w.sum())
    plan = te.plan(1, upto=0)
    np.testing.assert_array_equal(plan[:H - 1], 0)
    assert np.isnan(plan[H - 1, 0])
    for t in range(2, 2 + H):
        te.add(t, c1)
    assert all(b > 1 + H - H for b, _ in te.buf)
    latest = TemporalEnsembler(H, mode="latest")
    latest.add(0, c0)
    latest.add(1, c1)
    np.testing.assert_array_equal(latest.action(1), c1[0])


def test_segments_and_chunks():
    assert _segments(np.array([0, 1, 1, 0, 1], bool)) == [(1, 3), (4, 5)]
    lab = np.arange(8 * 6, dtype=np.float32).reshape(8, 6)
    Y, M = _chunks(lab, 2, 5)
    assert Y.shape == (3, H * NJ) and M.shape == (3, H)
    np.testing.assert_array_equal(M[0, :3], 1)
    assert M[0, 3:].sum() == 0 and M[2, 0] == 1 and M[2, 1:].sum() == 0
    np.testing.assert_array_equal(Y[0, :6], lab[2])


def test_rollout_smoke(tmp_path):
    from ml.datagen import demo_episode
    from ml.rollout import Backend, RolloutConfig, run_episode
    from ml.train import TrainConfig, train
    from sim.cards import sample_card
    from sim.env import So101Env
    e = demo_episode((11, "nominal", 0.01))
    d = {"X": e["X"], "Y": e["Y"], "EP": np.zeros(len(e["X"]), np.int32)}
    train(d, TrainConfig(n_members=2, hidden=[16, 16], steps=20, batch=16, warmup=5, log_every=10, threads=1),
          tmp_path, verbose=False)
    be = Backend(tmp_path / "policy.lsw")
    env = So101Env(seed=0)
    cfg = RolloutConfig(threshold=0.0, takeover="oracle", takeover_ticks=5, max_ticks=40, fork_verdicts=True)
    r = run_episode(env, be, 5, sample_card(5, "nominal"), cfg)
    tr = r["trace"]
    assert len(tr["SRC"]) == r["ticks"] or r["success"]
    assert r["n_asks"] >= 1 and tr["SRC"][0] == 1 and np.isfinite(tr["LAB"][0]).all()
    assert all(a["verdict"] in ("JUSTIFIED", "UNNECESSARY", "TOO_LATE") for a in r["asks"])
