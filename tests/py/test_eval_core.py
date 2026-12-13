"""EVAL unit tests: statistics, verdict rules, release gate, cards, detector bookkeeping, shadow determinism."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from evalx import common as C

REPO = Path(__file__).resolve().parents[2]


# ----------------------------------------------------------------------------- statistics
def test_wilson_and_mcnemar_match_devops_verifier():
    from tools.verify import mcnemar_exact, wilson
    for k, n in [(0, 10), (3, 10), (10, 10), (77, 100), (1, 1)]:
        assert np.allclose(C.wilson95(k, n), wilson(k, n), atol=1e-12)
    for b, c in [(0, 0), (1, 5), (7, 2), (10, 10), (0, 9)]:
        assert math.isclose(C.mcnemar_exact(b, c), mcnemar_exact(b, c))


def test_mcnemar_matches_scipy_binomtest():
    from scipy.stats import binomtest
    for b, c in [(1, 8), (3, 3), (0, 6), (12, 4)]:
        assert math.isclose(C.mcnemar_exact(b, c), binomtest(min(b, c), b + c, 0.5).pvalue, rel_tol=1e-9)


def test_bh_known_example():
    p = [0.01, 0.04, 0.03, 0.20]
    rej, adj = C.bh(p, 0.05)
    assert rej == [True, False, False, False]
    assert np.allclose(adj, [0.04, 0.0533333333, 0.0533333333, 0.2])


def test_beta_jeffreys_quantiles_monotone():
    assert C.beta_q(0, 8, 0.95) < 0.5 < C.beta_q(8, 8, 0.05)
    assert C.beta_q(4, 8, 0.05) < C.beta_q(4, 8, 0.95)


def test_auroc_edge_cases():
    assert C.auroc([3, 4], [1, 2]) == 1.0
    assert C.auroc([1, 2], [3, 4]) == 0.0
    assert C.auroc([1, 1], [1, 1]) == 0.5
    assert C.auroc([], [1]) is None


# ----------------------------------------------------------------------------- verdict rules
@pytest.mark.parametrize("kA,kB,K,want", [(8, 8, 8, "UNNECESSARY"), (0, 8, 8, "JUSTIFIED"), (0, 0, 8, "TOO_LATE"),
                                          (4, 4, 8, "AMBIGUOUS"), (0, 7, 8, "JUSTIFIED"), (1, 1, 32, "TOO_LATE")])
def test_verdict_rules(kA, kB, K, want):
    from evalx.ghost import classify
    assert classify(kA, K, kB, K) == want


# ----------------------------------------------------------------------------- release gate
def _card_row(name, k1, k2, split="heldout", n=10):
    from evalx.regress import category
    s1 = [i < k1 for i in range(n)]
    s2 = [i < k2 for i in range(n)]
    b = sum(x and not y for x, y in zip(s1, s2))
    c = sum(y and not x for x, y in zip(s1, s2))
    return {"name": name, "split": split, "verdict": category(k1 / n, k2 / n), "mcnemar": {"b": b, "c": c,
            "p_exact": C.mcnemar_exact(b, c)}, "bh": {"significant": False}}


def test_gate_fail_on_regressed_card():
    from evalx.regress import gate
    cmp = {"cards": [_card_row("a", 9, 1), _card_row("b", 1, 9)], "splits": []}
    assert gate(cmp, [])["verdict"] == "FAIL"


def test_gate_pass_and_invalid():
    from evalx.regress import gate
    cmp = {"cards": [_card_row("b", 1, 9), _card_row("c", 5, 5)], "splits": []}
    assert gate(cmp, [])["verdict"] == "PASS"
    assert gate(cmp, ["card id mismatch"])["verdict"] == "INVALID"
    assert gate({"cards": None}, [])["verdict"] == "INVALID"     # fail-closed on malformed input


def test_gate_fail_on_significant_split_decrease():
    from evalx.regress import gate
    s = {"name": "iid", "split": "perturbed", "mcnemar": {"b": 30, "c": 2, "p_exact": C.mcnemar_exact(30, 2)},
         "bh": {"significant": True}}
    assert gate({"cards": [], "splits": [s]}, [])["verdict"] == "FAIL"


def test_make_broken_changes_only_out_mean(tmp_path):
    from evalx.regress import make_broken
    from lspy.lockstep_c import parse_lsw
    src = REPO / "ml" / "artifacts" / "v1" / "policy.lsw"
    if not src.exists():
        pytest.skip("ML v1 weights not present")
    p = make_broken(src, tmp_path / "bad.lsw", 0.35, (1, 2))
    a, b = parse_lsw(src.read_bytes()), parse_lsw(p.read_bytes())
    d = (b["out_mean"] - a["out_mean"]).reshape(-1, 6)
    assert np.allclose(d[:, [1, 2]], 0.35, atol=1e-6) and np.all(d[:, [0, 3, 4, 5]] == 0)
    assert all(np.array_equal(x, y) for x, y in zip(a["W"][0], b["W"][0]))


# ----------------------------------------------------------------------------- cards
def test_card_id_is_canonical_sha256():
    c = C.with_id({"schema": C.SCHEMA, "name": "x", "tags": [], "split": "seen", "provenance": {"source": "synthetic"},
                   "sim": {"seed": 1}, "perturbations": [], "faults": [], "expected": {"outcome": "success"}})
    import hashlib
    body = {k: v for k, v in c.items() if k != "id"}
    assert c["id"] == "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    from tools.verify import canonical_json
    assert c["id"] == "sha256:" + hashlib.sha256(canonical_json(body)).hexdigest()


def test_committed_cards_validate_against_schema():
    import jsonschema
    schema = json.loads((REPO / "schemas" / "scenario-card.v1.json").read_text())
    files = sorted((REPO / "cards").glob("*.json"))
    if not files:
        pytest.skip("no cards generated yet (python -m evalx.run cards)")
    for f in files:
        card = json.loads(f.read_text())
        jsonschema.validate(card, schema)
        assert C.card_id(card) == card["id"], f


# ----------------------------------------------------------------------------- detector bookkeeping
def test_count_asks_refractory_and_clock():
    from evalx.detectors import clock_asks, count_asks
    s = np.array([0, 2, 2, 2, 0, 0, 2, 2], float)
    assert count_asks(s, 1.0, 3) == [1, 6]
    assert clock_asks(10, 4) == [3, 7]


def test_metrics_from_synthetic_matrix():
    """TEST DOUBLE matrix: 2 failing episodes with horizon (one timely ask each), 2 successes (one false ask)."""
    from evalx.detectors import metrics_from
    cp = {"false_alarm_cost": 0.2, "c_ask": 0.05}
    nan = np.nan
    # nask, ntl, hzdef, rec, lead, cost, never, sav, s_end, s_early, fail
    M = np.array([[1, 1, 1, 1, 10, 0.5, 2.0, 1.5, 0.9, 0.8, 1],
                  [1, 1, 1, 1, 30, 0.6, 2.0, 1.4, 0.8, 0.7, 1],
                  [1, 0, 0, 0, nan, 0.5, 0.3, nan, 0.7, 0.1, 0],
                  [0, 0, 0, 0, nan, 0.3, 0.3, nan, 0.1, 0.2, 0]], float)
    m = metrics_from(M, cp)
    assert m["precision_at_budget"] == pytest.approx(2 / 3)
    assert m["recall"] == 1.0 and m["lead_ticks"] == 20
    assert m["auroc_end"] == 1.0
    assert m["f_star"] == pytest.approx(1.45 / (1.45 + 0.2))
    assert m["decision"] == "decision-positive"


# ----------------------------------------------------------------------------- shadow determinism (real plant + C)
def test_shadow_snapshot_restore_is_bit_exact():
    lsw = REPO / "ml" / "artifacts" / "v1"
    if not (lsw / "policy.lsw").exists():
        pytest.skip("ML v1 weights not present")
    from sim.cards import sample_card
    from sim.env import So101Env
    from evalx.shadow import Model, Recorder, RunCfg, Shadow
    sh = Shadow(So101Env(seed=0), Model.from_artifact(lsw))
    ctx = sh.start(424242, sample_card(424242, "perturbed"), RunCfg(asks=True))
    sh.run(ctx, until=25)
    snap = sh.snapshot(ctx)
    runs = []
    for _ in range(2):
        c = sh.restore(snap)
        rec = Recorder(trace=False, poses=True, log=True)
        sh.run(c, rec, until=80)
        runs.append((np.asarray(rec.poses), rec.log))
    assert np.array_equal(runs[0][0], runs[1][0]) and runs[0][1] == runs[1][1]


def test_gate_log_is_valid_hash_chain():
    lsw = REPO / "ml" / "artifacts" / "v1"
    if not (lsw / "policy.lsw").exists():
        pytest.skip("ML v1 weights not present")
    from sim.cards import sample_card
    from sim.env import So101Env
    from evalx.shadow import Model, Recorder, RunCfg, Shadow
    from lspy.lockstep_c import verify_chain_lines
    sh = Shadow(So101Env(seed=0), Model.from_artifact(lsw))
    ctx = sh.start(400003, sample_card(400003, "perturbed"), RunCfg(asks=True))
    rec = Recorder(trace=False, log=True)
    sh.run(ctx, rec, until=120)
    ok, n, msg = verify_chain_lines(rec.log)
    assert ok and n == len(rec.log) > 0, msg
