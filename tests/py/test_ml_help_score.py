"""ML: help score = mean_{h,j} var_m(a_m[h][j]) / out_std[h*6+j]^2 (CONTRACTS §5) and ask counting."""
import numpy as np
import pytest

from ml.help_scores import count_asks, reversal_score, windowed
from ml.ref_forward import forward_exact, help_score_from_members, parse_lsw
from tests.py.test_ml_export import _toy
from ml.export import contract_layers, lsw_bytes


def test_formula_against_float64():
    rng = np.random.default_rng(0)
    members = rng.normal(size=(5, 10, 6)).astype(np.float32)
    out_std = rng.uniform(0.05, 0.5, size=60).astype(np.float32)
    s = help_score_from_members(members, out_std)
    m64 = members.astype(np.float64).reshape(5, 60)
    expect = np.mean(m64.var(axis=0, ddof=0) / out_std.astype(np.float64) ** 2)
    assert abs(float(s) - expect) / expect < 1e-5


def test_identical_members_score_zero_and_forward_consistency():
    members = np.tile(np.arange(60, dtype=np.float32).reshape(1, 10, 6), (5, 1, 1))
    assert float(help_score_from_members(members, np.ones(60, np.float32))) == 0.0
    model, norm, X = _toy(4)
    p = parse_lsw(lsw_bytes(*contract_layers(model, norm), norm))
    mem, mu, sc = forward_exact(p, X[:50])
    sc2 = help_score_from_members(mem, p["out_std"])
    assert np.array_equal(sc, sc2)  # same exact C order


def test_c_score_matches_formula():
    lc = pytest.importorskip("lspy.lockstep_c")
    try:
        lc.lib()
    except FileNotFoundError:
        pytest.skip("C library not built")
    model, norm, X = _toy(5)
    raw = lsw_bytes(*contract_layers(model, norm), norm)
    c = lc.Mlp(raw)
    p = parse_lsw(raw)
    for i in range(50):
        mem, _, sc = c.forward(X[i])
        assert np.float32(sc) == help_score_from_members(mem, p["out_std"])


def test_windowed_and_asks():
    s = np.array([0, 0, 1, 1, 1, np.nan, 1, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])
    w = windowed(s, 3)
    assert np.isnan(w[5]) and w[6] == 1.0 and abs(w[3] - 2 / 3) < 1e-12
    asks = count_asks(np.nan_to_num(s), 0.5, refractory=20)
    assert asks == [2, 22]
    assert count_asks(s, 2.0) == []


def test_reversal():
    a = np.zeros((12, 6))
    a[:, 0] = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
    r = reversal_score(a * 0.01, window=10)
    assert r[-1] == pytest.approx(10 / 60)
