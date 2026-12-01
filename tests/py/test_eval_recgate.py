"""Conformal recoverability gate (P0 item 1, evalx/preregistration_v2.yaml) [HOST].

* the v2 pre-registration is hash-locked and its pools are disjoint from every other pool;
* LSHELP03 (= LSHELP02 + u32 mode + u32 window) round-trips in Python and loads in C; LSHELP01/02 stay as they were;
* split-conformal threshold: k = floor(alpha (n+1)), veto rate of exchangeable scores <= alpha;
* the first-ask gate rule (evalx.recgate.gate_first_ask) on hand-made traces;
* AND-mode closed-loop parity: core/help_head.c (ls_hh_score + ls_hh_and_decide, runtime/policy_main.c's rule) makes
  bit-identical logits and the same ASK / NEEDS_RESET decisions as evalx/shadow.py on deployed episodes;
* the committed evidence (recgate_summary / frontier / breakeven) re-derives from evidence/eval/recgate.json and a
  tampered copy is caught by tools/verify.py."""
from __future__ import annotations

import ctypes
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
GATE = ART / "help_heads" / "gate_a10.lsh"


def _toy_head(seed=0, n_in=27):
    from ml.help_head import Head
    r = np.random.default_rng(seed)
    dims = [n_in, 8, 1]
    Ws = [r.normal(size=(8, n_in)).astype(np.float32), r.normal(size=(1, 8)).astype(np.float32)]
    bs = [r.normal(size=8).astype(np.float32), r.normal(size=1).astype(np.float32)]
    return Head(dims, Ws, bs, np.zeros(n_in, np.float32), np.ones(n_in, np.float32), np.zeros(25, np.float32),
                np.ones(25, np.float32), n_in == 27, 0.5)


def test_prereg_v2_locked_and_pools_disjoint():
    from evalx import recgate
    from evalx.common import load_prereg
    assert recgate.check_lock2() is None, recgate.check_lock2()
    p2, p1 = recgate.load_prereg2(), load_prereg()
    assert p2["gate"]["alphas"] == {"primary": 0.10, "secondary": 0.05}
    assert p2["gate"]["window_ticks"] == 40 and p2["evaluation"]["budget_ask_rate"] == 0.25
    assert "0.85" in p2["evaluation"]["guard"] and "c_ask = 0.05" in p2["evaluation"]["cost_model"]
    sp = p2["seed_pools"]
    new = {sp[k] for k in ("help_train2", "detectors_cal2", "detectors_test2")}
    assert new == {540000, 550000, 560000}
    off = sp["perturbed_offset"]

    def span(base, n):
        return set(range(base, base + n)) | set(range(base + off, base + off + n))
    v2 = [span(sp[k], max(p2["sizes"][k].values())) for k in ("help_train2", "detectors_cal2", "detectors_test2")]
    old = set()
    for k, base in p1["seed_pools"].items():
        if isinstance(base, int) and base >= 100000:
            old |= set(range(base, base + 5000 + 600))
    for a in v2:
        assert not (a & old)
    assert not (v2[0] & v2[1]) and not (v2[0] & v2[2]) and not (v2[1] & v2[2])


def test_lshelp03_roundtrip_and_c_load():
    from ml.help_head import CHead, Head, MAGIC, MAGIC2, MAGIC3, MODE_AND, MODE_OR
    h = _toy_head()
    b1 = h.to_bytes()
    assert b1[:8] == MAGIC
    h.deadline = 100.0
    b2 = h.to_bytes()
    assert b2[:8] == MAGIC2 and len(b2) == len(b1) + 8
    h.mode, h.window = MODE_AND, 40
    b3 = h.to_bytes()
    assert b3[:8] == MAGIC3 and len(b3) == len(b2) + 8 and b3[8:len(b2)] == b2[8:]
    g = Head.from_bytes(b3)
    assert g.is_and and g.window == 40 and g.deadline == 100.0 and g.to_bytes() == b3
    assert Head.from_bytes(b2).mode is None and Head.from_bytes(b2).to_bytes() == b2
    c3, c2 = CHead(b3), CHead(b2)
    assert [c3.gate_state(t) for t in (99, 100, 140, 141)] == [1, 2, 2, 3]
    assert c2.gate_state(150) == 0
    x = np.linspace(-1, 1, 25).astype(np.float32)
    assert c3.score(x, 120, 0.3).view(np.uint32) == np.float32(g.score_one(x, 120, 0.3)).view(np.uint32)
    h.mode = MODE_OR
    assert CHead(h.to_bytes()).gate_state(150) == 0
    bad = bytearray(b3)
    bad[-8:-4] = (7).to_bytes(4, "little")
    with pytest.raises(ValueError, match="-8"):
        CHead(bytes(bad))


def test_c_and_decide_sequence():
    from ml.help_head import CHead, MODE_AND
    h = _toy_head()
    h.threshold, h.deadline, h.mode, h.window = 1.0, 50.0, MODE_AND, 10
    c = CHead(h.to_bytes())
    done = ctypes.c_int(0)
    acts = [c.and_decide(t, 5.0 if t == 55 else 0.0, done) for t in range(0, 80)]
    assert [t for t, a in enumerate(acts) if a] == [55] and acts[55] == 1
    done = ctypes.c_int(0)
    acts = [c.and_decide(t, 0.9, done) for t in range(0, 80)]
    assert [(t, a) for t, a in enumerate(acts) if a] == [(61, 2)]


def test_conformal_q_bound():
    from evalx.recgate import conformal_q
    q, n, k = conformal_q([3.0, 1.0, 2.0], 0.10)
    assert k == 0 and q == float("-inf")
    q, n, k = conformal_q(list(range(1, 157)), 0.10)
    assert (n, k, q) == (156, 15, 15.0)
    r = np.random.default_rng(1)
    vetoed = []
    for _ in range(4000):
        s = r.normal(size=157)
        q, _, _ = conformal_q(s[:156], 0.10)
        vetoed.append(s[156] <= q)
    assert np.mean(vetoed) <= 0.10 + 0.015   # = k/(n+1) = 0.0955 in expectation


def test_gate_first_ask_rule():
    from evalx.recgate import gate_first_ask
    e = {"ticks": 400}
    s = np.zeros(400)
    s[30] = 9.0                                   # before D: ignored
    assert gate_first_ask(e, s, 100, 40, 1.0) == (None, True)
    s[120] = 2.0
    assert gate_first_ask(e, s, 100, 40, 1.0) == (120, False)
    s[120] = 1.0                                  # == q is a veto (ask iff logit > q)
    assert gate_first_ask(e, s, 100, 40, 1.0) == (None, True)
    s[140] = np.nan
    s[139] = 1.5
    assert gate_first_ask(e, s, 100, 40, 1.0) == (139, False)
    assert gate_first_ask({"ticks": 90}, s, 100, 40, 1.0) == (None, False)    # done before D: no ask, no reset
    assert gate_first_ask({"ticks": 130}, np.zeros(130), 100, 40, 1.0) == (None, False)  # ended inside window


@pytest.mark.skipif(not GATE.exists(), reason="no gate_a10.lsh (python -m evalx.recgate all)")
def test_and_mode_closed_loop_parity():
    from evalx.shadow import Model, RunCfg, Shadow
    from ml.help_head import CHead, Head
    from sim.cards import sample_card
    from sim.env import So101Env

    model = Model.from_artifact(ART, help_head=GATE)
    py: Head = model.head
    assert py.is_and
    ch = CHead(GATE)
    st = {"ticks": 0, "bits": 0, "decisions": 0, "dmis": 0, "asks": 0, "resets": 0}
    cur = {}
    orig = py.score_one

    def checked(x, t, sw):
        v = np.float32(orig(x, t, sw))
        c = ch.score(x, t, sw)
        st["ticks"] += 1
        st["bits"] += int(v.view(np.uint32) != c.view(np.uint32))
        cur["c_logit"] = c
        return float(v)

    py.score_one = checked
    env = So101Env(seed=0)
    sh = Shadow(env, model)
    real = sh.step

    def step(ctx, rec=None):
        t = env.tick
        elig = ctx.phase == "policy" and ctx.asks_enabled and t >= ctx.refr_until
        na, nr = len(ctx.asks), len(ctx.needs_reset)
        cur.pop("c_logit", None)
        out = real(ctx, rec)
        if elig and "c_logit" in cur:
            want = ch.and_decide(t, cur["c_logit"], cur["done"])
            got = 1 if len(ctx.asks) > na else 2 if len(ctx.needs_reset) > nr else 0
            st["decisions"] += want != 0
            st["dmis"] += int(want != got)
        return out

    sh.step = step
    seeds = [(s, "perturbed") for s in range(400100, 400130)]
    for seed, dist in seeds:
        cur["done"] = ctypes.c_int(0)
        ctx = sh.start(seed, sample_card(seed, dist), RunCfg(asks=True, help=True))
        sh.run(ctx)
        r = sh.result(ctx)
        st["asks"] += len(r["asks"])
        st["resets"] += len(r["needs_reset"])
        assert len(r["asks"]) + len(r["needs_reset"]) <= 1
    print(st)
    assert st["bits"] == 0 and st["dmis"] == 0, st
    assert st["ticks"] >= 2000 and st["decisions"] >= 2 and st["decisions"] == st["asks"] + st["resets"], st


def _evidence_present():
    return all((REPO / "evidence" / f).exists() for f in ("recgate_summary.json", "frontier.json", "breakeven.json",
                                                         "eval/recgate.json"))


@pytest.mark.skipif(not _evidence_present(), reason="recgate evidence not generated (make recgate)")
def test_recgate_evidence_rederives_and_tamper_is_caught(tmp_path):
    from tools import verify
    rep = verify.Report()
    verify.check_sourced(REPO / "evidence", REPO, rep)
    rows = [r for r in rep.results if r[0] == "sourced"]
    assert len(rows) == 3 and all(r[1] == "PASS" for r in rows), rows
    doc = json.loads((REPO / "evidence" / "eval" / "recgate.json").read_text())
    from evalx import recgate
    assert doc["prereg_v2_sha256"] in recgate.accepted_shas()
    # tamper: a copied tree with one frontier number changed must FAIL
    root = tmp_path / "r"
    (root / "evidence" / "eval").mkdir(parents=True)
    for f in ("recgate_summary.json", "frontier.json", "breakeven.json", "eval/recgate.json"):
        shutil.copyfile(REPO / "evidence" / f, root / "evidence" / f)
    fr = json.loads((root / "evidence" / "frontier.json").read_text())
    fr["points"][0]["rescues"] += 1
    (root / "evidence" / "frontier.json").write_text(json.dumps(fr))
    sm = json.loads((root / "evidence" / "recgate_summary.json").read_text())
    sm["entries"][2]["value"] = 0.999
    (root / "evidence" / "recgate_summary.json").write_text(json.dumps(sm))
    rep = verify.Report()
    verify.check_sourced(root / "evidence", root, rep)
    fails = [r for r in rep.results if r[1] == "FAIL"]
    assert len(fails) == 2 and any("frontier" in r[2] for r in fails) and any("recgate_summary" in r[2] for r in fails)


@pytest.mark.skipif(not _evidence_present(), reason="recgate evidence not generated (make recgate)")
def test_recgate_result_internal_consistency():
    doc = json.loads((REPO / "evidence" / "eval" / "recgate.json").read_text())
    p = doc["primary"]["gate_a10"]
    g, c = p["gate"], p["clock"]
    assert g["n_asks"] <= c["n_asks"] and p["asks_saved"] == c["n_asks"] - g["n_asks"]
    assert p["needs_reset"]["count"] + g["n_asks"] <= c["n_asks"]
    assert p["needs_reset"]["count"] == len(p["needs_reset"]["episodes"])
    assert p["beats_clock"] == (p["diff_net_rescue_per_ask"]["wins"] and p["rescue_guard"]["holds"])
    assert doc["frozen"]["D_star"] == p["D_star"] and doc["test2"]["replay_mismatch_seeds"] == []
    assert doc["test2"]["episodes"] == 600 and doc["cal2"]["episodes"] == 600
