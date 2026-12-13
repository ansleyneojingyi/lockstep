"""Scenario coverage of the release gate [HOST]: which perturbation kinds, and which pairs of kinds, the regression
suite exercises, what the candidate model did on them, and where the holes are.

    python -m evalx.coverage            # -> evidence/eval/coverage.json
    python -m evalx.coverage --check    # exit 1 if the committed file is not what the evidence gives

Inputs: the card catalogue of perturbation kinds (sim/cards.py, read from its source, so a new kind shows up as a
hole without editing this file) and the gate's cards (evidence/ci/v1_vs_v2.json: tags and per-card verdict).
This is descriptive coverage, in the sense of coverage-driven verification in scenario-based testing; it is not a
claim that the suite is sufficient.
"""
from __future__ import annotations

import argparse
import ast
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / "evidence" / "ci" / "v1_vs_v2.json"
OUT = ROOT / "evidence" / "eval" / "coverage.json"
OUTCOMES = ("fixed", "regressed", "still_failing", "unchanged")
THIN = 3   # a pair exercised by fewer cards than this is reported as thinly covered


def catalogue() -> list[str]:
    """The perturbation/fault kinds sim/cards.py samples from (its `kinds = [...]` list), as card tags spell them."""
    tree = ast.parse((ROOT / "sim" / "cards.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "kinds" for t in node.targets):
            return [k.replace("_", "-") for k in ast.literal_eval(node.value)]
    raise RuntimeError("no `kinds = [...]` list in sim/cards.py")


def build() -> dict:
    kinds = catalogue()
    doc = json.loads(CI.read_text())
    cards = doc["cards"]
    per = {k: {"cards": 0, "by_split": {}, "outcomes": dict.fromkeys(OUTCOMES, 0)} for k in kinds}
    pairs = {f"{a}+{b}": {"cards": 0, "outcomes": dict.fromkeys(OUTCOMES, 0)} for a, b in itertools.combinations(kinds, 2)}
    for c in cards:
        tags = set(c.get("tags") or [])
        present = [k for k in kinds if k in tags]
        v = c["verdict"]
        for k in present:
            p = per[k]
            p["cards"] += 1
            p["by_split"][c["split"]] = p["by_split"].get(c["split"], 0) + 1
            if v in p["outcomes"]:
                p["outcomes"][v] += 1
        for a, b in itertools.combinations([k for k in kinds if k in present], 2):
            q = pairs[f"{a}+{b}"]
            q["cards"] += 1
            if v in q["outcomes"]:
                q["outcomes"][v] += 1
    holes_k = [k for k in kinds if per[k]["cards"] == 0]
    holes_p = [p for p, q in pairs.items() if q["cards"] == 0]
    thin = sorted(p for p, q in pairs.items() if 0 < q["cards"] < THIN)
    return {
        "schema": "lockstep/coverage/v1",
        "env": "HOST",
        "source": {"cards": str(CI.relative_to(ROOT)), "catalogue": "sim/cards.py"},
        "note": "Descriptive coverage of the release gate's scenario cards (perturbation kinds and pairs of kinds), "
                "with the candidate model's per-card outcome. Not a claim that the suite is sufficient.",
        "n_cards": len(cards),
        "kinds": kinds,
        "per_kind": per,
        "pairs": pairs,
        "coverage": {"kinds_covered": len(kinds) - len(holes_k), "kinds_total": len(kinds),
                     "pairs_covered": len(pairs) - len(holes_p), "pairs_total": len(pairs)},
        "holes": {"kinds": holes_k, "pairs": holes_p},
        "thin_pairs": {"min_cards": THIN, "pairs": thin},
        "never_fixed": [k for k in kinds if per[k]["cards"] and per[k]["outcomes"]["fixed"] == 0],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    text = json.dumps(build(), indent=1) + "\n"
    if a.check:
        ok = OUT.exists() and OUT.read_text() == text
        print(f"[coverage] {'OK' if ok else 'STALE: run python -m evalx.coverage'}: {OUT.relative_to(ROOT)}")
        return 0 if ok else 1
    OUT.write_text(text)
    d = json.loads(text)["coverage"]
    print(f"[coverage] wrote {OUT.relative_to(ROOT)}: kinds {d['kinds_covered']}/{d['kinds_total']}, "
          f"pairs {d['pairs_covered']}/{d['pairs_total']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
