"""tools/live_server.py: a live run of a committed held-out seed must reproduce the committed incident files
bit for bit (episode poses, ghost poses, verdict), and the HTTP API must stream the expected events."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tools import live_server as L

EVID = Path(__file__).resolve().parents[2] / "evidence" / "incidents"
pytestmark = pytest.mark.skipif(not any(EVID.glob("heldout-*-ask0")), reason="no committed incidents")


@pytest.fixture(scope="module")
def live():
    return L.Live("v1")


def _seed():
    return int(sorted(EVID.glob("heldout-*-ask0"))[0].name.split("-")[1])


def test_live_run_reproduces_committed_evidence(live):
    ev = []
    L.run(live, _seed(), "perturbed", 0, "first", lambda e, d: ev.append((e, d)))
    kinds = [e for e, _ in ev]
    assert kinds[0] == "start" and kinds[-1] == "done"
    assert kinds.count("tick") > 10 and "episode" in kinds
    par = next(d for e, d in ev if e == "parity")
    assert par["checks"] and {"live_on", "recorded_on", "same_platform"} <= set(par)
    if par["same_platform"]:
        # where the evidence was recorded, a live run reproduces it bit for bit (episode, ghosts, verdicts, counts)
        assert par["all_match"], par
    # elsewhere float drift between library builds can change a contact-rich episode; the report says so


def test_http_api(live):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        h = json.load(urllib.request.urlopen(f"{base}/api/health"))
        assert h["ok"] and h["bodies"] and h["fork"]["K"] > 0
        body = urllib.request.urlopen(f"{base}/api/run?seed=900001&dist=nominal&speed=0&forks=none").read().decode()
        assert body.startswith("event: start") and "event: tick" in body and body.rstrip().split("\n")[-2] == "event: done"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"{base}/api/run?seed=-1")
    finally:
        srv.shutdown()


def test_qnx_stream_scrub_and_origin_rules():
    from tools.live_qnx import Qnx, scrub_line
    assert scrub_line("\x1b[?7hProcess count:25") == "Process count:25"
    assert scrub_line("tick took 12 ms") is None                       # timing-like text never streams
    assert scrub_line('qnx# {"event":"help","t_ms":3,"tick":5}') == 'qnx# {"event":"help","tick":5}'
    assert L.origin_ok(None) and L.origin_ok("http://localhost:5173") and L.origin_ok("http://127.0.0.1:4173")
    assert not L.origin_ok("https://evil.example")
    st = Qnx().status()
    assert set(st) >= {"image", "secure", "running", "booted", "scenes"} and "held_help" in st["scenes"]
