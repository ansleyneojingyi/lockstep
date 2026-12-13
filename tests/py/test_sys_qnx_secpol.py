"""Host tests for the QNX secure-image tooling (QNX-SEC): qnx/secpol/merge.py and qnx/trace_order.py.
These check the filtering/ordering logic on synthetic inputs; the real outputs come from the QNX target lane."""
from __future__ import annotations

from pathlib import Path

from qnx.secpol.merge import merge, statements
from qnx.trace_order import convert, incident_id

ROOT = Path(__file__).resolve().parents[2]
LS = (ROOT / "qnx/secpol/lockstep.pol").read_text()

GEN = """
type shell_t; type io_sock_t; type policy_t; type sts_t;
allow_attach io_sock_t /dev/socket/* socket_t;
allow_attach sts_t /dev/ser2;
allow policy_t sts_t:channel connect;
allow policy_t socket_t:channel connect;
allow policy_t proc_t:channel connect;
allow shell_t rtcore_t:lockstep takeover;
allow shell_t self:ability { lockstep/takeover spawn settypeid:policy_t,console_t };
allow policy_t self:ability { prot_exec spawn priority:1-63 channel_connect:socket_t,proc_t };
allow console_t self:ability { lockstep/takeover settypeid:console_t };
allow console_t proc_t:channel connect;
"""


def test_lockstep_pol_parses():
    st = statements(LS)
    assert any(s.startswith("class lockstep") for s in st)
    assert "derive_type rtcore_t policy policy_t" in st


def test_merge_drops_forbidden_rights():
    text, rep = merge(GEN, LS)
    assert not rep["problems"]
    assert {"sts_t", "socket_t", "io_sock_t"} <= set(rep["forbidden_targets"])
    body = text.split("# ---- generated (filtered)")[1]
    assert "allow policy_t sts_t:channel connect" not in body
    assert "socket_t" not in [l for l in body.splitlines() if l.startswith("allow policy_t")].__str__()
    assert "shell_t rtcore_t:lockstep" not in body                    # class grants only from lockstep.pol
    assert "allow shell_t self:ability { spawn settypeid:policy_t,console_t }" in body   # takeover ability removed
    pol_ab = [l for l in body.splitlines() if l.startswith("allow policy_t self:ability")]
    assert pol_ab == ["allow policy_t self:ability { prot_exec channel_connect:proc_t };"]
    assert "allow policy_t proc_t:channel connect;" in body          # needed system channel kept
    # console_noable_t gets console_t's observed rights minus the takeover ability
    assert "allow console_noable_t self:ability { settypeid:console_t };" in body
    assert "allow console_noable_t proc_t:channel connect;" in body


def test_trace_order_checks():
    txt = "\n".join([
        'CPU:00 USREVENT        :EVENT:42           STR:"ls:help_send", d0:0x683a736c',
        "CPU:00 THREAD          :THSEND             pid:7 tid:1 ",
        "CPU:00 THREAD          :THREPLY            pid:7 tid:1 ",
        "CPU:01 THREAD          :THRUNNING          pid:3 tid:1 ",
        'CPU:01 USREVENT        :EVENT:42           STR:"ls:takeover_take", d0:0x0',
        'CPU:01 USREVENT        :EVENT:42           STR:"ls:takeover_resolve", d0:0x0',
        "CPU:00 THREAD          :THREADY            pid:7 tid:1 ",
        "CPU:00 THREAD          :THRUNNING          pid:7 tid:1 ",
        'CPU:00 USREVENT        :EVENT:42           STR:"ls:help_replied", d0:0x0',
    ])
    out = convert(txt, {"policy": ["7"], "rt_core": ["3"]}, incident="x", arch="x86_64")
    assert all(out["checks"].values()), out["checks"]
    assert all("CPU" not in str(e) for e in out["events"])


def test_trace_order_detects_early_wake():
    txt = "\n".join([
        'STR:"ls:help_send"', "THREAD :THREPLY pid:7 tid:1 ", "THREAD :THREADY pid:7 tid:1 ",
        'STR:"ls:takeover_take"', "THREAD :THREPLY pid:7 tid:1 ", 'STR:"ls:takeover_resolve"',
        "THREAD :THREADY pid:7 tid:1 ", 'STR:"ls:help_replied"'])
    out = convert(txt, {"policy": ["7"]}, incident="x", arch="x86_64")
    assert out["checks"]["policy_stays_reply_blocked_until_resolve"] is False


def test_incident_id():
    assert incident_id(['{"kind":"BOOT","h":"00"}', '{"kind":"HELP","h":"abcdef0123456789"}']) == "qnx-help-abcdef012345"


def test_trace_order_decodes_unterminated_string_event():
    # 16-byte marker: traceprinter prints only the payload words (seen on the QNX target)
    line = "CPU:01 USREVENT        :EVENT:42          , d0:0x743a736c d1:0x6f656b61 d2:0x5f726576 d3:0x656b6174"
    from qnx.trace_order import parse
    assert parse(line, {}) == [{"actor": "user_event", "event": "ls:takeover_take", "i": 0}]


def test_scrub_removes_wall_clock_stamps():
    from qnx.target_lane import scrub
    out = scrub("2026-11-30 20:53:39 dumper (pid:3 uid:30) failed\nok 12 ms line\nplain\n")
    assert "2026" not in out and "20:53" not in out and "12 ms" not in out and "plain" in out


def test_feature_evidence_covers_all_features_without_timing_keys():
    import pytest
    from qnx.feature_evidence import build
    from tools.common import is_timing_key, iter_json_keys
    lane = ROOT / "evidence/qnx/x86_64-tcg-secure"
    if not (lane / "lane.json").exists():
        pytest.skip("no secure QNX lane committed")
    fe = build(lane)
    assert sorted(fe["features"]) == [f"F{i:02d}" for i in range(1, 16)]
    assert not [k for _, k in iter_json_keys(fe) if is_timing_key(k)]
