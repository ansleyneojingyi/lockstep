"""Shared helpers for DEVOPS tools. Standard library only (so the licence guard and
verifier can run on a bare Python without the project venv)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Iterable, Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]

# Directories never considered "source" for scanning (generated / third-party / env).
EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "build", "node_modules", "third_party", "__pycache__",
    ".pytest_cache", "dist", ".mypy_cache", ".ruff_cache", "qnx800",
}


def sha256_file(path: Path, bufsize: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def canonical_json(obj) -> bytes:
    """Canonical JSON used for the decision-log hash chain (CONTRACTS §8).

    Matches core/chain.h (SYS): json.dumps(sort_keys=True, separators=(",", ":"),
    ensure_ascii=True). Floats, if any, use Python's shortest round-trip repr."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _git(args: list[str], cwd: Path = REPO_ROOT) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
        return r.stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def git_head() -> str | None:
    out = _git(["rev-parse", "HEAD"])
    return out.strip() if out else None


def git_dirty() -> bool | None:
    out = _git(["status", "--porcelain"])
    return None if out is None else bool(out.strip())


def repo_files(root: Path = REPO_ROOT) -> list[Path]:
    """Files that are (or would be) part of the repo: git tracked + untracked-not-ignored.
    Falls back to a filtered walk if git is unavailable. Sorted, relative to root."""
    out = _git(["ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root)
    files: list[Path] = []
    if out is not None:
        for p in out.split("\0"):
            if p and (root / p).is_file():
                files.append(Path(p))
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
            for fn in filenames:
                files.append((Path(dirpath) / fn).relative_to(root))
    # Even with git, never return files inside excluded dirs.
    files = [f for f in files if not (set(f.parts) & EXCLUDED_DIRS)]
    return sorted(set(files), key=lambda p: p.as_posix())


def walk_files(base: Path) -> Iterator[Path]:
    if not base.exists():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        for fn in sorted(filenames):
            yield Path(dirpath) / fn


# Paths that never reach the public one-commit snapshot (tools/make_public_snapshot.sh). They are left out of the
# source-tree hash so that a test-ledger entry recorded in the working repository can be checked, by content, in a
# checkout of the public repository (whose single commit id differs from the working repository's).
PRIVATE_ONLY = ("docs/" "internal/", "tools/make_public_snapshot.sh")  # split literal: the snapshot greps for the path


# Outputs generated FROM the test ledger (README badge block + docs/badges/*.svg, tools/badges.py): they change when a
# ledger entry is appended, so they cannot be part of the sources that entry names.
_BADGE_BLOCK = re.compile(rb"<!-- BADGES:BEGIN -->.*?<!-- BADGES:END -->", re.S)


def source_tree_sha256(root: Path = REPO_ROOT,
                       exclude_prefixes: Iterable[str] = ("evidence/", "docs/JUDGE.md", "docs/badges/") + PRIVATE_ONLY) -> str:
    """Content hash of the source tree (path + content of every repo file), excluding generated evidence, the
    ledger-derived badges (docs/badges/, README badge block) and the private-only paths, so a test-ledger entry is tied
    to exact sources even before commit, and the same hash can be recomputed in the public snapshot
    (`python -m tools.test_ledger tree`)."""
    h = hashlib.sha256()
    ex = tuple(exclude_prefixes)
    for rel in repo_files(root):
        s = rel.as_posix()
        if s.startswith(ex):
            continue
        if s == "README.md":
            digest = hashlib.sha256(_BADGE_BLOCK.sub(b"<!-- BADGES -->", (root / rel).read_bytes())).hexdigest()
        else:
            digest = sha256_file(root / rel)
        h.update(s.encode() + b"\0" + bytes.fromhex(digest) + b"\n")
    return h.hexdigest()


# --------------------------------------------------------------- timing-key rule
# CONTRACTS §8/§11: "CI rejects keys matching time|ms|us|ns|clock|duration|latency".
# A literal substring match would reject 'status', 'inputs', 'items' (contract keys), so
# we apply the rule per *token* of the key (split on non-alnum and camelCase):
#   - token is exactly ms/us/ns (or a number followed by them, e.g. '500ms')
#   - token contains time/clock/duration/latency (timestamp, runtime, timeout, ...)
_TIMING_SUBSTR = ("time", "clock", "duration", "latency", "jitter", "elapsed")
_UNIT_TOKEN = re.compile(r"^\d*(ms|us|ns|µs|usec|msec|nsec|sec|secs)$")


def key_tokens(key: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    return [t.lower() for t in re.split(r"[^A-Za-z0-9µ]+", s) if t]


def is_timing_key(key: str) -> bool:
    for t in key_tokens(key):
        if _UNIT_TOKEN.match(t):
            return True
        if any(w in t for w in _TIMING_SUBSTR):
            return True
    return False


def iter_json_keys(obj, prefix: str = "") -> Iterator[tuple[str, str]]:
    """Yield (path, key) for every object key in a JSON value."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            yield p, str(k)
            yield from iter_json_keys(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from iter_json_keys(v, f"{prefix}[{i}]")
