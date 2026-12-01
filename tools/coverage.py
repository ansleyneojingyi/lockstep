"""Line coverage for the host build: Python (pytest-cov / coverage.py) and C (clang --coverage + llvm-cov gcov).

`make coverage` drives it:
  1. builds core/ + runtime/ into build/host-cov with `-O0 -g --coverage`,
  2. runs the C suites (core, runtime) from that build,
  3. runs pytest under pytest-cov with BUILD_DIR=build/host-cov, so the Python suite's subprocess tests
     (rt_core, policy, console_cli, the ctypes library) also count towards C coverage,
  4. `python -m tools.coverage collect` reduces both to small, deterministic reports in build/coverage/:
       py.json  coverage.py JSON report minus line lists and timestamps (per-file + totals)
       c.json   same shape for C: per source file under core/ and runtime/, union of executed lines over every
                .gcda (an object can be linked into several binaries)
  5. with EVIDENCE=1, `python -m tools.coverage evidence` copies them to evidence/ci/coverage_{py,c}.json and writes
     evidence/ci/coverage.json: items declared like summary.json keys (id, label, value, env, source{file,path}),
     re-derived and recomputed by `make verify` (check_coverage).

Scope, stated plainly: Python coverage is in-process only (processes spawned by tests are not traced);
tests/ and third_party/ are excluded. C coverage counts lines in core/*.c, core/*.h, runtime/*.c, runtime/*.h only
(not tests/c, fuzz/). Numbers are [HOST]; nothing here runs on QNX.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT  # noqa: E402

OUT = REPO_ROOT / "build" / "coverage"
C_SCOPE = ("core/", "runtime/")


def llvm_cov() -> list[str]:
    if os.environ.get("LLVM_COV"):
        return [os.environ["LLVM_COV"]]
    for name in ("llvm-cov", *(f"llvm-cov-{v}" for v in range(30, 13, -1))):
        if shutil.which(name):
            return [name]
    if sys.platform == "darwin" and shutil.which("xcrun"):
        return ["xcrun", "llvm-cov"]
    raise SystemExit("ERROR: llvm-cov not found (apt install llvm / Xcode command line tools; or set LLVM_COV)")


def _rel(src: str, cwd: Path) -> str | None:
    """Repo-relative path of a gcov 'Source:' entry if it exists from `cwd` and is in scope."""
    p = Path(src.strip())
    if not p.is_absolute():
        p = cwd / p
    if not p.is_file():
        return None
    try:
        r = p.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return None
    return r if r.startswith(C_SCOPE) else None


def parse_gcov(text: str, cwd: Path, hits: dict, valid: dict) -> None:
    """Merge `llvm-cov gcov -t` output (one or more sources): hits[file] |= executed lines, valid |= executable."""
    src = None
    for line in text.splitlines():
        cnt, _, rest = line.partition(":")
        lno, _, body = rest.partition(":")
        cnt, lno = cnt.strip(), lno.strip()
        if lno == "0":
            if body.startswith("Source:"):
                src = _rel(body[len("Source:"):], cwd)
            continue
        if src is None or cnt == "-" or not lno.isdigit():
            continue
        n = int(lno)
        valid.setdefault(src, set()).add(n)
        if cnt not in ("#####", "=====") and cnt.rstrip("*").isdigit() and int(cnt.rstrip("*")) > 0:
            hits.setdefault(src, set()).add(n)


def collect_c(build_dir: Path) -> dict:
    tool = llvm_cov()
    # Every compiled unit (.gcno) counts, run or not: a unit whose binary never ran (no .gcda) is 0% covered,
    # not left out of the denominator.
    gcnos = sorted(build_dir.resolve().rglob("*.gcno"))
    if not gcnos or not any(build_dir.resolve().rglob("*.gcda")):
        raise SystemExit(f"ERROR: no .gcno/.gcda under {build_dir}: build with --coverage and run the tests first")
    gcdas = [g.with_suffix(".gcda") for g in gcnos]
    hits: dict[str, set] = {}
    valid: dict[str, set] = {}
    # Relative 'Source:' names are relative to the compiling directory (core/ or runtime/; their file names do not
    # overlap), so read each .gcda from both and keep only the sources that exist there.
    for g in gcdas:
        for cwd in (REPO_ROOT / "core", REPO_ROOT / "runtime"):
            r = subprocess.run([*tool, "gcov", "-t", "-o", str(g.parent), str(g)], cwd=cwd,
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise SystemExit(f"ERROR: llvm-cov gcov failed on {g}: {r.stderr.strip()}")
            parse_gcov(r.stdout, cwd, hits, valid)
    files = {}
    for f in sorted(valid):
        k, n = len(hits.get(f, set()) & valid[f]), len(valid[f])
        files[f] = {"summary": {"covered_lines": k, "num_statements": n,
                                "percent_1dp": round(100.0 * k / n, 1) if n else 0.0}}
    k = sum(v["summary"]["covered_lines"] for v in files.values())
    n = sum(v["summary"]["num_statements"] for v in files.values())
    ver = [x.strip() for x in subprocess.run([*tool, "--version"], capture_output=True, text=True).stdout.splitlines()]
    ver = next((x for x in ver if "version" in x.lower()), "?")
    return {"schema": "lockstep/coverage-report/v1", "lang": "C", "env": "HOST",
            "tool": f"clang --coverage + llvm-cov gcov ({ver})",
            "platform": f"{platform.system()}-{platform.machine()}",
            "scope": "lines in core/*.{c,h} and runtime/*.{c,h}; union over every compiled unit, never-run units at 0% (C suites + pytest-driven "
                     "binaries and the ctypes library)",
            "files": files,
            "totals": {"covered_lines": k, "num_statements": n, "percent_1dp": round(100.0 * k / n, 1) if n else 0.0}}


def reduce_py(raw: dict) -> dict:
    files = {}
    for f, d in sorted(raw.get("files", {}).items()):
        s = d["summary"]
        files[f] = {"summary": {"covered_lines": s["covered_lines"], "num_statements": s["num_statements"],
                                "percent_1dp": round(100.0 * s["covered_lines"] / s["num_statements"], 1)
                                if s["num_statements"] else 0.0}}
    t = raw["totals"]
    k, n = t["covered_lines"], t["num_statements"]
    return {"schema": "lockstep/coverage-report/v1", "lang": "Python", "env": "HOST",
            "tool": f"coverage.py {raw.get('meta', {}).get('version', '?')} via pytest-cov",
            "platform": f"{platform.system()}-{platform.machine()}",
            "scope": "in-process line coverage of the repo's Python under `pytest` ([tool.coverage] in pyproject.toml; "
                     "tests/, third_party/, web/ excluded; subprocesses not traced)",
            "files": files,
            "totals": {"covered_lines": k, "num_statements": n, "percent_1dp": round(100.0 * k / n, 1) if n else 0.0}}


def dump(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")


def cmd_collect(a) -> int:
    raw = OUT / "py-raw.json"
    if raw.exists():
        dump(OUT / "py.json", reduce_py(json.loads(raw.read_text())))
    else:
        print(f"[coverage] {raw} missing: Python coverage not collected")
    dump(OUT / "c.json", collect_c(Path(a.build_dir)))
    for lang in ("py", "c"):
        p = OUT / f"{lang}.json"
        if p.exists():
            t = json.loads(p.read_text())["totals"]
            print(f"[coverage] {lang:2s} {t['percent_1dp']:5.1f}%  ({t['covered_lines']}/{t['num_statements']} lines)"
                  f"  -> {p.relative_to(REPO_ROOT)}")
    return 0


def cmd_evidence(_a) -> int:
    ci = REPO_ROOT / "evidence" / "ci"
    items = []
    for lang, cid, name in (("py", "coverage_py_lines_pct", "Python"), ("c", "coverage_c_lines_pct", "C")):
        src = OUT / f"{lang}.json"
        if not src.exists():
            raise SystemExit(f"ERROR: {src} missing — run `make coverage` first")
        dst = ci / f"coverage_{lang}.json"
        shutil.copyfile(src, dst)
        rep = json.loads(dst.read_text())
        items.append({"id": cid, "env": "HOST", "unit": "%",
                      "label": f"[HOST] {name} line coverage under `make coverage` (scope: see the source report)",
                      "value": rep["totals"]["percent_1dp"],
                      "source": {"file": f"evidence/ci/coverage_{lang}.json", "path": "totals.percent_1dp"}})
    dump(ci / "coverage.json", {"schema": "lockstep/coverage/v1", "env": "HOST",
                                "note": "Written by `make coverage EVIDENCE=1` (tools/coverage.py). Each item declares "
                                        "its raw source like evidence/summary.json; `make verify` re-derives it and "
                                        "recomputes the percentage from the line counts. [HOST] only.",
                                "items": items})
    print("[coverage] evidence/ci/coverage.json + coverage_{py,c}.json written (run `make sums readme` next)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--build-dir", default=str(REPO_ROOT / "build" / "host-cov"))
    sub.add_parser("evidence")
    a = ap.parse_args(argv)
    return {"collect": cmd_collect, "evidence": cmd_evidence}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
