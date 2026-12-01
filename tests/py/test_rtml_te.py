"""RT-ML: unit parity of core/temporal_ens.c (via lspy) with ml/rollout.py's TemporalEnsembler and ask rule.
Every comparison is bit-exact (np.array_equal on float64 / ==), not approximate."""
import numpy as np
import pytest

from lspy import lockstep_c as lc
from ml.common import H, NJ
from ml.rollout import TemporalEnsembler

pytest.importorskip("ctypes")


def _bits(a) -> bytes:
    return np.ascontiguousarray(a, np.float64).tobytes()


@pytest.mark.parametrize("m", [-0.5, 0.01, 0.1, 0.5, -0.25, 0.0, 1.0, -1.3])
def test_weights_match_numpy_exp(m):
    w_np = np.exp(-m * np.arange(H))
    w_c = np.array([lc.te_exp(-m * float(i)) for i in range(H)])
    assert _bits(w_np) == _bits(w_c)


def test_exp_sweep_correctly_rounded():
    """ls_te_exp is correctly rounded (checked against 60-digit decimal). numpy's exp (platform libm) is not
    always: the ensembling weights are bit-identical to numpy only where libm is correctly rounded, which holds
    for every te_m candidate ML used (test_weights_match_numpy_exp); mismatches elsewhere are libm's error."""
    from decimal import Decimal, getcontext
    getcontext().prec = 60
    rng = np.random.default_rng(1)
    xs = np.concatenate([rng.uniform(-10, 10, 20000), rng.uniform(-700, 700, 2000), -0.5 * np.arange(-9, 10)])
    c = np.array([lc.te_exp(float(x)) for x in xs])
    true = np.array([float(Decimal(float(x)).exp()) for x in xs])
    assert int(np.sum(c != true)) == 0
    print(f"numpy exp differs from correctly rounded on {int(np.sum(np.exp(xs) != true))}/{xs.size} inputs")


def test_np_sum_order_matches_numpy():
    rng = np.random.default_rng(2)
    for n in list(range(0, 20)) + [127, 128, 129, 300]:
        for _ in range(200):
            a = rng.standard_normal(n) * np.exp(rng.uniform(-20, 20, n))
            assert _bits([lc.np_sum_c(a)]) == _bits([a.sum()]), n


@pytest.mark.parametrize("mode,m", [("te", -0.5), ("te", 0.01), ("te", 0.5), ("latest", 0.01)])
def test_ensembler_random_stream(mode, m):
    rng = np.random.default_rng(3)
    py, c = TemporalEnsembler(H, m, mode), lc.TemporalEnsemblerC(H, m, mode)
    t = 0
    for step in range(3000):
        if rng.random() < 0.02:
            py.reset(); c.reset()
        t += 1 if rng.random() < 0.9 else int(rng.integers(2, 14))   # occasional missed ticks / long gaps
        chunk32 = (rng.standard_normal((H, NJ)) * 0.7).astype(np.float32)
        py.add(t, np.asarray(chunk32, np.float64))                   # as rollout: mean64 = float64(mean)
        c.add(t, chunk32)                                            # as policy_main: ls_te_add(float*)
        assert _bits(py.action(t)) == _bits(c.action(t)), step
        assert _bits(py.plan(t)) == _bits(c.plan(t)), step
        assert _bits(py.plan(t, upto=t - 1)) == _bits(c.plan(t, upto=t - 1)), step


def test_help_decider_matches_rollout_rule():
    rng = np.random.default_rng(4)
    thr, window, refr = 0.6775224804878235, 3, 20
    hd = lc.HelpDeciderC(thr, window, refr)
    scores, refr_until = [], -1
    for t in range(5000):
        if rng.random() < 0.01:
            scores = []; hd.reset_scores()
        s = float(np.float32(rng.gamma(1.0, 0.4)))
        scores.append(s)
        sw = float(np.mean(scores[-window:]))                        # ml/rollout.py run_episode
        ask_py = sw > thr and t >= refr_until
        if ask_py:
            refr_until = t + refr
        ask_c, sw_c = hd.step(t, s, as_float32=True)
        assert _bits([sw]) == _bits([sw_c]) and ask_py == ask_c, t
    never = lc.HelpDeciderC(None)
    assert not any(never.step(t, 1e9)[0] for t in range(10))
