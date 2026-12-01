#!/usr/bin/env bash
# macOS wrapper: run a command inside a linux/amd64 container that can execute the QNX SDP 8.0 Linux host tools
# (qcc, mkifs, secpolcompile, mkqnximage). Image: qnx/docker/Dockerfile ("lockstep-qnx", a lean variant of QNX's
# docker-mac, https://gitlab.com/qnx/projects/docker-mac). ~/qnx800 (ro), ~/.qnx and the repo are mounted at the
# same paths, so repo paths are identical inside and outside.
#   bash qnx/docker_build.sh build            # == qnx/build.sh inside the container
#   bash qnx/docker_build.sh image            # == qnx/mkimage.sh inside the container
#   bash qnx/docker_build.sh run -- CMD...    # any command with qnxsdp-env.sh sourced
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WHAT="${1:-build}"; shift || true
[ "${1:-}" = "--" ] && shift
QNX_SDP="${QNX_SDP:-$HOME/qnx800}"
IMAGE="${LS_QNX_IMAGE:-lockstep-qnx}"
[ -d "$QNX_SDP" ] || { echo "ERROR: $QNX_SDP missing (docs/SETUP_QNX.md). Nothing was built." >&2; exit 2; }
command -v docker >/dev/null && docker info >/dev/null 2>&1 || { echo "ERROR: Docker Desktop is not running." >&2; exit 2; }
# `docker image inspect` was seen to fail transiently right after a Docker Desktop VM restart, which triggered a
# rebuild that then hung on registry metadata; only build when no image with that tag is listed.
if [ -z "$(docker images -q "$IMAGE" 2>/dev/null)" ] && ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker build -t "$IMAGE" --platform linux/amd64 --build-arg USER_NAME="$(id -un)" \
    --build-arg USER_ID="$(id -u)" --build-arg GROUP_ID="$(id -g)" "$ROOT/qnx/docker"
fi
case "$WHAT" in
  build) CMD="bash qnx/build.sh" ;;
  image) CMD="bash qnx/mkimage.sh" ;;
  run)   CMD="$*" ;;
  *) echo "usage: $0 build|image|run -- CMD" >&2; exit 2 ;;
esac
TTY=(); [ -t 0 ] && TTY=(-t)
# Mount only what is needed (mounting all of $HOME made Docker Desktop's VM monitor crash under amd64 emulation).
exec docker run --rm ${TTY[@]+"${TTY[@]}"} --platform linux/amd64 -v "$QNX_SDP:$QNX_SDP:ro" -v "$HOME/.qnx:$HOME/.qnx" \
  -v "$ROOT:$ROOT" -w "$ROOT" -e HOME="$HOME" \
  -e QNX_SDP="$QNX_SDP" -e QNX_ARCH="${QNX_ARCH:-aarch64le}" -e LS_SECPOL="${LS_SECPOL:-secure}" \
  -e LS_WEIGHTS="${LS_WEIGHTS:-}" -e LS_CALIB="${LS_CALIB:-}" "$IMAGE" \
  bash -c "source '$QNX_SDP/qnxsdp-env.sh' >/dev/null && $CMD"
