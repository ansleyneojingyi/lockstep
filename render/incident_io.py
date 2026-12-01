"""Read one incident directory laid out per CONTRACTS §9.

evidence/incidents/<id>/
  real.f32    float32 [frames, n_bodies, 7]  (x y z, qw qx qy qz) world poses @20 Hz
  ghost.f32   same layout; the counterfactual "nobody answered" arm
  events.json [{"tick": .., "type": "HELP|TAKEOVER|FORK|LRP|RECOVERED|DROP|RESUME", "detail": {..}}]
  verdict.json (optional) {"verdict": "JUSTIFIED|UNNECESSARY|TOO_LATE|AMBIGUOUS", ...}
evidence/bodies.json   body names, index order of the f32 second axis.

Frame/tick alignment: real frame 0 corresponds to tick `frame0_tick` (taken from
events.json detail / verdict.json if present, else the smallest event tick is NOT assumed:
we default to 0). ghost.f32 either has the same frame count as real (aligned) or starts at the
FORK tick. Both cases are handled (an explicit field was proposed as change request FRONT).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

EVENT_TYPES = ("HELP", "TAKEOVER", "FORK", "LRP", "RECOVERED", "DROP", "RESUME")


def load_bodies(path: Path) -> list[str]:
    raw = json.loads(Path(path).read_text())
    if isinstance(raw, dict):
        raw = raw.get("bodies", raw.get("names"))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{path}: expected a non-empty list of body names")
    names = []
    for b in raw:
        names.append(b["name"] if isinstance(b, dict) else str(b))
    return names


def load_poses(path: Path, n_bodies: int) -> np.ndarray:
    arr = np.fromfile(path, dtype="<f4")
    per = n_bodies * 7
    if arr.size == 0 or arr.size % per:
        raise ValueError(f"{path}: {arr.size} floats is not a multiple of n_bodies*7={per}")
    poses = arr.reshape(-1, n_bodies, 7).astype(np.float64)
    if not np.all(np.isfinite(poses)):
        raise ValueError(f"{path}: non-finite pose values")
    q = poses[..., 3:]
    norms = np.linalg.norm(q, axis=-1)
    if np.any(np.abs(norms - 1.0) > 1e-3):
        raise ValueError(f"{path}: quaternions are not unit length (max err {np.abs(norms-1).max():.2e})")
    return poses


@dataclass
class Incident:
    id: str
    real: np.ndarray                 # [F, B, 7]
    ghost: np.ndarray | None         # [F, B, 7], aligned to real (NaN-free; equals real before fork)
    bodies: list[str]
    events: list[dict]
    verdict: dict = field(default_factory=dict)
    card: dict = field(default_factory=dict)
    frame0_tick: int = 0
    fork_frame: int | None = None

    @property
    def n_frames(self) -> int:
        return self.real.shape[0]

    def event_frames(self) -> list[tuple[int, str, dict]]:
        out = []
        for e in self.events:
            f = int(e["tick"]) - self.frame0_tick
            out.append((f, str(e["type"]), e.get("detail", {}) or {}))
        return sorted(out, key=lambda x: x[0])

    @property
    def verdict_label(self) -> str | None:
        v = self.verdict.get("verdict") or self.verdict.get("label")
        return str(v).upper() if v else None


def _frame0_tick(events: list[dict], verdict: dict) -> int:
    for src in (verdict, *[e.get("detail", {}) or {} for e in events]):
        for k in ("frame0_tick", "record_start_tick", "start_tick"):
            if isinstance(src, dict) and k in src:
                return int(src[k])
    return 0


def load_incident(inc_dir: Path, bodies_path: Path | None = None) -> Incident:
    inc_dir = Path(inc_dir)
    if bodies_path is None:
        cand = [inc_dir / "bodies.json", inc_dir.parent.parent / "bodies.json"]
        bodies_path = next((c for c in cand if c.exists()), None)
        if bodies_path is None:
            raise FileNotFoundError(f"no bodies.json next to {inc_dir} or in evidence/")
    bodies = load_bodies(bodies_path)
    real = load_poses(inc_dir / "real.f32", len(bodies))
    events = json.loads((inc_dir / "events.json").read_text()) if (inc_dir / "events.json").exists() else []
    if isinstance(events, dict):
        events = events.get("events", [])
    for e in events:
        if "tick" not in e or "type" not in e:
            raise ValueError(f"{inc_dir}/events.json: event missing tick/type: {e}")
    verdict = json.loads((inc_dir / "verdict.json").read_text()) if (inc_dir / "verdict.json").exists() else {}
    card = json.loads((inc_dir / "card.json").read_text()) if (inc_dir / "card.json").exists() else {}
    f0 = _frame0_tick(events, verdict)
    fork_ticks = [int(e["tick"]) for e in events if e["type"] == "FORK"]
    fork_frame = (fork_ticks[0] - f0) if fork_ticks else None

    ghost = None
    gp = inc_dir / "ghost.f32"
    if gp.exists():
        g = load_poses(gp, len(bodies))
        if g.shape[0] == real.shape[0]:
            ghost = g
        else:
            # ghost starts at the fork frame; before it the ghost IS the real arm.
            start = fork_frame if fork_frame is not None else 0
            start = max(0, min(start, real.shape[0]))
            n = max(real.shape[0], start + g.shape[0])
            ghost = np.empty((n, len(bodies), 7))
            ghost[:start] = real[:start]
            ghost[start:start + g.shape[0]] = g
            ghost[start + g.shape[0]:] = g[-1]
            if n > real.shape[0]:  # ghost outlives the real recording: hold real's last frame
                pad = np.repeat(real[-1:], n - real.shape[0], axis=0)
                real = np.concatenate([real, pad], axis=0)
    return Incident(id=inc_dir.name, real=real, ghost=ghost, bodies=bodies, events=events,
                    verdict=verdict, card=card, frame0_tick=f0, fork_frame=fork_frame)


def write_poses(path: Path, poses: np.ndarray) -> None:
    np.ascontiguousarray(poses, dtype="<f4").tofile(path)
