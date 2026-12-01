"""Host <-> QNX agreement of the policy process (QNX-SEC). No timing anywhere.

On the QNX lane the calibrated-HELP incident runs `policy_io` = runtime/policy_main.c compiled unchanged with every
ls_plat_send() routed through qnx/probe/ls_io_tap.c, which prints the policy's whole message interface as raw bytes
(`IO n type subtype ret errno status req_hex rep_hex`): inputs = OBS replies (the bus-quantised observation rt_core
published on the target, read from the emulator over /dev/ser2), gate replies, the held HELP's resolution;
outputs = OBS after_tick, ACT chunks (10x6 float32 targets), HELP messages. The lane copies that record to
evidence/qnx/<run>/policy_io.log.

This script builds the HOST C build of the same policy_main.c (clang, -ffp-contract=off, core/ SRCS) linked with
qnx/probe/ls_io_replay.c instead of a platform layer, feeds it the recorded inputs in the recorded order and
compares every output message byte for byte (=> same seed, same emulator, same bus quantisation, by construction).
Result -> evidence/qnx/io_agreement.json:

    PYTHONPATH=. .venv/bin/python -m qnx.io_agreement --run x86_64-tcg-secure-v3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "ml/artifacts/v1"
OUT = ROOT / "build/host-replay"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    srcs = re.search(r"^SRCS\s*:=\s*(.+)$", (ROOT / "core/Makefile").read_text(), re.M).group(1).split()
    exe = OUT / "policy_replay"
    ren = ["send", "connect", "weights_map", "confine", "close", "default_run_dir"]
    cmd = [os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off",
           f"-I{ROOT/'core'}", f"-I{ROOT/'runtime'}"]
    objs = []
    for f in [ROOT / "core" / s for s in srcs] + [ROOT / "qnx/probe/ls_io_replay.c"]:
        o = OUT / (f.stem + ".o")
        subprocess.run(cmd + ["-c", str(f), "-o", str(o)], check=True)
        objs.append(o)
    o = OUT / "policy_main_replay.o"
    subprocess.run(cmd + [f"-Dls_plat_{r}=ls_rp_{r}" for r in ren] + ["-c", str(ROOT / "runtime/policy_main.c"), "-o", str(o)],
                   check=True)
    subprocess.run([cmd[0], "-o", str(exe), str(o)] + [str(x) for x in objs], check=True)
    return exe


def qnx_args(lane: dict) -> tuple[list[str], str]:
    """The policy_io command line the lane used, with /proc/boot/<f> mapped to ml/artifacts/v1/<f>."""
    cmd = next(s["cmd"] for s in lane["scenarios"] if s["name"].startswith("start_help_policy") and "policy_io" in s["cmd"]
               and str(lane.get("help_held", {}).get("help_seed")) in s["name"])
    toks = shlex.split(cmd.split(">")[0])
    toks = toks[toks.index("/proc/boot/policy_io") + 1:]
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t == "--run-dir":
            i += 2
            continue
        out.append(str(ART / t[len("/proc/boot/"):]) if t.startswith("/proc/boot/") else t)
        i += 1
    return out, cmd


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="evidence/qnx/<run> holding lane.json + policy_io.log")
    ap.add_argument("--out", default=str(ROOT / "evidence/qnx/io_agreement.json"))
    a = ap.parse_args(argv)
    ev = ROOT / "evidence/qnx" / a.run
    lane = json.loads((ev / "lane.json").read_text())
    log = ev / "policy_io.log"
    args, qcmd = qnx_args(lane)
    exe = build()
    res_path = OUT / "replay_result.json"
    res_path.unlink(missing_ok=True)
    env = dict(os.environ, LS_IO_REPLAY=str(log), LS_IO_REPLAY_OUT=str(res_path))
    p = subprocess.run([str(exe)] + args + ["--run-dir", str(OUT)], env=env, capture_output=True, text=True,
                       timeout=600)
    rep = json.loads(res_path.read_text())
    host_ev = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]
    qnx_ev = [json.loads(l) for l in log.read_text().splitlines() if l.startswith("{")]

    def helps(evs):
        return [{k: e.get(k) for k in ("tick", "seq", "score", "score_w", "threshold", "task_tick", "detector_score", "trigger")}
                for e in evs if e.get("event") == "help"]

    def ready(evs):
        r = next((e for e in evs if e.get("event") == "ready"), {})
        return {k: r.get(k) for k in ("detector", "help", "threshold", "window", "refractory", "te_mode", "te_m",
                                      "range_clip", "members", "deadline_ticks")}
    staged = lane.get("staged_data_sha256", {})
    repo = {f: sha(ART / f) for f in ("policy.lsw", "calib.json", "help_head.lsh")}
    built = lane.get("built_sources_sha256") or []
    if not built and (ROOT / "build/qnx-x86_64/sources.sha256").exists():   # lanes started before build.sh wrote it
        built = [" ".join(l.split()) for l in (ROOT / "build/qnx-x86_64/sources.sha256").read_text().splitlines()
                 if len(l.split()) == 2]
    src_same = bool(built) and all(sha(ROOT / l.split()[1]) == l.split()[0] for l in built)
    n_out = rep["act"] + rep["help"] + rep["obs"]
    n_eq = rep["act_bitwise_equal"] + rep["help_bitwise_equal"] + rep["obs_req_equal"]
    out = {
        "schema": "lockstep/qnx-io-agreement/v1", "label": "[QNX] vs [HOST]",
        "what": "policy_main.c on QNX 8.0 x86_64 (QEMU TCG, secure image) vs the host C build (clang, -ffp-contract=off) "
                "fed the identical recorded inputs; every output message compared byte for byte. No timing.",
        "qnx_run": f"evidence/qnx/{a.run}", "qnx_cmd": qcmd, "host_args": [str(Path(x).relative_to(ROOT)) if x.startswith(str(ROOT)) else x for x in args],
        "host_platform": sys.platform, "help_seed": lane.get("help_held", {}).get("help_seed"),
        "help_trigger": lane.get("help_held", {}).get("help_trigger"),
        "artefacts_sha256": {"repo": repo, "qnx_image_stage": staged,
                             "identical": bool(staged) and all(staged.get(k) == v for k, v in repo.items())},
        "sources_sha256": {"qnx_build": built, "identical_to_host_replay_sources": src_same},
        "io_log_sha256": sha(log),
        "records_replayed": rep["records"], "type_mismatch": rep["type_mismatch"], "first_mismatch": rep["first_mismatch"],
        "ticks": {"first_act_tick": rep["first_tick"], "last_act_tick": rep["last_tick"]},
        "act": {"n": rep["act"], "bitwise_equal": rep["act_bitwise_equal"], "max_abs_diff_rad": rep["act_max_abs_diff"]},
        "help": {"n": rep["help"], "bitwise_equal": rep["help_bitwise_equal"],
                 "qnx_events": helps(qnx_ev), "host_events": helps(host_ev), "events_equal": helps(qnx_ev) == helps(host_ev)},
        "obs_requests": {"n": rep["obs"], "equal": rep["obs_req_equal"]},
        "ready": {"qnx": ready(qnx_ev), "host": ready(host_ev)},
        "agreement": f"{n_eq}/{n_out}",
        "per_tick_outputs_agree": f"{rep['act_bitwise_equal'] + rep['help_bitwise_equal']}/{rep['act'] + rep['help']}",
        "first_diff_tick": rep["first_diff_tick"],
        "host_exit": p.returncode,
    }
    Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: out[k] for k in ("agreement", "per_tick_outputs_agree", "act", "type_mismatch")}, indent=1,
                     default=str)[:1500])
    ok = rep["type_mismatch"] == 0 and n_eq == n_out and n_out > 0 and out["help"]["events_equal"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
