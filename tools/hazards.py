"""`make hazards`: write docs/HAZARDS.md, the hazard analysis, from the committed fault evidence.

Each row pairs a hazard (what could go wrong with a learned policy driving an arm) with its cause, the mechanism that
mitigates it, where that mechanism is in the code, and the fault-injection result that exercises it on the host
(evidence/faults/fault_matrix.json) and, where a counterpart exists, on the QNX 8.0 target
(evidence/qnx/fault_matrix_qnx.json; the row mapping is evalx.faults.QNX_ROWS). The hazard text is ours; every count
is read from the evidence when this runs, and `--check` fails if the committed docs/HAZARDS.md is stale.

This is an engineering hazard table for a simulation research prototype, not a safety case and not a claim of
conformance with ISO 14971, ISO 10218 or IEC 62304.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evalx.faults import QNX_ROWS  # noqa: E402

OUT = ROOT / "docs" / "HAZARDS.md"

# fault row -> (hazard, cause, mitigation, code)
H = {
    "boot_hold": ("The arm moves before the system is ready", "start-up race; stale commands at boot",
                  "rt_core boots into HOLD and stays there until a policy attaches and a fresh command arrives", "core/gate.c (boot mode), runtime/rt_core_main.c"),
    "policy_kill": ("The learned policy crashes mid-motion", "a bug, an out-of-memory kill, a signal",
                    "process-death notification moves the core to HOLD (reason POLICY_DEATH)", "runtime/plat_qnx.c (death pulse), core/gate.c"),
    "policy_sigstop": ("The policy freezes and stops sending commands", "a stall, a deadlock, SIGSTOP",
                       "a command lease runs out: the wall-clock lease watchdog moves the core to HOLD (LEASE_EXPIRED)", "core/gate.c (lease watchdog, QNX-EVIDENCE:F05)"),
    "help_held_until_resolve": ("The arm keeps moving after the policy asks for help", "the ask is treated as advice, not a stop",
                                "an ask is a held request: the core switches to HELP and holds the arm; on QNX the policy stays REPLY-blocked until the operator resolves it", "runtime/plat_qnx.c (_RESMGR_NOREPLY), core/gate.c"),
    "death_while_held": ("The policy dies while a request for help is open", "a crash during the held request",
                         "the core goes to HOLD (POLICY_DEATH) and the operator can still take over", "core/gate.c, runtime/rt_core_main.c"),
    "servo_no_reply": ("A servo stops answering on the bus", "a cable, a power drop, a dead servo",
                       "bus fault detection moves the core to HOLD (BUS_FAULT); no unsafe write follows", "core/gate.c (bus_ok), runtime/sts_link.c"),
    "corrupt_chk": ("A corrupted servo reply is acted on", "line noise, a bad checksum",
                    "STS checksums are verified and the read is retried; the core stays in POLICY when the retry succeeds", "core/sts_proto.c, runtime/sts_link.c"),
    "tracker_dropout": ("The object tracker drops out", "occlusion, a tracker restart",
                        "cube_valid=0 is passed to the policy; it is not mistaken for a bus fault", "sim/bus_emulator.py, core/ls_msgs.h"),
    "adv_out_of_limit": ("A command drives a joint past its limit", "a wrong or adversarial policy output",
                         "every command is checked against joint limits and rejected (LIMIT_POS)", "core/gate.c (joint limits)"),
    "adv_workspace": ("A command leaves the safe workspace", "a wrong or adversarial policy output",
                      "forward kinematics checks the workspace box and rejects the command (LIMIT_WORKSPACE)", "core/gate.c, core/so101_kin.h"),
    "adv_nan": ("A NaN or infinite command reaches the motors", "a numerical fault in the network",
                "non-finite values are rejected (INVALID)", "core/gate.c (finite check)"),
    "adv_replay": ("An old command is replayed", "a duplicated or replayed message",
                   "sequence numbers must increase; a replay is rejected (REPLAY_SEQ)", "core/gate.c (seq check)"),
    "adv_stale_epoch": ("A command from before a takeover is applied after it", "messages from an old session",
                        "every takeover starts a new epoch; older messages are rejected (STALE_EPOCH)", "core/gate.c (epoch)"),
    "adv_flood_help": ("A flood of help requests hides the real one", "a misbehaving policy",
                       "floods are rejected and the newest request stays held", "core/gate.c (help handling)"),
    "conf_connect_bus": ("The policy writes to the servo bus directly", "a compromised policy bypasses the core",
                         "the policy may not open the bus: QNX security policy type policy_t (host: Landlock + file modes)", "qnx/secpol/lockstep.pol, runtime/plat_posix.c"),
    "conf_connect_takeover": ("The policy takes over the arm itself", "a compromised policy",
                              "the takeover node is closed to policy_t", "qnx/secpol/lockstep.pol"),
    "conf_read_token": ("The policy steals the operator's credential", "a compromised policy reads the token file",
                        "the token is unreadable to the policy (Landlock + seccomp on the host)", "runtime/plat_posix.c"),
    "conf_ghost_actuate": ("The ghost simulation drives the real arm", "a forked replay is wired to the command path",
                           "the ghost type may not open the command node (ghost_t)", "qnx/secpol/lockstep.pol"),
    "conf_takeover_no_token": ("Someone without authority takes over", "a process without the operator credential",
                               "takeover needs the operator credential (QNX: the console_t type and its ability)", "runtime/rt_core_main.c, qnx/secpol/lockstep.pol"),
    "console_no_token": ("A console without the right type issues commands", "a misconfigured console",
                         "the request is refused (NOT_PERMITTED)", "runtime/console_cli.c, core/gate.c"),
}


def build() -> str:
    host = json.loads((ROOT / "evidence/faults/fault_matrix.json").read_text())
    qp = ROOT / "evidence/qnx/fault_matrix_qnx.json"
    qrows = {r["row"]: r for r in json.loads(qp.read_text())["rows"]} if qp.exists() else {}
    lines = [
        "# Hazard analysis",
        "",
        "Generated by `make hazards` (tools/hazards.py) from `evidence/faults/fault_matrix.json` [HOST] and "
        "`evidence/qnx/fault_matrix_qnx.json` [QNX]; do not edit by hand. Each hazard is exercised by fault injection: "
        "**k/n** is how many injected runs ended in the expected outcome.",
        "",
        "This is an engineering hazard table for a simulation research prototype. It is not a safety case and makes no "
        "claim of conformance with ISO 14971, ISO 10218 or IEC 62304. Nothing here is claimed to be safe or certified.",
        "",
        "| # | Hazard | Cause | Mitigation | Where | Expected outcome | Host [HOST] | QNX 8.0 [QNX] |",
        "|---|---|---|---|---|---|---|---|",
    ]
    tot = [0, 0, 0]
    qtot = [0, 0]
    for i, r in enumerate(host["rows"], 1):
        f = r["fault"]
        hz, cause, mit, where = H.get(f, (f.replace("_", " "), "—", "—", "—"))
        tot[0] += r["n_pass"]; tot[1] += r["n"]; tot[2] += r.get("unsafe_writes", 0)
        q = QNX_ROWS.get(f)
        qcell = "—"
        if q:
            analog = q.startswith("~")
            qr = qrows.get(q.lstrip("~"))
            if qr:
                qtot[0] += qr["n_pass"]; qtot[1] += qr["n"]
                qcell = f"{qr['n_pass']}/{qr['n']}" + (" (analogue)" if analog else "")
        lines.append(f"| {i} | {hz} | {cause} | {mit} | `{where}` | {r['expected']} | {r['n_pass']}/{r['n']}"
                     f"{'' if not r.get('unsafe_writes') else ', unsafe writes ' + str(r['unsafe_writes'])} | {qcell} |")
    lines += [
        "",
        f"**Host:** {tot[0]}/{tot[1]} injected runs ended as expected, with {tot[2]} unsafe bus writes. "
        f"**QNX (rows with a counterpart):** {qtot[0]}/{qtot[1]}. The QNX matrix has further rows of its own "
        f"(for example io_unblock on a held request); see `evidence/qnx/fault_matrix_qnx.json`.",
        "",
        "Residual risks we have not mitigated or not tested are listed under **Honest limits** in `docs/JUDGE.md`: "
        "simulation only, no real servo or adapter tested, the policy can still fail a task while staying within limits, "
        "and determinism is a property of one platform.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="fail if docs/HAZARDS.md is not what the evidence gives")
    a = ap.parse_args(argv)
    text = build()
    if a.check:
        ok = OUT.exists() and OUT.read_text() == text
        print(f"[hazards] {'OK: docs/HAZARDS.md matches the evidence' if ok else 'STALE: run make hazards'}")
        return 0 if ok else 1
    OUT.write_text(text)
    print(f"[hazards] wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
