"""HELP-IQ: unit tests of the counterfactual first-ask protocol (evalx/helpeval.py) and the .lsh round trip,
on synthetic episodes (test doubles, tests/ only)."""
from __future__ import annotations

import numpy as np

from evalx import helpeval as he


def _eps():
    # 4 episodes: two fail (run to 400), two succeed early. score rises late in the failures.
    eps = []
    for i, (succ, T) in enumerate([(False, 400), (False, 400), (True, 120), (True, 200)]):
        s = np.zeros(T)
        if not succ:
            s[150:] = 5.0
        s[10] = 1.0
        eps.append({"seed": i, "success": succ, "ticks": T, "scores": {"d": s}})
    return eps


def test_first_ask_only_and_clock_is_deadline():
    eps = _eps()
    assert he.first_ask(eps[0], "d", 2.0) == 150
    assert he.first_ask(eps[2], "d", 2.0) is None
    assert he.first_ask(eps[2], "clock", 150) is None and he.first_ask(eps[0], "clock", 150) == 150


def test_calibrate_budget_is_upper_bound():
    eps = _eps()
    thr, r = he.calibrate(eps, "d", 0.5)
    assert r <= 0.5 and he.first_ask(eps[0], "d", thr) is not None
    D, rc = he.calibrate(eps, "clock", 0.5)
    assert rc <= 0.5 and D >= 200


def test_metrics_rescue_and_harm():
    eps = _eps()
    asks = [150, None, 50, None]
    cf = {"out": {(0, 150): (True, 300, 20), (2, 50): (False, None, 20)}}
    m = he.metrics_from(he.outcome_matrix(eps, asks, cf))
    assert m["rescues"] == 1 and m["harms"] == 1 and m["n_asks"] == 2
    assert m["net_rescue_per_ask"] == 0.0 and m["success_rate"] == 0.5


def test_lsh_roundtrip_and_c_matches(tmp_path):
    from ml.help_head import CHead, Head
    rng = np.random.default_rng(0)
    dims = [27, 8, 1]
    h = Head(dims, [rng.normal(size=(8, 27)).astype(np.float32), rng.normal(size=(1, 8)).astype(np.float32)],
             [rng.normal(size=8).astype(np.float32), rng.normal(size=1).astype(np.float32)],
             rng.normal(size=27), np.abs(rng.normal(size=27)) + 0.5, rng.normal(size=25), np.abs(rng.normal(size=25)) + 0.5,
             True, 0.25)
    p = h.save(tmp_path / "h.lsh")
    h2 = Head.load(p)
    assert h2.to_bytes() == h.to_bytes() and h2.threshold == 0.25
    c = CHead(p)
    X = rng.normal(size=(500, 25)).astype(np.float32)
    t = rng.integers(0, 400, 500)
    sw = np.abs(rng.normal(size=500))
    ref = h.score_trace(X, t, sw).astype(np.float32)
    got = np.array([c.score(X[i], t[i], sw[i]) for i in range(500)], np.float32)
    assert np.array_equal(ref.view(np.uint32), got.view(np.uint32))
