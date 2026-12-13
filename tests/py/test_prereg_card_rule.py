"""The release gate's card rule exists twice: as text in the locked pre-registration and as code in
evalx/regress.py. This test evaluates the pre-registered text on a grid of success rates and checks the code
agrees everywhere, so the two cannot drift apart."""
import itertools
import re

from evalx import common as C
from evalx.regress import category


def _rule_from_prereg():
    reg = C.load_prereg()["regression"]
    conds = {}
    for k in ("fixed", "regressed", "still_failing"):
        expr = re.sub(r"\(.*\)", "", str(reg[k])).strip()          # drop the "(success rate over ...)" note
        assert re.fullmatch(r"(v[12] (<=|>=) [0-9.]+)( and v[12] (<=|>=) [0-9.]+)*", expr), expr
        conds[k] = expr
    assert str(reg["unchanged"]).strip() == "otherwise"
    return conds


def test_regress_category_matches_the_preregistered_text():
    conds = _rule_from_prereg()
    rates = [i / 10 for i in range(11)]
    for r1, r2 in itertools.product(rates, rates):
        want = next((k for k, e in conds.items() if eval(e, {}, {"v1": r1, "v2": r2})), "unchanged")  # noqa: S307
        assert category(r1, r2) == want, (r1, r2)
