"""ML: seeded determinism of demo generation and training (bit-identical .lsw)."""
import numpy as np

from ml.datagen import chunk_labels, demo_episode
from ml.train import TrainConfig, train


def test_chunk_labels():
    lab = np.arange(4 * 6, dtype=np.float32).reshape(4, 6)
    Y = chunk_labels(lab, 3)
    assert Y.shape == (4, 18)
    np.testing.assert_array_equal(Y[3].reshape(3, 6), np.stack([lab[3]] * 3))
    np.testing.assert_array_equal(Y[1].reshape(3, 6), lab[1:4])


def test_demo_episode_deterministic():
    a = demo_episode((123, "nominal", 0.01))
    b = demo_episode((123, "nominal", 0.01))
    assert a["success"] == b["success"]
    np.testing.assert_array_equal(a["X"], b["X"])
    np.testing.assert_array_equal(a["Y"], b["Y"])


def _data():
    eps = [demo_episode((s, "nominal", 0.01)) for s in (7, 8)]
    return {"X": np.concatenate([e["X"] for e in eps]), "Y": np.concatenate([e["Y"] for e in eps]),
            "EP": np.concatenate([np.full(len(e["X"]), i, np.int32) for i, e in enumerate(eps)])}


def test_train_deterministic(tmp_path):
    d = _data()
    cfg = dict(n_members=2, hidden=[32, 32], steps=60, batch=32, warmup=10, log_every=30, threads=1)
    r1 = train(d, TrainConfig(**cfg), tmp_path / "a", verbose=False)
    r2 = train(d, TrainConfig(**cfg), tmp_path / "b", verbose=False)
    assert r1["lsw"]["sha256"] == r2["lsw"]["sha256"]
    assert (tmp_path / "a" / "policy.lsw").read_bytes() == (tmp_path / "b" / "policy.lsw").read_bytes()
    r3 = train(d, TrainConfig(**{**cfg, "seed": 1}), tmp_path / "c", verbose=False)
    assert r3["lsw"]["sha256"] != r1["lsw"]["sha256"]
    assert r1["parity_torch_vs_ref_max_abs_rad"] < 1e-4
