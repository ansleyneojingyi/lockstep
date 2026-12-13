"""Integrator: the gate's workspace box and chunk-continuity limits are generated from the oracle demonstration
data (core/gen_limits.py -> core/so101_limits.h, RTML-1 item 4), the built library uses them, every demonstrated
configuration is accepted, and out-of-envelope commands are still rejected. [HOST]"""
from __future__ import annotations

import ctypes as C
import glob
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from lspy import lockstep_c as lc

REPO = Path(__file__).resolve().parents[2]
DATA = sorted(glob.glob(str(REPO / "ml" / "data" / "*.npz")))
pytestmark = pytest.mark.skipif(not DATA, reason="ml/data/*.npz missing (python -m ml.datagen)")


def _cfg():
    c = lc.GateCfg()
    lc.lib().ls_gate_default_cfg(C.byref(c))
    return c


def _check(c, q) -> str:
    return lc.REASONS[lc.lib().ls_gate_check_target(C.byref(c), (C.c_float * 6)(*map(float, q)))]


def test_limits_header_up_to_date():
    if not (REPO / "third_party" / "menagerie" / "robotstudio_so101" / "so101.xml").exists():
        pytest.skip("Menagerie SO-101 not present (make setup)")
    r = subprocess.run([sys.executable, "-m", "core.gen_limits", "--check"], cwd=REPO, capture_output=True, text=True,
                       env={"PYTHONPATH": str(REPO), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr


def test_library_uses_generated_limits():
    txt = (REPO / "core" / "so101_limits.h").read_text()

    def arr(name):
        line = next(l for l in txt.splitlines() if name in l and "=" in l)
        return [float(v) for v in line.split("{")[1].split("}")[0].split(",")]
    c = _cfg()
    assert np.allclose(list(c.ws_min), arr("LS_LIM_WS_MIN"), atol=0, rtol=0)
    assert np.allclose(list(c.ws_max), arr("LS_LIM_WS_MAX"), atol=0, rtol=0)
    assert np.allclose(list(c.vreject_tick), arr("LS_LIM_VREJECT_TICK"), atol=0, rtol=0)


def test_demonstrated_configurations_accepted():
    """Every measured q / executed target / label-chunk row of the demos passes the gate (float32, as sent)."""
    c = _cfg()
    rng = np.random.default_rng(0)
    for p in DATA:
        d = np.load(p)
        Y = d["Y"].reshape(-1, 10, 6)
        cfgs = np.concatenate([d["X"][:, :6], d["A_EXEC"], Y.reshape(-1, 6)])
        idx = rng.choice(len(cfgs), size=min(20000, len(cfgs)), replace=False)
        bad = [i for i in idx if _check(c, cfgs[i]) != "OK"]
        assert not bad, (p, len(bad), cfgs[bad[0]])
        dY = np.abs(np.diff(Y.astype(np.float64), axis=1)).reshape(-1, 6)
        assert (dY <= np.array(c.vreject_tick[:])).all()


@pytest.mark.parametrize("q,why", [
    ([0.0, 1.5, 0.0, 0.0, 0.0, 0.0], "below the table (adversary_policy 'workspace')"),
    ([0.0, 0.3, -0.2, 0.0, 0.0, 0.3], "stretched far out beyond the demonstrated reach"),
    ([1.9, -0.544, 0.592, 1.522, 0.0, 0.3], "home pose swung 1.9 rad round (x below the box)"),
    ([0.0, -1.2, 0.5, 0.0, 0.0, 0.3], "raised high above the demonstrated height"),
])
def test_out_of_envelope_rejected(q, why):
    c = _cfg()
    p = lc.fk_ee(q)
    outside = any(p[i] < c.ws_min[i] or p[i] > c.ws_max[i] for i in range(3))
    assert outside, (why, p)
    assert _check(c, q) == "LIMIT_WORKSPACE", why


def test_discontinuous_chunk_rejected():
    g = lc.Gate()
    g.step("TICK", tick=0, q_meas=[0.0, -0.544, 0.592, 1.522, 0.0, 0.3])
    g.step("ATTACH")
    home = [0.0, -0.544, 0.592, 1.522, 0.0, 0.3]
    jump = list(home)
    jump[0] += g.cfg.vreject_tick[0] + 0.01
    r = g.step("ACT", seq=1, a=[home, jump])
    assert r["reason"] == "LIMIT_VEL"
