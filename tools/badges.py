"""README badges generated from evidence — never hand-typed.

Every badge message is read from a committed evidence file, and the badge links to that file:

  QNX fault matrix [QNX]    evidence/summary.json  qnx_fault_matrix_pass / qnx_fault_matrix_total
  QNX mechanisms [QNX]      evidence/summary.json  qnx_features_shown / qnx_features_total
  QNX lane [QNX]            evidence/summary.json  qnx_fault_matrix_arch + evidence/qnx/summary_qnx.json accel
  replay fidelity [HOST]    evidence/summary.json  replay_fidelity
  host fault matrix [HOST]  evidence/summary.json  fault_matrix_pass / fault_matrix_total / unsafe_bus_writes
  tests [HOST]              evidence/ci/test_ledger.jsonl  totals of the last committed entry
  coverage [HOST]           evidence/ci/coverage.json  (items re-derived from coverage_py.json / coverage_c.json);
                            C and Python side by side; Python below PY_BADGE_MIN_PCT is marked "(in-process)"
  QNX timing                "none published": `make verify`'s qnx-scrub check must find no timing in evidence/qnx
  licence                   pyproject.toml [project].license

Each badge is a local flat SVG under docs/badges/ (works offline and in a private repo; no third-party
image service). The README block between `<!-- BADGES:BEGIN -->` and `<!-- BADGES:END -->` is rewritten
by `make readme` (tools/readme_numbers.py calls render()). `make verify` (check_docs) re-renders the block and
every SVG and fails on drift, checks the QNX values against evidence/qnx/summary_qnx.json, and only allows the
"none published" timing badge while the QNX log scrub is clean.

  python -m tools.badges            write docs/badges/*.svg + README block
  python -m tools.badges --check    exit 1 if anything is stale or inconsistent
  python -m tools.badges --print    print the badges as text (used by the Docker demo summary)

Deterministic: no dates, sorted output, fixed float formatting.
"""
from __future__ import annotations

import argparse
import json
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT  # noqa: E402

BEGIN, END = "<!-- BADGES:BEGIN -->", "<!-- BADGES:END -->"
BADGE_DIR = "docs/badges"
GREEN, RED, BLUE, GREY, YELLOW = "#2e7d32", "#c62828", "#1565c0", "#555", "#b58900"
# Python line coverage is in-process only and spans research/tooling scripts that are exercised end to end through
# subprocesses (not traced). It is always shown next to C coverage; below this threshold it is marked "(in-process)"
# so the number is not read as a whole-codebase quality claim.
PY_BADGE_MIN_PCT = 70.0


class BadgeError(Exception):
    pass


def _headline(root: Path) -> dict:
    p = root / "evidence" / "summary.json"
    if not p.exists():
        raise BadgeError("evidence/summary.json missing")
    return {h["id"]: h for h in json.loads(p.read_text()).get("headline", [])}


def _qnx_items(root: Path) -> dict:
    p = root / "evidence" / "qnx" / "summary_qnx.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text())
    return {"_doc": d, **{it["id"]: it for it in d.get("items", [])}}


def _val(idx: dict, hid: str, env: str):
    h = idx.get(hid)
    if h is None:
        raise BadgeError(f"summary.json has no headline id {hid!r}")
    if h.get("env") != env:
        raise BadgeError(f"{hid}: env {h.get('env')!r}, badge expects {env}")
    return h["value"]


def _frac(k, n) -> tuple[str, str]:
    return f"{k}/{n}", GREEN if (isinstance(k, int) and k == n and n > 0) else RED


def _last_ledger(root: Path) -> dict | None:
    p = root / "evidence" / "ci" / "test_ledger.jsonl"
    if not p.exists():
        return None
    lines = [ln for ln in p.read_text().splitlines() if ln.strip()]
    return json.loads(lines[-1]) if lines else None


def _coverage(root: Path) -> dict | None:
    p = root / "evidence" / "ci" / "coverage.json"
    if not p.exists():
        return None
    return {it["id"]: it for it in json.loads(p.read_text()).get("items", [])}


def _licence(root: Path) -> str:
    import tomllib
    return str(tomllib.loads((root / "pyproject.toml").read_text())["project"]["license"])


def collect(root: Path = REPO_ROOT) -> list[dict]:
    """The badge set, in display order. Raises BadgeError if a declared source is missing."""
    idx = _headline(root)
    q = _qnx_items(root)
    out: list[dict] = []

    def add(bid, label, message, color, src):
        out.append({"id": bid, "label": label, "message": message, "color": color, "source": src})

    msg, col = _frac(_val(idx, "qnx_fault_matrix_pass", "QNX"), _val(idx, "qnx_fault_matrix_total", "QNX"))
    add("qnx-faults", "QNX fault matrix [QNX]", f"{msg} runs", col, "evidence/qnx/fault_matrix_qnx.json")
    msg, col = _frac(_val(idx, "qnx_features_shown", "QNX"), _val(idx, "qnx_features_total", "QNX"))
    add("qnx-mechanisms", "QNX mechanisms [QNX]", f"{msg} in target logs", col, "evidence/qnx/feature_evidence.json")
    arch = _val(idx, "qnx_fault_matrix_arch", "QNX")
    accel = str(q.get("_doc", {}).get("accel", "")).upper()
    add("qnx-lane", "QNX 8.0 lane [QNX]", f"{arch} guest" + (f", QEMU {accel}" if accel else ""), BLUE,
        "evidence/qnx/summary_qnx.json")
    rf = str(_val(idx, "replay_fidelity", "HOST"))
    k, _, n = rf.partition("/")
    add("replay", "replay fidelity [HOST]", f"{rf} bit-exact",
        GREEN if k.isdigit() and k == n else RED, "evidence/eval/verdicts.json")
    fp, ft = _val(idx, "fault_matrix_pass", "HOST"), _val(idx, "fault_matrix_total", "HOST")
    uw = _val(idx, "unsafe_bus_writes", "HOST")
    add("host-faults", "host fault matrix [HOST]", f"{fp}/{ft}, {uw} unsafe writes",
        GREEN if fp == ft and uw == 0 else RED, "evidence/faults/fault_matrix.json")
    led = _last_ledger(root)
    if led is not None:
        t = led.get("totals", {})
        parts = [f"{t.get('passed', 0)} passed"]
        parts += [f"{t[x]} {x}" for x in ("failed", "skipped", "error") if t.get(x)]
        add("tests", "tests [HOST]", ", ".join(parts), GREEN if not t.get("failed") and not t.get("error") else RED,
            "evidence/ci/test_ledger.jsonl")
    cov = _coverage(root)
    if cov:
        parts = []
        for cid, name in (("coverage_c_lines_pct", "C"), ("coverage_py_lines_pct", "Python")):
            if cid not in cov:
                continue
            # Python is always shown next to C (hiding it would flatter the badge); below the threshold it is
            # marked as in-process only, which is what it measures
            low = cid == "coverage_py_lines_pct" and float(cov[cid]["value"]) < PY_BADGE_MIN_PCT
            parts.append(f"{name} {cov[cid]['value']:.1f}%" + (" (in-process)" if low else ""))
        if parts:
            add("coverage", "line coverage [HOST]", " · ".join(parts), BLUE, "evidence/ci/coverage.json")
    add("qnx-timing", "QNX timing", "none published", BLUE, "NOTICE-QNX.md")
    add("licence", "licence", _licence(root), GREY, "LICENSE")
    return out


# ------------------------------------------------------------------ SVG (shields.io "flat" look)
_W = {**{c: 7.0 for c in "abcdeghnopqsuvxyz"}, **{c: 4.0 for c in "fjrt"}, **{c: 3.0 for c in "il.,:;'|!"},
      "m": 10.7, "w": 9.0, "k": 6.5, " ": 3.9, "/": 5.0, "[": 4.5, "]": 4.5, "(": 4.5, ")": 4.5, "%": 11.9,
      "-": 4.9, "·": 4.0, "_": 7.0}


def _text_w(s: str) -> float:
    w = 0.0
    for c in s:
        if c in _W:
            w += _W[c]
        elif c.isdigit():
            w += 7.0
        elif c.isupper():
            w += 7.6
        else:
            w += 7.0
    return w


def svg(b: dict) -> str:
    lw = int(round(_text_w(b["label"]))) + 10
    mw = int(round(_text_w(b["message"]))) + 10
    w = lw + mw
    lab, msg = escape(b["label"]), escape(b["message"])
    title = escape(f"{b['label']}: {b['message']} (source: {b['source']})")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" aria-label="{lab}: {msg}">'
        f"<title>{title}</title>"
        '<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        '<stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{mw}" height="20" fill="{b["color"]}"/>'
        f'<rect width="{w}" height="20" fill="url(#s)"/></g>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
        f'<text x="{lw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{lab}</text>'
        f'<text x="{lw / 2:.1f}" y="14">{lab}</text>'
        f'<text x="{lw + mw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{msg}</text>'
        f'<text x="{lw + mw / 2:.1f}" y="14">{msg}</text></g></svg>\n')


def block(badges: list[dict]) -> str:
    lines = [BEGIN, "<!-- generated by tools/badges.py from evidence/ (make readme); do not edit. "
             "Each badge links to the file its value is read from. -->"]
    lines.append(" ".join(f'[![{b["label"]}: {b["message"]}]({BADGE_DIR}/{b["id"]}.svg)]({b["source"]})'
                          for b in badges))
    lines.append(END)
    return "\n".join(lines)


def render(readme: str, root: Path = REPO_ROOT) -> str:
    """Replace the badge block (no-op if the README has no BADGES markers)."""
    if BEGIN not in readme or END not in readme:
        return readme
    pre, rest = readme.split(BEGIN, 1)
    _, post = rest.split(END, 1)
    return pre + block(collect(root)) + post


def write_svgs(root: Path = REPO_ROOT) -> int:
    d = root / BADGE_DIR
    d.mkdir(parents=True, exist_ok=True)
    bs = collect(root)
    keep = {f"{b['id']}.svg" for b in bs}
    n = 0
    for b in bs:
        p = d / f"{b['id']}.svg"
        s = svg(b)
        if not p.exists() or p.read_text() != s:
            p.write_text(s)
            n += 1
    for p in sorted(d.glob("*.svg")):
        if p.name not in keep:
            p.unlink()
            n += 1
    return n


def check(root: Path = REPO_ROOT, timing_clean: bool | None = None) -> list[str]:
    """Errors (empty = badges agree with their sources). timing_clean: result of the QNX log scrub."""
    try:
        bs = collect(root)
    except BadgeError as e:
        return [f"badges: {e}"]
    errs = []
    readme = (root / "README.md").read_text() if (root / "README.md").exists() else ""
    if BEGIN not in readme or END not in readme:
        errs.append("README.md lacks BADGES markers")
    elif render(readme, root) != readme:
        errs.append("README.md badge block is stale (make readme)")
    for b in bs:
        p = root / BADGE_DIR / f"{b['id']}.svg"
        if not p.exists():
            errs.append(f"{p.relative_to(root)} missing (make readme)")
        elif p.read_text() != svg(b):
            errs.append(f"{p.relative_to(root)} text differs from its source {b['source']} (make readme)")
        if not (root / b["source"]).exists():
            errs.append(f"badge {b['id']}: linked source {b['source']} does not exist")
    extra = sorted(x.name for x in (root / BADGE_DIR).glob("*.svg")) if (root / BADGE_DIR).is_dir() else []
    extra = [x for x in extra if x[:-4] not in {b["id"] for b in bs}]
    if extra:
        errs.append(f"{BADGE_DIR}: stale badge files {extra} (make readme)")
    # QNX numbers: summary.json (EVAL) and summary_qnx.json (qnx/ lane tooling) must agree.
    idx, q = _headline(root), _qnx_items(root)
    for hid in ("qnx_fault_matrix_pass", "qnx_fault_matrix_total", "qnx_features_shown", "qnx_features_total"):
        if hid in q and idx.get(hid, {}).get("value") != q[hid].get("value"):
            errs.append(f"{hid}: summary.json {idx.get(hid, {}).get('value')!r} != "
                        f"evidence/qnx/summary_qnx.json {q[hid].get('value')!r}")
    if timing_clean is False:
        errs.append("badge 'QNX timing: none published' contradicts the QNX log scrub (timing found in evidence/qnx)")
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--print", action="store_true", dest="text")
    a = ap.parse_args(argv)
    root = REPO_ROOT
    if a.text:
        for b in collect(root):
            print(f"  {b['label']:26s} {b['message']:34s} <- {b['source']}")
        return 0
    if a.check:
        errs = check(root)
        for e in errs:
            print(f"[badges] {e}")
        print("[badges] " + ("stale/inconsistent" if errs else "up to date"))
        return 1 if errs else 0
    n = write_svgs(root)
    p = root / "README.md"
    cur = p.read_text()
    new = render(cur, root)
    if new != cur:
        p.write_text(new)
    print(f"[badges] {n} svg(s) updated; README block {'written' if new != cur else 'unchanged'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
