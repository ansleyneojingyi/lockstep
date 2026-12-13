#!/usr/bin/env bash
# Build the Lockstep static site.  Usage:  web/build.sh [--fixture-evidence DIR]
#   1. (optional) render clips:    PYTHONPATH=. .venv/bin/python -m render.incident --all
#   2. stage data + GLB meshes:    render.web_assets  (evidence/ -> web/public/generated/), then meshopt-compress the GLBs
#   3. type-check + bundle:        vite build -> web/dist   (GitHub-Pages-ready; BASE_PATH=/repo/ optional)
# Preview locally afterwards:      (cd web && npm run preview)   -> http://localhost:4173
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [[ "${1:-}" == "--fixture-evidence" ]]; then FIXTURE_EV="$(cd "$2" && pwd)"; fi
ROOT="$(cd "$HERE/.." && pwd)"
cd "$ROOT"
EXTRA=()
if [[ -n "${FIXTURE_EV:-}" ]]; then
  # tests only: the fixture's poses come from the real plant, its numbers are test doubles (banner shown)
  EXTRA=(--evidence "$FIXTURE_EV" --render-dir "$FIXTURE_EV/../render" --fixture)
fi
if [[ ! -d "$HERE/node_modules" ]]; then (cd "$HERE" && npm ci); fi
if [[ "${LOCKSTEP_SKIP_RENDER:-0}" != "1" && ${#EXTRA[@]} -eq 0 ]]; then
  PYTHONPATH=. .venv/bin/python -m render.incident --all
fi
PYTHONPATH=. .venv/bin/python -m render.web_assets ${EXTRA[@]+"${EXTRA[@]}"}
cd "$HERE"
node scripts/compress-meshes.mjs   # EXT_meshopt_compression for the staged GLB meshes (~5.9 MB -> ~1.1 MB)
npm run build
echo "[web] built $HERE/dist  (preview: cd web && npm run preview)"
