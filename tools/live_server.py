"""`make live` — run Lockstep live, on request, and stream it to the site's playground [HOST].

Nothing here is recorded or replayed. Each request to /api/run starts a fresh episode of the evaluated system:
the MuJoCo SO-101 scene (sim.env), the C MLP policy ensemble and the C safety gate (core/, through lspy), exactly
as evalx.incidents runs them, and streams every control tick as it is computed. When the episode ends it runs the
pre-registered ghost forks (evalx.ghost.verdict, K forks per branch) and streams each fork as it finishes, then the
verdict. If the seed is one the evaluation also ran (a held-out incident committed under evidence/incidents/),
the server compares what it just computed with the committed files and reports whether they are bit-identical.

    make live                       # http://127.0.0.1:8765 (the site's playground connects to it)
    make live LIVE_HOST=0.0.0.0     # in a container

Endpoints (CORS open: the API is read-only and runs nothing but the simulation):
    GET /api/health                 model, body list, rate, fork settings, committed seeds
    GET /api/card?seed=N&dist=D     the scenario card a seed draws (perturbations, faults)
    GET /api/run?seed=N&dist=D&speed=S&forks=first|all|none     text/event-stream:
        start, tick (one per control tick), ask, episode, fork (one per ghost fork), ghost, verdict, parity, done
    GET /api/qnx/status | /api/qnx/boot (stream) | /api/qnx/scene?name=..&seed=N (stream) | /api/qnx/stop
        the QNX 8.0 target in QEMU, live (tools/live_qnx.py). These start processes on this machine, so they
        answer only pages served from localhost / 127.0.0.1 or an origin listed in LIVE_ORIGINS.
One run at a time (the simulator is single-threaded); a second request gets HTTP 409.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evalx import common as C  # noqa: E402
from evalx import ghost, incidents  # noqa: E402
from evalx.shadow import Recorder  # noqa: E402
from lspy import lockstep_c as lc  # noqa: E402
from sim.cards import sample_card  # noqa: E402
from sim.recorder import bodies_description  # noqa: E402
from tools.live_qnx import Qnx  # noqa: E402

DISTS = ("perturbed", "nominal")
DIST = ROOT / "web" / "dist"          # the built site (make site); served at / so one URL is the whole live site
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
         ".woff2": "font/woff2", ".glb": "model/gltf-binary", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml",
         ".mp4": "video/mp4", ".gif": "image/gif", ".f32": "application/octet-stream", ".jsonl": "application/x-ndjson",
         ".txt": "text/plain", ".py": "text/plain", ".yaml": "text/plain"}
EVID = ROOT / "evidence" / "incidents"


class Live:
    """The evaluated system, initialised once (as one evalx.incidents worker), run once per request."""

    def __init__(self, model_key: str):
        self.pr = C.load_prereg()
        self.model_key = model_key
        self.art = C.REPO / self.pr["models"][model_key]
        incidents._init(str(self.art), self.pr, str(C.BUILD / "live"))
        self.sh = incidents._W["sh"]
        bd = bodies_description()
        self.bodies = [b["name"] for b in bd["bodies"]]
        self.rate = int(bd["rate_hz"])
        self.lock = threading.Lock()
        self.model_sha = C.sha256_file(self.art / "policy.lsw")

    def ask_rule(self) -> dict:
        """What the deployed model compares with the threshold (shown next to the score plot)."""
        hd = self.sh.model.head
        if hd is None:
            return {"score": "windowed ensemble score", "deadline": None}
        dl = float(getattr(hd, "deadline", -1))
        return {"score": "help-head logit" + (" (deadline AND recoverable gate)" if hd.is_and else ""),
                "deadline": dl if dl >= 0 else None}

    def score(self, tr) -> float | None:
        """The value the ask rule compared with the threshold on this tick, recomputed from the recorded input
        (help heads are pure functions of x, tick and the windowed score; the simulator is not touched)."""
        if int(tr["SRC"][-1]) != 0:
            return None
        hd, sw = self.sh.model.head, float(tr["SW"][-1])
        if hd is None:
            return None if np.isnan(sw) else sw
        return float(hd.score_one(np.asarray(tr["X"][-1]), int(tr["TICK"][-1]), sw))

    def committed(self) -> dict[int, list[str]]:
        """Seeds whose incidents are committed evidence (held-out pool, perturbed cards), by seed."""
        out: dict[int, list[str]] = {}
        for d in sorted(EVID.glob("heldout-*-ask*")):
            try:
                out.setdefault(int(d.name.split("-")[1]), []).append(d.name)
            except ValueError:
                continue
        return out

    def health(self) -> dict:
        gf = self.pr["ghost_fork"]
        base, n = self.pr["seed_pools"]["incidents_heldout"], self.pr["sizes"]["incidents_heldout"]
        return {"ok": True, "env": "HOST", "platform": platform_name(), "recorded_on": recorded_on(),
                "same_platform": platform_name() == recorded_on(), "model": self.model_key, "model_sha256": self.model_sha,
                "bodies": self.bodies, "rate_hz": self.rate, "dists": list(DISTS),
                "fork": {"K": gf["K"], "K_expanded": gf["K_expanded"], "tau": gf["tau"]},
                "threshold": float(self.sh.model.ask_threshold or 0), "ask_rule": self.ask_rule(),
                "heldout_seeds": [base, base + n], "committed": sorted(self.committed()),
                "busy": self.lock.locked()}


class Pool:
    """A few independent copies of the evaluated system, so several visitors can run at once (one run per copy)."""

    def __init__(self, model_key: str, n: int):
        self.items = [Live(model_key) for _ in range(max(1, n))]

    def acquire(self) -> Live | None:
        for it in self.items:
            if it.lock.acquire(blocking=False):
                return it
        return None

    def health(self) -> dict:
        h = self.items[0].health()
        free = sum(not it.lock.locked() for it in self.items)
        h.update(busy=free == 0, workers=len(self.items), free=free)
        return h


def platform_name() -> str:
    m = platform.machine().lower()
    return f"{'macOS' if sys.platform == 'darwin' else platform.system()}/{'arm64' if m in ('arm64', 'aarch64') and sys.platform == 'darwin' else m}"


def recorded_on() -> str | None:
    """The platform the committed host evidence was produced on (evidence/summary.json env_note)."""
    try:
        note = json.loads((ROOT / "evidence" / "summary.json").read_text()).get("env_note", "")
    except (OSError, ValueError):
        return None
    m = re.search(r"host-shim C on ([\w.-]+/[\w.-]+)", note)
    return m.group(1) if m else None


def b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, "<f4").tobytes()).decode()


def sha(a: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(a, "<f4").tobytes()).hexdigest()


def run(live: Live, seed: int, dist: str, speed: float, forks: str, send) -> None:
    """One live episode, streamed. Mirrors evalx.incidents._episode (deployed run, then ghost forks per ask)."""
    t_start = time.time()
    pr, sh = live.pr, live.sh
    gf, key = pr["ghost_fork"], pr["seed_pools"]["fork_noise_key"]
    card = sample_card(seed, dist)
    cfg = incidents._cfg(pr)
    rec = Recorder(trace=True, poses=True, log=True)
    ctx = sh.start(seed, card, cfg, rec)
    send("start", {"seed": seed, "dist": dist, "card": card, "bodies": live.bodies, "rate_hz": live.rate,
                   "threshold": float(sh.model.ask_threshold or 0), "ask_rule": live.ask_rule(), "model": live.model_key,
                   "model_sha256": live.model_sha, "pose0": b64(np.asarray(rec.poses[0]))})
    period = 0.0 if speed <= 0 else 1.0 / (live.rate * speed)
    nxt = time.monotonic()
    ask_snaps = []
    while not ctx.done:
        n = len(ctx.asks)
        snap = sh.snapshot(ctx) if ctx.phase == "policy" else None
        sh.step(ctx, rec)
        tr = rec.trace
        t = int(tr["TICK"][-1])
        mode = lc.MODES[tr["MODE"][-1]]
        sw = float(tr["SW"][-1])
        sc = live.score(tr)
        send("tick", {"t": t, "mode": mode, "sw": None if np.isnan(sw) else round(sw, 5), "score": None if sc is None else round(sc, 5), "src": int(tr["SRC"][-1]),
                      "pose": b64(np.asarray(rec.poses[-1]))})
        if len(ctx.asks) > n:
            a = ctx.asks[-1]
            ask_snaps.append((a["tick"], snap))
            send("ask", {"i": len(ask_snaps) - 1, "tick": a["tick"], "score": round(a["score"], 5),
                         "score_w": round(a["score_w"], 5), "latency_ticks": a["latency_ticks"]})
        if period:
            nxt += period
            time.sleep(max(0.0, nxt - time.monotonic()))
    res = sh.result(ctx)
    real = np.asarray(rec.poses, "<f4")
    send("episode", {"success": res["success"], "reason": res["reason"], "ticks": res["ticks"],
                     "n_asks": res["n_asks"], "takeovers": res["takeovers"], "needs_reset": res["needs_reset"],
                     "frames": int(real.shape[0]), "poses_sha256": sha(real), "log_head": rec.head,
                     "log_records": len(rec.log)})
    committed = live.committed().get(seed, []) if dist == "perturbed" else []
    verdicts = []
    todo = [] if forks == "none" else ask_snaps[:1] if forks == "first" else ask_snaps
    for i, (t, snap) in enumerate(todo):
        def on(branch, k, r, i=i):
            send("fork", {"i": i, "branch": branch, "k": k, "success": bool(r["success"]), "end_tick": r["end_tick"]})
        v = ghost.verdict(sh, snap, key, gf["K"], gf["K_expanded"], gf["tau"], tuple(gf["verdict_quantiles"]), on_rollout=on)
        g0, gp = ghost.rollout_branch(sh, snap, "A", 0, key, record_poses=True)
        gp = np.asarray(gp, "<f4")
        send("ghost", {"i": i, "start_tick": t, "frames": int(gp.shape[0]), "poses": b64(gp), "poses_sha256": sha(gp),
                       "success": bool(g0["success"]), "reason": g0["reason"], "end_tick": g0["end_tick"]})
        send("verdict", {"i": i, "tick": t, "verdict": v["verdict"], "K": v["K"], "expanded": v["expanded"],
                         "alone": v["alone"], "help": v["help"]})
        verdicts.append((v, sha(gp)))
    if committed:
        # Two levels. Outcome: what happened (episode end, success, ask ticks, verdict counts). Bytes: the poses.
        # Bit-identity is a property of one platform (the evidence was recorded on `recorded_on`); float results
        # from other builds of MuJoCo/NumPy/libm drift in the last bits, so elsewhere only the outcome is expected to match.
        checks = []
        d0 = EVID / committed[0]
        ev0 = json.loads((d0 / "verdict.json").read_text())
        eo = ev0.get("episode_outcome", {})
        ask_ev = [json.loads((EVID / f"heldout-{seed}-ask{i}" / "verdict.json").read_text()).get("ask_tick")
                  for i in range(len(committed)) if (EVID / f"heldout-{seed}-ask{i}" / "verdict.json").exists()]
        cls = lambda ok, reason: "success" if ok else str(reason).split("(")[0]   # noqa: E731 - class, not the distance
        live_o = f"{cls(res['success'], res['reason'])} at tick {res['ticks']}; asks at {[a['tick'] for a in res['asks']][:len(ask_ev)]}"
        ev_o = f"{cls(eo.get('success'), eo.get('reason'))} at tick {eo.get('ticks')}; asks at {ask_ev}"
        checks.append({"level": "outcome", "what": "episode outcome and ask ticks", "file": f"evidence/incidents/{committed[0]}/verdict.json", "live": live_o, "evidence": ev_o})
        checks.append({"level": "bytes", "what": "episode poses", "file": f"evidence/incidents/{committed[0]}/real.f32",
                       "live": sha(real), "evidence": hashlib.sha256((d0 / "real.f32").read_bytes()).hexdigest()})
        for i, (v, gsha) in enumerate(verdicts):
            d = EVID / f"heldout-{seed}-ask{i}"
            if not d.exists():
                continue
            ev = json.loads((d / "verdict.json").read_text())
            checks.append({"level": "outcome", "what": f"ask {i + 1} verdict", "file": f"evidence/incidents/{d.name}/verdict.json",
                           "live": v["verdict"], "evidence": ev["verdict"]})
            live_v = f"alone {v['alone']['k_success']}/{v['K']} help {v['help']['k_success']}/{v['K']}"
            ev_v = f"alone {ev['fork']['alone']['k_success']}/{ev['fork']['K']} help {ev['fork']['help']['k_success']}/{ev['fork']['K']}"
            checks.append({"level": "bytes", "what": f"ask {i + 1} fork counts", "file": f"evidence/incidents/{d.name}/verdict.json", "live": live_v, "evidence": ev_v})
            checks.append({"level": "bytes", "what": f"ask {i + 1} ghost poses", "file": f"evidence/incidents/{d.name}/ghost.f32",
                           "live": gsha, "evidence": hashlib.sha256((d / "ghost.f32").read_bytes()).hexdigest()})
        for c in checks:
            c["match"] = c["live"] == c["evidence"]
        send("parity", {"checks": checks, "all_match": all(c["match"] for c in checks),
                        "outcome_match": all(c["match"] for c in checks if c["level"] == "outcome"),
                        "live_on": platform_name(), "recorded_on": recorded_on(),
                        "same_platform": platform_name() == recorded_on()})
    send("done", {"elapsed_s": round(time.time() - t_start, 2)})


def origin_ok(origin: str | None) -> bool:
    """For the endpoints that start processes: no Origin (curl), a local page, or one listed in LIVE_ORIGINS."""
    if not origin:
        return True
    host = urlparse(origin).hostname or ""
    extra = [o.strip().rstrip("/") for o in os.environ.get("LIVE_ORIGINS", "").split(",") if o.strip()]
    return host in ("localhost", "127.0.0.1", "::1") or origin.rstrip("/") in extra


def make_handler(live: "Live | Pool", qnx: Qnx | None = None):
    qnx = qnx or Qnx()
    pool = live if isinstance(live, Pool) else None

    class H(BaseHTTPRequestHandler):
        server_version = "lockstep-live/1"

        def log_message(self, fmt, *args):  # one short line per request
            sys.stderr.write(f"[live] {self.address_string()} {fmt % args}\n")

        def _head(self, code=200, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def _json(self, obj, code=200):
            self._head(code)
            self.wfile.write(json.dumps(obj).encode())

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")  # Chrome Private Network Access
            self.end_headers()

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query).items()}
            if u.path.startswith("/api/qnx/"):
                return self._qnx(u.path[len("/api/qnx/"):], q)
            if not u.path.startswith("/api/"):
                return self._static(u.path)
            try:
                if u.path == "/api/health":
                    return self._json((pool or live).health())
                seed = int(q.get("seed", "620021"))
                dist = q.get("dist", "perturbed")
                if not (0 <= seed < 2**31) or dist not in DISTS:
                    return self._json({"error": "seed must be 0..2^31-1 and dist one of " + ", ".join(DISTS)}, 400)
                if u.path == "/api/card":
                    return self._json({"seed": seed, "dist": dist, "card": sample_card(seed, dist)})
                if u.path != "/api/run":
                    return self._json({"error": "not found"}, 404)
                speed = min(16.0, max(0.0, float(q.get("speed", "1"))))
                forks = q.get("forks", "first")
                if forks not in ("first", "all", "none"):
                    return self._json({"error": "forks must be first, all or none"}, 400)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            worker = pool.acquire() if pool else (live if live.lock.acquire(blocking=False) else None)
            if worker is None:
                return self._json({"error": "every simulator is busy with another live run; try again in a few seconds"}, 409)
            try:
                self._head(200, "text/event-stream")

                def send(event, data):
                    self.wfile.write(f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode())
                    self.wfile.flush()
                try:
                    run(worker, seed, dist, speed, forks, send)
                except (BrokenPipeError, ConnectionResetError):
                    sys.stderr.write("[live] client went away; run stopped\n")
                except Exception as e:  # report, do not hide
                    try:
                        send("error", {"error": f"{type(e).__name__}: {e}"})
                    except OSError:
                        pass
                    raise
            finally:
                worker.lock.release()
        def _static(self, path: str) -> None:
            """The built site (web/dist), so `make live` alone serves a fully live site on one origin."""
            if not DIST.is_dir():
                return self._json({"error": "site not built: make site (or use the site from GitHub Pages)"}, 404)
            rel = path.lstrip("/") or "index.html"
            f = (DIST / rel).resolve()
            if not str(f).startswith(str(DIST.resolve())) or not f.is_file():
                f = DIST / "index.html"
            body = f.read_bytes()
            if f.name == "index.html":   # tell the page that the live API is on this same origin
                body = body.replace(b"</head>", b'<meta name="lockstep-live" content="same-origin"></head>', 1)
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(f.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable" if "/assets/" in str(f) else "no-cache")
            self.end_headers()
            self.wfile.write(body)

        def _stream(self, fn) -> None:
            self._head(200, "text/event-stream")

            def send(event, data):
                self.wfile.write(f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode())
                self.wfile.flush()
            try:
                fn(send)
            except (BrokenPipeError, ConnectionResetError):
                sys.stderr.write("[live] client went away\n")

        def _qnx(self, action: str, q: dict) -> None:
            if action == "status":
                return self._json(qnx.status())
            if not origin_ok(self.headers.get("Origin")):
                return self._json({"error": "QNX control answers local pages only (set LIVE_ORIGINS to allow a site)"}, 403)
            if action == "stop":
                return self._json(qnx.stop())
            if action not in ("boot", "scene"):
                return self._json({"error": "not found"}, 404)
            try:
                seed = int(q.get("seed", "400119"))
            except ValueError:
                return self._json({"error": "seed must be an integer"}, 400)
            if not qnx.lock.acquire(blocking=False):
                return self._json({"error": "the QNX target is busy with another request"}, 409)
            try:
                if action == "boot":
                    self._stream(qnx.boot)
                else:
                    self._stream(lambda send: qnx.scene(q.get("name", ""), seed, send))
            finally:
                qnx.lock.release()
    return H


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))  # Cloud Run sets PORT
    ap.add_argument("--model", default="v1", help="model key from the pre-registration (v1 = the deployed model)")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("LIVE_WORKERS", "2")), help="simultaneous live runs")
    a = ap.parse_args(argv)
    pool = Pool(a.model, a.workers)
    live = pool.items[0]
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(pool))
    site = f"site + API on http://{a.host}:{a.port}/" if DIST.is_dir() else "API only (no web/dist: make site)"
    print(f"[live] Lockstep live server: {site}  model {a.model} ({live.model_sha[:12]})  "
          f"{len(live.bodies)} bodies @ {live.rate} Hz, {len(pool.items)} simulators.", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
