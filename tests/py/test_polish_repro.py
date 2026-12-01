"""Reproducibility fixes: run-dependent counts are checked as invariants, raw sources are
committed, and regenerating bit-identical demonstration data leaves the limits header unchanged."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from core import gen_limits
from tools.verify import derive, run_invariant_k_equals_n

REPO = Path(__file__).resolve().parents[2]


def _io(tmp_path: Path, agree: str, first_diff: int = -1, mismatch: int = 0) -> Path:
    p = tmp_path / "io_agreement.json"
    p.write_text(json.dumps({"per_tick_outputs_agree": agree, "first_diff_tick": first_diff, "type_mismatch": mismatch}))
    return p


def test_io_agreement_invariant_accepts_any_full_run(tmp_path):
    # a re-run of the QNX lane covers a different number of ticks; all-equal must still verify
    for agree in ("112/112", "98/98"):
        ok, why = run_invariant_k_equals_n(agree, _io(tmp_path, agree))
        assert ok, why


def test_io_agreement_invariant_rejects_disagreement(tmp_path):
    assert not run_invariant_k_equals_n("97/98", _io(tmp_path, "97/98"))[0]
    assert not run_invariant_k_equals_n("98/98", _io(tmp_path, "98/98", first_diff=40))[0]
    assert not run_invariant_k_equals_n("98/98", _io(tmp_path, "98/98", mismatch=1))[0]
    assert not run_invariant_k_equals_n("0/0", _io(tmp_path, "0/0"))[0]


def test_committed_io_agreement_headline_is_an_invariant():
    s = json.loads((REPO / "evidence" / "summary.json").read_text())
    h = next(x for x in s["headline"] if x["id"] == "qnx_host_io_agreement")
    assert h["source"].get("run_dependent") == "k_equals_n"
    assert run_invariant_k_equals_n(h["value"], REPO / h["source"]["file"])[0]


def test_hostile_ticks_derivable_from_committed_rows():
    # the total is the sum of per-row counts stored in the committed matrix, with 0 unsafe writes in every row
    s = json.loads((REPO / "evidence" / "summary.json").read_text())
    h = next(x for x in s["headline"] if x["id"] == "hostile_ticks")
    assert h["source"].get("sum") == "hostile_ticks"
    assert derive(h["source"], REPO) == h["value"] > 0
    fm = json.loads((REPO / "evidence" / "faults" / "fault_matrix.json").read_text())
    assert all(r["unsafe_writes"] == 0 for r in fm["rows"])
    assert all(len(r["control_ticks_per_run"]) == r["n"] for r in fm["rows"])


def test_limits_hash_ignores_npz_provenance(tmp_path):
    # same arrays, different provenance (wall_s, cmd) -> same header hash
    rng = np.random.default_rng(0)
    arrs = {"X": rng.standard_normal((4, 25)).astype(np.float32), "Y": rng.standard_normal((4, 60)).astype(np.float32)}
    a, b = tmp_path / "a.npz", tmp_path / "b.npz"
    np.savez_compressed(a, provenance=np.array(json.dumps({"wall_s": 1.0, "cmd": "x"})), **arrs)
    np.savez_compressed(b, provenance=np.array(json.dumps({"wall_s": 9.9, "cmd": "y"})), **arrs)
    assert gen_limits._arrays_sha256(str(a)) == gen_limits._arrays_sha256(str(b))
    arrs["X"][0, 0] += 1
    np.savez_compressed(b, **arrs)
    assert gen_limits._arrays_sha256(str(a)) != gen_limits._arrays_sha256(str(b))


def test_committed_data_sidecar_is_deterministic(tmp_path, monkeypatch):
    # `make data` must not modify tracked files: the committed sidecar holds no run-varying keys, and its array
    # hash is the one the limits header was generated from
    from ml import datagen
    side = json.loads((REPO / "ml" / "data" / "demos_nominal_400.npz.json").read_text())
    assert "sha256" not in side and not set(datagen.RUN_KEYS) & set(side["provenance"])
    assert side["arrays_sha256"] in (REPO / "core" / "so101_limits.h").read_text()
    rng = np.random.default_rng(1)
    arrs = {"X": rng.standard_normal((3, 25)).astype(np.float32)}
    monkeypatch.setattr(datagen, "REPO", tmp_path)
    out = tmp_path / "d.npz"
    s1 = datagen.save_dataset(out, arrs, {"kind": "t", "wall_s": 1.0, "cmd": "a"})
    j1 = (tmp_path / "d.npz.json").read_text()
    s2 = datagen.save_dataset(out, arrs, {"kind": "t", "wall_s": 2.0, "cmd": "b"})
    assert (tmp_path / "d.npz.json").read_text() == j1 and s1["arrays_sha256"] == s2["arrays_sha256"]
    assert json.loads((tmp_path / "build" / "data" / "d.npz.run.json").read_text())["wall_s"] == 2.0


def test_one_menagerie_path():
    # the setup path is the only Menagerie path the code and tests look in
    for f in ("core/gen_kin.py", "tests/py/test_sys_core.py", "sim/fetch_assets.py"):
        assert "mujoco_menagerie\" /" not in (REPO / f).read_text()
        assert '"mujoco_menagerie",' not in (REPO / f).read_text()
