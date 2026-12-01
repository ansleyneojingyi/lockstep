"""HELP-IQ [HOST]: real multi-process loop (sim.bus_emulator <-> rt_core --sync <-> policy over host-shim sockets)
with ml/artifacts/v1/help_head.lsh picked up automatically next to --calib. On a realistic perturbed card the
calibrated (NOT forced) learned head must ask, rt-core must hold the HELP until the console resolves it, and the
policy must drive again afterwards. No timing measured or reported. The loop is asynchronous, so the ask tick may
differ from the in-process shadow run (seed 400110: shadow asks at tick 93; seed 400119: tick 12)."""
from __future__ import annotations

from pathlib import Path

import pytest

from test_rtml_e2e import _kinds, _run, _teardown_stacks, emu  # noqa: F401  (RTML harness + module fixture + autouse teardown, same dir)

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
pytestmark = pytest.mark.skipif(not (ART / "help_head.lsh").exists(), reason="no v1 help_head.lsh (python -m evalx.helpiq)")


@pytest.mark.parametrize("seed", [400119, 400110])
def test_e2e_help_head_unforced_ask(emu, seed):  # noqa: F811
    from sim.cards import sample_card
    ready, events, st, recs, succ, _ = _run(emu, ["--calib", str(ART / "calib.json")], ticks=300, seed=seed,
                                            card=sample_card(seed, "perturbed"))
    assert ready["detector"] == "help_head" and ready["help"] is True
    c = st["counters"]
    assert c["unsafe_writes"] == 0
    helps = [e for e in events if e["event"] == "help"]
    assert helps, f"calibrated help head did not ask on perturbed seed {seed}"
    dl = ready.get("deadline_ticks", -1.0)
    for h in helps:   # shipped LSHELP02 hybrid (EVAL-2): an ask is a head crossing OR the once-per-task deadline
        assert h["threshold"] == ready["threshold"]
        if h.get("trigger") == "deadline":
            assert dl >= 0 and h["task_tick"] >= dl and h["detector_score"] <= h["threshold"]
        else:
            assert h["detector_score"] > h["threshold"]
    assert sum(h.get("trigger") == "deadline" for h in helps) <= 1
    assert len(_kinds(recs, "HELP")) == len(helps)
    t_res = min(r["tick"] for r in _kinds(recs, "RESOLVE"))
    resumed = [r for r in recs if r["kind"] == "LEASE" and r["tick"] > t_res and r["inputs"].get("event") == "ACT"
               and r["reason"] == "OK"]
    assert resumed, "policy did not drive again after RESOLVE(RESUME)"
    print(f"[HOST] e2e help_head seed={seed}: helps={[(h['tick'], h['task_tick'], round(h['detector_score'], 3)) for h in helps]} "
          f"threshold={ready['threshold']:.4f} reject={c['reject']} resumed_at_tick={resumed[0]['tick']} success={succ}")
