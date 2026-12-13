"""Burn labels, legend, timeline and verdict stamp into rendered frames (Pillow)."""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from render import style

REPO = Path(__file__).resolve().parents[1]
_FS = REPO / "web" / "node_modules" / "@fontsource"


@lru_cache(maxsize=None)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    """kind: 'display' (Bricolage Grotesque 800), 'text' (Bricolage 500), 'mono' (JetBrains Mono 400).

    Fonts come from the web/ npm install (OFL-1.1). Falls back to matplotlib's DejaVu so the
    renderer still works before `npm install` (frames then differ in typeface only).
    """
    cand = {
        "display": _FS / "bricolage-grotesque/files/bricolage-grotesque-latin-800-normal.woff",
        "text": _FS / "bricolage-grotesque/files/bricolage-grotesque-latin-500-normal.woff",
        "mono": _FS / "jetbrains-mono/files/jetbrains-mono-latin-400-normal.woff",
    }[kind]
    if cand.exists():
        return ImageFont.truetype(str(cand), size)
    import matplotlib
    fallback = Path(matplotlib.get_data_path()) / "fonts/ttf" / (
        "DejaVuSansMono.ttf" if kind == "mono" else "DejaVuSans-Bold.ttf" if kind == "display" else "DejaVuSans.ttf")
    return ImageFont.truetype(str(fallback), size)


def _rgba(h: str, a: int = 255) -> tuple[int, int, int, int]:
    return (*style.hex_rgb8(h), a)


EVENT_COLOR = {"HELP": style.HELP, "TAKEOVER": style.HELP, "FORK": style.GHOST, "LRP": style.INK,
               "RECOVERED": style.VERDICT["JUSTIFIED"], "DROP": style.VERDICT["UNNECESSARY"], "RESUME": style.INK_MUTED}
EVENT_TEXT = {"HELP": "help asked", "TAKEOVER": "human takes over", "FORK": "fork", "LRP": "last recoverable",
              "RECOVERED": "recovered", "DROP": "cube dropped", "RESUME": "policy resumes"}


def phase_caption(frame: int, events: list[tuple[int, str, dict]]) -> tuple[str, str]:
    """Return (caption, colour) describing what is happening at this frame."""
    cap, col = "Policy driving", style.INK_MUTED
    for f, t, _ in events:
        if f > frame:
            break
        if t == "HELP":
            cap, col = "Robot asked for help", style.HELP
        elif t == "TAKEOVER":
            cap, col = "Human answered, took over", style.HELP
        elif t == "FORK":
            cap, col = "Forked: the ghost is the future where nobody answered", style.GHOST
        elif t == "RESUME":
            cap, col = "Policy resumed", style.INK_MUTED
    return cap, col


def draw_chrome(img: Image.Image, *, frame: int, n_frames: int, events: list[tuple[int, str, dict]],
                title: str, mode: str, env_label: str = "HOST", show_legend: bool = True) -> None:
    """Common overlay: SIMULATION + env badge, title, legend, caption, timeline."""
    W, H = img.size
    d = ImageDraw.Draw(img, "RGBA")
    s = H / 720.0
    pad = int(24 * s)
    # top band for legibility
    d.rectangle([0, 0, W, int(78 * s)], fill=_rgba(style.BG, 170))
    f_badge = font("mono", int(15 * s))
    badge = f"SIMULATION  [{env_label}]"
    bw = d.textlength(badge, font=f_badge)
    d.rounded_rectangle([pad, pad - 6 * s, pad + bw + 20 * s, pad + 22 * s], radius=4 * s,
                        outline=_rgba(style.INK, 200), width=max(1, int(1.5 * s)))
    d.text((pad + 10 * s, pad - 3 * s), badge, font=f_badge, fill=_rgba(style.INK))
    d.text((pad, pad + 30 * s), title, font=font("text", int(18 * s)), fill=_rgba(style.INK_MUTED))

    if show_legend:
        items = [(style.SOLID, 255, "What happened"), (style.GHOST, 150, "If nobody answered"),
                 (style.HELP, 255, "Help asked")]
        f_leg = font("text", int(16 * s))
        x = W - pad
        for col, a, txt in reversed(items):
            tw = d.textlength(txt, font=f_leg)
            x -= tw
            d.text((x, pad - 2 * s), txt, font=f_leg, fill=_rgba(style.INK))
            x -= 22 * s
            d.ellipse([x, pad + 2 * s, x + 14 * s, pad + 16 * s], fill=_rgba(col, a),
                      outline=_rgba(col, 255), width=max(1, int(1.5 * s)))
            x -= 22 * s

    # bottom: caption + timeline
    band_top = H - int(96 * s)
    d.rectangle([0, band_top, W, H], fill=_rgba(style.BG, 200))
    cap, ccol = phase_caption(frame, events)
    d.text((pad, band_top + 12 * s), cap, font=font("display", int(24 * s)), fill=_rgba(ccol))
    tl_y = H - int(30 * s)
    x0, x1 = pad, W - pad
    d.line([x0, tl_y, x1, tl_y], fill=_rgba(style.RULE), width=max(1, int(3 * s)))
    denom = max(1, n_frames - 1)
    px = x0 + (x1 - x0) * min(frame, denom) / denom
    d.line([x0, tl_y, px, tl_y], fill=_rgba(style.INK_MUTED), width=max(1, int(3 * s)))
    f_ev = font("mono", int(12 * s))
    last_label_x = -1e9
    for f, t, _ in events:
        if not 0 <= f < n_frames:
            continue
        ex = x0 + (x1 - x0) * f / denom
        col = EVENT_COLOR.get(t, style.INK)
        d.polygon([(ex, tl_y - 9 * s), (ex + 6 * s, tl_y), (ex, tl_y + 9 * s), (ex - 6 * s, tl_y)], fill=_rgba(col))
        if ex - last_label_x > 70 * s:  # avoid overlapping labels
            d.text((ex - 4 * s, tl_y - 26 * s), t, font=f_ev, fill=_rgba(col))
            last_label_x = ex
    d.ellipse([px - 7 * s, tl_y - 7 * s, px + 7 * s, tl_y + 7 * s], fill=_rgba(style.INK))
    mode_txt = {"overlay": "Overlay", "split": "Split view"}.get(mode, mode)
    tw = d.textlength(mode_txt, font=font("text", int(15 * s)))
    d.text((W - pad - tw, band_top + 18 * s), mode_txt, font=font("text", int(15 * s)), fill=_rgba(style.INK_MUTED))


def draw_pane_label(img: Image.Image, x: int, text: str, colour: str) -> None:
    W, H = img.size
    s = H / 720.0
    d = ImageDraw.Draw(img, "RGBA")
    f = font("display", int(20 * s))
    d.text((x + 24 * s, int(92 * s)), text, font=f, fill=_rgba(colour))


def draw_stamp(img: Image.Image, verdict: str, reason: str | None, progress: float) -> Image.Image:
    """Rubber-stamp verdict, eased in with `progress` in [0,1]. Returns the composited image."""
    if progress <= 0:
        return img
    W, H = img.size
    s = H / 720.0
    col = style.VERDICT.get(verdict, style.INK)
    label = verdict.replace("_", " ")
    f = font("display", int(64 * s))
    tmp = Image.new("RGBA", (int(W * 0.8), int(220 * s)), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw = d.textlength(label, font=f)
    bx0, by0 = (tmp.width - tw) / 2 - 26 * s, 30 * s
    bx1, by1 = (tmp.width + tw) / 2 + 26 * s, 30 * s + 96 * s
    a = int(255 * min(1.0, progress * 1.6))
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=8 * s, outline=(*style.hex_rgb8(col), a), width=int(6 * s),
                        fill=(*style.hex_rgb8(style.BG), int(a * 0.72)))
    d.text(((tmp.width - tw) / 2, by0 + 8 * s), label, font=f, fill=(*style.hex_rgb8(col), a))
    if reason:
        fr = font("text", int(18 * s))
        rw = d.textlength(reason, font=fr)
        d.text(((tmp.width - rw) / 2, by1 + 12 * s), reason, font=fr, fill=(*style.hex_rgb8(style.INK), a))
    scale = 1.0 + 0.6 * (1 - min(1.0, progress)) ** 2   # slams down from slightly larger
    rot = tmp.rotate(-7 * min(1.0, progress) + 0.0, resample=Image.BICUBIC, expand=True)
    if scale != 1.0:
        rot = rot.resize((int(rot.width * scale), int(rot.height * scale)), Image.BICUBIC)
    base = img.convert("RGBA")
    base.alpha_composite(rot, (int((W - rot.width) / 2), int(H * 0.36 - rot.height / 2)))
    return base.convert("RGB")


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - math.pow(1 - t, 3)


def to_image(frame: np.ndarray) -> Image.Image:
    return Image.fromarray(frame)
