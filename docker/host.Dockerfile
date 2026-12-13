# syntax=docker/dockerfile:1
# Lockstep host side (Linux x86_64/arm64): one command, no QNX, no local setup.
#
#   docker build -f docker/host.Dockerfile -t lockstep-host . && docker run --rm lockstep-host
#   (or: make docker-demo)
#
# The default command (docker/host-demo.sh) runs the real multi-process host demo over real sockets, verifies its
# hash-chained logs, runs the C + Python tests, re-derives every committed evidence number (`make verify`), runs the
# licence guard, and prints a summary. Other entry points:
#   docker run --rm lockstep-host make test verify
#   docker run --rm lockstep-host make coverage
#   docker run --rm -p 127.0.0.1:8765:8765 lockstep-host make live LIVE_HOST=0.0.0.0   (or: make docker-live)
#     -> the whole site, live, on http://127.0.0.1:8765 (this is also what deploy/cloudrun.sh runs)
#
# NO QNX inside: no SDP, no qcc, no IFS/disk images. The committed QNX logs under evidence/qnx/ are re-checked,
# not re-produced; the build fails if any QNX SDP artefact made it into the context (see the guard step below).
# Base images are pinned by digest (resolved 2026-12-01).

FROM ghcr.io/astral-sh/uv:0.6.14@sha256:3362a526af7eca2fcd8604e6a07e873fb6e4286d8837cb753503558ce1213664 AS uv
# Node only to build the site (web/dist) into the image, so `make live` serves the whole live site on one URL.
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS nodejs

FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
ARG DEBIAN_FRONTEND=noninteractive
# clang/make for the C host shim; llvm for llvm-cov (make coverage); git for the pinned Menagerie sparse checkout;
# OSMesa/EGL so MuJoCo can render headless on CPU.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates clang llvm make git python3 \
        libosmesa6 libegl1 libgl1 libglx-mesa0 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
COPY --from=nodejs /usr/local/bin/node /usr/local/bin/node
COPY --from=nodejs /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && node --version && npm --version

ENV CC=clang \
    MUJOCO_GL=osmesa \
    PYOPENGL_PLATFORM=osmesa \
    PYTHONHASHSEED=0 \
    UV_LINK_MODE=copy \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    LS_RUN_DIR=/tmp/lockstep \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1

# Run as an unprivileged user: root ignores file modes, so the host-shim confinement tests (0600 takeover token,
# rt_core's permission checks) would wrongly "succeed" as attacks under root.
RUN useradd -m -u 10001 lockstep && mkdir -p /src /opt/uv-python && chown lockstep:lockstep /src /opt/uv-python
USER lockstep
WORKDIR /src
# Dependency layer first (cache-friendly): only the lock files.
COPY --chown=lockstep:lockstep requirements-linux-cpu.lock requirements.lock pyproject.toml ./
RUN uv venv --python 3.12 .venv \
 && uv pip install --python .venv/bin/python -r requirements-linux-cpu.lock --torch-backend cpu

# Assets layer: the pinned Menagerie SO-101 (depends only on the fetch script).
COPY --chown=lockstep:lockstep sim/__init__.py sim/fetch_assets.py sim/
COPY --chown=lockstep:lockstep Makefile ./
RUN make assets

COPY --chown=lockstep:lockstep . .
# Guard: no QNX SDP material in the image (names, images, traces, QNX ELF binaries), then the deep scan
# (tools/qnx_log_check.py: evidence binaries + timing in QNX logs). Fails the build, nothing is faked.
RUN bad=$(find / -xdev \( -name 'qnx800' -o -name '.qnx' -o -name '*.ifs' -o -name '*.kev' -o -name '*.qcow2' \
              -o -name 'qcc' -o -name 'mkqnximage' -o -name 'procnto*' \) -not -path '/proc/*' 2>/dev/null || true); \
    if [ -n "$bad" ]; then echo "QNX SDP artefacts in image:"; echo "$bad"; exit 1; fi; \
    PYTHON=.venv/bin/python bash tools/licence_guard.sh \
 && make core
# The site, built from this image's own evidence (no clip rendering): `make live` serves it with the live API.
RUN LOCKSTEP_SKIP_RENDER=1 bash web/build.sh

# `make live` (tools/live_server.py) listens here when the container is started with it (make docker-live).
EXPOSE 8765
CMD ["bash", "docker/host-demo.sh"]
