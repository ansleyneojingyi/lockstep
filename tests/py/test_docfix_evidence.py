"""DOCFIX tests: committed evaluation / QNX evidence is internally consistent, and the judged texts
(README, Devpost rendered texts) cannot drift from evidence/summary.json.

These read committed evidence only (no QNX, no MuJoCo). Requirement links are in docs/requirements.yaml.
"""
import json
import subprocess
from pathlib import Path

import pytest

from tools import readme_numbers, render_devpost, verify

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "evidence"


def _j(rel):
    return json.loads((ROOT / rel).read_text())


# ------------------------------------------------------------------ evaluation evidence
def test_committed_verdicts_use_only_the_four_labels():  # REQ-EVAL-001
    v = _j("evidence/eval/verdicts.json")
    labels = {a["verdict"] for a in v["asks"]}
    assert labels <= {"JUSTIFIED", "UNNECESSARY", "TOO_LATE", "AMBIGUOUS"}
    assert len(v["asks"]) > 0


def test_committed_detector_table_has_both_baselines():  # REQ-EVAL-002
    rows = _j("evidence/eval/helpiq.json")["models"]["v1"]["headline_test"]
    names = {r.get("name") or r.get("detector") for r in rows}
    assert {"random", "clock", "ensemble"} <= names, names


def test_committed_mcnemar_and_wilson_recompute():  # REQ-EVAL-003
    doc = _j("evidence/ci/v1_vs_v2.json")
    for sp in doc["splits"]:
        m = sp["mcnemar"]
        assert verify.mcnemar_exact(m["b"], m["c"]) == pytest.approx(m["p_exact"], abs=1e-12)
        for side in ("v1", "v2"):
            lo, hi = verify.wilson(sp[side]["k"], sp[side]["n"])
            assert (lo, hi) == pytest.approx(tuple(sp[side]["wilson95"]), abs=1e-9)


def test_committed_known_bad_policy_fails_the_gate():  # REQ-EVAL-004
    doc = _j("evidence/ci/v1_vs_v2.json")
    assert doc["known_bad"]["gate"]["verdict"] == "FAIL"
    idx = render_devpost.load_summary(ROOT)
    assert idx["known_bad_gate"]["value"] == "FAIL"


# ------------------------------------------------------------------ QNX evidence (committed lane outputs)
def test_committed_secure_lane_denies_the_policy():  # REQ-QNX-001
    lane = _j("evidence/qnx/x86_64-tcg-secure/lane.json")
    neg = lane["secpol_negative"]
    adv = {k: v for k, v in neg.items() if k.startswith("adversary_")}
    assert adv and all(v["defended"] for v in adv.values()), adv
    fe = _j("evidence/qnx/feature_evidence.json")["features"]
    for f in ("F06", "F07", "F11"):
        assert fe[f]["status"] == "SHOWN [QNX]" and all(fe[f]["checks"].values()), f


def test_committed_qnx_fault_matrix_all_rows_pass():  # REQ-QNX-002
    fm = _j("evidence/qnx/fault_matrix_qnx.json")
    assert fm["env"] == "QNX" and fm["arch"] == "x86_64"
    assert fm["rows"] and all(r["n_pass"] == r["n"] for r in fm["rows"])
    idx = render_devpost.load_summary(ROOT)
    assert idx["qnx_fault_matrix_pass"]["value"] == sum(r["n_pass"] for r in fm["rows"])
    assert idx["qnx_fault_matrix_total"]["value"] == sum(r["n"] for r in fm["rows"])


def test_committed_trace_order_shows_reply_block_until_resolve():  # REQ-QNX-003
    paths = sorted((EV / "qnx").glob("trace_order_*.json"))
    assert paths
    for p in paths:
        t = json.loads(p.read_text())
        assert t["checks"] and all(t["checks"].values()), p.name
        a = t["anchors"]
        assert a["help_send"] < a["policy_reply_blocked"] < a["takeover_resolve"] < a["policy_ready"]
        assert not any(k for e in t["events"] for k in e if "time" in k.lower() or k in ("ts", "ns", "us"))


# ------------------------------------------------------------------ judged texts vs summary.json
def test_rendered_devpost_and_readme_match_summary():
    assert render_devpost.check(ROOT) == []
    cur = (ROOT / "README.md").read_text()
    assert readme_numbers.render(cur, ROOT) == cur


def test_label_rule_rejects_host_number_in_qnx_sentence():
    idx = {"fault_matrix_pass": {"value": 400, "env": "HOST"},
           "qnx_fault_matrix_pass": {"value": 360, "env": "QNX"}}
    _, errs = render_devpost.render_text("On QNX: {{summary.fault_matrix_pass}} runs [QNX]", idx, "t")
    assert errs and "HOST number" in errs[0]
    out, errs = render_devpost.render_text("On QNX: {{summary.qnx_fault_matrix_pass}} runs [QNX]", idx, "t")
    assert errs == [] and out == "On QNX: 360 runs [QNX]"


def test_unknown_key_and_hand_typed_numbers_are_errors():
    with pytest.raises(render_devpost.RenderError):
        render_devpost.render_text("{{summary.nope}} [HOST]", {}, "t")
    errs = render_devpost.hand_typed_numbers("our asks are 0.53 more precise and 400/400 passed", "t")
    assert len(errs) == 2
    assert render_devpost.hand_typed_numbers("QNX 8.0, arXiv 2610.13516, `x 0.5`, {{summary.a|2}}", "t") == []


def test_formats():
    f = render_devpost.fmt
    assert f(0.6271025701571489, "2") == "0.63" and f(0.25, "pct") == "25%"
    assert f([-0.068, 0.078]) == "[-0.068, 0.078]" and f(176.0) == "176" and f(2.0495e-11) == "2.0e-11"


# ------------------------------------------------------------------ hygiene
def test_licence_guard_rejects_home_directory_paths(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "tools").mkdir()
    for f in ("licence_guard.sh", "qnx_log_check.py", "common.py", "__init__.py"):
        (tmp_path / "tools" / f).write_bytes((ROOT / "tools" / f).read_bytes())
    (tmp_path / "ok.txt").write_text("relative/path only\n")
    r = subprocess.run(["bash", "tools/licence_guard.sh"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    (tmp_path / "bad.json").write_text('{"cmd": "python ' + "/" + "Users/someone/x/ml/train.py" + '"}\n')
    r = subprocess.run(["bash", "tools/licence_guard.sh"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode != 0 and "bad.json" in r.stdout
