"""DEVOPS tool tests: verifier, licence guard, JUDGE.md generator, README numbers, test ledger,
and the demo-host supervisor (driven with clearly named test doubles in tests/py/devops_doubles)."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools import judge_md, readme_numbers, sha256sums, test_ledger, verify  # noqa: E402
from tools.common import canonical_json, is_timing_key  # noqa: E402
from tools import qnx_log_check  # noqa: E402

DOUBLES = ROOT / "tests" / "py" / "devops_doubles"
TAG = "QNX-" + "EVIDENCE"  # split so judge_md does not pick up this test file as a code location


def make_chain(n=5):
    prev, lines = verify.GENESIS, []
    for i in range(n):
        line = {"seq": i, "tick": i, "kind": "MODE", "mode": 1, "reason": 0, "inputs": {"q": [0.5, -1.25]}, "decision": {}}
        line["prev"] = prev
        line["h"] = verify.chain_hash(prev, line)
        prev = line["h"]
        lines.append(line)
    return lines


def write_jsonl(p: Path, lines):
    p.write_text("".join(json.dumps(l) + "\n" for l in lines))


# ------------------------------------------------------------------ hash chain
def test_chain_roundtrip_and_tamper(tmp_path):  # REQ-LOG-001
    p = tmp_path / "log.jsonl"
    lines = make_chain()
    write_jsonl(p, lines)
    ok, detail = verify.verify_chain(p)
    assert ok, detail
    # edit a field
    bad = [dict(l) for l in lines]
    bad[2]["tick"] = 99
    write_jsonl(p, bad)
    assert not verify.verify_chain(p)[0]
    # reorder
    write_jsonl(p, [lines[0], lines[2], lines[1], *lines[3:]])
    assert not verify.verify_chain(p)[0]
    # drop a middle line
    write_jsonl(p, lines[:2] + lines[3:])
    assert not verify.verify_chain(p)[0]


def test_chain_hash_definition():
    # h = sha256("LSv1\0" || prev_bytes || canonical_json(line without prev,h))  (CONTRACTS §8, core/chain.h)
    line = {"seq": 0, "kind": "BOOT", "b": 1, "a": [1.5, "é"]}
    want = hashlib.sha256(b"LSv1\x00" + bytes(32) + b'{"a":[1.5,"\\u00e9"],"b":1,"kind":"BOOT","seq":0}').hexdigest()
    assert verify.chain_hash("00" * 32, dict(line, prev="x", h="y")) == want


# ------------------------------------------------------------------ stats
def test_wilson_and_mcnemar_reference_values():
    stats = pytest.importorskip("scipy.stats")
    for k, n in [(0, 5), (8, 10), (10, 10), (37, 120)]:
        ref = stats.binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
        lo, hi = verify.wilson(k, n)
        assert abs(lo - ref.low) < 1e-12 and abs(hi - ref.high) < 1e-12
    for b, c in [(1, 9), (3, 3), (0, 7), (12, 30)]:
        assert abs(verify.mcnemar_exact(b, c) - stats.binomtest(b, b + c, 0.5).pvalue) < 1e-12
    assert verify.mcnemar_exact(0, 0) == 1.0
    # b=1, c=9: 2*P(X<=1 | Bin(10, .5)) = 2*11/1024
    assert abs(verify.mcnemar_exact(1, 9) - 22 / 1024) < 1e-12
    assert abs(verify.mcnemar_exact(9, 1) - 22 / 1024) < 1e-12


def build_evidence(tmp_path: Path, tamper_value=False, bad_ci=False) -> Path:
    ev = tmp_path / "evidence"
    inc = ev / "incidents" / "abc"
    (ev / "ci").mkdir(parents=True)
    inc.mkdir(parents=True)
    write_jsonl(inc / "log.jsonl", make_chain())
    card = {"schema": "lockstep/scenario-card/v1", "name": "t", "sim": {"seed": 1}}
    card["id"] = "sha256:" + hashlib.sha256(canonical_json(card)).hexdigest()
    (inc / "card.json").write_text(json.dumps(card))
    (ev / "bodies.json").write_text(json.dumps(["world", "cube", "gripper"]))
    (inc / "real.f32").write_bytes(b"\0" * (4 * 3 * 7 * 4))
    lo, hi = verify.wilson(7, 10)
    cards = [{"card": "a", "split": "heldout", "verdict": "fixed", "v2": {"k": 7, "n": 10, "wilson95": [lo, hi + (0.1 if bad_ci else 0)]}},
             {"card": "b", "split": "heldout", "verdict": "fixed"},
             {"card": "c", "split": "seen", "verdict": "fixed"},
             {"card": "d", "split": "heldout", "verdict": "regressed"}]
    (ev / "ci" / "v1_vs_v2.json").write_text(json.dumps({"cards": cards, "mcnemar": {"b": 1, "c": 9, "p_exact": 22 / 1024}}))
    summary = {"headline": [
        {"id": "heldout_fixed", "label": "held-out incidents fixed", "value": 3 if tamper_value else 2, "env": "HOST",
         "source": {"file": "evidence/ci/v1_vs_v2.json", "list": "cards", "count_where": {"split": "heldout", "verdict": "fixed"}}},
        {"id": "p", "label": "McNemar p", "value": 22 / 1024, "env": "HOST",
         "source": {"file": "evidence/ci/v1_vs_v2.json", "path": "mcnemar.p_exact"}},
    ]}
    (ev / "summary.json").write_text(json.dumps(summary))
    sha256sums.write(ev)
    return ev


def test_verify_passes_on_consistent_evidence(tmp_path):  # REQ-DEVOPS-002
    ev = build_evidence(tmp_path)
    rep = verify.run(ev, strict=True)
    fails = [r for r in rep.results if r[1] == "FAIL"]
    assert not fails, fails
    kinds = {r[0] for r in rep.results if r[1] == "PASS"}
    assert {"sums", "chain", "card-id", "f32", "wilson", "mcnemar", "summary"} <= kinds


@pytest.mark.parametrize("what", ["value", "ci", "sum", "unlisted", "card"])
def test_verify_detects_tampering(tmp_path, what):  # REQ-DEVOPS-002
    ev = build_evidence(tmp_path, tamper_value=(what == "value"), bad_ci=(what == "ci"))
    if what == "sum":
        (ev / "incidents" / "abc" / "real.f32").write_bytes(b"\1" * (4 * 3 * 7 * 4))
    if what == "unlisted":
        (ev / "ci" / "extra.json").write_text("{}")
    if what == "card":
        c = json.loads((ev / "incidents" / "abc" / "card.json").read_text())
        c["sim"]["seed"] = 2
        (ev / "incidents" / "abc" / "card.json").write_text(json.dumps(c))
        sha256sums.write(ev)
    rep = verify.run(ev, strict=True)
    assert rep.count("FAIL") >= 1


def test_verify_empty_evidence(tmp_path):
    assert verify.run(tmp_path / "evidence").count("FAIL") == 0
    assert verify.run(tmp_path / "evidence", strict=True).count("FAIL") == 1


# ------------------------------------------------------------------ licence guard
@pytest.mark.parametrize("key,bad", [
    ("status", False), ("inputs", False), ("items", False), ("reason", False), ("seq", False), ("tick", False),
    ("mode", False), ("n_pass", False), ("lead_ticks", False),
    ("timestamp", True), ("t_ms", True), ("latencyUs", True), ("duration", True), ("clock", True),
    ("dt_ns", True), ("lease_500ms", True), ("wall_time", True), ("runtime", True), ("timeout", True),
])
def test_timing_key_rule(key, bad):  # REQ-LOG-002
    assert is_timing_key(key) is bad


def _guard(root: Path) -> int:
    return qnx_log_check.main(["--root", str(root)])


def test_licence_guard_clean_and_violations(tmp_path):  # REQ-DEVOPS-001 REQ-LOG-002
    q = tmp_path / "evidence" / "qnx" / "run1"
    q.mkdir(parents=True)
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "gate.c").write_text("/* SPDX-License-Identifier: Apache-2.0 */\nint x;\n")
    (q / "log.jsonl").write_text(json.dumps({"seq": 0, "tick": 3, "status": "ok", "inputs": {}}) + "\n")
    (q / "fault_matrix.json").write_text(json.dumps({"rows": [{"fault": "drop", "n_pass": 20, "n": 20}]}))
    assert _guard(tmp_path) == 0
    # timing key
    (q / "log.jsonl").write_text(json.dumps({"seq": 0, "t_ms": 3}) + "\n")
    assert _guard(tmp_path) == 1
    (q / "log.jsonl").write_text(json.dumps({"seq": 0}) + "\n")
    # timing value in text
    (q / "console.txt").write_text("lease expired after 500 ms\n")
    assert _guard(tmp_path) == 1
    (q / "console.txt").write_text("lease expired -> HOLD\n")
    assert _guard(tmp_path) == 0
    # image / trace / binaries / SDP header
    for name, data in [("qnx/out.ifs", b"x"), ("evidence/qnx/run1/trace.kev", b"x"),
                       ("evidence/demo/rt_core", b"\x7fELF" + b"\0" * 60),
                       ("vendor/neutrino.h", b"/* Copyright 2007, QNX Software Systems. All Rights Reserved. */")]:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        assert _guard(tmp_path) == 1, name
        p.unlink()
    assert _guard(tmp_path) == 0


def test_licence_guard_flags_internal_review_labels(tmp_path):  # REQ-DEVOPS-001
    # public files must not name the team's internal review labels; the hash-locked preregistration is exempt
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "tools").mkdir()
    for n in ("__init__.py", "common.py", "qnx_log_check.py"):
        (tmp_path / "tools" / n).write_text((ROOT / "tools" / n).read_text())
    (tmp_path / "evalx").mkdir()
    label = "OVER" + "WATCH P0-1"
    (tmp_path / "evalx" / "preregistration.yaml").write_text(f"# {label}\n")
    guard = [str(ROOT / "tools" / "licence_guard.sh"), "--root", str(tmp_path)]

    def run():
        return subprocess.run(["bash", *guard], capture_output=True, text=True,
                              env={**os.environ, "PYTHON": sys.executable})
    assert run().returncode == 0, run().stdout
    for tok in (label, "VALI" + "DATOR F2", "IN" + "TEG-1"):
        (tmp_path / "evalx" / "x.py").write_text(f"# {tok}: note\n")
        r = run()
        assert r.returncode == 1 and "internal review labels" in r.stdout, tok
    (tmp_path / "evalx" / "x.py").write_text("# internal review: note\n")
    assert run().returncode == 0


def test_licence_guard_script_on_repo():  # REQ-DEVOPS-001
    r = subprocess.run(["bash", str(ROOT / "tools" / "licence_guard.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# ------------------------------------------------------------------ JUDGE.md
def test_judge_md_is_deterministic_on_repo():  # REQ-DEVOPS-003
    assert judge_md.build(ROOT) == judge_md.build(ROOT)


def test_judge_md_statuses(tmp_path):  # REQ-DEVOPS-003
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "requirements.yaml").write_text(json.dumps({
        "criteria": [{"id": "C-QNX", "name": "QNX"}],
        "features": [{"id": "F01", "title": "boot hold", "criteria": ["C-QNX"]},
                     {"id": "F02", "title": "held reply", "criteria": ["C-QNX"]}],
        "requirements": [
            {"id": "REQ-A-001", "text": "a", "criteria": ["C-QNX"], "tests": ["tests/py/test_x.py::test_a"]},
            {"id": "REQ-B-001", "text": "b", "criteria": ["C-QNX"]},
            {"id": "REQ-C-001", "text": "c", "criteria": ["C-QNX"], "qnx_evidence": ["evidence/qnx/*/boot*"]},
            {"id": "REQ-D-001", "text": "d", "criteria": ["C-QNX"]},
        ]}))
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "rt.c").write_text(f"int main(void) {{\n  hold(); /* {TAG}:F01 boot asserts HOLD */\n}}\n")
    (tmp_path / "tests" / "py").mkdir(parents=True)
    (tmp_path / "tests" / "py" / "test_x.py").write_text(
        "def test_a():\n    pass\n\n# REQ-B-001\ndef test_b():\n    assert 0\n\ndef test_d():\n    pass  # REQ-D-001\n")
    (tmp_path / "tests" / "c").mkdir()
    (tmp_path / "tests" / "c" / "t.c").write_text("static void test_c(void) {\n  /* REQ-C-001 */\n}\n")
    (tmp_path / "evidence" / "ci").mkdir(parents=True)
    entry = {"schema": "lockstep/test-ledger/v1", "scope": "all", "sanitizers": None, "commit": None, "platform": "x",
             "source_tree_sha256": "0" * 64, "totals": {"passed": 2, "failed": 1},
             "tests": [{"id": "tests/py/test_x.py::test_a", "outcome": "passed"},
                       {"id": "tests/py/test_x.py::test_b", "outcome": "failed"},
                       {"id": "c:c-core::test_c", "outcome": "passed"}]}
    (tmp_path / "evidence" / "ci" / "test_ledger.jsonl").write_text(json.dumps(entry) + "\n")
    (tmp_path / "evidence" / "qnx" / "r1").mkdir(parents=True)
    (tmp_path / "evidence" / "qnx" / "r1" / "boot_hold.json").write_text("{}")
    md = judge_md.build(tmp_path)
    assert md == judge_md.build(tmp_path)
    assert "[`core/rt.c:2`](../core/rt.c#L2)" in md and "boot asserts HOLD" in md
    row = {l.split("|")[1].strip(): l for l in md.splitlines() if l.startswith("| REQ-")}
    assert "PROVEN [HOST]" in row["REQ-A-001"]
    assert "FAILING [HOST]" in row["REQ-B-001"]
    assert "PROVEN [HOST]" in row["REQ-C-001"] and "SHOWN" in row["REQ-C-001"]
    assert "NOT RUN" in row["REQ-D-001"]
    assert "| F02 | held reply | **NOT FOUND**" in md


# ------------------------------------------------------------------ README numbers
def test_readme_numbers_block(tmp_path):
    readme = "# x\n<!-- HEADLINE:BEGIN -->\nold\n<!-- HEADLINE:END -->\ntail\n"
    out = readme_numbers.render(readme, tmp_path)
    assert "No results yet" in out and out.endswith("tail\n")
    ev = build_evidence(tmp_path)
    out = readme_numbers.render(readme, ev.parent)
    assert "**2** held-out incidents fixed" in out and "[HOST]" in out
    assert readme_numbers.render(out, ev.parent) == out


# ------------------------------------------------------------------ ledger
def test_ledger_append_replaces_same_key_keeps_history(tmp_path):
    ledger = tmp_path / "l.jsonl"
    e = tmp_path / "e.json"
    for commit, outcome in [("a", "failed"), ("a", "passed"), ("b", "passed")]:
        e.write_text(json.dumps({"commit": commit, "source_tree_sha256": commit, "scope": "all", "sanitizers": None,
                                 "tests": [{"id": "t", "outcome": outcome}]}))
        assert test_ledger.append(e, ledger) == 0
    entries = test_ledger.load(ledger)
    assert [x["commit"] for x in entries] == ["a", "b"]
    assert entries[0]["tests"][0]["outcome"] == "passed"


# ------------------------------------------------------------------ demo-host supervisor
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def demo_config(tmp_path: Path, driver_exit=0, service_dies=False, tamper=False, missing=False) -> Path:
    port = free_port()
    cfg = {
        "vars": {"out_dir": str(tmp_path / "out"), "run_dir": str(tmp_path / "run"), "port": str(port)},
        "free_ports": [f"127.0.0.1:{port}"],
        "timeout_s": 30,
        "processes": [
            {"name": "fake_bus", "cmd": ["{python}", str(DOUBLES / "fake_tcp_service.py"), "--port", "{port}"]
             + (["--die-after", "0.3"] if service_dies else []),
             "ready": {"tcp": "127.0.0.1:{port}"}},
            {"name": "fake_core", "requires": ["tests/py/devops_doubles/does_not_exist"] if missing else [],
             "cmd": ["{python}", str(DOUBLES / "fake_chain_writer.py"), "--root", "{root}",
                     "--out", "{out_dir}/decision_log.jsonl"] + (["--tamper"] if tamper else []),
             "ready": {"log": "^READY"}},
            {"name": "fake_driver", "role": "driver",
             "cmd": ["{python}", str(DOUBLES / "fake_driver.py"), "--port", "{port}", "--exit", str(driver_exit),
                     "--sleep", "1.0" if service_dies else "0"]},
        ],
        "expect_files": ["decision_log.jsonl"],
        "chain_logs": ["decision_log.jsonl"],
    }
    p = tmp_path / "demo.yaml"
    p.write_text(json.dumps(cfg))  # JSON is valid YAML
    return p


def run_demo(cfg: Path) -> int:
    from tools import demo_host
    return demo_host.main(["--config", str(cfg)])


def test_demo_host_pass(tmp_path):  # REQ-DEVOPS-004
    assert run_demo(demo_config(tmp_path)) == 0
    run = json.loads((tmp_path / "out" / "run.json").read_text())
    assert run["result"] == "PASS" and run["env"] == "HOST"
    assert (tmp_path / "out" / "logs" / "fake_driver.log").read_text().strip() == "driver done"
    assert sha256sums.check_dir(tmp_path / "out") == []


@pytest.mark.parametrize("kw,rc", [({"driver_exit": 1}, 1), ({"service_dies": True}, 1),
                                   ({"tamper": True}, 1), ({"missing": True}, 2)])
def test_demo_host_failures_are_loud(tmp_path, kw, rc):  # REQ-DEVOPS-004
    assert run_demo(demo_config(tmp_path, **kw)) == rc
    if rc == 1:
        assert json.loads((tmp_path / "out" / "run.json").read_text())["result"] == "FAIL"
