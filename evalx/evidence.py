"""Assemble evidence/ from the EVAL pipeline outputs (CONTRACTS §9, DEVOPS-3, FRONT-1/2, BD-2) [HOST].

  python -m evalx.evidence            # runs any missing pipeline stage (python -m evalx.run all), then assembles
  python -m evalx.evidence --assemble-only

Writes:
  evidence/summary.json                  headline numbers, each with env + a re-derivable raw source
  evidence/detectors.json                detector table (FRONT-2 shape) + by_budget + bootstrap CIs
  evidence/ci/v1_vs_v2.json              per-card + iid splits + release gate; known_bad and control comparisons
  evidence/faults/fault_matrix.json      host-shim fault matrix (x20), host<->QNX agreement
  evidence/incidents/<id>/               card.json events.json real.f32 ghost.f32 log.jsonl verdict.json SHA256SUMS
  evidence/eval/                         verdicts.json, falsifier.json, retrain.json, parity.json, gate_integration.json,
                                         preregistration.yaml (copy) + prereg.lock.json
and then SHA256SUMS for every evidence leaf directory (tools.sha256sums).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np

from evalx import common as C

EV = C.EVIDENCE
PICK = {"JUSTIFIED": 4, "TOO_LATE": 3, "UNNECESSARY": 3, "AMBIGUOUS": 2}


def _reason_sentence(a: dict, ep: dict) -> str:
    f = a["fork"]
    al, hp = f["alone"], f["help"]
    base = (f"Continuing alone succeeded in {al['k_success']}/{al['K']} forks; held + oracle takeover succeeded in "
            f"{hp['k_success']}/{hp['K']}.")
    v = a["verdict"]
    if v == "JUSTIFIED":
        return base + " The ask prevented a failure."
    if v == "UNNECESSARY":
        return base + " The policy would have managed without help."
    if v == "TOO_LATE":
        hz = (ep.get("horizon") or {}).get("horizon_tick")
        return base + (f" Help could still recover only until tick {hz}; the ask came at tick {a['tick']}."
                       if hz is not None else " No checkpoint was recoverable with help.")
    return base + " Not decisive even after expanding the forks."


def _events(a: dict, ep: dict, i: int) -> list[dict]:
    t = a["tick"]
    ev = [{"tick": t, "type": "HELP", "detail": {"score_w": a["score_w"], "frame0_tick": 0,
                                                  "latency_ticks": a["latency_ticks"], "ask_index": i}},
          {"tick": t, "type": "FORK", "detail": {"K": a["fork"]["K"], "alone_success": a["fork"]["alone"]["k_success"],
                                                 "help_success": a["fork"]["help"]["k_success"],
                                                 "ghost_start_tick": t}}]
    tk = [x for x in ep["result"]["takeovers"] if x["ask_index"] == i]
    if tk:
        ev.append({"tick": tk[0]["start"], "type": "TAKEOVER", "detail": {"by": "oracle"}})
        if tk[0]["end"] is not None:
            ev.append({"tick": tk[0]["end"], "type": "RESUME", "detail": {"resolution": "RESUME"}})
    hz = (ep.get("horizon") or {}).get("horizon_tick")
    if hz is not None and i == 0:
        ev.append({"tick": hz, "type": "LRP", "detail": {"meaning": "latest recoverable checkpoint without help"}})
    if tk and ep["result"]["success"] and ep["result"]["success_tick"] is not None:
        ev.append({"tick": ep["result"]["success_tick"], "type": "RECOVERED", "detail": {"outcome": "success"}})
    if ep["result"]["reason"].startswith("cube_fell"):
        ev.append({"tick": ep["result"]["ticks"], "type": "DROP", "detail": {"reason": ep["result"]["reason"]}})
    return sorted(ev, key=lambda e: e["tick"])


def write_incidents(out: Path, eps_by_pool: dict, model_sha: str, G: dict | None = None) -> list[dict]:
    from evalx.incidents import make_card
    root = EV / "incidents"
    if root.exists():
        shutil.rmtree(root)
    chosen, counts = [], {k: 0 for k in PICK}
    for pool in ("heldout", "seen"):
        for ep in sorted(eps_by_pool[pool], key=lambda e: e["seed"]):
            for i, a in enumerate(ep["asks"]):
                v = a["verdict"]
                if counts.get(v, 99) < PICK.get(v, 0) and ep["replay_ok"] and a["ghost"]["fork_replay_ok"]:
                    counts[v] += 1
                    chosen.append((pool, ep, i, a))
    rows = []
    for pool, ep, i, a in chosen:
        iid = f"{pool}-{ep['seed']}-ask{i}"
        d = root / iid
        d.mkdir(parents=True)
        src = out / "incidents" / pool / str(ep["seed"])
        shutil.copyfile(src / "real.f32", d / "real.f32")
        shutil.copyfile(src / f"ghost_{i}.f32", d / "ghost.f32")
        shutil.copyfile(src / "log.jsonl", d / "log.jsonl")
        card = make_card(ep, pool, model_sha)
        C.write_json(d / "card.json", card)
        C.write_json(d / "events.json", _events(a, ep, i))
        hz = (ep.get("horizon") or {}).get("horizon_tick")
        C.write_json(d / "verdict.json", {
            "verdict": a["verdict"], "reason": _reason_sentence(a, ep), "env": "HOST",
            "frame0_tick": 0, "ghost_start_tick": a["tick"], "ask_tick": a["tick"],
            "fork": {k: a["fork"][k] for k in ("K", "expanded", "alone", "help")},
            "ghost_outcome": a["ghost"], "episode_outcome": {k: ep["result"][k] for k in ("success", "reason", "ticks")},
            "horizon_tick": hz, "replay_fidelity": {"episode_bit_exact": ep["replay_ok"],
                                                    "ghost_bit_exact": a["ghost"]["fork_replay_ok"]},
            "log_head": ep["log_head"], "card_id": card["id"], "seed": ep["seed"], "pool": pool, **(G or {})})
        rows.append({"id": iid, "verdict": a["verdict"], "card_id": card["id"]})
    return rows


def parity(out: Path, n: int = 500) -> dict:
    """C ls_mlp_forward vs SYS's numpy float32 reference (lspy.mlp_forward_ref) on inputs seen in EVAL runs."""
    from lspy import lockstep_c as lc
    lsw = C.REPO / "ml" / "artifacts" / "v1" / "policy.lsw"
    raw = lsw.read_bytes()
    m = lc.Mlp(raw)
    X = []
    for f in sorted((out / "incidents" / "seen").glob("*/trace.npz")):
        z = np.load(f)
        X.append(z["X"][z["SRC"] == 0])
        if sum(len(x) for x in X) >= 20 * n:
            break
    X = np.concatenate(X)
    idx = np.random.Generator(np.random.PCG64(7)).choice(len(X), size=min(n, len(X)), replace=False)
    eq = 0
    for i in idx:
        a = m.forward(X[i])
        b = lc.mlp_forward_ref(raw, X[i])
        eq += int(np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1]) and
                  np.float32(a[2]).tobytes() == np.float32(b[2]).tobytes())
    return {"env": "HOST", "model_lsw_sha256": C.sha256_file(lsw), "n_inputs": int(len(idx)), "n_bitwise_equal": eq,
            "parity_check": f"bit-identical on {eq}/{len(idx)} inputs" if eq == len(idx) else f"MISMATCH {eq}/{len(idx)}",
            "compared": "lspy.Mlp (core/mlp.c) vs lspy.mlp_forward_ref: members, mean chunk, help score",
            "inputs": "policy inputs recorded during EVAL deployed runs (build/evalx/incidents/seen)"}


STAGE_FILES = ("detectors.json", "incidents_seen.json", "incidents_heldout.json", "retrain.json", "falsifier.json",
               "cards.json", "regress.json", "faults.json", "helpiq_v1.json", "helpiq_v2.json")


def check_gate(out: Path) -> dict:
    """Gate provenance: every stage output must carry the gate configuration that is loaded NOW (data-derived envelope of
    core/so101_limits.h). Refuse to assemble evidence from outputs of another (or an unrecorded) gate build."""
    cur = C.gate_provenance()
    bad = []
    for f in STAGE_FILES:
        p = out / f
        if not p.exists():
            bad.append(f"{f}: missing")
            continue
        h = C.read_json(p).get("gate_cfg_sha256")
        if h != cur["gate_cfg_sha256"]:
            bad.append(f"{f}: gate_cfg_sha256 {str(h)[:12]} != current {cur['gate_cfg_sha256'][:12]}")
    if bad:
        raise SystemExit("[evidence] stage outputs not produced with the current gate library (gate provenance); re-run "
                         "`python -m evalx.run all --force`:\n  " + "\n  ".join(bad))
    return cur


def qnx_fault_block() -> dict | None:
    """[QNX] fault matrix written by QNX-SEC/QNX-2 (evidence/qnx/fault_matrix_qnx.json), summarised with its sha256 so
    the headline can cite it; EVAL does not run or edit it."""
    p = EV / "qnx" / "fault_matrix_qnx.json"
    if not p.exists():
        return None
    q = C.read_json(p)
    rows = q.get("rows", [])
    return {"env": "QNX", "source_file": C.rel(p), "source_sha256": C.sha256_file(p),
            "image": q.get("image"), "arch": q.get("arch"), "label": q.get("label"),
            "gate_envelope": q.get("gate_envelope") or q.get("envelope") or q.get("gate_cfg_sha256") or
            "not recorded in the QNX file",
            "totals": {"n_pass": sum(int(r.get("n_pass", 0)) for r in rows), "n": sum(int(r.get("n", 0)) for r in rows),
                       "rows": len(rows)},
            "note": "QNX lane in QEMU (TCG); pass counts only, no timing. Produced by qnx/ (not EVAL)."}


def _dp(v, n=3):
    return None if v is None else round(float(v), n)


DET_LABEL = {
    "ensemble": "ensemble disagreement (variance of the 5 policy heads; our first detector)",
    "clock": "fixed-step clock / deadline (ask at task tick D; RESCUE's mandatory decoy baseline)",
    "random": "random asking at the same ask rate",
    "risk": "learned risk head (27-32-32-1 MLP on policy input + task clock + ensemble score; label = episode failed)",
    "risk_notime": "learned risk head without the task clock",
    "askvalue": "fork-trained askvalue head (same MLP; label = failed AND ghost forks show held help recovers it)",
    "askvalue_notime": "askvalue head without the task clock",
    "deadline_or_askvalue": "hybrid: deadline OR askvalue head",
    "deadline_or_risk": "hybrid: deadline OR risk head",
    "no_progress": "no-progress heuristic", "stall": "stall heuristic", "knn": "kNN novelty", "tide": "TIDE chunk "
    "discrepancy", "reversal": "direction-reversal rate"}


TRIGGER_RULE = ("which arm of the shipped detector fired each ask, re-derived the way runtime/policy_main.c labels it "
                "(by_deadline = !(ask_score > threshold)): 'head' if the logged head score exceeds the exported threshold, "
                "else 'deadline'; 'forced' = an ask injected by the harness; 'ensemble' = no learned head exported")


def ask_trigger_fn(exported: dict | None):
    """Label each deployed ask with the arm that fired it (hybrid 'deadline OR head')."""
    thr = None if not exported else exported.get("threshold")
    hybrid = bool(exported) and exported.get("deadline_ticks") is not None

    def f(a: dict) -> str:
        if a.get("forced"):
            return "forced"
        if thr is None:
            return "ensemble"
        if not hybrid or a["score"] > thr:
            return "head"
        return "deadline"
    return f


def describe_shipped(exp: dict | None) -> str:
    if not exp:
        return "ensemble disagreement (no learned head exported)"
    d = exp["detector"]
    base = DET_LABEL.get(d, d)
    dl = exp.get("deadline_ticks")
    return (f"{base}; logit threshold set on the disjoint cal split for a first-ask rate <= {exp['budget_ask_rate']}"
            + (f", plus a deadline at task tick {int(dl)}" if dl is not None else "")
            + "; selected by the pre-registered rule on cal")


def check_vs_qnx_summary(H: list[dict]) -> None:
    """QNX-2 publishes its own numbers in evidence/qnx/summary_qnx.json; ours are re-derived from the raw QNX files.
    Refuse to write a summary whose QNX values disagree with QNX-2's for the same id."""
    p = EV / "qnx" / "summary_qnx.json"
    if not p.exists():
        return
    theirs = {it["id"]: it.get("value") for it in C.read_json(p).get("items", [])}
    bad = [(h["id"], h["value"], theirs[h["id"]]) for h in H if h["env"] == "QNX" and h["id"] in theirs
           and h["value"] != theirs[h["id"]]]
    if bad:
        raise SystemExit(f"[evidence] QNX values disagree with evidence/qnx/summary_qnx.json: {bad}")


def build_headline(det_pub: dict, main: dict, hiq: dict, ci: dict) -> list[dict]:
    from tools.verify import derive
    H = []

    def add(group, id_, label, file, env="HOST", unit=None, **src):
        v = derive({"file": file, **src}, EV.parent)
        h = {"id": id_, "group": group, "label": label, "value": v, "env": env, "source": {"file": file, **src}}
        if unit:
            h["unit"] = unit
        H.append(h)

    HQ = "evidence/eval/helpiq.json"
    v1 = hiq.get("v1")
    hb = v1["headline_budget"] if v1 else None
    lb = min(v1["budgets"]) if v1 else None
    ht = {r["name"]: i for i, r in enumerate(v1["headline_test"])} if v1 else {}
    lt = {r["name"]: i for i, r in enumerate(v1["low_budget_test"])} if v1 else {}
    sel = v1["selection"]["selected"] if v1 else None
    proto = "net rescues per ask = (rescued - harmed episodes) / asks; counterfactual first-ask protocol, test split"

    def fa(id_, name, budget_rows, idx, budget, what, group="help detector"):
        add(group, id_, f"{DET_LABEL.get(name, name)}: {what} at ask rate <= {budget} ({proto})", HQ,
            path=f"models.v1.{budget_rows}[{idx[name]}].net_rescue_per_ask_3dp")

    if v1:
        # 1-3 = README headline: the discovery, then what fixed it at a budget a clock cannot reach
        fa("firstask_net_rescue_per_ask_ensemble", "ensemble", "headline_test", ht, hb, "net rescues per ask")
        fa("firstask_net_rescue_per_ask_clock", "clock", "headline_test", ht, hb, "net rescues per ask (baseline)")
        fa("firstask_lowbudget_net_rescue_per_ask_askvalue", "askvalue", "low_budget_test", lt, lb, "net rescues per ask")
        fa("firstask_lowbudget_net_rescue_per_ask_random", "random", "low_budget_test", lt, lb,
           "net rescues per ask (baseline)")
        add("help detector", "firstask_lowbudget_askvalue_minus_random_ci95", f"askvalue minus random, net rescues per "
            f"ask at ask rate <= {lb}: paired-bootstrap 95% CI (excludes 0 = significant)", HQ,
            path=f"models.v1.low_budget_test[{lt['askvalue']}].net_rescue_per_ask_diff_vs_random_ci95_3dp")
        add("help detector", "firstask_lowbudget_net_rescue_per_ask_clock", f"clock at ask rate <= {lb}: null = the "
            f"clock cannot ask that rarely (failures run to the end, so any deadline exceeds the budget)", HQ,
            path=f"models.v1.low_budget_test[{lt['clock']}].net_rescue_per_ask")
        add("help detector", "help_detector_shipped", "help detector shipped in runtime/policy_main.c + "
            "help_head.lsh (pre-registered selection on the cal split at ask rate <= " f"{hb})", HQ,
            path="models.v1.selection.selected")
        add("help detector", "help_detector_shipped_description", "what the shipped detector is", HQ,
            path="models.v1.shipped_description")
        fa(f"firstask_net_rescue_per_ask_{sel}", sel, "headline_test", ht, hb, "net rescues per ask (SHIPPED)")
        add("help detector", "firstask_shipped_minus_clock_ci95", f"shipped ({sel}) minus clock, net rescues per ask at "
            f"ask rate <= {hb}: paired-bootstrap 95% CI (includes 0 = no detectable difference)", HQ,
            path=f"models.v1.headline_test[{ht[sel]}].net_rescue_per_ask_diff_vs_clock_ci95_3dp")
        add("help detector", "firstask_shipped_minus_random_ci95", f"shipped ({sel}) minus random, net rescues per ask "
            f"at ask rate <= {hb}: paired-bootstrap 95% CI", HQ,
            path=f"models.v1.headline_test[{ht[sel]}].net_rescue_per_ask_diff_vs_random_ci95_3dp")
        fa("firstask_net_rescue_per_ask_random", "random", "headline_test", ht, hb, "net rescues per ask (baseline)")
        for name in [d for d in ("deadline_or_askvalue", "deadline_or_risk", "askvalue", "risk", "no_progress")
                     if d in ht and d != sel]:
            fa(f"firstask_net_rescue_per_ask_{name}", name, "headline_test", ht, hb, "net rescues per ask")
        if "hybrid_question" in v1["selection"]:
            add("help detector", "hybrid_selected_on_cal", "pre-registered EVAL-2 question: did a hybrid (deadline OR "
                "head) win the cal selection and ship?", HQ, path="models.v1.selection.hybrid_question.hybrid_selected")
        add("help detector", "ask_budget", "pre-registered headline ask-rate budget (fraction of episodes with an ask)",
            HQ, path="models.v1.headline_budget")
        add("help detector", "detector_table_ref", "help detectors compared under the corrected first-ask protocol "
            "(evidence/eval/helpiq.json)", HQ, len="models.v1.headline_test")
    # deployed verdicts
    V = "evidence/eval/verdicts.json"
    add("verdicts", "justified_share", "share of deployed help asks judged JUSTIFIED by ghost forks (shipped detector, "
        "v1, 350 perturbed episodes)", V, path="justified_share.rate")
    for v in ("JUSTIFIED", "UNNECESSARY", "TOO_LATE", "AMBIGUOUS"):
        add("verdicts", f"verdict_{v.lower()}", f"deployed help asks judged {v}", V, list="asks",
            count_where={"verdict": v})
    for t in ("deadline", "head"):     # which arm of the hybrid asked, and which arm asked too late
        add("verdicts", f"asks_by_{t}", f"deployed help asks fired by the shipped hybrid's {t} arm", V, list="asks",
            count_where={"trigger": t})
        for v in ("TOO_LATE", "JUSTIFIED"):
            add("verdicts", f"verdict_{v.lower()}_by_{t}", f"deployed help asks fired by the {t} arm and judged {v}",
                V, list="asks", count_where={"trigger": t, "verdict": v})
    add("verdicts", "replay_fidelity", "bit-exact replays (deployed episodes + ghost forks)", V,
        path="replay_fidelity.label")
    # regression + release gate
    R = "evidence/ci/v1_vs_v2.json"
    it = next(i for i, s in enumerate(main["splits"]) if s["split"] == "perturbed")
    add("release gate", "release_gate", "release gate v1 -> v2 (PASS = no card regressed and no significant decrease; "
        "it does NOT mean v2 is better overall)", R, path="gate.verdict")
    add("release gate", "heldout_fixed", "held-out incident cards fixed v1 -> v2 (v1 <= 30%, v2 >= 70% over 10 seeds)",
        R, list="cards", count_where={"split": "heldout", "verdict": "fixed"})
    add("release gate", "heldout_regressed", "held-out incident cards regressed v1 -> v2", R, list="cards",
        count_where={"split": "heldout", "verdict": "regressed"})
    add("release gate", "heldout_cards", "held-out incident cards", R, list="cards", count_where={"split": "heldout"})
    if "control" in ci:
        add("release gate", "control_heldout_fixed", "held-out cards fixed by the data-matched control (same extra "
            "data, no verdict keying): v2's gain is NOT shown to come from the verdicts", R, list="control.cards",
            count_where={"split": "heldout", "verdict": "fixed"})
        add("release gate", "control_gate", "release gate v1 -> data-matched control", R, path="control.gate.verdict")
        add("release gate", "control_heldout_regressed", "held-out incident cards the data-matched control regressed "
            "(v2 regressed none: the gate tells the two apart, on one card)", R, list="control.cards",
            count_where={"split": "heldout", "verdict": "regressed"})
        if ci["control"].get("regressed_heldout_seeds"):
            add("release gate", "control_regressed_heldout_seed", "scenario seed of the first held-out card the "
                "data-matched control regressed", R, path="control.regressed_heldout_seeds[0]")
            # the same card under v2 and under the control, so the text can say v2 also lost ground on it
            seed = ci["control"]["regressed_heldout_seeds"][0]
            j = next((i for i, c in enumerate(ci["cards"]) if c.get("split") == "heldout"
                      and str(c.get("name", "")).endswith(f"seed {seed}")), None)
            jc = None if j is None else next((i for i, c in enumerate(ci["control"]["cards"])
                                              if c.get("card_id") == ci["cards"][j]["card_id"]), None)
            if j is not None:
                add("release gate", "control_regressed_card_v1_k", "v1 successes on that card (of n seeds)", R,
                    path=f"cards[{j}].v1.k")
                add("release gate", "control_regressed_card_v2_k", "v2 successes on that card (of n seeds): v2 also "
                    "lost ground, short of the pre-registered regression threshold (v2 <= 0.3)", R,
                    path=f"cards[{j}].v2.k")
                add("release gate", "control_regressed_card_n", "seeds per card", R, path=f"cards[{j}].v2.n")
                add("release gate", "control_regressed_card_v2_verdict", "v2's verdict on that card", R,
                    path=f"cards[{j}].verdict")
            if jc is not None:
                add("release gate", "control_regressed_card_control_k", "data-matched control successes on that card "
                    "(of n seeds)", R, path=f"control.cards[{jc}].control.k")
    add("release gate", "known_bad_gate", "release gate on a deliberately broken policy (must FAIL)", R,
        path="known_bad.gate.verdict")
    add("release gate", "v1_perturbed_success", "v1 success rate, 200 fresh perturbed cards", R,
        path=f"splits[{it}].v1.rate")
    add("release gate", "v2_perturbed_success", "v2 success rate, 200 fresh perturbed cards", R,
        path=f"splits[{it}].v2.rate")
    add("release gate", "mcnemar_p", "exact McNemar p, v1 vs v2 on 200 fresh perturbed cards: no detectable change "
        "unless < 0.05 (this is NOT the test of the held-out fixes)", R, path=f"splits[{it}].mcnemar.p_exact")
    add("release gate", "mcnemar_p_bh", "same test, Benjamini-Hochberg adjusted", R, path=f"splits[{it}].bh.p_adj")
    add("release gate", "mcnemar_p_heldout_pooled", "exact McNemar p, held-out card x seed pairs pooled (pairs within "
        "a card are correlated: optimistic)", R, path="pooled.heldout.p_exact")
    # fault matrices: QNX (from evidence/qnx, produced by qnx/) and HOST (evalx.faults)
    QF, QE = "evidence/qnx/fault_matrix_qnx.json", "evidence/qnx/feature_evidence.json"
    if (EV.parent / QF).exists():
        add("fault matrix", "qnx_fault_matrix_pass", "[QNX] fault-injection runs ending in the expected outcome "
            "(QNX 8.0 in QEMU)", QF, env="QNX", list="rows", sum="n_pass")
        add("fault matrix", "qnx_fault_matrix_total", "[QNX] fault-injection runs", QF, env="QNX", list="rows", sum="n")
        add("fault matrix", "qnx_fault_rows", "[QNX] fault-matrix rows (scenarios)", QF, env="QNX", len="rows")
        add("fault matrix", "qnx_fault_matrix_arch", "[QNX] architecture of the QNX lane", QF, env="QNX", path="arch")
    if (EV.parent / QE).exists():
        add("fault matrix", "qnx_features_shown", "[QNX] QNX mechanisms shown in target logs", QE, env="QNX",
            dict="summary", count_values="SHOWN [QNX]")
        add("fault matrix", "qnx_features_total", "[QNX] QNX mechanisms tagged", QE, env="QNX", len="summary")
    QL, QI = "evidence/qnx/x86_64-tcg-secure/lane.json", "evidence/qnx/io_agreement.json"
    if (EV.parent / QL).exists():
        add("fault matrix", "qnx_help_trigger", "[QNX] what triggered the HELP on the secure QNX lane "
            "(calibrated_help_head = the shipped detector, not forced)", QL, env="QNX", path="help_held.help_trigger")
        add("fault matrix", "qnx_help_seed", "[QNX] scenario seed of that HELP", QL, env="QNX", path="help_held.help_seed")
    if (EV.parent / QI).exists():
        add("fault matrix", "qnx_host_io_agreement", "[QNX] vs [HOST]: policy_main.c output messages identical byte for "
            "byte on QNX and on the host build, fed the same recorded inputs (per-tick outputs agreeing / compared; the "
            "claim is k == n: how many ticks a lane run covers depends on the asynchronous emulator)", QI,
            env="QNX", path="per_tick_outputs_agree", run_dependent="k_equals_n")
    check_vs_qnx_summary(H)
    F = "evidence/faults/fault_matrix.json"
    add("fault matrix", "fault_matrix_pass", "[HOST] host-shim fault-matrix runs passed (real processes, shipped "
        "detector loaded via --calib)", F, path="totals.n_pass")
    add("fault matrix", "fault_matrix_total", "[HOST] host-shim fault-matrix runs", F, path="totals.n")
    add("fault matrix", "unsafe_bus_writes", "[HOST] unsafe bus writes across the host fault matrix", F,
        path="totals.unsafe_writes")
    add("fault matrix", "hostile_ticks", "[HOST] control ticks run under hostile inputs in the committed host fault "
        "matrix (sum of the per-row counts; run-dependent, real processes: the reproducible claim is 0 unsafe writes "
        "across all of them)", F, list="rows", sum="hostile_ticks")
    # original (flawed, multi-counting) metric, kept for transparency
    D = "evidence/detectors.json"
    dets = det_pub["detectors"]
    idx = {r["name"]: i for i, r in enumerate(dets)}
    from evalx.helpeval import HYBRIDS
    base = HYBRIDS.get(sel, sel)     # hybrids are not scored under the original metric: report their head part
    if base in idx:
        add("original metric", "help_precision_lift", f"ORIGINAL metric (flaw F1: multi-counts asks): "
            + (f"head part ({base}) of the shipped hybrid ({sel})" if base != sel else f"shipped detector ({sel})")
            + " timely-ask precision / random's, 1 ask per episode; below 1 = worse than random", D, unit="x",
            path=f"detectors[{idx[base]}].lift_vs_random_2dp")
    add("original metric", "ensemble_precision_lift", "ORIGINAL metric: ensemble timely-ask precision / random's at 1 "
        "ask per episode (below 1 = worse than random)", D, unit="x", path=f"detectors[{idx['ensemble']}].lift_vs_random_2dp")
    add("original metric", "ensemble_precision", "ORIGINAL metric: ensemble timely-ask precision at 1 ask per episode",
        D, path=f"detectors[{idx['ensemble']}].precision_at_budget")
    add("original metric", "clock_precision", "ORIGINAL metric: fixed-step clock timely-ask precision at 1 ask per "
        "episode", D, path=f"detectors[{idx['clock']}].precision_at_budget")
    # other
    add("other", "parity_check", "C MLP vs numpy reference", "evidence/eval/parity.json", path="parity_check")
    add("other", "falsifier_cem_per_500", "v1 failures per 500 sims, CEM search", "evidence/eval/falsifier.json",
        path="cem.failures_per_500")
    add("other", "falsifier_uniform_per_500", "v1 failures per 500 sims, uniform sampling",
        "evidence/eval/falsifier.json", path="uniform.failures_per_500")
    add("other", "gate_cfg_sha256", "sha256 of the gate configuration every [HOST] number was produced with",
        "evidence/eval/gate_integration.json", path="gate_cfg_sha256")
    return H


def write_readme(H: list[dict], hiq: dict) -> None:
    """evidence/README.md - "how to read these numbers". Generated from summary.json values (nothing typed by hand)."""
    V = {h["id"]: h["value"] for h in H}
    E = {h["id"]: h["env"] for h in H}

    def v(k, default="n/a"):
        x = V.get(k, default)
        if isinstance(x, float):
            x = round(x, 3)
        if isinstance(x, list):
            x = "[" + ", ".join(str(round(e, 3)) if isinstance(e, float) else str(e) for e in x) + "]"
        return f"**{x}** [{E.get(k, 'HOST')}]" if k in V else "n/a"
    m = hiq.get("v1", {})
    hb, lb = m.get("headline_budget"), min(m.get("budgets", [0.1]))
    sel = V.get("help_detector_shipped")
    hyb = (m.get("selection", {}).get("hybrid_question") or {})
    L = [
        "# How to read these numbers",
        "",
        "_Generated by `python -m evalx.evidence` from `summary.json`; every value below is re-derived by `make verify`._",
        "",
        "## Labels",
        "- **[HOST]**: in-process MuJoCo simulation + the same C core (gate, MLP, help head) on the development Mac, or the",
        "  host-shim processes (rt_core / policy / console over Unix sockets). Large-N statistics come from here.",
        "- **[QNX]**: QNX 8.0 in QEMU (" + str(V.get("qnx_fault_matrix_arch", "see evidence/qnx")) + ", TCG). Sources are under",
        "  `evidence/qnx/` only (written by `qnx/`, not by EVAL); `make verify` fails if a QNX label points anywhere else.",
        "  Pass counts and event order only - no timing of any kind is published.",
        "- Everything is simulation. Nothing here is a safety claim.",
        "- `gate_cfg_sha256` (" + str(V.get("gate_cfg_sha256", "?"))[:16] + "...) ties every [HOST] number to the gate",
        "  configuration (data-derived envelope, `core/so101_limits.h`) it was produced with.",
        "",
        "## The help detector: what we found (the honest story)",
        f"1. **Our first detector was worse than random.** Ensemble disagreement - the textbook uncertainty signal - had a",
        f"   precision ratio vs random of {v('ensemble_precision_lift')} under the original metric, and {v('firstask_net_rescue_per_ask_ensemble')}",
        f"   net rescues per ask under the corrected protocol at ask rate <= {hb}, against {v('firstask_net_rescue_per_ask_random')}",
        f"   for random asking and {v('firstask_net_rescue_per_ask_clock')} for a fixed clock.",
        "2. **How Lockstep caught it.** Every ask is forked in simulation (continue alone vs held + human takeover), so",
        "   each ask gets a counterfactual verdict, and the pre-registered detector table always includes the two decoys",
        "   RESCUE (arXiv:2610.13516) insists on: random asking at the same rate, and a fixed clock. In the first locked",
        "   run the clock beat every detector, which exposed that v1's failures are late time-outs that stay recoverable for a long time. Our own",
        "   audit then found the original precision metric multi-counts asks (F1) and credits asks from one realisation",
        "   (F2); the corrected metric (one ask per episode, executed counterfactually, net rescues per ask) was",
        "   pre-registered and locked before any new detector was scored.",
        f"3. **What works.** At a low ask rate (<= {lb}) the fork-trained askvalue head rescues",
        f"   {v('firstask_lowbudget_net_rescue_per_ask_askvalue')} episodes per ask vs {v('firstask_lowbudget_net_rescue_per_ask_random')}",
        f"   for random (difference CI {v('firstask_lowbudget_askvalue_minus_random_ci95')}); a clock cannot ask that rarely",
        "   (value null).",
        f"4. **What ships.** The pre-registered rule (best net rescues per ask on the *cal* split at ask rate <= {hb}) picked",
        f"   **{sel}**: {V.get('help_detector_shipped_description', '')}. On test it gets",
        f"   {v('firstask_net_rescue_per_ask_' + str(sel))} net rescues per ask; difference vs the clock",
        f"   {v('firstask_shipped_minus_clock_ci95')} (a CI that includes 0 means we cannot claim it beats the clock),",
        f"   vs random {v('firstask_shipped_minus_random_ci95')}.",
    ]
    if hyb:
        L += [f"5. **Hybrid (EVAL-2, pre-registered).** 'deadline OR head' detectors were added and re-locked before scoring.",
              f"   Did a hybrid win the cal selection and ship? {v('hybrid_selected_on_cal')}. Test results:",
              f"   deadline_or_askvalue {v('firstask_net_rescue_per_ask_deadline_or_askvalue')},"
              f" deadline_or_risk {v('firstask_net_rescue_per_ask_deadline_or_risk')} net rescues per ask at ask rate <= {hb}",
              "   (if one of them shipped, its value is the 'SHIPPED' line above). Full grid: `eval/helpiq.json`",
              "   `models.v1.hybrid_selection`."]
    L += [
        "",
        "## Deployed asks and the release gate",
        f"- Deployed v1 with the shipped detector: {v('justified_share')} of asks were JUSTIFIED by ghost forks",
        f"  ({v('verdict_justified')} justified, {v('verdict_unnecessary')} unnecessary, {v('verdict_too_late')} too late,",
        f"  {v('verdict_ambiguous')} ambiguous). Replays: {v('replay_fidelity')} bit-exact.",
        f"- By trigger: the risk head fired {v('asks_by_head')} asks ({v('verdict_justified_by_head')} justified,"
        f" {v('verdict_too_late_by_head')} too late), the deadline {v('asks_by_deadline')}",
        f"  ({v('verdict_justified_by_deadline')} justified, {v('verdict_too_late_by_deadline')} too late)."
        " `eval/verdicts.json` `by_trigger` (each ask's `trigger` re-derived as runtime/policy_main.c labels it).",
        f"- Release gate v1 -> v2: {v('release_gate')}. Held-out incident cards fixed {v('heldout_fixed')} of {v('heldout_cards')},",
        f"  regressed {v('heldout_regressed')}. A data-matched control (same extra data, no verdict keying) fixed",
        f"  {v('control_heldout_fixed')} but regressed {v('control_heldout_regressed')} (seed"
        f" {v('control_regressed_heldout_seed', 'none')}; its gate: {v('control_gate')}); a deliberately broken model:"
        f" {v('known_bad_gate')}.",
        f"- On 200 fresh perturbed cards v1 {v('v1_perturbed_success')} vs v2 {v('v2_perturbed_success')}, exact McNemar p",
        f"  {v('mcnemar_p')}: no detectable change unless p < 0.05. **PASS means nothing regressed and the gate rejects a",
        "  broken model; it does not mean v2 is better overall.**",
        "",
        "## Fault matrices",
        f"- [QNX] {v('qnx_fault_matrix_pass')} of {v('qnx_fault_matrix_total')} fault-injection runs ({v('qnx_fault_rows')} rows)",
        f"  ended as expected; {v('qnx_features_shown')} of {v('qnx_features_total')} QNX mechanisms shown in target logs.",
        f"  On the secure lane the HELP was triggered by {v('qnx_help_trigger')} (seed {v('qnx_help_seed')}); the policy",
        f"  process's output messages on QNX and on the host build agree byte for byte on every tick compared",
        f"  ({v('qnx_host_io_agreement')} in the committed run; the count varies with the emulator, `make verify` checks k == n)",
        "  when fed identical recorded inputs (`qnx/io_agreement.json`).",
        f"- [HOST] {v('fault_matrix_pass')} of {v('fault_matrix_total')} host-shim runs passed with the shipped detector loaded",
        f"  (`--calib`), {v('unsafe_bus_writes')} unsafe bus writes. Host and QNX are different runs; never mix their labels.",
        "",
        "## Files",
        "| File | What |",
        "|---|---|",
        "| `summary.json` | every headline number: `id`, `group`, `label`, `value`, `env`, `source` (re-derivable) |",
        "| `eval/helpiq.json` | corrected first-ask table (all detectors, budgets 0.1/0.25/0.5, bootstrap CIs), selection, hybrid grid |",
        "| `detectors.json` | original-metric detector table (kept for transparency; multi-counts asks) |",
        "| `eval/verdicts.json` | every deployed ask with its ghost-fork verdict |",
        "| `ci/v1_vs_v2.json` | per-card regression, iid splits, release gate, control, known-bad |",
        "| `faults/fault_matrix.json` | [HOST] fault matrix + host/QNX agreement + a copy of the [QNX] totals with the QNX file's sha256 |",
        "| `eval/gate_integration.json` | gate configuration and the as-built (no-clip) finding |",
        "| `eval/preregistration.yaml`, `eval/prereg.lock.json` | what was frozen before scoring |",
        "| `incidents/<id>/` | replayable incidents (poses, ghost, hash-chained log, verdict) |",
        "| `qnx/` | QNX lane evidence (not EVAL's) |",
        ""]
    (EV / "README.md").write_text("\n".join(L))


def assemble(out: Path = C.BUILD) -> None:
    from tools import sha256sums
    out = Path(out)
    pr = C.load_prereg()
    lock = C.read_json(EV / "eval" / "prereg.lock.json")
    if lock["sha256"] != C.sha256_file(C.PREREG):
        raise SystemExit("[evidence] preregistration.yaml changed after lock: refusing to assemble")
    (EV / "eval").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(C.PREREG, EV / "eval" / "preregistration.yaml")
    gate = check_gate(out)
    C.scrub_abs_paths(C.eval_owned_artifact_jsons())
    G = {"gate_cfg_sha256": gate["gate_cfg_sha256"]}

    # detectors
    det = C.read_json(out / "detectors.json")
    det_pub = {k: v for k, v in det.items() if k != "definitions"}
    det_pub["definitions"] = det["definitions"].strip().splitlines()
    for r in det_pub["detectors"]:   # display copy (2 dp) for headline use; full precision stays alongside
        r["lift_vs_random_2dp"] = round(r["lift_vs_random"], 2) if r["lift_vs_random"] is not None else None
    det_pub.update(G)
    C.write_json(EV / "detectors.json", det_pub)

    # incidents + verdicts
    eps = {p: C.read_json(out / f"incidents_{p}.json") for p in ("seen", "heldout")}
    model_sha = eps["seen"]["model_sha256"]
    allv = []
    n_ep, n_rep, n_asks, n_frep = 0, 0, 0, 0
    exported = C.read_json(out / "helpiq_v1.json").get("exported") if (out / "helpiq_v1.json").exists() else None
    trigger = ask_trigger_fn(exported)
    for p, d in eps.items():
        for e in d["episodes"]:
            n_ep += 1
            n_rep += int(e["replay_ok"])
            for a in e["asks"]:
                n_asks += 1
                n_frep += int(a["ghost"]["fork_replay_ok"])
                allv.append({"pool": p, "seed": e["seed"], "tick": a["tick"], "verdict": a["verdict"],
                             "alone": f"{a['fork']['alone']['k_success']}/{a['fork']['K']}",
                             "help": f"{a['fork']['help']['k_success']}/{a['fork']['K']}",
                             "expanded": a["fork"]["expanded"], "trigger": trigger(a)})
    silent = [{"pool": p, "seed": e["seed"], "reason": e["result"]["reason"].split("(")[0],
               "horizon_tick": (e.get("horizon") or {}).get("horizon_tick")}
              for p, d in eps.items() for e in d["episodes"] if not e["asks"] and not e["result"]["success"]]
    deployed = {p: {"episodes": len(d["episodes"]),
                    "success_with_help": C.rate(sum(e["result"]["success"] for e in d["episodes"]), len(d["episodes"])),
                    "asks": sum(len(e["asks"]) for e in d["episodes"])} for p, d in eps.items()}
    nj = sum(x["verdict"] == "JUSTIFIED" for x in allv)
    C.write_json(EV / "eval" / "verdicts.json", {
        "env": "HOST", "model_sha256": model_sha, **G, "asks": allv,
        "justified_share": C.rate(nj, len(allv)),
        "detector": (C.read_json(out / "helpiq_v1.json").get("exported") or {"detector": "ensemble"}),
        "counts": {v: sum(x["verdict"] == v for x in allv) for v in ("JUSTIFIED", "UNNECESSARY", "TOO_LATE", "AMBIGUOUS")},
        "by_trigger": {t: {v: sum(x["trigger"] == t and x["verdict"] == v for x in allv)
                           for v in ("JUSTIFIED", "UNNECESSARY", "TOO_LATE", "AMBIGUOUS")}
                       for t in sorted({x["trigger"] for x in allv})},
        "trigger_rule": TRIGGER_RULE,
        "silent_failures": silent, "deployed": deployed,
        "replay_fidelity": {"episodes_bit_exact": n_rep, "episodes": n_ep, "ghost_forks_bit_exact": n_frep,
                            "ghost_forks": n_asks, "label": f"{n_rep + n_frep}/{n_ep + n_asks}"},
        "method": "evalx.ghost (RESCUE-style branching, Jeffreys posteriors, pre-registered rules)"})
    inc_rows = write_incidents(out, {p: d["episodes"] for p, d in eps.items()}, model_sha, G)

    # CI
    rg = C.read_json(out / "regress.json")
    main = rg["docs"]["v2"]
    heldout = [c for c in main["cards"] if c["split"] == "heldout"]
    b = sum(c["mcnemar"]["b"] for c in heldout)
    cc = sum(c["mcnemar"]["c"] for c in heldout)
    ci = dict(main)
    ci.update(G)
    ci["pooled"] = {"heldout": {"b": b, "c": cc, "p_exact": C.mcnemar_exact(b, cc),
                                "note": "all held-out card x seed pairs pooled (pairs within a card are not independent)"}}
    kb = rg["docs"]["known_bad"]
    ci["known_bad"] = {"model": kb["models"]["known_bad"], "gate": kb["gate"],
                       "splits": kb["splits"], "regressed_cards": sum(c["verdict"] == "regressed" for c in kb["cards"]),
                       "requirement": "a deliberately broken policy (v1, out_mean +0.35 rad on joints 1-2) must FAIL",
                       "requirement_met": kb["gate"]["verdict"] == "FAIL"}
    if "control" in rg["docs"]:
        ct = rg["docs"]["control"]
        names = {c["card_id"]: c.get("name", "") for c in main["cards"]}
        ci["control"] = {"model": ct["models"]["control"], "gate": ct["gate"], "splits": ct["splits"],
                         "fixed_cards": sum(c["verdict"] == "fixed" for c in ct["cards"]),
                         # name the held-out cards the control broke (v2's own list is in `cards`)
                         "regressed_heldout_cards": [names.get(c["card_id"], c["card_id"]) for c in ct["cards"]
                                                     if c["split"] == "heldout" and c["verdict"] == "regressed"],
                         "regressed_heldout_seeds": [int(m.group(1)) for c in ct["cards"]
                                                     if c["split"] == "heldout" and c["verdict"] == "regressed"
                                                     and (m := re.search(r"seed (\d+)$", names.get(c["card_id"], "")))],
                         "cards": [{"card_id": c["card_id"], "split": c["split"], "verdict": c["verdict"],
                                    "control": c["v2"], "v1": c["v1"], "mcnemar": c["mcnemar"]} for c in ct["cards"]]}
    C.write_json(EV / "ci" / "v1_vs_v2.json", ci)
    C.write_json(EV / "eval" / "gate_integration.json", {
        "env": "HOST", **G, "gate": gate,
        "integ1": "every [HOST] stage output in build/evalx/ was produced by `python -m evalx.run all --force` with "
                  "this gate configuration (ls_gate_default_cfg of the loaded library, data-derived envelope); "
                  "evalx.evidence refuses to assemble otherwise", "finding": "EVAL-1: without a policy-side clip to the MJCF joint ranges the C gate hard-rejects "
                                  "(LIMIT_POS) chunks whose late rows overshoot the gripper's closed limit; the gate then "
                                  "disarms and the arm holds until a human releases it.",
        "iid": rg["noclip"]})

    # falsifier / retrain / faults / parity
    fz = C.read_json(out / "falsifier.json")
    C.write_json(EV / "eval" / "falsifier.json", {k: v for k, v in fz.items() if k not in ("rows", "uniform_rows", "gate")})
    rt = C.read_json(out / "retrain.json")
    rt.pop("gate", None)
    C.write_json(EV / "eval" / "retrain.json", rt)
    fm = C.read_json(out / "faults.json")
    fm.pop("gate", None)
    from evalx.faults import qnx_agreement
    fm["qnx_agreement"] = qnx_agreement(fm["rows"])      # recomputed against the QNX lanes present at assembly
    fm["qnx"] = qnx_fault_block()
    C.write_json(EV / "faults" / "fault_matrix.json", fm)
    C.write_json(EV / "eval" / "parity.json", {**parity(out), **G})

    # HELP-IQ: corrected counterfactual first-ask evaluation + shipped learned head (evalx.helpiq)
    hiq = {}
    for key in ("v1", "v2"):
        f = out / f"helpiq_{key}.json"
        if f.exists():
            r = C.read_json(f)
            hb = str(r["headline_budget"])
            hiq[key] = {k: v for k, v in r.items() if k not in ("definitions", "gate")}
            hiq[key]["definitions"] = r["definitions"].strip().splitlines()
            hiq[key]["headline_test"] = r["by_split"]["test"]["by_budget"][hb]
            hiq[key]["headline_cal"] = r["by_split"]["cal"]["by_budget"][hb]
            hiq[key]["low_budget_test"] = r["by_split"]["test"]["by_budget"][str(min(r["budgets"]))]
            hiq[key]["shipped_description"] = describe_shipped(r.get("exported"))
            for rows in (hiq[key]["headline_test"], hiq[key]["low_budget_test"], hiq[key]["headline_cal"]):
                for row in rows:   # display copies for headline use; full precision stays alongside
                    row["net_rescue_per_ask_3dp"] = _dp(row["net_rescue_per_ask"])
                    row["success_rate_3dp"] = _dp(row["success_rate"])
                    for k_src, k_dst in (("boot95", "ci95_3dp"), ("diff_vs_clock_boot95", "diff_vs_clock_ci95_3dp"),
                                         ("diff_vs_random_boot95", "diff_vs_random_ci95_3dp")):
                        ci_ = (row.get(k_src) or {}).get("net_rescue_per_ask")
                        row[f"net_rescue_per_ask_{k_dst}"] = None if ci_ is None else [_dp(ci_[0]), _dp(ci_[1])]
    if hiq:
        C.write_json(EV / "eval" / "helpiq.json", {"env": "HOST", **G, "models": hiq})

    # summary: the honest story leads; every entry has env + a re-derivable source.
    # Order = reading order; the first 3 are the README headline (tools/readme_numbers.py).
    H = build_headline(det_pub, main, hiq, ci)
    C.write_json(EV / "summary.json", {
        "schema": "lockstep/summary/v1",
        "env_note": "env HOST = in-process sim + host-shim C on macOS/arm64; env QNX = QNX 8.0 lane in QEMU (sources "
                    "under evidence/qnx/, produced by qnx/, not by EVAL). See evidence/README.md.",
        "preregistration_sha256": lock["sha256"], **G, "headline": H, "incidents": inc_rows})
    write_readme(H, hiq)
    # public-repo hygiene: repo-relative paths in every EVAL-written evidence JSON (cards excluded:
    # their id hashes the content, and they carry no paths)
    C.scrub_abs_paths([p for p in EV.rglob("*.json") if p.parts[len(EV.parts)] not in ("qnx", "demo")
                       and p.name != "card.json"])
    # SHA256SUMS for EVAL's leaves only: evidence/qnx is written by QNX-SEC/QNX-2, evidence/{ci,demo} sums by DEVOPS
    # `make sums`; the top-level evidence/SHA256SUMS lists only top-level files.
    for sub in sorted(p for p in EV.iterdir() if p.is_dir() and p.name not in ("qnx",)):
        sha256sums.write(sub)
    from tools.sha256sums import render
    (EV / "SHA256SUMS").write_text(render(EV))
    n = "evidence/ minus qnx/"
    print(f"[evidence] assembled; {len(inc_rows)} incidents; SHA256SUMS refreshed ({n})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--assemble-only", action="store_true")
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)
    if not a.assemble_only:
        from evalx import run
        args = ["all"] + (["--workers", str(a.workers)] if a.workers else [])
        run.main(args)
        return 0
    assemble()
    return 0


if __name__ == "__main__":
    sys.exit(main())
