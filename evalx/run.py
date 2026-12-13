"""EVAL pipeline CLI [HOST].

  python -m evalx.run [STAGE ...] [--smoke] [--workers N] [--force] [--relock]

Stages (default `all`, in this order; each caches its output under build/evalx/ and is skipped when the cache
exists unless --force):
  prereg     freeze evalx/preregistration.yaml: write evidence/eval/prereg.lock.json (sha256). Later stages
             refuse to run if the yaml no longer matches the lock (use --relock to re-freeze deliberately).
  helpiq     HELP-IQ: learned help heads (help_train pool) + counterfactual first-ask evaluation of every detector;
             exports the cal-selected head to ml/artifacts/v1/help_head.lsh             (build/evalx/helpiq_v1.json)
  detectors  shadow episodes of v1 + recoverability horizons -> detector table      (build/evalx/detectors.json)
  incidents  deployed v1 runs (seen + held-out pools) with ghost-fork verdicts       (build/evalx/incidents_*.json)
  retrain    export EVAL-verdict interventions; regenerate ml/artifacts/{v2,v2_control} via ml.retrain
  helpiq_v2  same HELP-IQ procedure for v2 (its own help_train rollouts), exports ml/artifacts/v2/help_head.lsh
  falsifier  CEM vs uniform falsification of v1                                        (build/evalx/falsifier.json)
  cards      write cards/*.json (seen / heldout / falsifier) validated against schemas/scenario-card.v1.json
  regress    v1 vs v2 / control / known-bad on cards x 10 seeds + iid splits; release gate (build/evalx/regress.json)
  faults     host-shim fault matrix, real processes, x20                               (build/evalx/faults.json)
  evidence   assemble evidence/ (python -m evalx.evidence does the same)
--smoke: tiny sizes into build/evalx/smoke/, nothing written to evidence/ or cards/ or ml/ (CI plumbing check).
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

from evalx import common as C

STAGES = ["prereg", "helpiq", "detectors", "incidents", "retrain", "helpiq_v2", "falsifier", "cards", "regress", "faults", "evidence"]


class Ctx:
    def __init__(self, a):
        self.smoke = a.smoke
        self.workers = a.workers
        self.force = a.force
        self.relock = a.relock
        self.pr = C.load_prereg()
        self.out = C.BUILD / "smoke" if a.smoke else C.BUILD
        self.out.mkdir(parents=True, exist_ok=True)
        if a.smoke:
            s = self.pr["sizes"]
            s.update(detectors_cal={"nominal": 6, "perturbed": 6}, detectors_test={"nominal": 6, "perturbed": 6},
                     incidents_seen=6, incidents_heldout=4, iid_nominal=4, iid_perturbed=4, seeds_per_card=10,
                     falsifier_budget=20, max_cards_per_split=2)
            self.pr["detectors"]["bootstrap"]["n"] = 20
            self.pr["ghost_fork"]["K"], self.pr["ghost_fork"]["K_expanded"] = 4, 4
        self.lock = (C.BUILD / "smoke" / "prereg.lock.json") if a.smoke else (C.EVIDENCE / "eval" / "prereg.lock.json")

    def cached(self, name):
        p = self.out / name
        return p.exists() and not self.force

    def art(self, key):
        return C.REPO / self.pr["models"][key]


def _wstage(path, obj):
    """Write a stage output with the gate configuration actually loaded in this process (gate provenance)."""
    obj = dict(obj)
    obj["gate"] = C.gate_provenance()
    obj["gate_cfg_sha256"] = obj["gate"]["gate_cfg_sha256"]
    return C.write_json(path, obj)


def log(msg):
    print(f"[evalx] {msg}", flush=True)


def prereg_sha():
    return C.sha256_file(C.PREREG)


def check_lock(cx) -> str | None:
    if not cx.lock.exists():
        return f"no pre-registration lock ({C.rel(cx.lock)}); run `python -m evalx.run prereg` first"
    lk = C.read_json(cx.lock)
    if lk.get("sha256") != prereg_sha():
        return f"evalx/preregistration.yaml changed after it was locked ({lk.get('sha256', '')[:12]} != {prereg_sha()[:12]})"
    return None


# ----------------------------------------------------------------------------- stages
def st_prereg(cx):
    if cx.lock.exists() and not cx.relock:
        err = check_lock(cx)
        if err:
            raise SystemExit(f"[evalx] {err}. Re-freeze deliberately with --relock.")
        log(f"pre-registration already locked: {prereg_sha()[:16]}")
        return
    C.write_json(cx.lock, {"file": C.rel(C.PREREG), "sha256": prereg_sha(), "env": "HOST",
                           "note": "written before the final evaluation; every later stage checks it"})
    log(f"locked pre-registration sha256 {prereg_sha()[:16]} -> {C.rel(cx.lock)}")


def st_detectors(cx):
    if cx.cached("detectors.json"):
        return log("detectors: cached")
    from evalx import detectors
    t = time.time()
    r = detectors.run(cx.art("v1"), cx.pr, cx.out, cx.workers, cache=not cx.force)
    r["preregistration_sha256"] = prereg_sha()
    _wstage(cx.out / "detectors.json", r)
    log(f"detectors: {r['episodes']} ({time.time() - t:.0f}s)")


def _helpiq(cx, key):
    name = f"helpiq_{key}.json"
    if cx.cached(name):
        return log(f"helpiq {key}: cached")
    if cx.smoke:
        return log(f"helpiq {key}: skipped in --smoke")
    from evalx import helpiq
    t = time.time()
    r = helpiq.run(cx.art(key), cx.pr, cx.workers)
    r["preregistration_sha256"] = prereg_sha()
    _wstage(cx.out / name, r)
    log(f"helpiq {key}: selected {r['selection']['selected']} ({time.time() - t:.0f}s)")


def st_helpiq(cx):
    _helpiq(cx, "v1")


def st_helpiq_v2(cx):
    _helpiq(cx, "v2")


def st_incidents(cx):
    from evalx import incidents
    for pool in ("seen", "heldout"):
        name = f"incidents_{pool}.json"
        if cx.cached(name):
            log(f"incidents {pool}: cached")
            continue
        t = time.time()
        eps = incidents.mine(cx.art("v1"), cx.pr, pool, cx.workers, cx.out / "incidents")
        _wstage(cx.out / name, {"pool": pool, "model": C.rel(cx.art("v1")),
                                     "model_sha256": C.sha256_file(cx.art("v1") / "policy.lsw"), "episodes": eps})
        vs = [a["verdict"] for e in eps for a in e["asks"]]
        log(f"incidents {pool}: {len(eps)} episodes, {len(vs)} asks, "
            f"{ {v: vs.count(v) for v in set(vs)} } ({time.time() - t:.0f}s)")


def st_retrain(cx):
    if cx.cached("retrain.json"):
        return log("retrain: cached")
    from evalx import retrain
    seen = C.read_json(cx.out / "incidents_seen.json")["episodes"]
    ds = retrain.export_dataset(seen, cx.out / "interventions", cx.out / "incidents")
    if cx.smoke:
        _wstage(cx.out / "retrain.json", {"dataset": ds, "trained": None, "note": "smoke: no training"})
        return log("retrain (smoke): dataset exported, training skipped")
    t = time.time()
    tr = retrain.retrain_v2(cx.out / "interventions", workers=cx.workers)
    _wstage(cx.out / "retrain.json", {"dataset": ds, "trained": tr, "env": "HOST"})
    log(f"retrain: {tr['cmd']} ({time.time() - t:.0f}s)")


def st_falsifier(cx):
    if cx.cached("falsifier.json"):
        return log("falsifier: cached")
    from evalx import falsifier
    t = time.time()
    r = falsifier.search(cx.art("v1"), cx.pr, cx.workers)
    r["model_sha256"] = C.sha256_file(cx.art("v1") / "policy.lsw")
    _wstage(cx.out / "falsifier.json", r)
    log(f"falsifier: uniform {r['uniform']['failures_per_500']:.0f}/500, cem {r['cem']['failures_per_500']:.0f}/500 "
        f"({time.time() - t:.0f}s)")


def _select_incident_cards(eps, split, model_sha, nmax):
    from evalx.incidents import make_card
    cand = [e for e in eps if e["alone_fails"]]
    cand.sort(key=lambda e: e["seed"])
    out, seen_ids = [], set()
    for e in cand:
        c = make_card(e, split, model_sha)
        if c["id"] not in seen_ids:
            seen_ids.add(c["id"])
            out.append(c)
        if len(out) >= nmax:
            break
    return out


def st_cards(cx):
    import jsonschema
    from evalx import falsifier
    schema = json.loads((C.REPO / "schemas" / "scenario-card.v1.json").read_text())
    nmax = cx.pr["sizes"]["max_cards_per_split"]
    cards = []
    for pool in ("seen", "heldout"):
        d = C.read_json(cx.out / f"incidents_{pool}.json")
        cards += _select_incident_cards(d["episodes"], pool, d["model_sha256"], nmax)
    fz = C.read_json(cx.out / "falsifier.json")
    fails = [r for r in fz["rows"] if not r["success"]]
    ids = set()
    for r in fails:
        c = falsifier.make_card(r, fz["model_sha256"])
        if c["id"] not in ids:
            ids.add(c["id"])
            cards.append(c)
        if len(ids) >= nmax:
            break
    for c in cards:
        jsonschema.validate(c, schema)
        assert C.card_id(c) == c["id"]
    cdir = cx.out / "cards" if cx.smoke else C.CARDS_DIR
    cdir.mkdir(parents=True, exist_ok=True)
    if not cx.smoke:
        for f in cdir.glob("*.json"):
            f.unlink()
    for c in cards:
        C.write_json(cdir / f"{c['split']}-{C.short_id(c['id'])}.json", c)
    _wstage(cx.out / "cards.json", {"cards": cards})
    log(f"cards: {len(cards)} -> {C.rel(cdir)} " +
        str({s: sum(c['split'] == s for c in cards) for s in ('seen', 'heldout', 'falsifier')}))


def st_regress(cx):
    if cx.cached("regress.json"):
        return log("regress: cached")
    from evalx import regress
    cards = C.read_json(cx.out / "cards.json")["cards"]
    units = regress.units_from(cards, cx.pr)
    broken = regress.make_broken(cx.art("v1") / "policy.lsw", cx.out / "known_bad" / "policy.lsw")
    models = {"v1": {"dir": str(cx.art("v1"))}, "v2": {"dir": str(cx.art("v2"))},
              "control": {"dir": str(cx.art("control"))},
              "known_bad": {"dir": str(cx.art("v1")), "lsw": str(broken)}}
    if cx.smoke:
        models.pop("control")
    t = time.time()
    res = regress.run_all(models, units, cx.pr, cx.workers)
    # as-built check (EVAL-1): v1 without the policy-side clip, iid splits only
    iid = [u for u in units if u.get("dist")]
    nc = regress.run_all({"v1_noclip": {"dir": str(cx.art("v1")), "clip": False}}, iid, cx.pr, cx.workers)
    lock_err = check_lock(cx)
    extra = [lock_err] if lock_err else []
    sha = prereg_sha()
    docs = {k: regress.build_ci_doc(res, units, models, "v1", k, cx.pr, sha, extra)
            for k in models if k != "v1"}
    noclip = {}
    for u in iid:
        o = nc["v1_noclip"][u["key"]]
        k = sum(v[0] for v in o.values())
        rej = sum(v[2] > 0 for v in o.values())
        o1 = res["v1"][u["key"]]
        noclip[u["key"]] = {"no_clip": C.rate(k, len(o)), "with_clip": C.rate(sum(v[0] for v in o1.values()), len(o1)),
                            "episodes_with_gate_hard_reject_no_clip": rej}
    _wstage(cx.out / "regress.json", {"docs": docs, "noclip": noclip,
                                           "raw": {m: {k: {str(s): v for s, v in d.items()} for k, d in r.items()}
                                                   for m, r in res.items()}})
    log(f"regress: " + ", ".join(f"v1 vs {k}: {d['gate']['verdict']}" for k, d in docs.items()) +
        f" ({time.time() - t:.0f}s)")


def st_faults(cx):
    if cx.cached("faults.json"):
        return log("faults: cached")
    from evalx import faults
    t = time.time()
    r = faults.run(repeats=2 if cx.smoke else cx.pr["faults"]["repeats"], parallel=6)
    _wstage(cx.out / "faults.json", r)
    log(f"faults: {r['totals']} ({time.time() - t:.0f}s)")


def st_evidence(cx):
    if cx.smoke:
        return log("evidence: skipped in --smoke")
    from evalx import evidence
    evidence.assemble(cx.out)


FN = {s: globals()[f"st_{s}"] for s in STAGES}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stages", nargs="*", default=["all"])
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--relock", action="store_true")
    a = ap.parse_args(argv)
    stages = STAGES if a.stages in (["all"], []) else a.stages
    for s in stages:
        if s not in FN:
            ap.error(f"unknown stage {s}")
    cx = Ctx(a)
    gp = C.gate_provenance()   # raises on a stale library (envelope != core/so101_limits.h)
    log(f"gate cfg sha256 {gp['gate_cfg_sha256'][:16]} (lib {gp['lib_sha256'][:12]})")
    for s in stages:
        if s != "prereg":
            err = check_lock(cx)
            if err and not (a.smoke and "prereg" in stages):
                if a.smoke:
                    st_prereg(cx)
                else:
                    raise SystemExit(f"[evalx] {err}")
        log(f"stage {s}")
        FN[s](cx)
        # workers are spawned processes that load the library themselves: a rebuild during a stage would mix envelopes
        if C.sha256_file(C.REPO / gp["lib"]) != gp["lib_sha256"]:
            raise SystemExit(f"[evalx] {gp['lib']} changed during stage {s}: outputs may mix gate builds; re-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
