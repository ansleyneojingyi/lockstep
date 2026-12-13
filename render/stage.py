"""Load the plant model for rendering and restyle its stage (sky, floor, light) to the Lockstep palette.

The kinematic/visual geometry is untouched; only the backdrop textures, haze and offscreen buffer
size change. Model resolution order:
  1. explicit path argument / --model
  2. evidence/model.json {"xml": "<repo-relative path>"} (if EVAL/SIM write one)
  3. sim.scene.build_spec() -- the actual Lockstep plant (SIM), built programmatically
  4. third_party/menagerie/robotstudio_so101/scene_box.xml (Menagerie SO-101 + box)
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import mujoco

from render import style

REPO = Path(__file__).resolve().parents[1]
MENAGERIE_SCENE = REPO / "third_party" / "menagerie" / "robotstudio_so101" / "scene_box.xml"


SIM_SCENE = "sim.scene"  # sentinel "path" meaning: build the plant with sim.scene.build_spec()


def resolve_model_path(explicit: str | Path | None = None, evidence: Path | None = None) -> Path | str:
    if explicit:
        return Path(explicit)
    ev = evidence or (REPO / "evidence")
    mj = ev / "model.json"
    if mj.exists():
        p = json.loads(mj.read_text()).get("xml")
        if p:
            return (REPO / p) if not Path(p).is_absolute() else Path(p)
    try:
        if hasattr(importlib.import_module("sim.scene"), "build_spec"):
            return SIM_SCENE
    except Exception:
        pass
    return MENAGERIE_SCENE


def load_spec(path: Path | str) -> mujoco.MjSpec:
    if str(path) == SIM_SCENE:
        return importlib.import_module("sim.scene").build_spec()
    return mujoco.MjSpec.from_file(str(path))


def _rgb(h: str):
    return list(style.hex_rgba(h)[:3])


def staged_spec(spec: mujoco.MjSpec, width: int, height: int) -> mujoco.MjSpec:
    has_sky = False
    for t in spec.textures:
        if t.type == mujoco.mjtTexture.mjTEXTURE_SKYBOX:
            has_sky = True
            t.builtin = mujoco.mjtBuiltin.mjBUILTIN_GRADIENT
            t.rgb1 = _rgb(style.PANEL)
            t.rgb2 = _rgb(style.BG)
        elif t.type == mujoco.mjtTexture.mjTEXTURE_2D and t.builtin == mujoco.mjtBuiltin.mjBUILTIN_CHECKER:
            t.rgb1 = _rgb(style.FLOOR_A)
            t.rgb2 = _rgb(style.FLOOR_B)
            t.markrgb = _rgb(style.RULE)
    if not has_sky:
        spec.add_texture(name="ls_sky", type=mujoco.mjtTexture.mjTEXTURE_SKYBOX,
                         builtin=mujoco.mjtBuiltin.mjBUILTIN_GRADIENT,
                         rgb1=_rgb(style.PANEL), rgb2=_rgb(style.BG), width=256, height=1536)
    for g in spec.worldbody.geoms:  # restyle world-attached stage furniture (floor, table)
        if g.type == mujoco.mjtGeom.mjGEOM_PLANE and not g.material:
            g.rgba = list(style.hex_rgba(style.FLOOR_A))
        elif g.type == mujoco.mjtGeom.mjGEOM_BOX:
            g.rgba = list(style.hex_rgba(style.TABLE))
    spec.visual.rgba.haze = list(style.hex_rgba(style.BG))
    spec.visual.global_.offwidth = max(spec.visual.global_.offwidth, width)
    spec.visual.global_.offheight = max(spec.visual.global_.offheight, height)
    spec.visual.headlight.ambient = [0.32, 0.36, 0.38]
    spec.visual.headlight.diffuse = [0.55, 0.57, 0.58]
    spec.visual.quality.shadowsize = 4096
    return spec


def load_stage_model(path: Path | str, width: int = 960, height: int = 720) -> mujoco.MjModel:
    spec = load_spec(path)
    return staged_spec(spec, width, height).compile()


def load_stage_model_from_string(xml: str, width: int = 960, height: int = 720) -> mujoco.MjModel:
    spec = mujoco.MjSpec.from_string(xml)
    return staged_spec(spec, width, height).compile()
