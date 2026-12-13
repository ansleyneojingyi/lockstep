"""Lockstep visual grammar, shared by the offscreen renderer and (mirrored in) web/src/styles/tokens.css.

Semantic colours, never decorative:
  SOLID  = what actually happened (bone grey arm)
  GHOST  = the forked future nobody lived (translucent ice blue)
  HELP   = the robot asked for help (amber) -- used for nothing else
  verdict colours always travel with a text label (WCAG 1.4.1: colour is never the only cue).
"""
from __future__ import annotations


def hex_rgba(h: str, a: float = 1.0) -> tuple[float, float, float, float]:
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)


def hex_rgb8(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


BG = "#0F1E27"        # fathom: deep blue-slate (not near-black)
PANEL = "#16303C"
RULE = "#2B4A58"
INK = "#E8EFF1"
INK_MUTED = "#9CB2BC"
SOLID = "#CDD3CF"     # bone: the arm that really moved
GHOST = "#A6E3F7"     # ice: the counterfactual arm
HELP = "#FFB224"      # amber: help requested
CUBE = "#FF7096"      # coral-pink cube so it never reads as HELP or verdict
FLOOR_A = "#13262F"
TABLE = "#1F3D4B"     # tabletop: one step lighter than the floor
TARGET = "#E8EFF1"    # target region marker (translucent ink)
FLOOR_B = "#172D38"

VERDICT = {
    "JUSTIFIED": "#6FE3A8",
    "UNNECESSARY": "#FF8A7A",
    "TOO_LATE": "#FF8A7A",
    "AMBIGUOUS": "#C9B6FF",
}

GHOST_ALPHA = 0.38
