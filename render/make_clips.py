"""Alias entry point expected by the top-level Makefile (`make render`): render every incident.

PYTHONPATH=. .venv/bin/python -m render.make_clips [--evidence evidence] [render.incident options]
"""
from __future__ import annotations

import sys

from render.incident import main

if __name__ == "__main__":
    sys.exit(main(["--all", *sys.argv[1:]]))
