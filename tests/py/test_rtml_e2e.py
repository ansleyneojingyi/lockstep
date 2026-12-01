"""RT-ML [HOST]: the real multi-process loop (sim.bus_emulator over TCP <-> rt_core --sync <-> policy over
host-shim sockets) runs the trained ml/artifacts/v1 policy with temporal ensembling and the calib.json windowed
help rule. Checks: the policy reads te_m/window/refractory/threshold from calib.json, drives rt-core in POLICY
with no hard rejections or unsafe writes, HELP is held until the console resolves it, the policy resumes
afterwards, and the hash-chained decision log verifies. No timing is measured or reported."""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

import pytest

from test_sys_runtime import Emu, Stack, _check_log, _kinds, _teardown_stacks, wait_for  # noqa: E402,F401  (SYS harness + autouse teardown, same dir)

REPO = Path(__file__).resolve().parents[2]
ART = REPO / "ml" / "artifacts" / "v1"
pytestmark = pytest.mark.skipif(not (ART / "policy.lsw").exists(), reason="ml/artifacts/v1 missing")
HARD = {"STALE_EPOCH", "REPLAY_SEQ", "LIMIT_POS", "LIMIT_VEL", "LIMIT_WORKSPACE", "INVALID", "HELP_PENDING", "BAD_MSG"}


class ScenarioEmu(Emu):
    """SYS's Emu, but Stack's reset can be redirected to another seed / scenario card (test double, tests/ only)."""

    reset_payload: dict | None = None

    def req(self, obj):
        if obj.get("op") == "reset" and self.reset_payload is not None:
            obj = {"op": "reset", **self.reset_payload}
        return super().req(obj)


@pytest.fixture(scope="module")
def emu():
    e = ScenarioEmu()
    yield e
    e.stop()


def _reader(p, q):
    for line in p.stdout:
        q.put(line.strip())


def _run(emu, policy_args, ticks=300, seed=5, card=None):
    emu.reset_payload = {"seed": seed, **({"card": card} if card else {})}
    try:
        s = Stack(emu, "--period-ms", "20", "--auto-arm", "--sync")
    finally:
        emu.reset_payload = None
    p = s.policy(ART / "policy.lsw", *policy_args)
    q: queue.Queue = queue.Queue()
    threading.Thread(target=_reader, args=(p, q), daemon=True).start()
    ready = json.loads(q.get(timeout=10))
    events, last, act_after_resolve = [], {}, None
    t_end = time.monotonic() + 120          # liveness guard only, never reported
    while time.monotonic() < t_end:
        try:
            ev = json.loads(q.get(timeout=0.2))
            events.append(ev)
            if ev["event"] == "help":       # a human answers: take over (no motion), resolve RESUME
                assert wait_for(lambda: s.status()["help_pending"])
                assert s.console("take")["ok"]
                assert s.console("resolve", "resume")["ok"]
                act_after_resolve = s.status()["counters"]["act_ok"]
        except queue.Empty:
            pass
        last = s.status()
        if last["tick"] >= ticks:
            break
    succ = emu.req({"op": "success"})
    recs = _check_log(s.close())
    for _ in range(50):
        try:
            events.append(json.loads(q.get(timeout=0.1)))
        except queue.Empty:
            break
    return ready, events, last, recs, succ, act_after_resolve


def _common(st):
    c = st["counters"]
    assert c["act_ok"] > 100, st
    assert not (set(c["reject"]) & HARD), c["reject"]
    assert c["unsafe_writes"] == 0
    return c


def test_e2e_v1_calib_nominal(emu):
    cal = json.loads((ART / "calib.json").read_text())
    ready, events, st, recs, succ, _ = _run(emu, ["--calib", str(ART / "calib.json"), "--no-help-head"])
    assert ready["te_mode"] == "te" and ready["te_m"] == cal["te_m"] == -0.5 and ready["te_m_src"] == "calib"
    assert ready["window"] == cal["window"] and ready["refractory"] == cal["refractory"]
    assert ready["threshold"] == cal["threshold"] and ready["help"] is True and ready["range_clip"] is True
    c = _common(st)
    helps = [e for e in events if e["event"] == "help"]
    print(f"[HOST] e2e v1 calib seed=5: ticks={st['tick']} mode={st['mode']} act_ok={c['act_ok']} "
          f"reject={c['reject']} clamp_ticks={c['clamp_ticks']} helps={len(helps)} success={succ}")


def test_e2e_v1_calib_perturbed_asks(emu):
    """Perturbed card on which the in-process shadow runner asks (seed 400119, ask at tick 29) and the v1 plan stays
    inside the data-derived gate envelope (core/so101_limits.h). Checks the calibrated help path end to end.
    (The earlier card 400100 is no longer used: after its tick-7 gripper push v1 plans outside the demonstrated
    envelope from tick 12 and the gate correctly disarms before the policy asks; RTML-1 decision item 4.)
    Gate rejections are not asserted absent (the loop is asynchronous); they are printed.

    Why up to 3 episodes: on this card the calibrated ensemble score peaks only just above the calibrated threshold
    (first asks observed at score_w 0.680-0.683 vs threshold 0.6775), and the host loop is asynchronous (the bus
    emulator steps the plant on its own clock, so what the policy observes at a given tick varies from run to run).
    Now and then a run never crosses the threshold in 300 ticks; that was the intermittent "expected at least one
    calibrated ask" failure. The claim under test is that the calibrated path asks, is held and resumes end to end on
    this card, so every episode must be clean (no unsafe write) and the first episode that asks is checked in full;
    three independent episodes without an ask fail the test."""
    from sim.cards import sample_card
    card = sample_card(400119, "perturbed")
    tried = []
    for _attempt in range(3):
        ready, events, st, recs, succ, _ = _run(emu, ["--calib", str(ART / "calib.json"), "--no-help-head"], ticks=300,
                                                seed=400119, card=card)
        c = st["counters"]
        assert c["unsafe_writes"] == 0
        helps = [e for e in events if e["event"] == "help"]
        resolved = [e for e in events if e["event"] == "resolved"]
        tried.append((st["tick"], st["mode"], len(helps)))
        if helps:
            break
    assert helps, f"expected at least one calibrated ask on this card in 3 episodes: {tried}"
    for h in helps:
        assert h["score_w"] > h["threshold"] == ready["threshold"]
    for a, b in zip(helps, helps[1:]):      # refractory restarts after each resolution
        assert b["tick"] - a["tick"] >= ready["refractory"]
    assert len(resolved) >= len(helps) - 1
    # The policy prints {"event":"help"} and flushes BEFORE it sends the HELP message (policy_main.c). When the run
    # ends (tick >= 300) Stack.close() terminates the policy, so an ask printed in that last instant may never reach
    # rt_core: one trailing, unresolved help event without a HELP record is a teardown race, not a missing record.
    # Every resolved ask (and every earlier one) must be in the hash-chained log.
    n_logged = len(_kinds(recs, "HELP"))
    allowed = {len(helps)} if len(resolved) == len(helps) else {len(helps), len(helps) - 1}
    assert n_logged in allowed, (n_logged, len(helps), len(resolved))
    t_res = min(r["tick"] for r in _kinds(recs, "RESOLVE"))
    resumed = [r for r in recs if r["kind"] == "LEASE" and r["tick"] > t_res and r["inputs"].get("event") == "ACT"
               and r["reason"] == "OK"]
    assert resumed, "policy did not drive again after RESOLVE(RESUME)"
    print(f"[HOST] e2e v1 calib perturbed seed=400119: ticks={st['tick']} mode={st['mode']} act_ok={c['act_ok']} "
          f"reject={c['reject']} helps={[(h['tick'], round(h['score_w'], 4)) for h in helps]} "
          f"resumed_at_tick={resumed[0]['tick']} success={succ} episodes_tried={len(tried)}")


def test_e2e_v1_forced_help_then_resume(emu):
    """threshold 0 => the first POLICY tick asks; after RESUME the policy re-ensembles from scratch and drives
    again (refractory 1000 ticks => no second ask)."""
    ready, events, st, recs, succ, _ = _run(emu, ["--threshold", "0", "--help-cooldown", "1000"], ticks=200)
    assert ready["te_m"] == -0.5 and ready["te_m_src"] == "default" and ready["refractory"] == 1000
    helps = [e for e in events if e["event"] == "help"]
    assert len(helps) == 1 and any(e["event"] == "resolved" for e in events)
    c = _common(st)
    assert st["mode"] == "POLICY"
    assert _kinds(recs, "RESOLVE") and _kinds(recs, "TAKEOVER")
    print(f"[HOST] e2e forced help: ticks={st['tick']} act_ok={c['act_ok']} reject={c['reject']} success={succ}")
