"""Licence/honesty scanner used by tools/licence_guard.sh (CONTRACTS §8, §11; plan §9).

Checks
  1. No QNX SDP artefacts among repo files or anywhere under evidence/:
     IFS/disk images, kernel-event traces (.kev), anything under a qnx800/ tree,
     QNX ELF binaries (ldqnx interpreter / QNX ELF note), and SDP-style headers
     (QNX/BlackBerry copyright banner in a .h/.c/.cpp we did not write).
  2. No compiled binaries at all inside evidence/ (ELF / Mach-O / PE).
  3. QNX logs (evidence/qnx/**) contain no timing: JSON/JSONL keys are checked with the
     token rule in tools.common.is_timing_key, and all text is scanned for numeric
     durations like '12 ms', '3.4us', '1e-3 s', 'pidin times'.

Exit 0 = clean, 1 = violations (printed), 2 = usage error. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT, is_timing_key, iter_json_keys, repo_files, walk_files  # noqa: E402

BANNED_SUFFIXES = {".ifs", ".qcow2", ".img", ".kev", ".qvm", ".vmdk", ".bin.qnx"}
BANNED_PATH_PARTS = {"qnx800", ".qnx"}
SDP_BANNER = re.compile(rb"(QNX Software Systems|BlackBerry Limited)", re.I)
OWN_BANNER = re.compile(rb"SPDX-License-Identifier:\s*Apache-2\.0|Lockstep", re.I)
TEXT_TIMING = re.compile(
    r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s?(?:ms|us|µs|ns|msec|usec|nsec|sec|secs|seconds?)(?![A-Za-z])"
    r"|pidin\s+(?:-\w+\s+)*times|\bClockCycles\b|\bclock_gettime\b",
)
# Files we author that legitimately *mention* banned words (docs about the rule itself).
ALLOW_TEXT = {"tools/qnx_log_check.py", "tools/licence_guard.sh", "NOTICE-QNX.md"}


def _is_binary_exec(head: bytes) -> str | None:
    if head.startswith(b"\x7fELF"):
        return "ELF"
    if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf"):
        return "Mach-O"
    if head.startswith(b"MZ"):
        return "PE"
    return None


def scan_artefacts(root: Path, files: list[Path], evidence_files: list[Path]) -> list[str]:
    errs: list[str] = []
    for rel in sorted(set(files) | set(evidence_files), key=lambda p: p.as_posix()):
        s = rel.as_posix()
        p = root / rel
        low = s.lower()
        if any(low.endswith(suf) for suf in BANNED_SUFFIXES):
            errs.append(f"{s}: QNX image/trace artefact type is not allowed in the repo or evidence")
            continue
        if set(rel.parts) & BANNED_PATH_PARTS:
            errs.append(f"{s}: path inside a QNX SDP/licence tree")
            continue
        try:
            with open(p, "rb") as f:
                head = f.read(1 << 16)
        except OSError:
            continue
        kind = _is_binary_exec(head)
        in_evidence = s.startswith("evidence/")
        if kind:
            if b"ldqnx" in head or b"QNX\x00" in head:
                errs.append(f"{s}: QNX {kind} binary (must never be committed)")
            elif in_evidence:
                errs.append(f"{s}: {kind} binary inside evidence/ (evidence must be data, not executables)")
            continue
        if s in ALLOW_TEXT:
            continue
        if low.endswith((".h", ".c", ".cc", ".cpp", ".hpp", ".s", ".S")) and SDP_BANNER.search(head) \
                and not OWN_BANNER.search(head):
            errs.append(f"{s}: looks like a QNX SDP source/header (QNX/BlackBerry banner)")
    return errs


def scan_qnx_logs(qnx_dir: Path, root: Path) -> list[str]:
    errs: list[str] = []
    for p in walk_files(qnx_dir):
        rel = p.relative_to(root).as_posix() if p.is_relative_to(root) else str(p)
        if p.name == "SHA256SUMS":
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            errs.append(f"{rel}: non-text file in QNX evidence (raw traces/binaries are not allowed)")
            continue
        docs = []
        if p.suffix == ".json":
            try:
                docs.append((0, json.loads(text)))
            except json.JSONDecodeError as e:
                errs.append(f"{rel}: invalid JSON ({e})")
        elif p.suffix == ".jsonl":
            for i, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    try:
                        docs.append((i, json.loads(line)))
                    except json.JSONDecodeError as e:
                        errs.append(f"{rel}:{i}: invalid JSON line ({e})")
        for lineno, doc in docs:
            for path, key in iter_json_keys(doc):
                if is_timing_key(key):
                    loc = f"{rel}:{lineno}" if lineno else rel
                    errs.append(f"{loc}: timing key '{path}' (CONTRACTS §8: no wall-clock/timing in QNX logs)")
        for i, line in enumerate(text.splitlines(), 1):
            m = TEXT_TIMING.search(line)
            if m:
                errs.append(f"{rel}:{i}: timing-like value '{m.group(0)}' in QNX log")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument("--evidence", default="evidence")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    ev = root / a.evidence
    files = repo_files(root)
    ev_files = [p.relative_to(root) for p in walk_files(ev)]
    errs = scan_artefacts(root, files, ev_files)
    errs += scan_qnx_logs(ev / "qnx", root)
    print(f"[licence-guard] scanned {len(files)} repo files, {len(ev_files)} evidence files, "
          f"QNX log dir {'present' if (ev / 'qnx').exists() else 'absent'}")
    for e in errs:
        print(f"[licence-guard] FAIL {e}")
    if errs:
        print(f"[licence-guard] {len(errs)} violation(s)")
        return 1
    print("[licence-guard] OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
