"""Render one incident (or all) to MP4 + GIF + poster PNG.

Usage (repo root):
  PYTHONPATH=. .venv/bin/python -m render.incident evidence/incidents/<id> [--out build/render/<id>]
  PYTHONPATH=. .venv/bin/python -m render.incident --all            # every evidence/incidents/*
  PYTHONPATH=. .venv/bin/python -m render.incident --regif build/render/<id>/hero.gif [--gif-out PATH]
                                     # re-encode an existing hero.gif under the size budget (no re-render)

Outputs per incident (default build/render/<id>/):
  overlay.mp4   solid arm + translucent ghost arm, trails, fork marker, verdict stamp
  split.mp4     left: what happened, right: ghost (nobody answered); shared timeline
  hero.gif      overlay, from just before the fork, 10 fps, shared palette, at most GIF_BUDGET bytes (Devpost)
  poster.png    overlay frame at maximal real/ghost end-effector divergence
  render.json   provenance: inputs' sha256, model path, frame counts (no timing)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image

from render import annotate, style
from render.incident_io import Incident, load_incident
from render.replay import CameraSpec, ReplayRenderer, auto_camera
from render.stage import REPO, load_stage_model, resolve_model_path

TAIL_FRAMES = 36      # held final frames while the stamp lands (1.8 s of video @20 fps)
TRAIL_LEN = 60        # frames of end-effector trail kept


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _ee_track(r: ReplayRenderer, poses: np.ndarray, ee_body: str, ee_site: str | None) -> np.ndarray:
    try:
        return np.stack([r.binder.point(p, ee_body, ee_site) for p in poses])
    except KeyError:
        # fall back to the deepest non-free recorded body
        ids = [b for b in r.binder.ids if b not in r.free_body_ids]
        col = int(np.nonzero(r.binder.body_ids == max(ids))[0][0])
        return poses[:, col, :3].copy()


def _model_label(p) -> str:
    pp = Path(str(p)).resolve()
    return str(pp.relative_to(REPO)) if pp.exists() and pp.is_relative_to(REPO) else str(p)


def _help_window(inc: Incident) -> tuple[int, int] | None:
    ev = inc.event_frames()
    helps = [f for f, t, _ in ev if t == "HELP"]
    if not helps:
        return None
    h = helps[0]
    ends = [f for f, t, _ in ev if t in ("TAKEOVER", "RESUME") and f >= h]
    return h, (ends[0] if ends else h + 20)


def render_incident(inc: Incident, out_dir: Path, *, model_path: Path | str, width: int = 1280, height: int = 720,
                    fps: int = 20, ee_body: str = "gripper", ee_site: str | None = "gripperframe",
                    camera: CameraSpec | None = None, env_label: str = "HOST", gif: bool = True,
                    split: bool = True, max_frames: int | None = None) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    F = inc.n_frames if max_frames is None else min(inc.n_frames, max_frames)
    real = inc.real[:F]
    ghost = inc.ghost[:F] if inc.ghost is not None else None
    events = inc.event_frames()
    fork = inc.fork_frame if inc.fork_frame is not None else (0 if ghost is not None else None)
    title = inc.card.get("name") or f"Incident {inc.id}"
    verdict = inc.verdict_label
    reason = inc.verdict.get("reason") or inc.verdict.get("summary")
    if isinstance(reason, (dict, list)):
        reason = None

    model = load_stage_model(model_path, width, height)
    cam = camera or auto_camera(real, ghost)
    r_full = ReplayRenderer(model, inc.bodies, width, height, cam)
    missing = r_full.binder.missing
    ee_real = _ee_track(r_full, real, ee_body, ee_site)
    ee_ghost = _ee_track(r_full, ghost, ee_body, ee_site) if ghost is not None else None
    hw = _help_window(inc)

    def overlay_frame(i: int) -> Image.Image:
        lo = max(0, i - TRAIL_LEN)
        g = ghost[i] if (ghost is not None and fork is not None and i >= fork) else None
        tg = ee_ghost[max(lo, fork):i + 1] if g is not None else None
        hm = ee_real[i] if (hw and hw[0] <= i <= hw[1]) else None
        fm = ee_real[fork] if (fork is not None and i >= fork and ghost is not None) else None
        rgb = r_full.render(real[i], g, trail_real=ee_real[lo:i + 1], trail_ghost=tg, help_marker=hm, fork_marker=fm)
        img = annotate.to_image(rgb)
        annotate.draw_chrome(img, frame=i, n_frames=F, events=events, title=title, mode="overlay", env_label=env_label)
        return img

    paths: dict[str, str] = {}
    # ---- overlay.mp4 (+ frames kept small for GIF) ----
    gif_frames: list[np.ndarray] = []
    gif_start = max(0, (fork or 0) - 10)
    ov_path = out_dir / "overlay.mp4"
    w = imageio.get_writer(ov_path, fps=fps, codec="libx264", quality=8, pixelformat="yuv420p",
                           macro_block_size=8, ffmpeg_log_level="error")
    last = None
    div = np.linalg.norm(ee_real - ee_ghost, axis=1) if ee_ghost is not None else np.zeros(F)
    poster_i = int(np.argmax(div)) if ee_ghost is not None else F - 1
    poster = None
    for i in range(F):
        img = overlay_frame(i)
        if i == poster_i:
            poster = img.copy()
        last = img
        w.append_data(np.asarray(img))
        if gif and i >= gif_start and (i - gif_start) % 2 == 0:
            gif_frames.append(np.asarray(img.resize((640, 360), Image.LANCZOS)))
    for k in range(TAIL_FRAMES):
        img = last
        if verdict:
            img = annotate.draw_stamp(last, verdict, reason, annotate.ease_out((k + 1) / 10))
        w.append_data(np.asarray(img))
        if gif and k % 2 == 0:
            gif_frames.append(np.asarray(img.resize((640, 360), Image.LANCZOS)))
    w.close()
    paths["overlay"] = str(ov_path)
    if poster is not None:
        pp = out_dir / "poster.png"
        (annotate.draw_stamp(poster, verdict, None, 1.0) if verdict else poster).save(pp)
        paths["poster"] = str(pp)
    r_full.close()

    # ---- split.mp4 ----
    if split and ghost is not None:
        half = (width // 2) // 8 * 8
        cam_s = CameraSpec(cam.lookat, cam.distance * 1.08, cam.azimuth, cam.elevation)
        model_s = load_stage_model(model_path, half, height)
        r_l = ReplayRenderer(model_s, inc.bodies, half, height, cam_s)
        r_r = ReplayRenderer(model_s, inc.bodies, half, height, cam_s)
        sp_path = out_dir / "split.mp4"
        w = imageio.get_writer(sp_path, fps=fps, codec="libx264", quality=8, pixelformat="yuv420p",
                               macro_block_size=8, ffmpeg_log_level="error")
        for i in range(F + TAIL_FRAMES):
            j = min(i, F - 1)
            lo = max(0, j - TRAIL_LEN)
            hm = ee_real[j] if (hw and hw[0] <= j <= hw[1]) else None
            left = r_l.render(real[j], trail_real=ee_real[lo:j + 1], help_marker=hm)
            after = fork is not None and j >= fork
            right = r_r.render(real[j], ghost[j] if after else real[j], ghost_only=after,
                               trail_ghost=ee_ghost[max(lo, fork or 0):j + 1] if after else None)
            canvas = np.full((height, half * 2, 3), style.hex_rgb8(style.BG), dtype=np.uint8)
            canvas[:, :half] = left
            canvas[:, half:] = right
            canvas[:, half - 1:half + 1] = style.hex_rgb8(style.RULE)
            img = Image.fromarray(canvas)
            annotate.draw_chrome(img, frame=j, n_frames=F, events=events, title=title, mode="split",
                                 env_label=env_label, show_legend=False)
            annotate.draw_pane_label(img, 0, "With help: what happened", style.SOLID)
            annotate.draw_pane_label(img, half, "Nobody answered: ghost fork", style.GHOST)
            if i >= F and verdict:
                img = annotate.draw_stamp(img, verdict, reason, annotate.ease_out((i - F + 1) / 10))
            w.append_data(np.asarray(img))
        w.close()
        r_l.close()
        r_r.close()
        paths["split"] = str(sp_path)

    if gif and gif_frames:
        gp = out_dir / "hero.gif"
        gif_info = write_gif(gif_frames, gp)
        paths["gif"] = str(gp)

    meta = {
        "incident": inc.id,
        "frames": F,
        "fork_frame": fork,
        "verdict": verdict,
        "model": _model_label(model_path),
        "bodies_missing_in_model": missing,
        "camera": {"lookat": list(cam.lookat), "distance": cam.distance, "azimuth": cam.azimuth, "elevation": cam.elevation},
        "outputs": {k: Path(v).name for k, v in paths.items()},
        "env": env_label,
    }
    if gif and gif_frames:
        meta["gif"] = gif_info
    (out_dir / "render.json").write_text(json.dumps(meta, indent=2))
    return paths


GIF_BUDGET = 4_500_000   # bytes; Devpost and most READMEs choke on GIFs over ~5 MB


def _encode_gif(frames: list[Image.Image], colors: int, ms: int) -> bytes:
    """One shared adaptive palette (from a mosaic of sampled frames), no dithering: far smaller than per-frame
    palettes, and the scene's flat colours survive."""
    import io
    sample = frames[:: max(1, len(frames) // 48)] + frames[-1:]
    w, h = sample[0].size
    mosaic = Image.new("RGB", (w, h * len(sample)))
    for k, f in enumerate(sample):
        mosaic.paste(f.convert("RGB"), (0, h * k))
    pal = mosaic.quantize(colors=colors, method=Image.Quantize.FASTOCTREE)
    q = [f.convert("RGB").quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    buf = io.BytesIO()
    q[0].save(buf, format="GIF", save_all=True, append_images=q[1:], duration=ms, loop=0, optimize=True, disposal=1)
    return buf.getvalue()


def write_gif(frames: list, path: Path, budget: int = GIF_BUDGET, ms: int = 100) -> dict:
    """Write `frames` as a GIF no larger than `budget` bytes, stepping down palette size, then frame rate, then
    width until it fits. Returns what was used (recorded in render.json)."""
    imgs = [f if isinstance(f, Image.Image) else Image.fromarray(np.asarray(f)) for f in frames]
    data, used = b"", {}
    for width in (imgs[0].size[0], 560, 480):
        scaled = imgs if width == imgs[0].size[0] else [
            f.resize((width, round(f.size[1] * width / f.size[0])), Image.LANCZOS) for f in imgs]
        for step in (1, 2):
            sub = scaled[::step]
            for colors in (256, 128, 64):
                data = _encode_gif(sub, colors, ms * step)
                used = {"width": width, "colors": colors, "frame_step": step, "frames": len(sub), "bytes": len(data)}
                if len(data) <= budget:
                    Path(path).write_bytes(data)
                    return used
    Path(path).write_bytes(data)   # smallest attempt; caller sees bytes > budget in the result
    return used


def regif(src: Path, dst: Path, budget: int = GIF_BUDGET) -> dict:
    """Re-encode an existing GIF (e.g. one rendered before the budget existed) under the budget."""
    im = Image.open(src)
    frames, ms = [], im.info.get("duration", 100)
    try:
        while True:
            frames.append(im.convert("RGB").copy())
            im.seek(im.tell() + 1)
    except EOFError:
        pass
    return write_gif(frames, dst, budget, ms)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("incident", nargs="?", help="evidence/incidents/<id> directory")
    ap.add_argument("--all", action="store_true", help="render every incident under --evidence")
    ap.add_argument("--evidence", default=str(REPO / "evidence"))
    ap.add_argument("--out", help="output dir (default build/render/<id>)")
    ap.add_argument("--model", help="MuJoCo XML used for geometry (see render/stage.py for resolution order)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--no-split", action="store_true")
    ap.add_argument("--no-gif", action="store_true")
    ap.add_argument("--env", default="HOST", choices=["HOST", "QNX"])
    ap.add_argument("--regif", help="re-encode this existing GIF under the size budget instead of rendering")
    ap.add_argument("--gif-out", help="output path for --regif (default: overwrite in place)")
    a = ap.parse_args(argv)
    if a.regif:
        src = Path(a.regif)
        dst = Path(a.gif_out) if a.gif_out else src
        dst.parent.mkdir(parents=True, exist_ok=True)
        info = regif(src, dst)
        print(f"[render] {src} -> {dst}: {info}")
        return 0 if info["bytes"] <= GIF_BUDGET else 1
    ev = Path(a.evidence)
    dirs = sorted(p for p in (ev / "incidents").glob("*") if (p / "real.f32").exists()) if a.all else (
        [Path(a.incident)] if a.incident else [])
    if not dirs:
        print(f"[render] no incidents found (looked in {ev / 'incidents'}). Run `make evidence` first.")
        return 0 if a.all else 2
    model = resolve_model_path(a.model, ev)
    for d in dirs:
        inc = load_incident(d, ev / "bodies.json" if (ev / "bodies.json").exists() else None)
        out = Path(a.out) if (a.out and not a.all) else REPO / "build" / "render" / inc.id
        paths = render_incident(inc, out, model_path=model, width=a.width, height=a.height, env_label=a.env,
                                gif=not a.no_gif, split=not a.no_split)
        print(f"[render] {inc.id}: {inc.n_frames} frames -> " + ", ".join(f"{k}={v}" for k, v in paths.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
