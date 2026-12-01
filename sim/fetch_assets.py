"""Fetch the MuJoCo Menagerie SO-101 model (Apache-2.0) into third_party/menagerie.

Pinned to a specific Menagerie commit so the plant is reproducible. Uses a sparse,
blob-filtered git clone so only `robotstudio_so101/` is downloaded.

Usage:  PYTHONPATH=. .venv/bin/python -m sim.fetch_assets [--force]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

MENAGERIE_URL = "https://github.com/google-deepmind/mujoco_menagerie.git"
# Pinned commit (HEAD of main on 2026-12-01 when this was written).
MENAGERIE_COMMIT = "79a68d43c43bf2a2b281495be4c0fe7759506db2"
SUBDIR = "robotstudio_so101"

REPO_ROOT = Path(__file__).resolve().parents[1]
DEST = REPO_ROOT / "third_party" / "menagerie"
MODEL_DIR = DEST / SUBDIR


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def assets_present() -> bool:
    return (MODEL_DIR / "so101.xml").exists() and (MODEL_DIR / "assets").is_dir()


def fetch(force: bool = False) -> Path:
    if assets_present() and not force:
        try:
            head = _run(["git", "rev-parse", "HEAD"], cwd=DEST)
        except Exception:
            head = "?"
        if head == MENAGERIE_COMMIT:
            print(f"[fetch_assets] already present at {MODEL_DIR} (commit {head})")
            return MODEL_DIR
        print(f"[fetch_assets] present but commit {head} != pinned; refetching")
    if DEST.exists():
        shutil.rmtree(DEST)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    _run(["git", "clone", "--filter=blob:none", "--no-checkout", MENAGERIE_URL, str(DEST)])
    _run(["git", "sparse-checkout", "init", "--cone"], cwd=DEST)
    _run(["git", "sparse-checkout", "set", SUBDIR], cwd=DEST)
    _run(["git", "checkout", MENAGERIE_COMMIT], cwd=DEST)
    head = _run(["git", "rev-parse", "HEAD"], cwd=DEST)
    assert head == MENAGERIE_COMMIT, head
    assert assets_present(), "so101.xml / assets missing after checkout"
    print(f"[fetch_assets] fetched {SUBDIR} @ {head} -> {MODEL_DIR}")
    return MODEL_DIR


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    fetch(force=a.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
