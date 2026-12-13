"""pytest plugin: record every test's node id and outcome (no durations) to $LS_LEDGER_OUT.

Loaded by tools/run_tests.py with `-p ls_ledger_plugin` (PYTHONPATH=tools/pytest_plugins)."""
from __future__ import annotations

import json
import os

_results: dict[str, str] = {}


def pytest_runtest_logreport(report):
    nid = report.nodeid
    if report.when == "call":
        if hasattr(report, "wasxfail"):
            _results[nid] = "xfailed" if report.skipped else "xpassed"
        else:
            _results[nid] = report.outcome  # passed / failed / skipped
    elif report.failed:  # setup/teardown failure
        _results[nid] = "error"
    elif report.skipped and report.when == "setup":
        _results[nid] = "skipped"


def pytest_collectreport(report):
    if report.failed:
        _results[f"{report.nodeid}::<collection>"] = "error"


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("LS_LEDGER_OUT")
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w") as f:
            json.dump({"exitstatus": int(exitstatus),
                       "tests": [{"id": k, "outcome": v} for k, v in sorted(_results.items())]},
                      f, indent=1, sort_keys=True)
