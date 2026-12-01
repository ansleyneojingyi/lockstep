"""Per-commit test ledger (append-only JSONL, failures included, no durations).

  python -m tools.test_ledger append   # build/test-results/ledger_entry.json -> evidence/ci/test_ledger.jsonl
  python -m tools.test_ledger show     # print the latest entry's totals
  python -m tools.test_ledger tree     # does this checkout have the latest entry's sources? (exit 1 if not)

An entry is keyed by (commit, source_tree_sha256, scope, sanitizers); re-running on identical
sources replaces the previous entry with that key instead of duplicating it. Older entries
(including failing ones) are never deleted — the ledger is the history judges can audit.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT, source_tree_sha256  # noqa: E402

ENTRY = REPO_ROOT / "build" / "test-results" / "ledger_entry.json"
LEDGER = REPO_ROOT / "evidence" / "ci" / "test_ledger.jsonl"


def key(e: dict) -> tuple:
    return (e.get("commit"), e.get("source_tree_sha256"), e.get("scope"), e.get("sanitizers"))


def load(ledger: Path = LEDGER) -> list[dict]:
    if not ledger.exists():
        return []
    return [json.loads(l) for l in ledger.read_text().splitlines() if l.strip()]


def latest(ledger: Path = LEDGER, scope: str = "all") -> dict | None:
    entries = [e for e in load(ledger) if e.get("scope") == scope and not e.get("sanitizers")]
    return entries[-1] if entries else None


def append(entry_path: Path = ENTRY, ledger: Path = LEDGER) -> int:
    if not entry_path.exists():
        print(f"[ledger] {entry_path} missing — run `make test` first")
        return 2
    e = json.loads(entry_path.read_text())
    entries = [x for x in load(ledger) if key(x) != key(e)]
    entries.append(e)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in entries))
    print(f"[ledger] {len(entries)} entr{'y' if len(entries) == 1 else 'ies'} in {ledger}; latest totals {e.get('totals')}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["append", "show", "tree"])
    a = ap.parse_args(argv)
    if a.cmd == "append":
        return append()
    e = latest()
    if a.cmd == "tree":
        # The ledger names a run by the content of the sources it tested, not only by a commit id: the public repository
        # is a one-commit snapshot whose commit id differs from the working repository's, but its sources hash the same.
        cur = source_tree_sha256()
        want = (e or {}).get("source_tree_sha256")
        ok = cur == want
        print(f"[ledger] this checkout's source tree sha256 {cur[:16]}; latest ledger entry {str(want)[:16]} "
              f"(recorded at working-repo commit {str((e or {}).get('commit'))[:12]}): {'MATCH' if ok else 'DIFFERENT SOURCES'}")
        return 0 if ok else 1
    print(json.dumps({k: e[k] for k in ("commit", "dirty", "totals", "suites")} if e else None, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
