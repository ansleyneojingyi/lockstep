"""ML: split-conformal quantile math and budget thresholds."""
import math

import numpy as np

from ml.calibrate import auroc, budget_threshold, conformal_threshold, mean_asks


def test_conformal_index():
    s = np.arange(1, 10, dtype=float)  # n=9
    thr, k, n = conformal_threshold(s, 0.1)
    assert (k, n) == (9, 9) and thr == 9.0  # ceil(10*0.9)=9
    thr, k, n = conformal_threshold(np.arange(1, 9, dtype=float), 0.1)  # n=8: ceil(9*0.9)=9>8
    assert k == 9 and math.isinf(thr)
    thr, k, n = conformal_threshold(np.arange(100, dtype=float)[::-1], 0.2)  # ceil(101*0.8)=81
    assert k == 81 and thr == 80.0


def test_conformal_coverage_simulation():
    rng = np.random.default_rng(0)
    alpha, n, miss, trials = 0.1, 50, 0, 4000
    for _ in range(trials):
        cal = rng.random(n)
        thr, _, _ = conformal_threshold(cal, alpha)
        miss += rng.random() > thr
    # marginal guarantee P(new > thr) <= alpha (exact: 1 - ceil(51*0.9)/51 = 5/51 = 0.098)
    assert miss / trials <= alpha + 0.015


def test_budget_threshold():
    rng = np.random.default_rng(1)
    scores = [rng.random(100) for _ in range(30)]
    for b in (0.5, 1.0, 2.0):
        thr, m = budget_threshold(scores, b, refractory=20)
        assert m <= b
        vals = np.unique(np.concatenate(scores))
        lower = vals[vals < thr]
        if len(lower):
            assert mean_asks(scores, lower[-1], 20) > b


def test_auroc():
    assert auroc([2, 3], [0, 1]) == 1.0
    assert auroc([0], [0]) == 0.5


def test_mcnemar_and_wilson():
    from ml.common import wilson
    from ml.compare import mcnemar_exact
    assert mcnemar_exact(0, 0) == 1.0
    assert abs(mcnemar_exact(1, 9) - 2 * 11 / 1024) < 1e-12
    lo, hi = wilson(412, 500)
    assert 0.788 < lo < 0.789 and 0.854 < hi < 0.855
