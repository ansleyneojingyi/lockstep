"""QNX-2 (QNX-SEC): host replay harness for the host<->QNX agreement check, the committed QNX evidence it produced,
and the summary-ready QNX numbers. No QNX needed: the replay runs the host C build of runtime/policy_main.c on the
policy_io.log recorded on the QNX target (committed evidence). No timing."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "evidence/qnx"
SECURE = EV / "x86_64-tcg-secure"


def test_replay_builds_and_ends_cleanly_on_empty_log(tmp_path):
    from qnx.io_agreement import build
    exe = build()
    out = tmp_path / "r.json"
    p = subprocess.run([str(exe), "--weights", str(ROOT / "ml/artifacts/v1/policy.lsw"), "--calib",
                        str(ROOT / "ml/artifacts/v1/calib.json"), "--run-dir", str(tmp_path)],
                       env=dict(os.environ, LS_IO_REPLAY=os.devnull, LS_IO_REPLAY_OUT=str(out)),
                       capture_output=True, text=True, timeout=60)
    assert '"why":"rt_core_gone"' in p.stdout
    assert json.loads(out.read_text())["records"] == 0


def test_replay_detects_a_changed_output(tmp_path):
    """Flip one byte of a recorded ACT chunk: the replay must report it as not bitwise equal."""
    log = SECURE / "policy_io.log"
    if not log.exists():
        pytest.skip("no committed QNX IO record")
    from qnx.io_agreement import build
    exe = build()
    lines = log.read_text().splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith("IO ") and l.split()[2] == "2")
    f = lines[i].split()
    req = f[7]
    f[7] = req[:-2] + ("00" if req[-2:] != "00" else "01")
    lines[i] = " ".join(f)
    bad = tmp_path / "bad.log"
    bad.write_text("\n".join(lines) + "\n")
    lane = json.loads((SECURE / "lane.json").read_text())
    from qnx.io_agreement import qnx_args
    args, _ = qnx_args(lane)
    out = tmp_path / "r.json"
    subprocess.run([str(exe), *args, "--run-dir", str(tmp_path)], capture_output=True, text=True, timeout=600,
                   env=dict(os.environ, LS_IO_REPLAY=str(bad), LS_IO_REPLAY_OUT=str(out)))
    r = json.loads(out.read_text())
    assert r["act"] >= 1 and r["act_bitwise_equal"] == r["act"] - 1


def test_committed_agreement_is_complete():
    p = EV / "io_agreement.json"
    if not p.exists():
        pytest.skip("no io_agreement.json")
    j = json.loads(p.read_text())
    assert j["type_mismatch"] == 0 and j["help"]["events_equal"] is True
    k, n = map(int, j["per_tick_outputs_agree"].split("/"))
    assert n > 0 and k == n
    assert j["artefacts_sha256"]["identical"] is True


def test_secure_lane_help_is_calibrated_not_forced():
    lane = json.loads((SECURE / "lane.json").read_text())
    for key in ("help_held", "help_traced"):
        assert lane[key]["help_trigger"] == "calibrated_help_head", key
        att = [a for a in lane[key]["attempts"] if a["help_pending"]]
        assert att and att[0]["ready"]["detector"] == "help_head"
        assert all(h["detector_score"] > h["threshold"] for h in att[0]["help_events"])


def test_summary_qnx_matches_sources():
    s = json.loads((EV / "summary_qnx.json").read_text())
    fm = json.loads((EV / "fault_matrix_qnx.json").read_text())
    fe = json.loads((EV / "feature_evidence.json").read_text())
    it = {i["id"]: i["value"] for i in s["items"]}
    assert it["qnx_fault_matrix_pass"] == sum(r["n_pass"] for r in fm["rows"])
    assert it["qnx_fault_matrix_total"] == sum(r["n"] for r in fm["rows"])
    assert it["qnx_features_shown"] == sum(1 for v in fe["features"].values() if v["status"] == "SHOWN [QNX]")
    assert s["arch"] == "x86_64"


def test_superseded_lanes_are_labelled():
    for d in ("x86_64-tcg-lane2", "x86_64-tcg-open"):
        j = json.loads((EV / d / "lane.json").read_text())
        assert j.get("status") == "superseded" and j.get("status_note")
