"""`make test` driver: run C suites (core, runtime) and pytest, keep going after a failure,
and write a per-test ledger entry (failures included, no durations) to
build/test-results/ledger_entry.json. `make ledger` appends it to evidence/ci/test_ledger.jsonl.

C suites may print machine-readable lines `LSTEST <name> PASS|FAIL|SKIP` (a
change-request convention); each becomes a ledger test id `c:<suite>::<name>`.
Exit status: 0 only if every suite ran and passed.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT, git_dirty, git_head, source_tree_sha256  # noqa: E402

OUT_DIR = REPO_ROOT / "build" / "test-results"
LSTEST = re.compile(r"^LSTEST\s+(\S+)\s+(PASS|FAIL|SKIP)\b", re.M)


def has_target(makefile: Path, target: str) -> bool:
    if not makefile.exists():
        return False
    return re.search(rf"^{re.escape(target)}\s*:", makefile.read_text(), re.M) is not None


def run_suite(name: str, cmd: list[str], env: dict, log: Path) -> tuple[int, str]:
    print(f"\n=== [{name}] $ {' '.join(cmd)}", flush=True)
    p = subprocess.Popen(cmd, cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out_lines = []
    assert p.stdout is not None
    for line in p.stdout:
        sys.stdout.write(line)
        out_lines.append(line)
    rc = p.wait()
    text = "".join(out_lines)
    log.write_text(text)
    return rc, text


def tool_version(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()[0].strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["c", "py"], default=None)
    ap.add_argument("--san", default="")
    ap.add_argument("--cc", default=os.environ.get("CC", "clang"))
    ap.add_argument("--build-dir", default=str(REPO_ROOT / "build" / "host"))
    ap.add_argument("--pytest-args", default="")
    a = ap.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("LS_BUILD_DIR", a.build_dir)
    if "address" in a.san:
        env.setdefault("ASAN_OPTIONS", "abort_on_error=1:strict_string_checks=1:detect_stack_use_after_return=1"
                       + (":detect_leaks=1" if sys.platform.startswith("linux") else ""))
    if "undefined" in a.san:
        env.setdefault("UBSAN_OPTIONS", "halt_on_error=1:print_stacktrace=1")
    make_vars = [f"BUILD_DIR={a.build_dir}", f"CC={a.cc}", f"SAN={a.san}"]

    suites: list[dict] = []
    tests: list[dict] = []

    def c_suite(name: str, d: str, target: str):
        mk = REPO_ROOT / d / "Makefile"
        if not mk.exists():
            print(f"\n=== [{name}] ERROR: {d}/Makefile missing (SYS owns {d}/) — suite not run")
            suites.append({"name": name, "status": "missing", "rc": None, "cmd": f"make -C {d} {target}"})
            return
        if not has_target(mk, target):
            print(f"\n=== [{name}] ERROR: {d}/Makefile has no '{target}' target — suite not run")
            suites.append({"name": name, "status": "missing", "rc": None, "cmd": f"make -C {d} {target}"})
            return
        cmd = ["make", "--no-print-directory", "-C", d, target, *make_vars]
        rc, text = run_suite(name, cmd, env, OUT_DIR / f"{name}.log")
        suites.append({"name": name, "status": "passed" if rc == 0 else "failed", "rc": rc, "cmd": " ".join(cmd[:5])})
        for m in LSTEST.finditer(text):
            tests.append({"id": f"c:{name}::{m.group(1)}", "outcome": {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}[m.group(2)]})

    if a.only in (None, "c"):
        c_suite("c-core", "core", "test")
        if (REPO_ROOT / "runtime" / "Makefile").exists() and has_target(REPO_ROOT / "runtime" / "Makefile", "test"):
            c_suite("c-runtime", "runtime", "test")

    if a.only in (None, "py"):
        out = OUT_DIR / "pytest.json"
        if out.exists():
            out.unlink()
        # -P + no repo root in PYTHONPATH: the repo dir `py/` must not shadow pytest's `py`
        # shim; pyproject's `pythonpath = ["."]` adds the root after pytest has started.
        penv = dict(env, LS_LEDGER_OUT=str(out))
        keep = [x for x in os.environ.get("PYTHONPATH", "").split(os.pathsep)
                if x and Path(x).resolve() != REPO_ROOT]
        penv["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "tools" / "pytest_plugins"), *keep])
        cmd = [sys.executable, "-P", "-m", "pytest", "-q", "-p", "ls_ledger_plugin", "-p", "no:cacheprovider",
               *a.pytest_args.split()]
        rc, _ = run_suite("pytest", cmd, penv, OUT_DIR / "pytest.log")
        status = {0: "passed", 5: "no-tests"}.get(rc, "failed")
        suites.append({"name": "pytest", "status": status, "rc": rc, "cmd": "python -m pytest -q"})
        if out.exists():
            tests += json.loads(out.read_text())["tests"]

    totals: dict[str, int] = {}
    for t in tests:
        totals[t["outcome"]] = totals.get(t["outcome"], 0) + 1
    entry = {
        "schema": "lockstep/test-ledger/v1",
        "env": "HOST",
        "commit": git_head(),
        "dirty": git_dirty(),
        "source_tree_sha256": source_tree_sha256(),
        "platform": f"{platform.system()}-{platform.machine()}",
        "python": platform.python_version(),
        "cc": tool_version([a.cc, "--version"]),
        "sanitizers": a.san or None,
        "scope": a.only or "all",
        "suites": suites,
        "totals": dict(sorted(totals.items())),
        "tests": sorted(tests, key=lambda t: t["id"]),
    }
    (OUT_DIR / "ledger_entry.json").write_text(json.dumps(entry, indent=1, sort_keys=True) + "\n")
    ok = all(s["status"] == "passed" for s in suites)
    print("\n=== summary")
    for s in suites:
        print(f"  {s['name']:10s} {s['status']}")
    print(f"  per-test: {entry['totals']}  -> {OUT_DIR / 'ledger_entry.json'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
