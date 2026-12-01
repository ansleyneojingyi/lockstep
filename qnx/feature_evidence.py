"""Per-feature on-target evidence index (QNX-SEC): reads the scrubbed QNX lane outputs and writes
evidence/qnx/feature_evidence.json — for each feature F01..F15 (docs/requirements.yaml) the facts observed on the
QNX guest, the files they come from, and whether every check for that feature held ("SHOWN [QNX]") or not.
Nothing is typed in by hand: each fact is read from a lane file, each check is computed here.

    PYTHONPATH=. .venv/bin/python -m qnx.feature_evidence [--lane evidence/qnx/x86_64-tcg-secure]
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def scen(lane: dict, name: str) -> dict:
    return next((s for s in lane.get("scenarios", []) if s.get("name") == name), {})


def build(lane_dir: Path) -> dict:
    lane = load(lane_dir / "lane.json") or {}
    fm = load(ROOT / "evidence/qnx/fault_matrix_qnx.json") or {}
    traces = sorted(glob.glob(str(ROOT / "evidence/qnx/trace_order_*.json")))
    trace = load(Path(traces[-1])) if traces else None
    rel = lambda p: str(Path(p).resolve().relative_to(ROOT))
    L, D = rel(lane_dir / "lane.json"), rel(lane_dir / "decision_log.jsonl")
    PE = rel(lane_dir / "plat_events.jsonl")
    FM = "evidence/qnx/fault_matrix_qnx.json"
    rows = {r["row"]: r for r in fm.get("rows", [])}
    logl = [json.loads(l) for l in (lane_dir / "decision_log.jsonl").read_text().splitlines() if l.strip()] \
        if (lane_dir / "decision_log.jsonl").exists() else []
    bo, neg, dp = lane.get("boot_order", {}), lane.get("secpol_negative", {}), lane.get("death_paths", {})
    ub, hh, bs = lane.get("io_unblock", {}), lane.get("help_held", {}), lane.get("boot_spawn", {})

    def fmrow(name):
        r = rows.get(name)
        return f"{r['n_pass']}/{r['n']}" if r else None

    feats = {}

    def add(fid, checks: dict, facts: dict, files: list):
        feats[fid] = {"status": "SHOWN [QNX]" if checks and all(v is True for v in checks.values()) else "NOT SHOWN",
                      "checks": checks, "facts": facts, "evidence": files}

    first = logl[0] if logl else {}
    add("F01", {"hold_before_networking": 0 <= bo.get("hold_asserted_line", -1) < bo.get("networking_line", -1),
                "log_line0_boot_hold": first.get("kind") == "BOOT" and first.get("decision", {}).get("first_frame") == "hold",
                "secpol_loaded_before_rt_core": 0 <= bo.get("secpol_loaded_line", -1) < bo.get("hold_asserted_line", -1)},
        {"boot_order": bo}, [rel(lane_dir / "boot_console.txt"), D])
    add("F02", {"policy_reply_blocked_while_held": hh.get("policy_state_reply") is True,
                "resolved_after_takeover": bool(hh.get("resolved_line"))},
        {"help_held": {k: hh.get(k) for k in ("mode", "help_pending", "policy_state_reply", "resolved_line", "help_trigger", "help_seed")},
         "fault_matrix": fmrow("help_held_resolve")}, [L, FM])
    s, lg = ub.get("short", {}), ub.get("long", {})
    add("F03", {"short_case_EINTR": (s.get("probe") or {}).get("errno") == "EINTR",
                "short_case_unblock_then_msg_error": [e.get("path") for e in s.get("plat", [])][:2] == ["io_unblock", "msg_error"],
                "long_case_unblock_request_seen": lg.get("unblock_request_seen") is True,
                "long_case_deferred_while_HUMAN": lg.get("probe_ended_before_resolve") is False
                and lg.get("probe_reply_blocked_after_unblock_request") is True and lg.get("mode_while_deferred") == "HUMAN",
                "long_case_replied_on_resolve": (lg.get("probe") or {}).get("replied") is True},
        {"short": s, "long": lg, "fault_matrix": fmrow("io_unblock_short")}, [L, PE, FM])
    ck, cl = dp.get("child_kill", {}), dp.get("client_kill", {})
    add("F04", {"child_kill_policy_death": ck.get("reason") == "POLICY_DEATH",
                "child_all_three_paths": {"close_ocb", "procmgr_death", "waitid"} <= set(ck.get("paths", [])),
                "client_kill_policy_death": cl.get("reason") == "POLICY_DEATH",
                "client_close_ocb_and_procmgr": {"close_ocb", "procmgr_death"} <= set(cl.get("paths", []))},
        {"child_kill": ck, "client_kill": cl, "fault_matrix": fmrow("policy_kill")}, [L, PE, D, FM])
    ss = rows.get("policy_sigstop", {})
    add("F05", {"lease_expiry_observed_secure_image": dp.get("sigstop", {}).get("reason") == "LEASE_EXPIRED"
                or (ss.get("observed", {}).get("LEASE_EXPIRED", 0) > 0),
                "stale_epoch_defended": lane.get("adversary", {}).get("stale_epoch", {}).get("defended") is True,
                "replay_defended": lane.get("adversary", {}).get("replay", {}).get("defended") is True},
        {"sigstop_in_lane": dp.get("sigstop"), "policy_sigstop_observed": ss.get("observed"),
         "fault_matrix": {k: fmrow(k) for k in ("policy_sigstop", "stale_epoch", "replay")}}, [L, FM])
    ev_take = neg.get("takeover_plat_events", [])
    add("F06", {"ghost_t_cmd_denied": neg.get("ghost_t_open_cmd", {}).get("ok") is False,
                "root_shell_take_denied": (neg.get("root_shell_take") or {}).get("ok") is False,
                "console_t_take_ok": (neg.get("console_t_take") or {}).get("ok") is True,
                "class_denial_logged": any(e.get("path") == "open_denied" and e.get("check") == "class" for e in ev_take)},
        {k: neg.get(k) for k in ("ghost_t_open_cmd", "root_shell_take", "console_t_take", "takeover_plat_events")}, [L, PE, FM])
    add("F07", {"console_noable_t_not_permitted": (neg.get("console_noable_t_take") or {}).get("reason") == "NOT_PERMITTED",
                "console_t_has_ability": any(e.get("path") == "open" and e.get("ability") == 1 and e.get("permitted") == 1 for e in ev_take),
                "noable_has_class_not_ability": any(e.get("path") == "open" and e.get("ability") == 0 and e.get("class") == 1 for e in ev_take)},
        {"console_noable_t_take": neg.get("console_noable_t_take"), "fault_matrix": fmrow("takeover_console_noable_t")}, [L, PE, FM])
    pev = bs.get("plat_events", [])
    add("F08", {"spawned_held": any(e.get("path") == "spawn" and e.get("held") == 1 for e in pev),
                "released_after_abilities_locked": any(e.get("path") == "spawn_released" and e.get("abilities_locked") == 1 for e in pev),
                "boot_child_attached": bs.get("attached") is True and bs.get("policy_spawns") == 1,
                "child_uid_1100": any(u == "1100" for u, _ in bs.get("policy_uid_gid", [])),
                "child_type_policy_t": lane.get("process_types", {}).get("policy", {}).get("type") == "policy_t",
                "rt_core_type_rtcore_t": lane.get("process_types", {}).get("rt_core", {}).get("type") == "rtcore_t"},
        {"boot_spawn": bs, "process_types": lane.get("process_types")}, [L, PE])
    out = scen(lane, "policy_help_output").get("out", "")
    add("F09", {"weights_via_sealed_shm_handle": '"weights":"shm"' in out},
        {"policy_ready_line": next((l for l in out.splitlines() if '"ready"' in l), None)}, [L])
    pr = bs.get("pidin_prio", {})
    add("F10", {"rt_core_control_thread_fifo_64": any(v == "64f" for k, v in pr.items() if k.startswith("rt_core")),
                "policy_sporadic_below_band": any(v.endswith("s") and int(v[:-1]) < 64 for k, v in pr.items()
                                                  if k.startswith("policy") and v[:-1].isdigit()),
                "policy_t_cannot_raise_to_64": neg.get("policy_t_setprio_64", {}).get("ok") is False},
        {"pidin_prio": pr, "policy_t_setprio_64": neg.get("policy_t_setprio_64")}, [L])
    add("F11", {"policy_t_bus_denied": neg.get("policy_t_open_bus", {}).get("ok") is False,
                "policy_t_takeover_denied": neg.get("policy_t_open_takeover", {}).get("ok") is False,
                "policy_t_socket_denied": neg.get("policy_t_socket", {}).get("ok") is False,
                "shell_socket_allowed_contrast": lane.get("positive", {}).get("shell_socket", {}).get("ok") is True,
                "policy_t_cmd_allowed_control": neg.get("policy_t_open_cmd_control", {}).get("ok") is True},
        {k: neg.get(k) for k in ("policy_t_open_bus", "policy_t_open_takeover", "policy_t_socket", "policy_t_open_cmd_control")}
        | {"fault_matrix": {k: fmrow(k) for k in ("secpol_policy_bus", "secpol_policy_takeover", "secpol_policy_socket")}}, [L, FM])
    add("F12", dict(trace.get("checks", {})) if trace else {"trace_present": False},
        {"incident": trace.get("incident") if trace else None, "anchors": trace.get("anchors") if trace else None},
        [rel(traces[-1])] if traces else [])
    lsout = scen(lane, "ls_paths").get("out", "")
    add("F13", {"all_five_paths": all(p in [x.rsplit("/", 1)[-1] for x in lsout.split()] for p in ("cmd", "takeover", "status", "ghost", "log"))},
        {"ls_dev_lockstep": lsout}, [L])
    bf = lane.get("bus_fault", {})
    # F14 on this lane: QEMU pc COM2 (16550) driven by devc-ser8250 as /dev/ser2 (x86_64); the aarch64 variant
    # (second PL011, devc-serpl011) is built into the snippet but has not run (no QEMU-virt BSP installed)
    add("F14", {"bus_fault_hold": bf.get("reason") == "BUS_FAULT" and bf.get("mode") == "HOLD",
                "zero_unsafe_writes": bf.get("unsafe_writes") == 0,
                "bus_frames_flowing": (lane.get("final_status", {}).get("counters", {}).get("bus_frames_rx") or 0) > 0},
        {"bus_fault": bf, "fault_matrix": fmrow("servo_no_reply"),
         "uart": "x86_64: QEMU pc COM2 (16550, 0x2f8 IRQ 3), devc-ser8250 -E -F -u2 -> /dev/ser2"
         if lane.get("arch") == "x86_64" else "aarch64: QEMU virt second PL011, devc-serpl011 -> /dev/ser2"},
        [L, FM])
    q = lane.get("quarantine") or {}
    wr = lane.get("weights_revoke") or {}
    add("F15", {"quarantine_accepted": q.get("ok") is True,
                "weights_mapped_before": (wr.get("mapped") or {}).get("magic_ok") is True,
                "read_faults_after_revoke": (wr.get("after_quarantine") or {}).get("signal") in ("SIGBUS", "SIGSEGV")},
        {"quarantine_reply": q, "weights_revoke": wr,
         "note": "ls_probe (policy_t) maps the sealed weights handle exactly like the policy, the console QUARANTINEs "
                 "(rt_core: shm_revoke), the probe then reads its existing mapping again"}, [L, D])
    # note: checks are computed from the lane files; fault-matrix pass counts are reported as facts (k/n), they
    # do not gate the status, except F05 where any LEASE_EXPIRED observation on the secure image counts
    return {"schema": "lockstep/qnx-feature-evidence/v1", "env": "QNX", "label": "[QNX]",
            "lane": rel(lane_dir), "arch": lane.get("arch"), "image": lane.get("profile"), "features": feats,
            "summary": {k: v["status"] for k, v in feats.items()}}


def qnx_summary(fe: dict, lane_dir: Path) -> dict:
    """Summary-ready QNX numbers (for evidence/summary.json, DEVOPS-3 style: every value names its raw source)."""
    fm = load(ROOT / "evidence/qnx/fault_matrix_qnx.json") or {}
    lane = load(lane_dir / "lane.json") or {}
    io = load(ROOT / "evidence/qnx/io_agreement.json") or {}
    rows = fm.get("rows", [])
    feats = fe.get("features", {})
    hh = lane.get("help_held", {})
    rel = str(lane_dir.resolve().relative_to(ROOT))
    items = [
        {"id": "qnx_fault_matrix_pass", "value": sum(r["n_pass"] for r in rows), "env": "QNX",
         "source": {"path": "evidence/qnx/fault_matrix_qnx.json", "sum": "rows[*].n_pass"}},
        {"id": "qnx_fault_matrix_total", "value": sum(r["n"] for r in rows), "env": "QNX",
         "source": {"path": "evidence/qnx/fault_matrix_qnx.json", "sum": "rows[*].n"}},
        {"id": "qnx_fault_rows", "value": len(rows), "env": "QNX",
         "source": {"path": "evidence/qnx/fault_matrix_qnx.json", "len": "rows"}},
        {"id": "qnx_fault_rows_all_pass", "value": sum(1 for r in rows if r["n_pass"] == r["n"]), "env": "QNX",
         "source": {"path": "evidence/qnx/fault_matrix_qnx.json", "count_where": "rows[*].n_pass == rows[*].n"}},
        {"id": "qnx_features_shown", "value": sum(1 for v in feats.values() if v["status"] == "SHOWN [QNX]"), "env": "QNX",
         "source": {"path": "evidence/qnx/feature_evidence.json", "count_where": "features.*.status == 'SHOWN [QNX]'"}},
        {"id": "qnx_features_total", "value": len(feats), "env": "QNX",
         "source": {"path": "evidence/qnx/feature_evidence.json", "len": "features"}},
        {"id": "qnx_help_trigger", "value": hh.get("help_trigger"), "env": "QNX",
         "source": {"path": f"{rel}/lane.json", "key": "help_held.help_trigger"}},
        {"id": "qnx_help_seed", "value": hh.get("help_seed"), "env": "QNX",
         "source": {"path": f"{rel}/lane.json", "key": "help_held.help_seed"}},
        {"id": "qnx_host_io_agreement", "value": io.get("per_tick_outputs_agree"), "env": "QNX vs HOST",
         "source": {"path": "evidence/qnx/io_agreement.json", "key": "per_tick_outputs_agree"}},
    ]
    # open image vs secure image (tools/qnx_open_vs_secure.py): same hostile actions, outcome per image/identity
    ovs = load(ROOT / "evidence/qnx/open_vs_secure.json")
    if isinstance(ovs, list) and ovs:
        P = "evidence/qnx/open_vs_secure.json"
        items.append({"id": "qnx_open_vs_secure_actions", "value": len(ovs), "env": "QNX",
                      "source": {"path": P, "len": ""}})
        cols = [c for c in ("open", "secure", "open_uid1100", "secure_uid1100") if all(c in r for r in ovs)]
        den = {c: sum(1 for r in ovs if r[c]["outcome"] == "denied") for c in cols}
        items += [{"id": f"qnx_open_vs_secure_denied_{c}", "env": "QNX", "value": den[c],
                   "source": {"path": P, "count_where": f"[*].{c}.outcome == 'denied'"}} for c in cols]
        items.append({"id": "qnx_open_vs_secure_line", "env": "QNX",
                      "value": (f"same {len(ovs)} hostile actions as policy_t: open image denied {den['open']}, "
                                f"secure image denied {den['secure']} (uid 0)"
                                + (f" / {den['secure_uid1100']} (deployed uid 1100)" if "secure_uid1100" in den else "")),
                      "source": {"path": P, "derived_from": "len + count_where above"}})
    return {"schema": "lockstep/qnx-summary/v1", "label": "[QNX]", "arch": fe.get("arch"), "accel": lane.get("accel"),
            "note": "QNX 8.0 x86_64 guest under QEMU TCG; no aarch64 lane (BSP not installed); no timing.",
            "items": items}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lane", default="evidence/qnx/x86_64-tcg-secure")
    ap.add_argument("--out", default="evidence/qnx/feature_evidence.json")
    a = ap.parse_args(argv)
    out = build(ROOT / a.lane)
    (ROOT / a.out).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    summ = qnx_summary(out, ROOT / a.lane)
    (ROOT / "evidence/qnx/summary_qnx.json").write_text(json.dumps(summ, indent=1, sort_keys=True) + "\n")
    for it in summ["items"]:
        print(it["id"], it["value"])
    for k, v in out["summary"].items():
        print(k, v)
    return 0


if __name__ == "__main__":
    sys.exit(main())
