"""Kernel trace -> event-ORDER lane for one HELP incident (QNX-SEC, feature F12).

Input: the text that qnx/target_lane.py captured from the QNX guest, produced ON THE TARGET by
    traceprinter -f <ring>.kev -p 'CPU:%02C %-16Z:%-18z' | grep -v -e CONTROL -e TIME | grep <pids / user events>
i.e. traceprinter was given a format string WITHOUT the cycle-count/timestamp fields and the CONTROL/TIME records
were removed before anything left the guest. The .kev ring itself is deleted on the target.

Output (evidence/qnx/trace_order_<incident>.json): an ordered list of events — index, actor (policy / rt_core /
console), what happened (thread state such as REPLY / READY / RUNNING, or a Lockstep user event such as
ls:help_send) — plus ordering checks. Defensive scrub: any field that looks like a time (t:, 0x… cycle values,
numbers with time units) is dropped, and the per-line CPU number is not kept. No durations, no timestamps.

    python -m qnx.trace_order build/qnx/<run>/trace_help_filtered.txt --policy-pid N --rtcore-pid M
"""
from __future__ import annotations

import argparse
import json
import re
import sys

USER_RE = re.compile(r"\b(ls:[a-z_]+)")
PID_RE = re.compile(r"\bpid:(\d+)")
DWORD_RE = re.compile(r"\bd\d+:0x([0-9a-fA-F]{8})")
STATE_RE = re.compile(r":\s*(TH[A-Z_]+)\b")
TIMEISH = re.compile(r"\bt:0x[0-9a-fA-F]+|\b0x[0-9a-fA-F]{6,}\b|\d+(?:\.\d+)?\s?(?:ms|us|ns|sec|s)\b")

STATE_NAMES = {"THREPLY": "REPLY", "THSEND": "SEND", "THRECEIVE": "RECEIVE", "THREADY": "READY",
               "THRUNNING": "RUNNING", "THDEAD": "DEAD", "THDESTROY": "DESTROY", "THCREATE": "CREATE",
               "THSTOPPED": "STOPPED", "THSIGWAITINFO": "SIGWAITINFO", "THMUTEX": "MUTEX", "THCONDVAR": "CONDVAR",
               "THNANOSLEEP": "NANOSLEEP", "THINTR": "INTR", "THSEM": "SEM", "THWAITPAGE": "WAITPAGE",
               "THJOIN": "JOIN", "THSIGSUSPEND": "SIGSUSPEND", "THWAITTHREAD": "WAITTHREAD", "THNET_SEND": "NET_SEND",
               "THNET_REPLY": "NET_REPLY", "THWAITCTX": "WAITCTX"}


def incident_id(log_lines: list[str]) -> str:
    """Incident id = first 12 hex of the chain hash of the first HELP line in the decision log."""
    for l in log_lines:
        try:
            j = json.loads(l)
        except json.JSONDecodeError:
            continue
        if j.get("kind") == "HELP":
            return f"qnx-help-{j.get('h', '')[:12]}"
    return "qnx-help-unknown"


def parse(text: str, pids: dict) -> list[dict]:
    pol = {str(p) for p in pids.get("policy", [])}
    rtc = {str(p) for p in pids.get("rt_core", [])}
    events = []
    for line in text.splitlines():
        if "USREVENT" in line and "STR:" not in line:
            # a string whose length is a multiple of 4 has no NUL inside the payload words and traceprinter then
            # prints only d0..dN (little-endian 32-bit words): decode them (these are string bytes, not times)
            raw = b"".join(int(h, 16).to_bytes(4, "little") for h in DWORD_RE.findall(line))
            txt = raw.split(b"\0", 1)[0].decode("ascii", "replace")
            if USER_RE.fullmatch(txt):
                events.append({"actor": "user_event", "event": txt})
            continue
        line = TIMEISH.sub("", line)
        u = USER_RE.search(line)
        if u:
            events.append({"actor": "user_event", "event": u.group(1)})
            continue
        m = PID_RE.search(line)
        s = STATE_RE.search(line)
        if not (m and s):
            continue
        pid = m.group(1)
        actor = "policy" if pid in pol else "rt_core" if pid in rtc else None
        if actor is None:
            continue
        tid = re.search(r"\btid:(\d+)", line)
        events.append({"actor": actor, "thread": int(tid.group(1)) if tid else None,
                       "event": STATE_NAMES.get(s.group(1), s.group(1))})
    # collapse immediate repeats (same actor+thread+event)
    out = []
    for e in events:
        if out and all(out[-1].get(k) == e.get(k) for k in ("actor", "thread", "event")):
            continue
        out.append(e)
    for i, e in enumerate(out):
        e["i"] = i
    return out


def first(ev, pred, start=0):
    return next((e["i"] for e in ev if e["i"] >= start and pred(e)), None)


def convert(text: str, pids: dict, incident: str, arch: str) -> dict:
    ev = parse(text, pids)
    i_send = first(ev, lambda e: e["event"] == "ls:help_send")
    i_reply = first(ev, lambda e: e["actor"] == "policy" and e["event"] == "REPLY", i_send or 0) if i_send is not None else None
    i_take = first(ev, lambda e: e["event"] == "ls:takeover_take", i_reply or 0) if i_reply is not None else None
    i_res = first(ev, lambda e: e["event"] == "ls:takeover_resolve", i_take or 0) if i_take is not None else None
    i_wake = first(ev, lambda e: e["actor"] == "policy" and e["event"] in ("READY", "RUNNING"), i_res or 0) if i_res is not None else None
    i_done = first(ev, lambda e: e["event"] == "ls:help_replied", i_res or 0) if i_res is not None else None
    # was the policy still REPLY-blocked (no READY/RUNNING for it) between its REPLY and the resolve?
    blocked_through = None
    if i_reply is not None and i_res is not None:
        blocked_through = not any(e["actor"] == "policy" and e["event"] in ("READY", "RUNNING") and i_reply < e["i"] < i_res
                                  for e in ev)
    checks = {
        "help_send_seen": i_send is not None,
        "policy_reply_blocked_after_help_send": i_reply is not None,
        "takeover_after_block": i_take is not None,
        "resolve_after_takeover": i_res is not None,
        "policy_stays_reply_blocked_until_resolve": blocked_through,
        "policy_wakes_after_resolve": i_wake is not None,
        "help_replied_after_resolve": i_done is not None,
    }
    # keep the window around the incident only (from help_send to help_replied, plus a little context)
    lo = max(0, (i_send or 0) - 3)
    hi = (i_done if i_done is not None else len(ev) - 1) + 3
    window = [e for e in ev if lo <= e["i"] <= hi]
    return {"schema": "lockstep/trace-order/v1", "env": "QNX", "label": "[QNX]", "arch": arch, "incident": incident,
            "source": "tracelogger ring (-r) + TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT) markers; rendered on the "
                      "target by traceprinter with a format string without timestamps; ORDER ONLY",
            "anchors": {"help_send": i_send, "policy_reply_blocked": i_reply, "takeover_take": i_take,
                        "takeover_resolve": i_res, "policy_ready": i_wake, "help_replied": i_done},
            "checks": checks, "events": window, "n_events_total": len(ev)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("text")
    ap.add_argument("--policy-pid", action="append", default=[])
    ap.add_argument("--rtcore-pid", action="append", default=[])
    ap.add_argument("--incident", default="manual")
    ap.add_argument("--arch", default="x86_64")
    a = ap.parse_args(argv)
    out = convert(open(a.text).read(), {"policy": a.policy_pid, "rt_core": a.rtcore_pid}, a.incident, a.arch)
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
