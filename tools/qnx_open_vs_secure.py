"""Open image vs secure image: per-action outcome table (QNX target, [QNX]); see docs/CONTRACTS.md and docs/QNX_BUILD.md.

Input : evidence/qnx/open_vs_secure/hostile_actions.jsonl, written by `qnx/target_lane.py --profile hostile` once on
        the open image (mkqnximage --secpol=open) and once on the secure image (--secpol=secure). One line per
        (image, action): {"image", "action", "cmd", "rc", "out": <the probe's / console_cli's JSON line>, ...}.
Output: evidence/qnx/open_vs_secure.json, a list of
        {"action", "open": {"outcome", "errno"}, "secure": {"outcome", "errno"}, "source_log"}.

Outcome rule (the only interpretation applied; tools/verify.py re-derives the JSON with this same function):
  out.ok is true  -> "allowed", errno "OK"
  out.ok is false -> "denied",  errno = out.errno (ls_probe) | out.reason (rt_core's reply, e.g. NOT_PERMITTED) |
                     the errno name for out.error (console_cli's strerror text)
  no JSON line    -> "error",   errno "NO_OUTPUT"
Outcome and status only: nothing time-related is read or written. Standard library only.

    python -m tools.qnx_open_vs_secure            # write evidence/qnx/open_vs_secure.json
    python -m tools.qnx_open_vs_secure --check    # exit 1 if the committed JSON differs from the log
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = "evidence/qnx/open_vs_secure/hostile_actions.jsonl"
OUT = "evidence/qnx/open_vs_secure.json"
IMAGES = ("open", "secure")
IDENTITIES = ("uid0", "uid1100")
COLUMNS = ("open", "secure", "open_uid1100", "secure_uid1100")


def column(image: str, identity: str) -> str:
    return image if identity == "uid0" else f"{image}_{identity}"
# console_cli prints strerror() text when the open itself fails (QNX libc wording)
STRERROR = {"Operation not permitted": "EPERM", "Permission denied": "EACCES", "No such file or directory": "ENOENT",
            "Function not implemented": "ENOSYS", "Interrupted function call": "EINTR"}


def outcome(out) -> dict:
    if not isinstance(out, dict) or "ok" not in out:
        return {"outcome": "error", "errno": "NO_OUTPUT"}
    if out.get("ok") is True:
        return {"outcome": "allowed", "errno": "OK"}
    if out.get("errno") not in (None, "OK"):
        e = out["errno"]
    elif out.get("reason") not in (None, "OK"):
        e = out["reason"]
    elif out.get("error"):
        e = STRERROR.get(out["error"], out["error"])
    else:
        e = "UNKNOWN"
    return {"outcome": "denied", "errno": e}


def build(log_lines: list[str], source_log: str = LOG) -> list[dict]:
    rows: dict[str, dict] = {}
    order: list[str] = []
    for l in log_lines:
        if not l.strip():
            continue
        j = json.loads(l)
        a, img, ident = j["action"], j["image"], j.get("identity", "uid0")
        if img not in IMAGES or ident not in IDENTITIES:
            raise ValueError(f"unknown image/identity {img!r}/{ident!r} in {source_log}")
        if a not in rows:
            rows[a] = {}
            order.append(a)
        col = column(img, ident)
        if col in rows[a]:
            raise ValueError(f"duplicate line for ({col}, {a}) in {source_log}")
        rows[a][col] = outcome(j.get("out"))
    res = []
    for a in order:
        miss = [c for c in COLUMNS if c not in rows[a]]
        if miss:
            raise ValueError(f"action {a!r} has no line for column(s) {miss} in {source_log}")
        res.append({"action": a, **{c: rows[a][c] for c in COLUMNS}, "source_log": source_log})
    return res


def build_from_repo(root: Path = ROOT) -> list[dict]:
    return build((root / LOG).read_text().splitlines())


def render(rows: list[dict]) -> str:
    return json.dumps(rows, indent=1, sort_keys=True) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    txt = render(build_from_repo())
    p = ROOT / OUT
    if a.check:
        ok = p.exists() and p.read_text() == txt
        print(f"[open-vs-secure] {'PASS' if ok else 'FAIL'} {OUT} {'matches' if ok else 'differs from'} {LOG}")
        return 0 if ok else 1
    p.write_text(txt)
    print(f"{'action':22s} " + " ".join(f"{c:22s}" for c in COLUMNS))
    for r in json.loads(txt):
        print(f"{r['action']:22s} " + " ".join(f"{r[c]['outcome'] + ' ' + r[c]['errno']:22s}" for c in COLUMNS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
