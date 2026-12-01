"""`make verify` — independently re-check committed evidence. Needs no QNX, no MuJoCo,
no torch: standard library only, so a judge can run it on any Python >= 3.11.

Checks (each reported PASS / FAIL / SKIP with a reason):
  sums       every evidence dir's SHA256SUMS matches the files (and lists all of them)
  chain      every hash-chained decision log (*.jsonl with prev/h) re-hashes (CONTRACTS §8)
  card-id    every scenario card's id == sha256(canonical JSON without "id") (CONTRACTS §7)
  f32        real.f32 / ghost.f32 sizes are frames x n_bodies x 7 x 4 bytes (CONTRACTS §9)
  wilson     every {k, n, wilson95:[lo,hi]} object re-computes (95% Wilson score interval)
  mcnemar    every {b, c, p_exact} object re-computes (exact two-sided McNemar / binomial)
  summary    every headline number in summary.json carries env HOST|QNX and re-derives from
             its declared raw source (source convention: tools/verify.py derive());
             env QNX <=> source file under evidence/qnx/ (a [HOST] number can never be labelled [QNX])
  coverage   every evidence/ci/coverage.json item (env HOST) re-derives from its declared raw report and equals
             100 * covered_lines / num_statements recomputed from that report (1 dp)
  badges     README badge block + docs/badges/*.svg regenerate byte-identically from evidence (tools/badges.py);
             QNX badge values agree between summary.json and qnx/summary_qnx.json; the "QNX timing: none
             published" badge is a FAIL unless the qnx-scrub rule finds no timing in evidence/qnx
  sourced    every value in the sourced evidence files (schema in SOURCED_SCHEMAS: recgate_summary.json,
             frontier.json, breakeven.json - the pre-registered recoverability gate, the asks-vs-rescues frontier
             and the break-even ask cost) re-derives from its declared source: an object with "source" and
             "value" is compared like a summary headline; an object with "source" and "fields" must equal the
             derived object on each listed field. Env HOST only, never from evidence/qnx/.
  ovs        [QNX] evidence/qnx/open_vs_secure.json re-derives from qnx/open_vs_secure/hostile_actions.jsonl
             (tools/qnx_open_vs_secure.py), each image's lane file names the image that booted, and the
             qnx_open_vs_secure_* counts in qnx/summary_qnx.json match
  qnx-scrub  QNX logs contain no timing keys/values (same rule as tools/licence_guard.sh)
  docs       cross-doc consistency: devpost/rendered/*.md and the README headline block are exactly what
             evidence/summary.json renders to (tools/render_devpost.py, tools/readme_numbers.py), every QNX number
             sits on a [QNX] line and every HOST number on a [HOST] line, no hand-typed result numbers in the judged
             prose, and the site's staged summary (web/public|dist/generated/data/summary.json) equals evidence's.
             SKIP where those files are absent (e.g. the in-browser verifier).

Exit 0 = no FAIL. With --strict, an empty/absent evidence dir or missing summary.json is a FAIL.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import canonical_json, walk_files  # noqa: E402
from tools import sha256sums  # noqa: E402
from tools.qnx_log_check import scan_qnx_logs  # noqa: E402

Z95 = 1.959963984540054
TOL = 1e-6
CHAIN_DOMAIN = b"LSv1\x00"
GENESIS = "00" * 32


@dataclass
class Report:
    results: list[tuple[str, str, str]] = field(default_factory=list)  # (check, status, detail)

    def add(self, check: str, status: str, detail: str) -> None:
        self.results.append((check, status, detail))

    def count(self, status: str) -> int:
        return sum(1 for r in self.results if r[1] == status)


# ------------------------------------------------------------------ chain
def chain_hash(prev_hex: str, line_obj: dict) -> str:
    body = {k: v for k, v in line_obj.items() if k not in ("prev", "h")}
    return hashlib.sha256(CHAIN_DOMAIN + bytes.fromhex(prev_hex) + canonical_json(body)).hexdigest()


def verify_chain(path: Path) -> tuple[bool, str]:
    prev = GENESIS
    n = 0
    expected_seq = None
    with open(path, encoding="utf-8") as f:
        for i, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError as e:
                return False, f"line {i}: invalid JSON ({e})"
            if obj.get("prev") != prev:
                return False, f"line {i}: prev link broken (expected {prev[:12]}…, got {str(obj.get('prev'))[:12]}…)"
            h = chain_hash(prev, obj)
            if obj.get("h") != h:
                return False, f"line {i}: hash mismatch (recomputed {h[:12]}…, stored {str(obj.get('h'))[:12]}…)"
            seq = obj.get("seq")
            if expected_seq is not None and seq != expected_seq:
                return False, f"line {i}: seq {seq} != expected {expected_seq}"
            expected_seq = (seq + 1) if isinstance(seq, int) else None
            prev = h
            n += 1
    if n == 0:
        return False, "empty log"
    return True, f"{n} entries, head {prev[:16]}…"


def is_chain_log(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                if raw.strip():
                    o = json.loads(raw)
                    return isinstance(o, dict) and "prev" in o and "h" in o
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    return False


# ------------------------------------------------------------------ stats
def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    hw = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - hw), min(1.0, c + hw))


def mcnemar_exact(b: int, c: int) -> float:
    m = b + c
    if m == 0:
        return 1.0
    tail = sum(math.comb(m, i) for i in range(0, min(b, c) + 1)) / (2 ** m)
    return min(1.0, 2 * tail)


WILSON_KEYS = ("wilson95", "wilson", "ci95")
MCNEMAR_P_KEYS = ("p_exact", "p", "p_value")


def walk_stats(obj, path: str, rep: Report, src: str) -> None:
    if isinstance(obj, dict):
        if isinstance(obj.get("k"), int) and isinstance(obj.get("n"), int):
            for wk in WILSON_KEYS:
                ci = obj.get(wk)
                if isinstance(ci, list) and len(ci) == 2:
                    lo, hi = wilson(obj["k"], obj["n"])
                    ok = abs(lo - ci[0]) <= TOL and abs(hi - ci[1]) <= TOL
                    rep.add("wilson", "PASS" if ok else "FAIL",
                            f"{src}:{path or '$'} k={obj['k']} n={obj['n']} stored={ci} recomputed=[{lo:.6f}, {hi:.6f}]")
        if isinstance(obj.get("b"), int) and isinstance(obj.get("c"), int):
            for pk in MCNEMAR_P_KEYS:
                if isinstance(obj.get(pk), (int, float)):
                    p = mcnemar_exact(obj["b"], obj["c"])
                    ok = abs(p - obj[pk]) <= TOL
                    rep.add("mcnemar", "PASS" if ok else "FAIL",
                            f"{src}:{path or '$'} b={obj['b']} c={obj['c']} stored={obj[pk]} recomputed={p:.6g}")
                    break
        for k, v in obj.items():
            walk_stats(v, f"{path}.{k}" if path else k, rep, src)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_stats(v, f"{path}[{i}]", rep, src)


# ------------------------------------------------------------------ summary
def json_path_get(doc, path: str):
    """Minimal dotted path: a.b[2].c"""
    cur = doc
    for part in path.replace("]", "").split("."):
        if not part:
            continue
        name, *idxs = part.split("[")
        if name:
            cur = cur[name]
        for ix in idxs:
            cur = cur[int(ix)]
    return cur


def derive(src: dict, root: Path):
    """Re-derive a headline value from raw evidence according to its declared source."""
    f = root / src["file"]
    doc = json.loads(f.read_text())
    if "path" in src:
        return json_path_get(doc, src["path"])
    if "sum" in src:  # sum a numeric field over list items (EVAL-2: QNX fault-matrix totals)
        items = json_path_get(doc, src["list"]) if src.get("list") else doc
        return sum(it[src["sum"]] for it in items)
    if "count_values" in src:  # count values of a dict equal to a constant (EVAL-2: QNX features shown)
        d = json_path_get(doc, src["dict"]) if src.get("dict") else doc
        return sum(1 for v in d.values() if v == src["count_values"])
    if "count_where" in src:  # count list items (at src.get('list','')) whose fields match
        items = json_path_get(doc, src["list"]) if src.get("list") else doc
        cond = src["count_where"]
        return sum(1 for it in items if all(it.get(k) == v for k, v in cond.items()))
    if "len" in src:
        return len(json_path_get(doc, src["len"]) if src["len"] else doc)
    raise ValueError(f"unknown source spec keys: {sorted(src)}")


def run_invariant_k_equals_n(v, raw: Path) -> tuple[bool, str]:
    """'k/n' with k == n > 0, and the raw record reports no first differing tick and no type mismatch."""
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(v))
    if not m:
        return False, f"not of the form k/n: {v!r}"
    k, n = int(m.group(1)), int(m.group(2))
    doc = json.loads(raw.read_text())
    fd, tm = doc.get("first_diff_tick", -1), doc.get("type_mismatch", 0)
    ok = n > 0 and k == n and fd == -1 and tm == 0
    return ok, f"k={k} n={n} first_diff_tick={fd} type_mismatch={tm}"


def values_equal(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def check_summary(ev: Path, root: Path, rep: Report, strict: bool) -> None:
    p = ev / "summary.json"
    if not p.exists():
        rep.add("summary", "FAIL" if strict else "SKIP", f"{p} not present (EVAL produces it via `make evidence`)")
        return
    doc = json.loads(p.read_text())
    heads = doc.get("headline", doc.get("headlines"))
    if not isinstance(heads, list):
        rep.add("summary", "FAIL", f"{p}: no 'headline' list")
        return
    for h in heads:
        hid = h.get("id", "?")
        if h.get("env") not in ("HOST", "QNX"):
            rep.add("summary", "FAIL", f"{hid}: env must be HOST or QNX (got {h.get('env')!r})")
            continue
        src = h.get("source")
        if not isinstance(src, dict) or "file" not in src:
            rep.add("summary", "FAIL", f"{hid}: no raw 'source' declared; number cannot be re-derived")
            continue
        is_qnx_src = str(src["file"]).replace("\\", "/").startswith("evidence/qnx/")
        if (h["env"] == "QNX") != is_qnx_src:
            rep.add("summary", "FAIL", f"{hid}: env {h['env']} but source {src['file']} "
                    f"({'is' if is_qnx_src else 'is not'} under evidence/qnx/): QNX numbers must come from QNX evidence")
            continue
        try:
            v = derive(src, root)
        except Exception as e:  # noqa: BLE001 — report, don't crash
            rep.add("summary", "FAIL", f"{hid}: cannot re-derive from {src}: {e!r}")
            continue
        if src.get("run_dependent") == "k_equals_n":
            # How many ticks a QNX lane run covers depends on the asynchronous emulator, so the claim is
            # the invariant "every compared output identical" (k == n > 0, no first diff, no type mismatch), not the
            # count of one particular run. A re-run of `make qnx-lanes` must still pass `make verify`.
            ok, why = run_invariant_k_equals_n(v, root / src["file"])
            rep.add("summary", "PASS" if ok else "FAIL",
                    f"{hid} [{h['env']}] invariant k == n: re-derived={v!r} ({why}); stored count {h.get('value')!r} "
                    f"is the committed run's")
            continue
        ok = values_equal(v, h.get("value"))
        rep.add("summary", "PASS" if ok else "FAIL",
                f"{hid} [{h['env']}] stored={h.get('value')!r} re-derived={v!r} from {src['file']}")


# ------------------------------------------------------------------ coverage (evidence/ci/coverage.json)
def check_coverage(ev: Path, root: Path, rep: Report) -> None:
    """Every coverage item declares env + raw source like a summary key; re-derive it, and recompute the
    percentage from the raw covered/total line counts (so the stored percent cannot drift from the counts)."""
    p = ev / "ci" / "coverage.json"
    if not p.exists():
        rep.add("coverage", "SKIP", f"{p} not present (make coverage EVIDENCE=1)")
        return
    doc = json.loads(p.read_text())
    for it in doc.get("items", []):
        iid, src = it.get("id", "?"), it.get("source")
        if it.get("env") != "HOST" or not isinstance(src, dict) or "file" not in src:
            rep.add("coverage", "FAIL", f"{iid}: needs env HOST and a raw source file")
            continue
        try:
            v = derive(src, root)
            raw = json.loads((root / src["file"]).read_text())["totals"]
            k, n = raw["covered_lines"], raw["num_statements"]
        except Exception as e:  # noqa: BLE001
            rep.add("coverage", "FAIL", f"{iid}: cannot re-derive from {src}: {e!r}")
            continue
        pct = round(100.0 * k / n, 1) if n else 0.0
        ok = values_equal(v, it.get("value")) and values_equal(pct, it.get("value"))
        rep.add("coverage", "PASS" if ok else "FAIL",
                f"{iid} [HOST] stored={it.get('value')!r} re-derived={v!r} recomputed={pct} ({k}/{n} lines) "
                f"from {src['file']}")


# ------------------------------------------------------------------ sourced evidence files (recgate, frontier, break-even)
SOURCED_SCHEMAS = ("lockstep/recgate-summary/v1", "lockstep/frontier/v1", "lockstep/breakeven/v1")


def _sourced_objects(obj, path=""):
    if isinstance(obj, dict):
        if isinstance(obj.get("source"), dict) and "file" in obj["source"] and ("value" in obj or "fields" in obj):
            yield path, obj
            return
        for k, v in obj.items():
            yield from _sourced_objects(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _sourced_objects(v, f"{path}[{i}]")


def check_sourced(ev: Path, root: Path, rep: Report) -> None:
    found = 0
    for f in sorted(walk_files(ev)):
        if f.suffix != ".json":
            continue
        try:
            doc = json.loads(f.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(doc, dict) or doc.get("schema") not in SOURCED_SCHEMAS:
            continue
        found += 1
        n_ok, errs = 0, []
        for path, o in _sourced_objects(doc):
            src = o["source"]
            if str(src["file"]).replace("\\", "/").startswith("evidence/qnx/") or o.get("env", doc.get("env")) != "HOST":
                errs.append(f"{path}: sourced values must be [HOST] and not from evidence/qnx/")
                continue
            try:
                v = derive(src, root)
            except Exception as e:  # noqa: BLE001
                errs.append(f"{path}: cannot re-derive from {src}: {e!r}")
                continue
            if "fields" in o:
                bad = [k for k in o["fields"] if not isinstance(v, dict) or k not in v or not values_equal(v[k], o.get(k))]
                if bad:
                    errs.append(f"{path}: fields {bad} differ from {src['file']}:{src.get('path')}")
                    continue
            elif not values_equal(v, o["value"]):
                errs.append(f"{path} ({o.get('id', '')}): stored={o['value']!r} re-derived={v!r}")
                continue
            n_ok += 1
        if n_ok == 0 and not errs:
            errs.append("no sourced values")
        for e in errs:
            rep.add("sourced", "FAIL", f"{f}: {e}")
        if not errs:
            rep.add("sourced", "PASS", f"{f}: {n_ok} values re-derive from their declared sources")
    if not found:
        rep.add("sourced", "SKIP", "no sourced evidence files (recgate_summary/frontier/breakeven) yet")


# ------------------------------------------------------------------ docs (cross-doc consistency)
def check_docs(ev: Path, root: Path, rep: Report) -> None:
    if not (root / "devpost").is_dir() or not (root / "README.md").exists():
        rep.add("docs", "SKIP", "no devpost/ or README.md next to the evidence dir (nothing to cross-check)")
        return
    try:
        from tools import readme_numbers, render_devpost
    except ImportError as e:  # the in-browser verifier ships only the evidence tools
        rep.add("docs", "SKIP", f"renderers not available ({e})")
        return
    try:
        errs = render_devpost.check(root)
    except Exception as e:  # noqa: BLE001
        errs = [f"render failed: {e!r}"]
    for e in errs:
        rep.add("docs", "FAIL", e)
    if not errs:
        n = len(list((root / "devpost" / "rendered").glob("*.md")))
        rep.add("docs", "PASS", f"devpost/rendered: {n} texts match evidence/summary.json; [QNX]/[HOST] label rule holds")
    readme = (root / "README.md").read_text()
    try:
        fresh = readme_numbers.render(readme, root)
    except SystemExit as e:
        fresh = None
        rep.add("docs", "FAIL", f"README.md: {e}")
    if fresh is not None:
        rep.add("docs", "PASS" if fresh == readme else "FAIL",
                "README.md headline block " + ("matches evidence/summary.json" if fresh == readme else "is stale (make readme)"))
    outside = readme.split(readme_numbers.BEGIN)[0] + readme.split(readme_numbers.END)[-1]
    try:
        from tools import badges
    except ImportError as e:
        badges = None
        rep.add("badges", "SKIP", f"tools/badges.py not available ({e})")
    if badges is not None:
        if badges.BEGIN in outside and badges.END in outside:  # generated block: checked below, not prose
            outside = outside.split(badges.BEGIN)[0] + outside.split(badges.END)[-1]
        timing_clean = not scan_qnx_logs(ev / "qnx", root) if (ev / "qnx").exists() else None
        berrs = badges.check(root, timing_clean=timing_clean)
        for e in berrs:
            rep.add("badges", "FAIL", e)
        if not berrs:
            rep.add("badges", "PASS", f"{len(badges.collect(root))} README badges match their evidence sources "
                    "(docs/badges/*.svg + README block regenerate byte-identically; QNX values agree with "
                    "summary_qnx.json; timing badge backed by a clean QNX log scrub)")
    hand = render_devpost.hand_typed_numbers(outside, "README.md")
    rep.add("docs", "FAIL" if hand else "PASS", "; ".join(hand) if hand else "README.md: no hand-typed result numbers")
    want = (ev / "summary.json").read_bytes() if (ev / "summary.json").exists() else None
    for site in ("web/public/generated/data/summary.json", "web/dist/generated/data/summary.json"):
        sp = root / site
        if not sp.exists():
            rep.add("docs", "SKIP", f"{site} not built (site data is staged by web/build.sh)")
        elif want is not None:
            ok = sp.read_bytes() == want
            rep.add("docs", "PASS" if ok else "FAIL",
                    f"{site} {'equals' if ok else 'differs from'} evidence/summary.json" + ("" if ok else " (rebuild the site)"))


# ------------------------------------------------------------------ open vs secure (evidence/qnx/open_vs_secure.json)
def check_open_vs_secure(ev: Path, rep: Report) -> None:
    """[QNX] open image vs secure image: re-derive the per-action table from the target log
    (qnx/open_vs_secure/hostile_actions.jsonl) with tools/qnx_open_vs_secure.py's outcome rule, check that each
    image's lane file says that image actually booted, and that summary_qnx.json's counts match the table."""
    p, log = ev / "qnx" / "open_vs_secure.json", ev / "qnx" / "open_vs_secure" / "hostile_actions.jsonl"
    if not p.exists():
        rep.add("ovs", "SKIP", "no evidence/qnx/open_vs_secure.json (make qnx-open-vs-secure, needs the QNX SDP)")
        return
    try:
        from tools.qnx_open_vs_secure import build, LOG
    except ImportError as e:
        rep.add("ovs", "SKIP", f"tools/qnx_open_vs_secure.py not available ({e})")
        return
    try:
        want = build(log.read_text().splitlines(), LOG)
        have = json.loads(p.read_text())
    except Exception as e:  # noqa: BLE001
        rep.add("ovs", "FAIL", f"cannot re-derive {p} from {log}: {e!r}")
        return
    rep.add("ovs", "PASS" if have == want else "FAIL",
            f"{p}: {len(have)} actions " + ("re-derive from" if have == want else "DIFFER from") + f" {log}")
    for img in ("open", "secure"):
        lp = ev / "qnx" / "open_vs_secure" / f"lane_{img}.json"
        booted = (json.loads(lp.read_text()).get("image") or {}).get("booted") if lp.exists() else None
        rep.add("ovs", "PASS" if booted == img else "FAIL", f"{lp}: booted image {booted!r} (want {img!r})")
        if img == "secure" and lp.exists():
            dp = json.loads(lp.read_text()).get("deployed_policy") or {}
            fk = (dp.get("abilities") or {}).get("fork", "")
            ok = dp.get("euid") == "1100" and dp.get("type") == "policy_t" and fk[:2] == "--"
            rep.add("ovs", "PASS" if ok else "FAIL", f"{lp}: deployed policy (rt_core's child) euid {dp.get('euid')!r} "
                    f"type {dp.get('type')!r} fork flags {fk!r} (want 1100, policy_t, fork denied '--..')")
    sq = ev / "qnx" / "summary_qnx.json"
    if sq.exists():
        it = {i["id"]: i.get("value") for i in json.loads(sq.read_text()).get("items", [])}
        exp = {"qnx_open_vs_secure_actions": len(want)}
        for c in ("open", "secure", "open_uid1100", "secure_uid1100"):
            exp[f"qnx_open_vs_secure_denied_{c}"] = sum(1 for r in want if r[c]["outcome"] == "denied")
        bad = {k: (it.get(k), v) for k, v in exp.items() if it.get(k) != v}
        rep.add("ovs", "FAIL" if bad else "PASS",
                f"{sq}: open-vs-secure counts " + (f"stored/derived differ {bad}" if bad else f"match {exp}"))


def check_prereg_locks(ev: Path, root: Path, rep: Report) -> None:
    """What the pre-registration locks can prove from public files: each yaml matches its lock's file hash, and for v2
    the parsed content matches the lock's content hash (so the recorded comment-only amendment changed no rule).
    The locks cannot prove WHEN they were written; that order is our stated process, not something verify can check."""
    for lock_name in ("prereg.lock.json", "prereg_v2.lock.json"):
        lp = ev / "eval" / lock_name
        if not lp.exists():
            rep.add("prereg", "SKIP", f"no {lp}")
            continue
        lk = json.loads(lp.read_text())
        yp = root / lk["file"]
        if not yp.exists():
            rep.add("prereg", "FAIL", f"{lp}: {lk['file']} missing")
            continue
        got = hashlib.sha256(yp.read_bytes()).hexdigest()
        rep.add("prereg", "PASS" if got == lk.get("sha256") else "FAIL",
                f"{lk['file']}: sha256 {got[:12]} {'matches' if got == lk.get('sha256') else '!='} {lp.name}")
        if "content_sha256" in lk:
            try:
                import yaml
                doc = yaml.safe_load(yp.read_text())
            except Exception as e:  # noqa: BLE001 - no PyYAML: report, do not guess
                rep.add("prereg", "SKIP", f"{lk['file']}: cannot parse YAML ({e!r})")
                continue
            c = hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
            n_am = len(lk.get("amendments", []))
            rep.add("prereg", "PASS" if c == lk["content_sha256"] else "FAIL",
                    f"{lk['file']}: parsed-content sha256 {c[:12]} {'matches' if c == lk['content_sha256'] else '!='} "
                    f"the lock ({n_am} comment-only amendment(s) recorded; the pre-amendment file is not published)")


# ------------------------------------------------------------------ main
def run(ev: Path, strict: bool = False) -> Report:
    rep = Report()
    root = ev.resolve().parent
    files = list(walk_files(ev))
    if not files:
        rep.add("evidence", "FAIL" if strict else "SKIP", f"{ev} is empty or absent — nothing to verify yet")
        return rep
    # sums
    for d in sha256sums.dirs_with_files(ev):
        errs = sha256sums.check_dir(d)
        rep.add("sums", "FAIL" if errs else "PASS", "; ".join(errs) if errs else f"{d}")
    # chains
    for f in files:
        if f.suffix == ".jsonl" and is_chain_log(f):
            ok, detail = verify_chain(f)
            rep.add("chain", "PASS" if ok else "FAIL", f"{f}: {detail}")
    # cards
    for f in files:
        if f.name == "card.json" or (f.suffix == ".json" and f.parent.name == "cards"):
            try:
                card = json.loads(f.read_text())
            except json.JSONDecodeError as e:
                rep.add("card-id", "FAIL", f"{f}: invalid JSON {e}")
                continue
            if card.get("schema") != "lockstep/scenario-card/v1":
                continue
            want = "sha256:" + hashlib.sha256(canonical_json({k: v for k, v in card.items() if k != "id"})).hexdigest()
            rep.add("card-id", "PASS" if card.get("id") == want else "FAIL", f"{f}: id {'ok' if card.get('id') == want else f'!= {want}'}")
    # f32 shapes
    bodies_p = ev / "bodies.json"
    n_bodies = None
    if bodies_p.exists():
        b = json.loads(bodies_p.read_text())
        n_bodies = len(b if isinstance(b, list) else b.get("bodies", []))
    for f in files:
        if f.suffix == ".f32":
            size = f.stat().st_size
            if n_bodies is None:
                rep.add("f32", "SKIP", f"{f}: evidence/bodies.json missing, cannot check shape")
            else:
                row = n_bodies * 7 * 4
                ok = row > 0 and size % row == 0
                rep.add("f32", "PASS" if ok else "FAIL", f"{f}: {size} B = {size / row if row else '?'} frames x {n_bodies} bodies x 7 f32")
    # stats
    for f in files:
        if f.suffix == ".json":
            try:
                walk_stats(json.loads(f.read_text()), "", rep, str(f))
            except json.JSONDecodeError:
                rep.add("json", "FAIL", f"{f}: invalid JSON")
    check_summary(ev, root, rep, strict)
    check_coverage(ev, root, rep)
    check_sourced(ev, root, rep)
    check_docs(ev, root, rep)
    check_open_vs_secure(ev, rep)
    check_prereg_locks(ev, root, rep)
    # QNX scrub
    qerrs = scan_qnx_logs(ev / "qnx", root)
    if (ev / "qnx").exists():
        rep.add("qnx-scrub", "FAIL" if qerrs else "PASS", "; ".join(qerrs[:5]) if qerrs else "no timing keys/values")
    else:
        rep.add("qnx-scrub", "SKIP", "no evidence/qnx yet (produced only on a QNX target run)")
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Re-check Lockstep evidence (no QNX needed).")
    ap.add_argument("evidence", nargs="?", default="evidence")
    ap.add_argument("--strict", action="store_true", help="absent evidence/summary is a failure")
    ap.add_argument("-q", "--quiet", action="store_true", help="print only FAIL lines and the total")
    a = ap.parse_args(argv)
    rep = run(Path(a.evidence), a.strict)
    for check, status, detail in rep.results:
        if not a.quiet or status == "FAIL":
            print(f"[verify] {status:4s} {check:9s} {detail}")
    print(f"[verify] total: {rep.count('PASS')} PASS, {rep.count('FAIL')} FAIL, {rep.count('SKIP')} SKIP")
    return 1 if rep.count("FAIL") else 0


if __name__ == "__main__":
    sys.exit(main())
