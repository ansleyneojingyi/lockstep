"""`make lock-check`: fail if requirements*.lock no longer match pyproject.toml.

Re-resolves with the exact command recorded in each lock's header and compares the pinned
`name==version` lines. Note: re-resolution consults the package index, so a newly released
version of an unpinned transitive dependency also shows up as drift — that is intended
(it tells you `make lock` would change the environment)."""
from __future__ import annotations

import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT  # noqa: E402

LOCKS = ["requirements.lock", "requirements-linux-cpu.lock"]
PIN = re.compile(r"^([A-Za-z0-9_.\-]+==\S+)")


def pins(text: str) -> list[str]:
    return sorted(m.group(1).lower() for l in text.splitlines() if (m := PIN.match(l)))


def main() -> int:
    bad = 0
    for name in LOCKS:
        p = REPO_ROOT / name
        if not p.exists():
            print(f"[lock-check] {name} missing — run `make lock`")
            bad += 1
            continue
        head = p.read_text().splitlines()[:3]
        cmdline = next((l.lstrip("# ").strip() for l in head if "uv pip compile" in l), None)
        if not cmdline:
            print(f"[lock-check] {name}: no generating command in header")
            bad += 1
            continue
        argv = shlex.split(cmdline)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / name
            i = argv.index("-o")
            argv[i + 1] = str(out)
            r = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"[lock-check] {name}: resolution failed:\n{r.stderr}")
                bad += 1
                continue
            old, new = set(pins(p.read_text())), set(pins(out.read_text()))
        if old != new:
            print(f"[lock-check] {name} is stale:")
            for x in sorted(old - new):
                print(f"    - {x}")
            for x in sorted(new - old):
                print(f"    + {x}")
            bad += 1
        else:
            print(f"[lock-check] {name} OK ({len(old)} pins)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
