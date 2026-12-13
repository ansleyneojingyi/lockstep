"""README badges (tools/badges.py) and coverage evidence (tools/coverage.py, verify check_coverage). REQ-DEVOPS."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from tools import badges, coverage, verify

ROOT = Path(__file__).resolve().parents[2]


def _mini_root(tmp: Path) -> Path:
    """Copy just what the badges read and link to."""
    for rel in ["README.md", "pyproject.toml", "LICENSE", "NOTICE-QNX.md", "evidence/summary.json",
                "evidence/qnx/summary_qnx.json", "evidence/ci/test_ledger.jsonl", "evidence/ci/coverage.json",
                "evidence/ci/coverage_py.json", "evidence/ci/coverage_c.json", "evidence/qnx/fault_matrix_qnx.json",
                "evidence/qnx/feature_evidence.json", "evidence/eval/verdicts.json", "evidence/faults/fault_matrix.json"]:
        if (ROOT / rel).exists():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, tmp / rel)
    shutil.copytree(ROOT / "docs" / "badges", tmp / "docs" / "badges")
    return tmp


def test_badges_match_repo_evidence():
    assert badges.check(ROOT) == []


def test_badge_values_come_from_summary():
    idx = {h["id"]: h["value"] for h in json.loads((ROOT / "evidence/summary.json").read_text())["headline"]}
    by = {b["id"]: b for b in badges.collect(ROOT)}
    assert by["qnx-faults"]["message"].startswith(f"{idx['qnx_fault_matrix_pass']}/{idx['qnx_fault_matrix_total']}")
    assert by["qnx-mechanisms"]["message"].startswith(f"{idx['qnx_features_shown']}/{idx['qnx_features_total']}")
    assert by["replay"]["message"].startswith(str(idx["replay_fidelity"]))
    for b in by.values():  # every badge SVG carries exactly its message
        assert badges.escape(b["message"]) in badges.svg(b)


def test_tampered_svg_and_summary_drift_fail(tmp_path):
    root = _mini_root(tmp_path)
    assert badges.check(root) == []
    svg = root / "docs/badges/qnx-faults.svg"
    svg.write_text(svg.read_text().replace("runs", "runs!"))
    assert any("qnx-faults.svg" in e for e in badges.check(root))
    shutil.copyfile(ROOT / "docs/badges/qnx-faults.svg", svg)
    s = json.loads((root / "evidence/summary.json").read_text())
    for h in s["headline"]:
        if h["id"] == "qnx_fault_matrix_pass":
            h["value"] -= 1
    (root / "evidence/summary.json").write_text(json.dumps(s))
    errs = badges.check(root)
    assert any("stale" in e for e in errs) and any("summary_qnx.json" in e for e in errs)


def test_timing_badge_requires_clean_scrub():
    assert any("timing" in e for e in badges.check(ROOT, timing_clean=False))


def test_coverage_items_rederive_and_tamper_fails(tmp_path):
    if not (ROOT / "evidence/ci/coverage.json").exists():
        return
    rep = verify.Report()
    verify.check_coverage(ROOT / "evidence", ROOT, rep)
    assert rep.count("FAIL") == 0 and rep.count("PASS") >= 1
    root = _mini_root(tmp_path)
    raw = json.loads((root / "evidence/ci/coverage_c.json").read_text())
    raw["totals"]["covered_lines"] += 100  # counts no longer match the stored percent
    (root / "evidence/ci/coverage_c.json").write_text(json.dumps(raw))
    rep = verify.Report()
    verify.check_coverage(root / "evidence", root, rep)
    assert rep.count("FAIL") == 1


def test_parse_gcov_counts_union():
    text = ("        -:    0:Source:gate.c\n"
            "        5:    1:int a;\n"
            "    #####:    2:int b;\n"
            "        -:    3:/* c */\n"
            "       2*:    4:x;\n")
    hits, valid = {}, {}
    coverage.parse_gcov(text, ROOT / "core", hits, valid)
    assert valid["core/gate.c"] == {1, 2, 4} and hits["core/gate.c"] == {1, 4}


def _coverage_root(tmp: Path, py: float, c: float) -> Path:
    root = _mini_root(tmp)
    p = root / "evidence/ci/coverage.json"
    d = json.loads(p.read_text())
    for it in d["items"]:
        it["value"] = {"coverage_py_lines_pct": py, "coverage_c_lines_pct": c}[it["id"]]
    p.write_text(json.dumps(d))
    return root


def test_python_coverage_badge_only_from_threshold(tmp_path):
    """C and Python coverage are both on the badge; below PY_BADGE_MIN_PCT Python is marked "(in-process)"."""
    if not (ROOT / "evidence/ci/coverage.json").exists():
        return
    lo_pct = badges.PY_BADGE_MIN_PCT - 0.1
    lo = {b["id"]: b for b in badges.collect(_coverage_root(tmp_path / "lo", lo_pct, 83.3))}
    assert lo["coverage"]["message"] == f"C 83.3% · Python {lo_pct:.1f}% (in-process)"
    hi = {b["id"]: b for b in badges.collect(_coverage_root(tmp_path / "hi", badges.PY_BADGE_MIN_PCT, 83.3))}
    assert hi["coverage"]["message"] == f"C 83.3% · Python {badges.PY_BADGE_MIN_PCT:.1f}%"


def test_reduce_py_and_evidence_roundtrip_through_verify(tmp_path, monkeypatch):
    """coverage.py JSON -> reduce_py (no line lists / timestamps, percent recomputed from counts) -> cmd_evidence ->
    verify.check_coverage re-derives both items; the written items are exactly the evidence contract."""
    raw = {"meta": {"version": "7.6.10", "timestamp": "2026-12-01T00:00:00"},
           "files": {"b.py": {"executed_lines": [1, 2], "missing_lines": [3],
                              "summary": {"covered_lines": 2, "num_statements": 3, "percent_covered": 66.67}},
                     "a.py": {"summary": {"covered_lines": 0, "num_statements": 0}}},
           "totals": {"covered_lines": 2, "num_statements": 3}}
    py = coverage.reduce_py(raw)
    assert list(py["files"]) == ["a.py", "b.py"] and py["files"]["a.py"]["summary"]["percent_1dp"] == 0.0
    assert py["files"]["b.py"] == {"summary": {"covered_lines": 2, "num_statements": 3, "percent_1dp": 66.7}}
    assert py["totals"]["percent_1dp"] == 66.7 and "timestamp" not in json.dumps(py)
    c = {"files": {}, "totals": {"covered_lines": 9, "num_statements": 10, "percent_1dp": 90.0}}
    out = tmp_path / "build" / "coverage"
    coverage.dump(out / "py.json", py)
    coverage.dump(out / "c.json", c)
    (tmp_path / "evidence" / "ci").mkdir(parents=True)
    monkeypatch.setattr(coverage, "OUT", out)
    monkeypatch.setattr(coverage, "REPO_ROOT", tmp_path)
    assert coverage.main(["evidence"]) == 0
    doc = json.loads((tmp_path / "evidence/ci/coverage.json").read_text())
    assert {it["id"]: it["value"] for it in doc["items"]} == {"coverage_py_lines_pct": 66.7, "coverage_c_lines_pct": 90.0}
    rep = verify.Report()
    verify.check_coverage(tmp_path / "evidence", tmp_path, rep)
    assert rep.count("PASS") == 2 and rep.count("FAIL") == 0
    (out / "c.json").unlink()                       # evidence without a collected report is refused
    try:
        coverage.main(["evidence"])
        raise AssertionError("cmd_evidence accepted a missing c.json")
    except SystemExit as e:
        assert "c.json" in str(e)
