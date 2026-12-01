"""ML: .lsw export round-trip and parity (PyTorch vs numpy C-order reference vs C library)."""
import struct

import numpy as np
import pytest
import torch

from ml.export import contract_layers, lsw_bytes
from ml.model import EnsembleMLP, Normalizer, predict_abs
from ml.ref_forward import forward_exact, forward_fast, obs_to_input, parse_lsw


def _toy(seed=0, M=3, hidden=(32, 32)):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(500, 25)).astype(np.float32)
    X[:, 24] = 1.0
    Y = (np.repeat(X[:, :6], 10, axis=1) + 0.1 * rng.normal(size=(500, 60))).astype(np.float32)
    norm = Normalizer.fit(X, Y)
    model = EnsembleMLP(M, hidden=list(hidden), seeds=[seed * 10 + m for m in range(M)])
    with torch.no_grad():  # make the passthrough matter: non-trivial weights
        for W in model.W:
            W.mul_(1.5)
    return model, norm, X


def test_header_and_roundtrip():
    model, norm, X = _toy()
    dims, members = contract_layers(model, norm)
    raw = lsw_bytes(dims, members, norm)
    assert raw[:8] == b"LSMLP001"
    M, L = struct.unpack_from("<II", raw, 8)
    assert (M, L) == (3, 3)
    assert list(struct.unpack_from("<4I", raw, 16)) == [25, 32 + 12, 32 + 12, 60]
    assert struct.unpack_from("<II", raw, 32) == (25, 60)
    p = parse_lsw(raw)
    np.testing.assert_array_equal(p["in_mean"], norm.in_mean)
    np.testing.assert_array_equal(p["out_std"], norm.out_std)
    for m in range(M):
        for l_ in range(L):
            np.testing.assert_array_equal(p["W"][m][l_], members[m][l_][0])
    expected = 8 + 8 + 4 * (L + 1) + 8 + 4 * (2 * 25 + 2 * 60) + sum(
        4 * (W.size + b.size) for mem in members for W, b in mem)
    assert len(raw) == expected
    with pytest.raises(ValueError):
        parse_lsw(raw + b"\0\0\0\0")
    with pytest.raises(ValueError):
        parse_lsw(b"XXXXXXXX" + raw[8:])


def test_torch_vs_ref_parity_residual_passthrough():
    model, norm, X = _toy(1)
    p = parse_lsw(lsw_bytes(*contract_layers(model, norm), norm))
    mem_r, mu_r, sc_r = forward_exact(p, X)
    mem_t = predict_abs(model, norm, X).transpose(1, 0, 2).reshape(mem_r.shape)
    assert np.max(np.abs(mem_t - mem_r)) < 2e-5
    mem_f, mu_f, sc_f = forward_fast(p, X)
    assert np.max(np.abs(mem_f - mem_r)) < 2e-5
    np.testing.assert_allclose(sc_f, sc_r, rtol=1e-4, atol=1e-7)


def test_ref_matches_c_library_bitwise():
    lc = pytest.importorskip("lspy.lockstep_c")
    try:
        lc.lib()
    except FileNotFoundError:
        pytest.skip("build/host/libls_core not built")
    model, norm, X = _toy(2, M=5, hidden=(64, 64, 64))
    raw = lsw_bytes(*contract_layers(model, norm), norm)
    p = parse_lsw(raw)
    c = lc.Mlp(raw)
    mem_r, mu_r, sc_r = forward_exact(p, X[:200])
    for i in range(200):
        mem_c, mu_c, sc_c = c.forward(X[i])
        assert np.array_equal(mem_c, mem_r[i])
        assert np.array_equal(mu_c, mu_r[i])
        assert np.float32(sc_c) == sc_r[i]


def test_obs_to_input_matches_c():
    lc = pytest.importorskip("lspy.lockstep_c")
    try:
        lc.lib()
    except FileNotFoundError:
        pytest.skip("build/host/libls_core not built")
    rng = np.random.default_rng(3)
    for _ in range(300):
        qt = rng.normal(size=4)
        obs = {"q": rng.normal(size=6), "qd": rng.normal(size=6), "cube_pos": rng.normal(size=3) * 0.2,
               "cube_quat": qt / np.linalg.norm(qt), "cube_valid": int(rng.integers(0, 2)),
               "target": rng.normal(size=3) * 0.2}
        assert np.array_equal(obs_to_input(obs), lc.obs_to_input(obs))
