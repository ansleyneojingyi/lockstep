"""Shared EVAL helpers: paths, pre-registration, canonical JSON / card ids, statistics.

Statistics implemented here (all re-checkable; DEVOPS tools/verify.py re-computes Wilson and McNemar):
  wilson95(k, n)            95% Wilson score interval (Wilson 1927; Brown, Cai & DasGupta 2001)
  mcnemar_exact(b, c)       exact two-sided McNemar = binomial test on discordant pairs (McNemar 1947)
  bh(pvals, q)              Benjamini-Hochberg step-up FDR control (Benjamini & Hochberg 1995)
  beta_q(k, K, q)           Jeffreys posterior quantile Beta(k+1/2, K-k+1/2) (as in RESCUE, arXiv:2610.13516)
  auroc(pos, neg)           Mann-Whitney AUROC with ties counted 1/2
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "evidence"
CARDS_DIR = REPO / "cards"
BUILD = REPO / "build" / "evalx"
PREREG = REPO / "evalx" / "preregistration.yaml"
SCHEMA = "lockstep/scenario-card/v1"
Z95 = 1.959963984540054


# ----------------------------------------------------------------------------- io
def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _default(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def clean(obj):
    """Recursively convert numpy types; NaN/inf -> None (JSON has no NaN; verify uses allow_nan=False)."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return clean(obj.tolist())
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return f if math.isfinite(f) else None
    return obj


def write_json(path, obj, indent=1) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(clean(obj), indent=indent, allow_nan=False) + "\n")
    os.replace(tmp, p)
    return p


def read_json(path):
    return json.loads(Path(path).read_text())


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    try:
        return str(Path(p).resolve().relative_to(REPO))
    except ValueError:
        return str(p)


def load_prereg(path=PREREG) -> dict:
    import yaml
    return yaml.safe_load(Path(path).read_text())


# ----------------------------------------------------------------------------- cards
def card_id(card: dict) -> str:
    body = {k: v for k, v in card.items() if k != "id"}
    return "sha256:" + hashlib.sha256(canonical(body).encode()).hexdigest()


def with_id(card: dict) -> dict:
    c = {k: v for k, v in card.items() if k != "id"}
    c = clean(c)
    c["id"] = card_id(c)
    return c


def short_id(cid: str, n: int = 12) -> str:
    return cid.split(":", 1)[-1][:n]


# ----------------------------------------------------------------------------- statistics
def wilson95(k: int, n: int, z: float = Z95) -> list[float]:
    if n <= 0:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    hw = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, c - hw), min(1.0, c + hw)]


def rate(k: int, n: int) -> dict:
    return {"k": int(k), "n": int(n), "rate": (k / n) if n else None, "wilson95": wilson95(int(k), int(n))}


def mcnemar_exact(b: int, c: int) -> float:
    m = b + c
    if m == 0:
        return 1.0
    tail = sum(math.comb(m, i) for i in range(0, min(b, c) + 1)) / (2 ** m)
    return min(1.0, 2 * tail)


def mcnemar_one_sided(b: int, c: int) -> float:
    """P(X >= c | Bin(b+c, 1/2)): one-sided evidence that v2 fixes more (c = v1 fail & v2 pass)."""
    m = b + c
    if m == 0:
        return 1.0
    return sum(math.comb(m, i) for i in range(c, m + 1)) / (2 ** m)


def bh(pvals, q: float = 0.05) -> tuple[list[bool], list[float]]:
    """Benjamini-Hochberg: (reject flags, adjusted p) in input order."""
    p = np.asarray(pvals, float)
    m = len(p)
    if m == 0:
        return [], []
    order = np.argsort(p, kind="stable")
    adj = np.empty(m)
    run = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        run = min(run, p[i] * m / rank)
        adj[i] = run
    return [bool(a <= q) for a in adj], [float(a) for a in adj]


def beta_q(k: int, K: int, q: float) -> float:
    from scipy.stats import beta
    return float(beta.ppf(q, k + 0.5, K - k + 0.5))


def auroc(pos, neg) -> float | None:
    pos = np.asarray([v for v in pos if v is not None and np.isfinite(v)], float)
    neg = np.asarray([v for v in neg if v is not None and np.isfinite(v)], float)
    if len(pos) == 0 or len(neg) == 0:
        return None
    from scipy.stats import rankdata
    r = rankdata(np.concatenate([pos, neg]))
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def pct_ci(samples, lo=2.5, hi=97.5) -> list[float] | None:
    s = np.asarray([v for v in samples if v is not None and np.isfinite(v)], float)
    if len(s) == 0:
        return None
    return [float(np.percentile(s, lo)), float(np.percentile(s, hi))]


def n_workers(requested=None) -> int:
    if requested:
        return max(1, int(requested))
    return max(1, (os.cpu_count() or 2) - 2)


def pool_map(fn, jobs, workers=None, init=None, initargs=(), chunksize=1):
    w = n_workers(workers)
    if w == 1 or len(jobs) <= 1:
        if init:
            init(*initargs)
        return [fn(j) for j in jobs]
    import multiprocessing as mp
    with mp.get_context("spawn").Pool(w, initializer=init, initargs=initargs) as pool:
        return pool.map(fn, jobs, chunksize=chunksize)


# ----------------------------------------------------------------------------- gate provenance
_GATE_PROV: dict | None = None
GATE_SOURCES = ("core/gate.c", "core/gate.h", "core/so101_limits.h", "core/so101_kin.h")


def _limits_from_header() -> dict:
    """WS box + continuity limit as written in the generated core/so101_limits.h (what the gate SHOULD use)."""
    import re
    txt = (REPO / "core" / "so101_limits.h").read_text()
    out = {}
    for name, key in (("LS_LIM_WS_MIN", "ws_min"), ("LS_LIM_WS_MAX", "ws_max"), ("LS_LIM_VREJECT_TICK", "vreject_tick")):
        m = re.search(name + r"\[\d\]\s*=\s*\{([^}]*)\}", txt)
        out[key] = [float(v) for v in m.group(1).split(",")]
    return out


def gate_provenance(refresh: bool = False) -> dict:
    """The gate configuration ACTUALLY loaded in this process (ls_gate_default_cfg of build/host/libls_core), its
    sha256, and the hashes of the library and gate sources. Raises if the loaded envelope is not the one in the
    committed core/so101_limits.h (i.e. a stale library). Every EVAL stage output carries this block."""
    global _GATE_PROV
    if _GATE_PROV is not None and not refresh:
        return _GATE_PROV
    import ctypes
    from lspy import lockstep_c as lc
    cfg = lc.GateCfg()
    lc.lib().ls_gate_default_cfg(ctypes.byref(cfg))
    dump = {}
    for f, _ in cfg._fields_:
        v = getattr(cfg, f)
        dump[f] = [float(x) for x in v] if hasattr(v, "__len__") else (float(v) if isinstance(v, float) else int(v))
    hdr = _limits_from_header()
    stale = [k for k, v in hdr.items() if not np.allclose(dump[k], v, rtol=0, atol=1e-12)]
    if stale:
        raise RuntimeError(f"stale gate library {lc._lib_path()}: {stale} differ from core/so101_limits.h; run `make core`")
    lib_p = lc._lib_path()
    _GATE_PROV = {"gate_cfg": dump,
                  "gate_cfg_sha256": hashlib.sha256(canonical(dump).encode()).hexdigest(),
                  "envelope": "data-derived (core/so101_limits.h, core/gen_limits.py)",
                  "lib": rel(lib_p), "lib_sha256": sha256_file(lib_p),
                  "lib_sha256_note": "identifies this build only (debug info and paths change it on every rebuild); "
                                     "not a reproducibility anchor: gate_cfg_sha256 is",
                  "sources_sha256": {s: sha256_file(REPO / s) for s in GATE_SOURCES}}
    return _GATE_PROV


def gate_cfg_sha256() -> str:
    return gate_provenance()["gate_cfg_sha256"]


# ----------------------------------------------------------------------------- public-repo hygiene
def scrub_abs_paths(paths) -> list[str]:
    """Rewrite absolute paths under the repo to repo-relative ones in JSON files the EVAL pipeline writes or triggers
    (string replacement of the repo prefix only; values and hashes are untouched). Returns the files changed."""
    pre = str(REPO)
    changed = []
    for p in paths:
        p = Path(p)
        if not p.is_file():
            continue
        t = p.read_text()
        if pre not in t:
            continue
        p.write_text(t.replace(pre + "/", "").replace(pre, "."))
        changed.append(rel(p))
    return changed


def eval_owned_artifact_jsons() -> list[Path]:
    art = REPO / "ml" / "artifacts"
    out = [art / "v1" / "calib.json"]
    for d in ("v2", "v2_control"):
        out += sorted((art / d).glob("*.json"))
    return out
