"""evidence/eval/coverage.json must be what the gate's cards and the card catalogue give today."""
import json

from evalx import coverage


def test_coverage_file_is_current():
    assert coverage.OUT.read_text() == json.dumps(coverage.build(), indent=1) + "\n", "run python -m evalx.coverage"


def test_catalogue_is_read_from_the_card_sampler():
    ks = coverage.catalogue()
    assert len(ks) >= 4 and all("_" not in k for k in ks)
    d = coverage.build()
    assert d["coverage"]["pairs_total"] == len(ks) * (len(ks) - 1) // 2
