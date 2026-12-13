"""EVAL-2: hybrid "deadline OR head" help detector - first-ask protocol, calibration, LSHELP02 file format (Python
and C loaders), shadow-runtime rule. Synthetic episodes and random heads are test doubles (tests/ only)."""
from __future__ import annotations

import ctypes

import numpy as np
import pytest

from evalx import helpeval as he


def _eps():
    eps = []
    for i, (succ, T) in enumerate([(False, 400), (False, 400), (True, 120), (True, 200), (True, 90), (True, 100)]):
        s = np.zeros(T)
        if i == 0:
            s[150:] = 5.0          # the head sees failure 0 early; failure 1 only the deadline catches
        s[10] = 1.0
        eps.append({"seed": i, "success": succ, "ticks": T, "scores": {"askvalue": s, "risk": s}})
    return eps


def test_hybrid_first_ask_is_min_of_head_and_deadline():
    e = _eps()
    assert he.first_ask(e[0], "deadline_or_askvalue", (300, 2.0)) == 150
    assert he.first_ask(e[1], "deadline_or_askvalue", (300, 2.0)) == 300
    assert he.first_ask(e[2], "deadline_or_askvalue", (300, 2.0)) is None      # finished before D
    assert he.first_ask(e[1], "deadline_or_askvalue", (None, 2.0)) is None     # no deadline = pure head
    assert he.first_ask(e[0], "deadline_or_askvalue", (None, 2.0)) == he.first_ask(e[0], "askvalue", 2.0)


def test_calibrate_hybrid_budget_and_infeasible():
    e = _eps()
    assert he.calibrate_hybrid(e, "askvalue", 100, 0.5) is None                 # 4 of 6 still running at 100 > 3
    thr, r = he.calibrate_hybrid(e, "askvalue", 300, 0.5)
    asks = [he.first_ask(x, "deadline_or_askvalue", (300, thr)) for x in e]
    assert r <= 0.5 and np.mean([a is not None for a in asks]) == pytest.approx(r)
    # no deadline: identical to the pure head's calibration
    assert he.calibrate_hybrid(e, "askvalue", None, 0.5)[0] == he.calibrate(e, "askvalue", 0.5)[0]


def _head(deadline=-1.0, thr=0.25):
    from ml.help_head import Head
    rng = np.random.default_rng(1)
    return Head([27, 8, 1], [rng.normal(size=(8, 27)).astype(np.float32), rng.normal(size=(1, 8)).astype(np.float32)],
                [rng.normal(size=8).astype(np.float32), rng.normal(size=1).astype(np.float32)],
                rng.normal(size=27), np.abs(rng.normal(size=27)) + 0.5, rng.normal(size=25),
                np.abs(rng.normal(size=25)) + 0.5, True, thr, deadline)


def test_lsh_v1_unchanged_and_v2_roundtrip(tmp_path):
    from ml.help_head import CHead, Head
    h1 = _head()
    assert h1.to_bytes()[:8] == b"LSHELP01"                                  # no deadline -> old format, old size
    h2 = _head(deadline=275.0)
    raw = h2.to_bytes()
    assert raw[:8] == b"LSHELP02" and len(raw) == len(h1.to_bytes()) + 8
    p = tmp_path / "h.lsh"
    p.write_bytes(raw)
    back = Head.load(p)
    assert back.deadline == 275.0 and back.deadline_ticks() == 275 and back.to_bytes() == raw
    c = CHead(p)                                                              # C loader accepts LSHELP02
    X = np.random.default_rng(2).normal(size=(50, 25)).astype(np.float32)
    got = np.array([c.score(X[i], i, 0.1) for i in range(50)], np.float32)
    assert np.array_equal(got.view(np.uint32), h2.score_trace(X, np.arange(50), np.full(50, 0.1)).astype(np.float32).view(np.uint32))
    L = c._L
    L.ls_hh_deadline_due.argtypes = [ctypes.c_void_p, ctypes.c_int64]
    L.ls_hh_deadline_due.restype = ctypes.c_int
    assert L.ls_hh_deadline_due(c._h, 274) == 0 and L.ls_hh_deadline_due(c._h, 275) == 1
    c1 = CHead(h1.to_bytes())
    assert L.ls_hh_deadline_due(c1._h, 10 ** 6) == 0                          # LSHELP01: never


def test_lsh_v2_rejects_negative_or_truncated(tmp_path):
    from ml.help_head import CHead
    import struct
    raw = _head(deadline=10.0).to_bytes()
    with pytest.raises(ValueError):
        CHead(raw[:-8] + struct.pack("<d", -1.0))
    with pytest.raises(ValueError):
        CHead(raw[:-4])


def test_shadow_deadline_asks_once(tmp_path):
    """Shadow runtime (evalx/shadow.py) with a never-firing head + deadline: exactly one ask, at tick D."""
    from sim.env import So101Env
    from sim.cards import sample_card
    from evalx.shadow import Model, RunCfg, Shadow
    from evalx.common import REPO
    art = REPO / "ml" / "artifacts" / "v1"
    if not (art / "help_head.lsh").exists():
        pytest.skip("no shipped head")
    from ml.help_head import Head
    h = Head.load(art / "help_head.lsh")
    h.threshold, h.deadline = 1e30, 30.0
    m = Model.from_artifact(art, help_head=False)
    m.head = h
    sh = Shadow(So101Env(seed=0), m)
    ctx = sh.start(250001, sample_card(250001, "nominal"), RunCfg(asks=True, help=False))
    sh.run(ctx, until=120)
    assert [a["tick"] for a in ctx.asks] == [30]
