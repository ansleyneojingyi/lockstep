"""Summary sources for QNX numbers (sum, count_values) and the env <=> evidence/qnx rule in
tools/verify.py. Synthetic evidence trees in tmp_path (test doubles)."""
from __future__ import annotations

import json
from pathlib import Path

from tools import verify


def _tree(tmp_path: Path, heads: list[dict]) -> Path:
    ev = tmp_path / "evidence"
    (ev / "qnx").mkdir(parents=True)
    (ev / "faults").mkdir()
    (ev / "qnx" / "fault_matrix_qnx.json").write_text(json.dumps({"rows": [{"n_pass": 20, "n": 20}, {"n_pass": 19, "n": 20}]}))
    (ev / "qnx" / "feature_evidence.json").write_text(json.dumps({"summary": {"F01": "SHOWN [QNX]", "F02": "NOT SHOWN"}}))
    (ev / "faults" / "fault_matrix.json").write_text(json.dumps({"totals": {"n_pass": 400}}))
    (ev / "summary.json").write_text(json.dumps({"schema": "lockstep/summary/v1", "headline": heads}))
    return ev


def test_qnx_sum_and_count_values(tmp_path):
    root = _tree(tmp_path, [])
    assert verify.derive({"file": "evidence/qnx/fault_matrix_qnx.json", "list": "rows", "sum": "n_pass"}, root.parent) == 39
    assert verify.derive({"file": "evidence/qnx/feature_evidence.json", "dict": "summary",
                          "count_values": "SHOWN [QNX]"}, root.parent) == 1


def test_env_must_match_source_location(tmp_path):
    heads = [
        {"id": "ok_qnx", "value": 39, "env": "QNX",
         "source": {"file": "evidence/qnx/fault_matrix_qnx.json", "list": "rows", "sum": "n_pass"}},
        {"id": "host_as_qnx", "value": 400, "env": "QNX", "source": {"file": "evidence/faults/fault_matrix.json",
                                                                      "path": "totals.n_pass"}},
        {"id": "qnx_as_host", "value": 39, "env": "HOST",
         "source": {"file": "evidence/qnx/fault_matrix_qnx.json", "list": "rows", "sum": "n_pass"}},
    ]
    ev = _tree(tmp_path, heads)
    rep = verify.Report()
    verify.check_summary(ev, ev.parent, rep, True)
    status = {d.split(":")[0].split(" ")[0]: st for _, st, d in rep.results}
    assert status["ok_qnx"] == "PASS"
    assert status["host_as_qnx"] == "FAIL" and status["qnx_as_host"] == "FAIL"
