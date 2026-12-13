"""Recoverability gate [HOST], real processes: sim.bus_emulator <-> rt_core --sync <-> build/host/policy with
--help-head ml/artifacts/v1/help_heads/gate_a10.lsh (LSHELP03, AND mode). The policy must report gate_mode "and",
ask only inside [D, D + window] with logit > threshold ("trigger":"deadline_gate"), print at most one ask or one
needs_reset per task, and never send a HELP for a needs_reset. In the in-process shadow run seed 400106 asks at tick
100 and seed 400100 is vetoed (NEEDS_RESET at tick 141); the loop is asynchronous, so the test only requires the
rule, plus at least one gate decision across the two seeds. A corrupted LSHELP03 head is fatal (exit 2)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from test_rtml_e2e import _run, _teardown_stacks, emu  # noqa: F401  (RTML harness + module fixture, same dir)
from test_sys_runtime import POLICY  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
GATE = ART / "help_heads" / "gate_a10.lsh"
pytestmark = pytest.mark.skipif(not GATE.exists(), reason="no gate_a10.lsh (python -m evalx.recgate all)")
_SEEN = []


@pytest.mark.parametrize("seed", [400106, 400100])
def test_e2e_and_gate(emu, seed):  # noqa: F811
    from sim.cards import sample_card
    ready, events, st, recs, succ, _ = _run(emu, ["--calib", str(ART / "calib.json"), "--help-head", str(GATE)],
                                            ticks=300, seed=seed, card=sample_card(seed, "perturbed"))
    assert ready["detector"] == "help_head" and ready["gate_mode"] == "and"
    D, W = ready["deadline_ticks"], ready["gate_window_ticks"]
    assert D >= 0 and W == 40
    assert st["counters"]["unsafe_writes"] == 0
    helps = [e for e in events if e["event"] == "help"]
    resets = [e for e in events if e["event"] == "needs_reset"]
    for h in helps:
        assert h["trigger"] == "deadline_gate" and D <= h["task_tick"] <= D + W and h["detector_score"] > h["threshold"]
    for r in resets:
        assert r["task_tick"] > D + W and r["window_max_score"] <= r["threshold"] and r["predicted_verdict"] == "TOO_LATE"
    assert len(helps) + len(resets) <= 1
    _SEEN.append(len(helps) + len(resets))
    print(f"[HOST] e2e gate seed={seed}: helps={[(h['task_tick'], round(h['detector_score'], 3)) for h in helps]} "
          f"needs_reset={[r['task_tick'] for r in resets]} success={succ}")
    if len(_SEEN) == 2:
        assert sum(_SEEN) >= 1, "no gate decision on either seed"


def test_policy_rejects_bad_lshelp03(tmp_path):
    pol = POLICY                                       # BUILD_DIR-aware (the --coverage build under make coverage)
    if not pol.exists():
        pytest.skip(f"{pol} not built")
    raw = bytearray(GATE.read_bytes())
    raw[-8:-4] = (9).to_bytes(4, "little")             # mode 9
    bad = tmp_path / "bad.lsh"
    bad.write_bytes(bytes(raw))
    r = subprocess.run([str(pol), "--weights", str(ART / "policy.lsw"), "--help-head", str(bad), "--run-dir",
                        str(tmp_path / "nope")], capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "bad help head" in r.stderr and "bad mode" in r.stderr
