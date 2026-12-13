"""Generate docs/JUDGE.md — the judge-facing index — from committed inputs only:

  (a) `QNX-EVIDENCE:Fnn` tags grepped from source (file:line) and `REQ-...` tags in tests,
  (b) evidence/ (summary.json headline numbers, file inventory + sha256, QNX runs),
  (c) docs/requirements.yaml (criteria, QNX features, requirements -> tests),
  (d) evidence/ci/test_ledger.jsonl (latest full HOST test run, failures included).

Output is deterministic: no dates, no absolute paths, everything sorted. `--check` exits 1 if
docs/JUDGE.md differs from what would be generated (used in CI with git diff --exit-code).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT, repo_files, sha256_file, walk_files  # noqa: E402
from tools import render_devpost, test_ledger  # noqa: E402

TAG_RE = re.compile(r"QNX-EVIDENCE:(F\d{2})\b[\s:\-–—]*(.*)")
REQ_RE = re.compile(r"\b(REQ-[A-Z0-9]+-\d{3})\b")
PY_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(")
PY_CLASS = re.compile(r"^class\s+(Test\w*)")
C_TEST_DEF = re.compile(r"^\s*(?:(?:static\s+)?(?:void|int|bool)\s+(test_\w+)\s*\(|TEST\(\s*(test_\w+)\s*\))")
SRC_EXT = {".c", ".h", ".py", ".sh", ".mk", ".pol", ".build", ".yaml", ".yml", ".ts", ".js", ".txt", ""}
SELF_EXCLUDE = {"tools/judge_md.py", "docs/requirements.yaml"}


def rel(p: Path, root: Path) -> str:
    return p.relative_to(root).as_posix()


def scan_sources(root: Path) -> tuple[dict[str, list[tuple[str, int, str]]], dict[str, set[str]]]:
    """Return (feature -> [(file, line, text)], req -> {test ids}).

    REQ tags in tests: a tag on a test's def line or inside its (indented) body belongs to
    that test; a tag in a comment above a test belongs to the next test defined."""
    feats: dict[str, list[tuple[str, int, str]]] = {}
    reqs: dict[str, set[str]] = {}
    for rp in repo_files(root):
        s = rp.as_posix()
        if s in SELF_EXCLUDE or s.startswith(("docs/", "evidence/")) or rp.suffix == ".md":
            continue
        if rp.suffix not in SRC_EXT and rp.name not in ("Makefile", "buildfile"):
            continue
        try:
            lines = (root / rp).read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        is_test = s.startswith("tests/") and rp.suffix in (".py", ".c", ".h")
        cur_test: str | None = None
        cur_class: str | None = None
        pending: list[str] = []
        for i, line in enumerate(lines, 1):
            m = TAG_RE.search(line)
            if m:
                txt = re.sub(r"\s*(\*/|-->|#)\s*$", "", m.group(2)).strip()
                feats.setdefault(m.group(1), []).append((s, i, txt))
            if not is_test:
                continue
            indented = line[:1].isspace()
            stripped = line.strip()
            if rp.suffix == ".py":
                cm = PY_CLASS.match(line)
                dm = PY_TEST_DEF.match(line)
                if cm:
                    cur_class, cur_test = cm.group(1), None
                elif dm:
                    cur_test = f"{s}::{cur_class}::{dm.group(1)}" if (indented and cur_class) else f"{s}::{dm.group(1)}"
                elif stripped and not indented and not stripped.startswith(("@", "#")):
                    cur_test, cur_class = None, None
            else:
                dm = C_TEST_DEF.match(line)
                if dm:
                    cur_test = f"c:*::{dm.group(1) or dm.group(2)}"
                elif line.startswith("}"):
                    cur_test = None
            if dm and pending:
                for r in pending:
                    reqs.setdefault(r, set()).add(cur_test)  # type: ignore[arg-type]
                pending = []
            for r in REQ_RE.findall(line):
                if cur_test and (dm or indented):
                    reqs.setdefault(r, set()).add(cur_test)
                else:
                    pending.append(r)
    for v in feats.values():
        v.sort()
    return feats, reqs


def ledger_outcomes(entry: dict | None) -> dict[str, str]:
    if not entry:
        return {}
    return {t["id"]: t["outcome"] for t in entry.get("tests", [])}


def resolve(test_id: str, outcomes: dict[str, str]) -> str | None:
    if test_id.startswith("c:*::"):
        name = test_id[5:]
        hits = [o for k, o in outcomes.items() if k.startswith("c:") and k.endswith("::" + name)]
        if not hits:
            return None
        return "failed" if any(h in ("failed", "error") for h in hits) else hits[0]
    if test_id in outcomes:
        return outcomes[test_id]
    # parametrized tests: path::name[param]
    hits = [o for k, o in outcomes.items() if k.startswith(test_id + "[")]
    if hits:
        return "failed" if any(h in ("failed", "error") for h in hits) else "passed" if all(h == "passed" for h in hits) else hits[0]
    return None


def link(f: str, line: int | None = None) -> str:
    target = f"../{f}" + (f"#L{line}" if line else "")
    label = f + (f":{line}" if line else "")
    return f"[`{label}`]({target})"


def disp(v) -> str:
    """Display a headline value: floats to 3 significant decimals (tiny p-values in scientific notation); the exact
    value stays in evidence/summary.json and is what `make verify` re-derives."""
    if isinstance(v, float) and not isinstance(v, bool):
        if v != 0 and abs(v) < 1e-3:
            return f"{v:.2e}"
        return f"{round(v, 3):g}"
    return str(v)


def esc(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def build(root: Path = REPO_ROOT) -> str:
    spec = yaml.safe_load((root / "docs" / "requirements.yaml").read_text())
    criteria = spec["criteria"]
    features = spec["features"]
    requirements = spec["requirements"]
    feats, tagged = scan_sources(root)
    ledger_path = root / "evidence" / "ci" / "test_ledger.jsonl"
    entry = test_ledger.latest(ledger_path)
    outcomes = ledger_outcomes(entry)
    ev = root / "evidence"
    qnx_files = sorted(rel(p, root) for p in walk_files(ev / "qnx"))

    # requirement status
    rows = []
    for r in requirements:
        tests = sorted(set(r.get("tests", [])) | tagged.get(r["id"], set()))
        res = {t: resolve(t, outcomes) for t in tests}
        if not tests:
            host = "NO TEST"
        elif any(v in ("failed", "error", "xpassed") for v in res.values()):
            host = "FAILING [HOST]"
        elif all(v is None for v in res.values()):
            host = "NOT RUN"
        elif all(v == "passed" for v in res.values()):
            host = "PROVEN [HOST]"
        else:
            host = "PARTIAL [HOST]"
        qhits = sorted({f for g in r.get("qnx_evidence", []) for f in qnx_files if fnmatch.fnmatch(f, g)})
        rows.append((r, tests, res, host, qhits))

    out: list[str] = []
    w = out.append
    w("<!-- GENERATED by tools/judge_md.py from docs/requirements.yaml, source tags, evidence/ and the test ledger. Do not edit by hand; run `make judge`. -->")
    w("# Lockstep — JUDGE.md")
    w("")
    w("**Others gate what the AI does; Lockstep grades what it asks.** Every request for help is checked against a ghost "
      "fork of the simulated world and becomes a regression card the next model must pass, on QNX 8.0.")
    w("")
    w("Every claim below points at a file:line or a committed evidence file. Statuses are computed, not typed:")
    w("**PROVEN [HOST]** = all linked tests passed in the latest full host test run recorded in "
      "[`evidence/ci/test_ledger.jsonl`](../evidence/ci/test_ledger.jsonl); **SHOWN [QNX]** = scrubbed QNX target logs "
      "matching the requirement are committed under `evidence/qnx/`. Anything else is listed as not proven.")
    w("")
    w("> Simulation only. No QNX timing/performance numbers are published (QNX licence + CONTRACTS §11). "
      "Every figure is labelled [HOST] or [QNX]. Lockstep makes no safety, certification or compliance claim.")
    w("")

    # 2-minute path
    w("## 2-minute path")
    w("")
    w("1. Read **The result in brief** below, then the full headline table (each number re-derivable from a raw evidence file).")
    w("2. `make docker-demo` — one command, only Docker needed: builds the host-only image and runs the demo, the tests, "
      "`make verify` and the licence guard inside it. Or natively: `make setup && make verify` — re-checks hash chains, "
      "SHA256SUMS and statistics from raw files (no QNX needed).")
    w("3. `make test` — C unit tests + pytest; `make demo-host` — the real multi-process stack over sockets on your machine.")
    w("4. `make live` (or `make docker-live`), then the site's **Live run** page: a fresh episode, its ghost forks and the "
      "verdict, computed while you watch. On the platform the evidence was recorded on (macOS/arm64), a committed held-out seed comes back "
      "bit-identical to its incident files. Elsewhere, float drift between library builds can change this contact-rich episode, "
      "and the page names both platforms. With a QNX SDP 8.0 image built, "
      "the same page boots it in QEMU and runs a held HELP, a policy kill, the security policy and a servo fault live on the QNX kernel.")
    w("5. Skim the **Criterion → evidence** table; click any `file:line` to see the mechanism in code.")
    w("6. QNX target lane: `make qnx-lanes` (= `bash qnx/lanes.sh`; QNX 8.0 x86_64 guest under QEMU TCG — every committed QNX log comes from it; "
      "aarch64 is cross-built only). Needs your own QNX SDP 8.0 licence; see [`docs/SETUP_QNX.md`](SETUP_QNX.md) and [`docs/QNX_BUILD.md`](QNX_BUILD.md).")
    w("")

    sp = ev / "summary.json"
    # the honest story (same lines as README.md and the Devpost text; tools/render_devpost.py STORY)
    if sp.exists():
        story = render_devpost.story_lines(render_devpost.load_summary(root))
        if story:
            w("## The result in brief")
            w("")
            w("Generated from `evidence/summary.json`, `evidence/recgate_summary.json` and `evidence/qnx/summary_qnx.json` (the same lines appear in README.md and the Devpost text; "
              "`make verify` checks they agree).")
            w("")
            for line in story:
                w(f"- {line}")
            w("")
    try:
        ovs = render_devpost.open_vs_secure_table(root)
    except render_devpost.RenderError:
        ovs = None
    if ovs:
        w("## Open image vs secure image [QNX]")
        w("")
        w("The same hostile process (`policy_t`) on two QNX 8.0 images built from the same code: without our secpol policy "
          "(open) and with it (secure); uid 1100 is the identity rt-core gives the policy it spawns. Outcomes and errno "
          "names only, generated from [`evidence/qnx/open_vs_secure.json`](../evidence/qnx/open_vs_secure.json) "
          "(`make verify` check `ovs` re-derives it from the raw lines).")
        w("")
        w(ovs)
        w("")
    w("## Honest limits")
    w("")
    w("- The pre-registered recoverability gate ([`evalx/preregistration_v2.yaml`](../evalx/preregistration_v2.yaml)) wins "
      "per ask but fails its 15% rescue guard at the primary setting: not a win; the shipped detector is unchanged "
      "([`evidence/recgate_summary.json`](../evidence/recgate_summary.json)) [HOST].")
    w("- secpol on QNX 8.0 cannot deny `fork` to a process that rt-core did not spawn, nor stop a uid-0 process from "
      "signalling rt-core (both rows are in the table above). The policy rt-core spawns runs as uid 1100 with fork "
      "denied (`make verify` check `ovs`) [QNX].")
    w("- The Linux host shim's Landlock layer (`runtime/plat_posix.c`) has not been tested on a kernel with Landlock "
      "enabled; only its seccomp layer has run (Docker Desktop's kernel has no Landlock) [HOST].")
    w("- Every QNX result is from the x86_64 guest under QEMU TCG; no aarch64 or hardware lane; no QNX timing published.")
    w("")

    # headline
    w("## Headline numbers")
    w("")
    if sp.exists():
        doc = json.loads(sp.read_text())
        heads = doc.get("headline", doc.get("headlines", []))
        w("| # | Metric | Value | Env | Raw source |")
        w("|---|---|---|---|---|")
        for i, h in enumerate(heads, 1):
            src = h.get("source", {}) if isinstance(h.get("source"), dict) else {}
            w(f"| {i} | {esc(h.get('label', h.get('id', '?')))} | {esc(disp(h.get('value')))}{(' ' + esc(h['unit'])) if h.get('unit') else ''} "
              f"| [{esc(h.get('env', '?'))}] | {link(src['file']) if src.get('file') else 'NOT DECLARED'} |")
    else:
        w("_No `evidence/summary.json` yet — numbers appear only after `make evidence` produces them from a run._")
    w("")

    # criterion table
    w("## Criterion → evidence")
    w("")
    w("| Criterion | QNX features (code locations) | Requirements (status) |")
    w("|---|---|---|")
    for c in criteria:
        fl = []
        for f in features:
            if c["id"] in f.get("criteria", []):
                locs = feats.get(f["id"], [])
                fl.append(f"**{f['id']}** " + (", ".join(link(a, b) for a, b, _ in locs) if locs else "_no tag yet_"))
        rl = [f"{r['id']} ({host}{', SHOWN [QNX]' if q else ''})" for r, _, _, host, q in rows if c["id"] in r.get("criteria", [])]
        w(f"| **{c['id']}** {esc(c['name'])} | {'<br>'.join(fl) or '—'} | {'<br>'.join(rl) or '—'} |")
    w("")

    # feature table
    w("## QNX feature table")
    w("")
    w("Tag convention: a comment `QNX-EVIDENCE:Fnn <what>` on the implementing line.")
    w("")
    # On-target record per feature: evidence/qnx/feature_evidence.json (written by qnx/feature_evidence.py from
    # the scrubbed secure-image lane; status computed there from the lane files, never typed by hand).
    fe_path = ev / "qnx" / "feature_evidence.json"
    fe = {}
    if fe_path.exists():
        try:
            fe = json.loads(fe_path.read_text()).get("features", {})
        except (OSError, ValueError):
            fe = {}

    def on_target(fid: str) -> str:
        r = fe.get(fid)
        if not r:
            return "_no on-target record_"
        failed = [k for k, v in r.get("checks", {}).items() if v is not True]
        files = ", ".join(link(x) for x in r.get("evidence", [])[:2])
        return f"**{r['status']}** ({files})" + (f"; not shown: {esc(', '.join(failed))}" if failed else "")

    w("| ID | Feature | Implemented at | Note in code | On target |")
    w("|---|---|---|---|---|")
    for f in features:
        locs = feats.get(f["id"], [])
        if locs:
            for j, (a, b, t) in enumerate(locs):
                w(f"| {f['id'] if j == 0 else ''} | {esc(f['title']) if j == 0 else ''} | {link(a, b)} | {esc(t)} | "
                  f"{on_target(f['id']) if j == 0 else ''} |")
        else:
            w(f"| {f['id']} | {esc(f['title'])} | **NOT FOUND** (no tag in source) | | {on_target(f['id'])} |")
    unknown = sorted(set(feats) - {f["id"] for f in features})
    for u in unknown:
        for a, b, t in feats[u]:
            w(f"| {u} | _(tag not declared in requirements.yaml)_ | {link(a, b)} | {esc(t)} | |")
    w("")

    # traceability
    w("## Requirements traceability")
    w("")
    if entry:
        w(f"Test ledger: latest full run on `{esc(entry.get('platform'))}` over source tree sha256 "
          f"`{entry.get('source_tree_sha256', '')[:16]}` (a content hash of every source file except `evidence/`, this file, the generated badges "
          f"and the team's internal notes; `python -m tools.test_ledger tree` recomputes it for your checkout and says "
          f"whether it matches), recorded at commit `{(entry.get('commit') or 'uncommitted')[:12]}` of the working repository"
          f"{' (dirty tree)' if entry.get('dirty') else ''}. The public repository is a one-commit snapshot of the tagged "
          f"release, so that commit id is not in its history; the source tree hash is what ties the run to the code. "
          f"Totals {', '.join(f'{k}={v}' for k, v in sorted(entry.get('totals', {}).items())) or 'none'}; "
          f"suites {', '.join(f"{x['name']}={x['status']}" for x in entry.get('suites', [])) or 'none'}.")
    else:
        w("Test ledger: **no recorded test run yet** (`make test && make ledger`). Every requirement below is therefore NOT RUN or NO TEST.")
    w("")
    w("| Requirement | Text | Source | Tests (latest outcome) | HOST | QNX |")
    w("|---|---|---|---|---|---|")
    for r, tests, res, host, q in rows:
        tl = "<br>".join(f"`{esc(t)}` {res[t] or 'not in ledger'}" for t in tests) or "—"
        ql = "SHOWN: " + ", ".join(link(x) for x in q) if q else ("not shown" if r.get("qnx_evidence") else "n/a")
        w(f"| {r['id']} | {esc(r['text'])} | {esc(r.get('source', ''))} | {tl} | {host} | {ql} |")
    w("")

    # ledger
    w("## Proven / not-proven ledger")
    w("")
    groups: dict[str, list[str]] = {}
    for r, _, _, host, q in rows:
        groups.setdefault(host, []).append(r["id"])
    for k in ("PROVEN [HOST]", "PARTIAL [HOST]", "FAILING [HOST]", "NOT RUN", "NO TEST"):
        ids = groups.get(k, [])
        w(f"- **{k}** ({len(ids)}): {', '.join(ids) if ids else '—'}")
    shown = [r["id"] for r, _, _, _, q in rows if q]
    w(f"- **SHOWN [QNX]** ({len(shown)}): {', '.join(shown) if shown else '— (no scrubbed QNX target logs committed yet)'}")
    missing_f = [f["id"] for f in features if f["id"] not in feats]
    w(f"- **QNX features without a code tag** ({len(missing_f)}): {', '.join(missing_f) if missing_f else '—'}")
    w("")

    # evidence inventory
    w("## Evidence inventory")
    w("")
    files = [p for p in walk_files(ev) if p.name not in (".gitkeep", ".DS_Store")]
    if files:
        w("| File | sha256 (first 16) |")
        w("|---|---|")
        for p in files:
            w(f"| {link(rel(p, root))} | `{sha256_file(p)[:16]}` |")
    else:
        w("_evidence/ is empty._")
    w("")

    # licence
    w("## Licence note")
    w("")
    w("Lockstep source is Apache-2.0 ([`LICENSE`](../LICENSE)). QNX® is a trademark of BlackBerry Limited. "
      "No QNX SDP files, headers, binaries or images are in this repository; building the QNX lane requires each user's "
      "own QNX licence (see [`NOTICE-QNX.md`](../NOTICE-QNX.md)). `tools/licence_guard.sh` enforces this in CI and rejects "
      "timing fields in QNX logs.")
    w("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="exit 1 if docs/JUDGE.md is stale")
    ap.add_argument("--out", default=str(REPO_ROOT / "docs" / "JUDGE.md"))
    a = ap.parse_args(argv)
    text = build()
    out = Path(a.out)
    if a.check:
        cur = out.read_text() if out.exists() else ""
        if cur != text:
            print(f"[judge] {out} is stale — run `make judge` and commit it")
            return 1
        print(f"[judge] {out} up to date")
        return 0
    out.write_text(text)
    print(f"[judge] wrote {out} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
