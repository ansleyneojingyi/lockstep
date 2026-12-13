"""Write / check `SHA256SUMS` files (coreutils `sha256sum` format) for evidence dirs.

One SHA256SUMS per directory that contains files, listing that directory's files
(non-recursive, sorted, SHA256SUMS itself excluded) — so `incidents/<id>/SHA256SUMS`
matches CONTRACTS §9 and `cd <dir> && sha256sum -c SHA256SUMS` works with stock tools.

  python -m tools.sha256sums write evidence
  python -m tools.sha256sums check evidence
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import sha256_file  # noqa: E402

NAME = "SHA256SUMS"
SKIP = {NAME, ".DS_Store", ".gitkeep"}


def dirs_with_files(base: Path) -> list[Path]:
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        if any(f not in SKIP for f in filenames):
            out.append(Path(dirpath))
    return sorted(out, key=lambda p: p.as_posix())


def render(d: Path) -> str:
    lines = [f"{sha256_file(d / f)}  {f}" for f in sorted(os.listdir(d))
             if (d / f).is_file() and f not in SKIP]
    return "\n".join(lines) + "\n"


def write(base: Path) -> int:
    n = 0
    for d in dirs_with_files(base):
        new = render(d)
        p = d / NAME
        if not p.exists() or p.read_text() != new:
            p.write_text(new)
            n += 1
    print(f"[sha256sums] {n} file(s) updated under {base}")
    return 0


def parse(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        h, _, name = line.partition("  ")
        if not name:  # also accept binary-mode marker "hash *name"
            h, _, name = line.partition(" *")
        out[name.strip()] = h.strip().lower()
    return out


def check_dir(d: Path) -> list[str]:
    """Return a list of problems for directory d (empty = OK)."""
    errs = []
    p = d / NAME
    files = sorted(f for f in os.listdir(d) if (d / f).is_file() and f not in SKIP)
    if not p.exists():
        return [f"{d}: missing {NAME} (run `make sums`)"] if files else []
    listed = parse(p)
    for name, h in sorted(listed.items()):
        fp = d / name
        if not fp.is_file():
            errs.append(f"{fp}: listed in {NAME} but missing")
        elif sha256_file(fp) != h:
            errs.append(f"{fp}: sha256 mismatch")
    for f in files:
        if f not in listed:
            errs.append(f"{d / f}: present but not listed in {NAME}")
    return errs


def check(base: Path) -> int:
    errs = []
    for d in dirs_with_files(base):
        errs += check_dir(d)
    for e in errs:
        print(f"[sha256sums] FAIL {e}")
    print(f"[sha256sums] {'OK' if not errs else f'{len(errs)} problem(s)'}")
    return 1 if errs else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["write", "check"])
    ap.add_argument("base", nargs="?", default="evidence")
    a = ap.parse_args(argv)
    base = Path(a.base)
    if not base.exists():
        print(f"[sha256sums] {base} does not exist; nothing to do")
        return 0
    return write(base) if a.mode == "write" else check(base)


if __name__ == "__main__":
    sys.exit(main())
