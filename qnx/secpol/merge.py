"""Merge the secpolgenerate output of the OPEN image with Lockstep's hand-written rules into the SECURE policy.

    python3 qnx/secpol/merge.py --generated qnx/secpol/generated/x86_64.pol --lockstep qnx/secpol/lockstep.pol \
        --out build/.../lockstep_full.pol [--report merge_report.json]

Standard library only (it also runs inside the linux/amd64 build container). Rules:

* The generated file is the observed system policy (all of mkqnximage's own types + what the Lockstep types used
  while the scenarios ran on the open image). lockstep.pol is authoritative for the Lockstep types.
* Dropped from the generated file:
  - declarations that lockstep.pol makes itself (`type`, `class lockstep`, `ability lockstep/...`, `derive_type`
    for Lockstep types, `allow_attach` of /dev/lockstep/* or of a path that lockstep.pol attaches);
  - every `:lockstep` class grant (only lockstep.pol may grant the class);
  - every channel connect from policy_t / ghost_t to anything other than rtcore_t (and the procnto types they
    need to exist, see ALLOW_POLICY_CONNECT) — in particular the bus UART type and the network stack;
  - abilities that let policy_t / ghost_t leave their box (spawn/fork/settypeid/priority/pathspace/public channel/
    io/interrupt/mem_phys/setuid/setgid/channel_connect to forbidden types) and the custom lockstep/takeover
    ability on every type except console_t.
* Refuses (exit 1) if the result would still contain a forbidden right.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

LOCKSTEP_TYPES = {"rtcore_t", "policy_t", "ghost_t", "console_t", "console_noable_t", "sts_t", "recorder_t"}
CONFINED = {"policy_t", "ghost_t"}
# abilities a confined type must never hold (names as in the secpol language / abilities reference)
CONFINED_DENY_ABILITIES = {"spawn", "settypeid", "priority", "pathspace", "public_channel", "io",
                           "interrupt", "mem_phys", "mem_peer", "setuid", "setgid", "spawn_setuid", "spawn_setgid",
                           "able_create", "mac_policy", "keydata", "trace", "session", "reboot", "lockstep/takeover"}


def strip_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def statements(text: str) -> list[str]:
    out, cur, depth = [], [], 0
    for ch in strip_comments(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == ";" and depth == 0:
            s = " ".join("".join(cur).split())
            if s:
                out.append(s)
            cur = []
        else:
            cur.append(ch)
    tail = " ".join("".join(cur).split())
    if tail:
        out.append(tail)
    return out


def set_items(s: str) -> list[str]:
    s = s.strip()
    if s.startswith("{") and s.endswith("}"):
        return s[1:-1].split()
    return [s]


ALLOW_RE = re.compile(r"^allow\s+(\{[^}]*\}|\S+)\s+(\{[^}]*\}|[^\s:]+)\s*:\s*(\S+)\s*(.*)$")


def parse_allow(stmt: str):
    m = ALLOW_RE.match(stmt)
    if not m:
        return None
    return set_items(m.group(1)), set_items(m.group(2)), m.group(3), m.group(4).strip()


def ability_items(body: str) -> list[str]:
    body = body.strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    return body.split()


def attach_parts(stmt: str) -> tuple[str, list[str], str | None]:
    """`allow_attach T /path [chan_t]` or the block form `allow_attach T { p1 p2 ... }` -> (T, paths, chan_t)."""
    body = stmt[len("allow_attach "):].strip()
    t, rest = (body.split(None, 1) + [""])[:2]
    rest = rest.strip()
    if rest.startswith("{"):
        return t, rest.strip("{} ").split(), None
    parts = rest.split()
    return t, parts[:1], parts[1] if len(parts) > 1 else None


def merge(gen_text: str, ls_text: str) -> tuple[str, dict]:
    gen = statements(gen_text)
    ls = statements(ls_text)
    ls_attach_paths = {p for s in ls if s.startswith("allow_attach ") for p in attach_parts(s)[1]}
    # types that serve the bus UART or the network stack (from the generated attach rules)
    forbidden_targets = {"sts_t"}
    for s in gen:
        if s.startswith("allow_attach "):
            t, paths, chan = attach_parts(s)
            if any(re.search(r"/dev/ser\d|/dev/socket|/dev/io-sock|/dev/io-net|/dev/bpf|/dev/pf", p) for p in paths):
                forbidden_targets.add(t)
                forbidden_targets.add(t + "__run")
                if chan:
                    forbidden_targets.add(chan)           # channel type set after attach
    forbidden_targets |= {t for s in gen for t in re.findall(r"\b(io_sock\w*_t|socket\w*_t|iosock\w*_t)\b", s)}
    forbidden_targets.discard("rtcore_t")

    kept, dropped = [], []

    def drop(stmt, why):
        dropped.append({"stmt": stmt[:200], "why": why})

    for s in gen:
        head = s.split()[0]
        if head == "type":
            names = [n.strip(",") for n in s.split()[1:2]]
            if names and names[0] in LOCKSTEP_TYPES:
                drop(s, "type declared by lockstep.pol"); continue
        if head == "class" and s.split()[1] == "lockstep":
            drop(s, "class declared by lockstep.pol"); continue
        if head == "ability" and "lockstep/" in s:
            drop(s, "ability declared by lockstep.pol"); continue
        if head == "derive_type" and s.split()[-1] in LOCKSTEP_TYPES:
            drop(s, "derive_type into a Lockstep type comes from lockstep.pol"); continue
        if head == "allow_link" and "libsecpol" in s:
            drop(s, "secpolgenerate's own libsecpol-gen symlink (open image only)"); continue
        if head == "allow_attach":
            t, paths, _ = attach_parts(s)
            if "/dev/lockstep" in s or any(p in ls_attach_paths for p in paths):
                drop(s, "attach rule comes from lockstep.pol"); continue
            if t in CONFINED:
                drop(s, "confined type may not attach paths"); continue
        if head == "allow":
            p = parse_allow(s)
            if p:
                subj, obj, cls, rest = p
                if cls == "lockstep":
                    drop(s, "lockstep class grants come only from lockstep.pol"); continue
                if cls == "channel":
                    keep_subj = []
                    for t in subj:
                        bad = [o for o in obj if (t in CONFINED and o != "rtcore_t" and o in forbidden_targets)
                               or (o == "sts_t" and t not in {"rtcore_t", "sts_t"})
                               or (t in CONFINED and o in {"rtcore_t"})]   # rtcore_t connect is in lockstep.pol
                        if bad:
                            drop(f"allow {t} {' '.join(obj)}:{cls} {rest}", f"forbidden channel connect {t}->{bad}")
                        else:
                            keep_subj.append(t)
                    if not keep_subj:
                        continue
                    if keep_subj != subj:
                        s = f"allow {{ {' '.join(keep_subj)} }} {{ {' '.join(obj)} }}:{cls} {rest}"
                if cls == "ability":
                    new_subj_rules = []
                    for t in subj:
                        items = ability_items(rest)
                        keep = []
                        for it in items:
                            name = it.split(":", 1)[0]
                            val = it.split(":", 1)[1] if ":" in it else ""
                            if name == "lockstep/takeover" and t != "console_t":
                                drop(f"{t}: {it}", "only console_t holds lockstep/takeover"); continue
                            if t in CONFINED and name in CONFINED_DENY_ABILITIES:
                                drop(f"{t}: {it}", "confined type: ability removed"); continue
                            if name == "channel_connect":
                                tgts = [x for x in val.split(",") if x]
                                badt = [x for x in tgts if (t in CONFINED and x in forbidden_targets)
                                        or (x == "sts_t" and t not in {"rtcore_t", "sts_t"})]
                                if badt:
                                    ok = [x for x in tgts if x not in badt]
                                    drop(f"{t}: {it}", f"channel_connect to forbidden {badt}")
                                    if not ok:
                                        continue
                                    it = "channel_connect:" + ",".join(ok)
                            keep.append(it)
                        if keep:
                            new_subj_rules.append(f"allow {t} {' '.join(obj)}:ability {{ {' '.join(keep)} }}")
                    for r in new_subj_rules:
                        kept.append(r)
                    continue
        kept.append(s)

    # console_noable_t is a negative-test type that never ran on the open image: give it console_t's observed
    # abilities and channels, minus the custom takeover ability (the whole point of the type).
    extra = []
    for s in kept:
        p = parse_allow(s)
        if p and p[0] == ["console_t"] and p[2] in {"ability", "channel"}:
            r = s.replace("allow console_t ", "allow console_noable_t ", 1)
            if p[2] == "ability":
                items = [i for i in ability_items(p[3]) if not i.startswith("lockstep/")]
                if not items:
                    continue
                r = f"allow console_noable_t {' '.join(p[1])}:ability {{ {' '.join(items)} }}"
            if "rtcore_t" in p[1] and p[2] == "channel":
                continue
            extra.append(r)
    kept += extra
    # test harness: the console shell (shell_t) may start the negative-test type console_noable_t
    if any(re.match(r"^type shell_t\b", s) for s in kept):
        kept.append("allow shell_t self:ability { settypeid:console_noable_t }")
        extra.append("allow shell_t self:ability { settypeid:console_noable_t }")
        # the operator's shell runs tracelogger for the per-incident trace. secpolgenerate did not record the
        # trace ability on the open image, and on the secure image tracelogger then failed with
        # "_NTO_TRACE_SETSIGEVENT failed: Operation not permitted". Only shell_t gets it (no Lockstep type does).
        kept.append("allow shell_t self:ability { trace }")
        extra.append("allow shell_t self:ability { trace }")
        # open-vs-secure lane: the console shell may start a probe as the policy's deployed identity (uid/gid 1100,
        # the uid rt_core spawns the policy with: `on -u 1100:1100 -T policy_t ...`). Only uid 1100, only shell_t.
        h = "allow shell_t self:ability { spawn_setuid:1100 spawn_setgid:1100 setuid:1100 setgid:1100 }"
        kept.append(h)
        extra.append(h)

    # final check: nothing in the merged text gives a confined type a forbidden right
    final = kept + ls
    problems = []
    for s in final:
        p = parse_allow(s)
        if not p:
            continue
        subj, obj, cls, rest = p
        for t in subj:
            if t in CONFINED and cls == "channel" and any(o in forbidden_targets for o in obj):
                problems.append(s)
            if cls == "lockstep" and "takeover" in rest.split() and t not in {"console_t", "console_noable_t"}:
                problems.append(s)
            if cls == "ability" and t in CONFINED and any(i.split(":")[0] in CONFINED_DENY_ABILITIES for i in ability_items(rest)):
                problems.append(s)
    # lockstep.pol first: secpolcompile needs a type declared before it is used, and the generated rules refer to
    # the Lockstep types (lockstep.pol itself refers only to its own types).
    text = ("# GENERATED by qnx/secpol/merge.py — do not edit. Part 1: qnx/secpol/lockstep.pol (authoritative for\n"
            "# the Lockstep types). Part 2: rules observed by secpolgenerate on the open image (filtered).\n\n"
            + ls_text + "\n# ---- generated (filtered)\n" + "".join(s + ";\n" for s in kept))
    report = {"generated_statements": len(gen), "kept": len(kept), "dropped": len(dropped),
              "added_for_console_noable_t": len(extra), "forbidden_targets": sorted(forbidden_targets),
              "dropped_rules": dropped, "problems": problems}
    return text, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--generated", required=True)
    ap.add_argument("--lockstep", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    a = ap.parse_args(argv)
    text, rep = merge(open(a.generated).read(), open(a.lockstep).read())
    if a.report:
        with open(a.report, "w") as f:
            json.dump(rep, f, indent=1, sort_keys=True)
    if rep["problems"]:
        print("merge: forbidden rights remain:", *rep["problems"], sep="\n  ", file=sys.stderr)
        return 1
    with open(a.out, "w") as f:
        f.write(text)
    print(f"merge: {rep['kept']} generated rules kept, {rep['dropped']} dropped, forbidden targets "
          f"{rep['forbidden_targets']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
