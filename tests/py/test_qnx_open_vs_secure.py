"""Open image vs secure image table ([QNX], evidence/qnx/open_vs_secure.json): the outcome rule and the committed
table re-derive from the committed target log. Host-only: reads committed evidence, needs no QNX."""
import json
from pathlib import Path

import pytest

from tools import qnx_open_vs_secure as ovs

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "evidence/qnx"


def test_outcome_rule():
    assert ovs.outcome({"ok": True, "errno": "OK"}) == {"outcome": "allowed", "errno": "OK"}
    assert ovs.outcome({"ok": False, "errno": "EPERM"}) == {"outcome": "denied", "errno": "EPERM"}
    assert ovs.outcome({"ok": False, "reason": "NOT_PERMITTED"}) == {"outcome": "denied", "errno": "NOT_PERMITTED"}
    assert ovs.outcome({"ok": False, "error": "Operation not permitted"}) == {"outcome": "denied", "errno": "EPERM"}
    assert ovs.outcome({"raw": "x"}) == {"outcome": "error", "errno": "NO_OUTPUT"}


def test_build_needs_every_column():
    def ln(img, ident, ok):
        return json.dumps({"image": img, "identity": ident, "action": "a",
                           "out": {"ok": ok, "errno": "OK" if ok else "EPERM"}})
    lines = [ln("open", "uid0", True), ln("secure", "uid0", False), ln("open", "uid1100", True)]
    with pytest.raises(ValueError):
        ovs.build(lines)
    rows = ovs.build(lines + [ln("secure", "uid1100", False)])
    A, D = {"outcome": "allowed", "errno": "OK"}, {"outcome": "denied", "errno": "EPERM"}
    assert rows == [{"action": "a", "open": A, "secure": D, "open_uid1100": A, "secure_uid1100": D,
                     "source_log": ovs.LOG}]


@pytest.mark.skipif(not (EV / "open_vs_secure.json").exists(), reason="no QNX open-vs-secure evidence committed")
def test_committed_table_rederives():
    have = json.loads((EV / "open_vs_secure.json").read_text())
    assert have == ovs.build_from_repo(ROOT)
    for r in have:
        assert set(r) == {"action", "source_log", *ovs.COLUMNS}
        for img in ovs.COLUMNS:
            assert set(r[img]) == {"outcome", "errno"} and r[img]["outcome"] in ("allowed", "denied", "error")
    by = {r["action"]: r for r in have}
    # the positive control works on both images, so a denial is not a broken probe
    assert all(by["control_open_cmd"][c]["outcome"] == "allowed" for c in ovs.COLUMNS)
    for img in ("open", "secure"):
        lane = json.loads((EV / "open_vs_secure" / f"lane_{img}.json").read_text())
        assert lane["image"]["booted"] == img and lane["env"] == "QNX"
