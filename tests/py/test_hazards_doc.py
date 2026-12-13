"""docs/HAZARDS.md is generated from the fault evidence; it must match what the evidence gives today."""
from tools import hazards


def test_hazards_doc_is_current():
    assert hazards.OUT.read_text() == hazards.build(), "docs/HAZARDS.md is stale: run make hazards"


def test_every_host_fault_row_has_a_hazard():
    import json
    rows = json.loads((hazards.ROOT / "evidence/faults/fault_matrix.json").read_text())["rows"]
    assert {r["fault"] for r in rows} <= set(hazards.H)
