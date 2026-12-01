"""Generate core/so101_limits.h: the gate's end-effector workspace box and per-joint chunk-continuity limits,
derived from the scripted-oracle demonstration data (ml/data/*.npz) instead of being hand-picked.

Usage (from repo root):
    PYTHONPATH=. .venv/bin/python -m core.gen_limits            # (re)write core/so101_limits.h
    PYTHONPATH=. .venv/bin/python -m core.gen_limits --check    # exit 1 if the committed header is stale

Method (documented in the generated header and docs/CONTRACTS.md §4; RTML-1 decision):
  * Joint configurations = every measured q (X[:, 0:6]), every executed target (A_EXEC) and every row of every
    clean-label action chunk (Y reshaped [N*H, 6]) in all ml/data/*.npz files. Each configuration is saturated to
    the MJCF joint range first (exactly what ls_gate_check_target does before its FK).
  * End-effector point = MuJoCo `site_xpos` of the `gripperframe` site of the simulated plant (sim.scene), i.e. the
    reference the C FK in gate.c is tested against (tests/py/test_sys_core.py::test_fk_matches_mujoco).
  * Workspace box = [min - WS_MARGIN_M, max + WS_MARGIN_M] per world axis over all those points.
  * Chunk-continuity limit (vreject_tick, rad per tick, per joint) = VEL_FACTOR x the largest per-tick change seen
    in the data, either between consecutive rows of a label chunk or between consecutive executed targets.
  * The executed rate limit (vmax_tick) is NOT data-derived: it is the actuator speed (STS3215, 4 rad/s), a
    physical property, and stays in gate.c.
  * WS_MARGIN_M and VEL_FACTOR were fixed on validation rollouts (ML-1 seed range 200000..200039, nominal +
    perturbed, v1 policy and the oracle), never on the held-out eval seeds (400000..) used for reporting.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import os
import sys

import numpy as np

WS_MARGIN_M = 0.05     # m, every face of the box
VEL_FACTOR = 1.5       # x data maximum per-tick change
JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
H, NJ = 10, 6
DEFAULT_GLOB = os.path.join("ml", "data", "*.npz")
DEFAULT_OUT = os.path.join("core", "so101_limits.h")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _arrays_sha256(path: str) -> str:
    """Hash of the npz's array content only (name, dtype, shape, bytes; sorted by name). The pickled provenance
    holds wall_s and the command line, so the zip's own sha256 changes on every regeneration even when the data is
    bit-identical; the header must change only when the data does."""
    h = hashlib.sha256()
    with np.load(path, allow_pickle=False) as z:
        for k in sorted(z.files):
            if k == "provenance":
                continue
            a = np.ascontiguousarray(z[k])
            h.update(f"{k}|{a.dtype.str}|{a.shape}|".encode())
            h.update(a.tobytes())
    return h.hexdigest()


def load_configs(files: list[str]) -> tuple[np.ndarray, np.ndarray, dict]:
    """Returns (configs [M,6] float64, vel_max [6], stats)."""
    cfgs, vmax = [], np.zeros(NJ)
    n_rows = 0
    for p in files:
        d = np.load(p)
        X, Y, A, EP = d["X"], d["Y"], d["A_EXEC"], d["EP"]
        if Y.shape[1] != H * NJ:
            raise ValueError(f"{p}: Y has {Y.shape[1]} columns, expected {H * NJ}")
        Yc = Y.reshape(-1, H, NJ).astype(np.float64)
        cfgs += [X[:, :NJ].astype(np.float64), A.astype(np.float64), Yc.reshape(-1, NJ)]
        vmax = np.maximum(vmax, np.abs(np.diff(Yc, axis=1)).reshape(-1, NJ).max(0))
        same = EP[1:] == EP[:-1]
        vmax = np.maximum(vmax, np.abs(np.diff(A.astype(np.float64), axis=0))[same].max(0))
        n_rows += len(X)
    C = np.concatenate(cfgs)
    return C, vmax, {"n_samples": int(n_rows), "n_configs": int(len(C))}


def ee_points(configs: np.ndarray) -> np.ndarray:
    import mujoco

    from sim import scene

    m = scene.load_model()
    d = mujoco.MjData(m)
    adr = np.array([m.joint(j).qposadr[0] for j in JOINTS])
    lo, hi = m.jnt_range[[m.joint(j).id for j in JOINTS], 0], m.jnt_range[[m.joint(j).id for j in JOINTS], 1]
    mujoco.mj_kinematics(m, d)
    base = d.body("base").xpos.copy()
    if np.any(np.abs(base) > 1e-12):
        raise ValueError(f"robot base is not at the world origin ({base}); gate.c assumes base_pos = 0")
    sid = m.site("gripperframe").id
    q = np.clip(np.unique(configs, axis=0), lo, hi)
    out = np.empty((len(q), 3))
    for i, qi in enumerate(q):
        d.qpos[adr] = qi
        mujoco.mj_kinematics(m, d)
        out[i] = d.site_xpos[sid]
    return out


def derive(files: list[str]) -> dict:
    C, vmax, st = load_configs(files)
    P = ee_points(C)
    pmin, pmax = P.min(0), P.max(0)
    return {
        "files": [(os.path.relpath(p), _arrays_sha256(p)) for p in files], **st, "n_unique": int(len(P)),
        "ee_min": pmin, "ee_max": pmax, "ws_min": pmin - WS_MARGIN_M, "ws_max": pmax + WS_MARGIN_M,
        "vel_data": vmax, "vreject": vmax * VEL_FACTOR,
    }


def _f(x: float) -> str:
    return repr(round(float(x), 6))


def render(r: dict) -> str:
    L = ["/* GENERATED by core/gen_limits.py from the oracle demonstration data -- DO NOT EDIT.",
         " * Regenerate: PYTHONPATH=. .venv/bin/python -m core.gen_limits   (check: --check)"]
    for p, h in r["files"]:
        L.append(f" * data: {p} arrays_sha256 {h} (array content; provenance excluded)")
    L += [f" * {r['n_samples']} samples -> {r['n_configs']} joint configurations (measured q, executed targets, label",
          f" * chunk rows), {r['n_unique']} unique; saturated to the MJCF ranges; EE = MuJoCo gripperframe site_xpos.",
          " * data EE extent (m): min {" + ", ".join(_f(x) for x in r["ee_min"]) + "} max {" +
          ", ".join(_f(x) for x in r["ee_max"]) + "}",
          f" * workspace box = data extent +/- {WS_MARGIN_M} m per axis; chunk-continuity limit = {VEL_FACTOR} x the largest",
          " * per-tick change in the data (consecutive label-chunk rows or consecutive executed targets):",
          " *   data max (rad/tick): {" + ", ".join(_f(x) for x in r["vel_data"]) + "}",
          " * Margin and factor were fixed on validation rollouts (seeds 200000..200039), not on eval seeds.",
          " */",
          "#ifndef LS_SO101_LIMITS_H", "#define LS_SO101_LIMITS_H", "",
          f"#define LS_LIM_WS_MARGIN_M {WS_MARGIN_M}",
          f"#define LS_LIM_VEL_FACTOR {VEL_FACTOR}",
          "/* end-effector (gripperframe) box, world frame == base frame (base at origin), m */",
          "static const double LS_LIM_WS_MIN[3] = {" + ", ".join(_f(x) for x in r["ws_min"]) + "};",
          "static const double LS_LIM_WS_MAX[3] = {" + ", ".join(_f(x) for x in r["ws_max"]) + "};",
          "/* reject a chunk whose consecutive rows differ by more than this, rad per tick; order: " +
          ", ".join(JOINTS) + " */",
          "static const double LS_LIM_VREJECT_TICK[6] = {" + ", ".join(_f(x) for x in r["vreject"]) + "};",
          "", "#endif /* LS_SO101_LIMITS_H */"]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=DEFAULT_GLOB, help="glob of oracle-demo npz files")
    ap.add_argument("-o", "--out", default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="exit 1 if the header on disk differs")
    a = ap.parse_args(argv)
    files = sorted(glob.glob(a.data))
    if not files:
        print(f"no data files match {a.data} (run: python -m ml.datagen)", file=sys.stderr)
        return 2
    text = render(derive(files))
    if a.check:
        try:
            same = open(a.out).read() == text
        except OSError:
            same = False
        print("so101_limits.h up to date" if same else "so101_limits.h OUT OF DATE")
        return 0 if same else 1
    with open(a.out, "w") as f:
        f.write(text)
    print(f"wrote {a.out}")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
