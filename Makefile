# Lockstep — top-level build (DEVOPS owns; see docs/CONTRACTS.md §10).
#
# Every target either does real work or fails with a clear message that names the
# missing piece and its owner. Nothing here fabricates a result.
#
#   make help        list targets
#   make setup       uv venv + pinned deps (requirements.lock) + MuJoCo Menagerie SO-101
#   make core        host C libs/binaries (delegates to core/ and runtime/)   -> build/host/
#   make data        seeded expert demonstrations (ml/data/*.npz) for `make limits`, train and the limits tests
#   make test        C tests + pytest; writes build/test-results/ledger_entry.json
#   make demo-host   end-to-end multi-process run over real sockets          -> build/demo/
#                    (EVIDENCE=1 -> evidence/demo/, only when you mean to refresh committed evidence)
#   make coverage    [HOST] line coverage: pytest-cov + clang --coverage/llvm-cov  -> build/coverage/
#                    (EVIDENCE=1 -> evidence/ci/coverage*.json, re-derived by make verify; badges via make readme)
#   make docker-demo one-command host demo in Docker (no QNX): demo-host + test + verify + summary
#   make verify      re-check committed evidence (hash chains, SHA256SUMS, stats); no QNX needed
#   make recgate     [HOST] pre-registered conformal recoverability gate (evalx/preregistration_v2.yaml): collect
#                    help_train2 -> train head -> collect cal2 -> freeze D*/q_alpha (LSHELP03) -> collect test2 ->
#                    evaluate -> evidence/eval/recgate.json + evidence/{recgate_summary,frontier,breakeven}.json
#   make recgate-prereg  lock evalx/preregistration_v2.yaml (refuses to relock silently)
#   make recgate-evidence  rewrite the recgate evidence files from build/evalx/recgate/result.json + SHA256SUMS
#   make evidence    regenerate evidence/ (EVAL) + SHA256SUMS + test ledger + JUDGE.md + README numbers
#   make site        build the static site (web/)
#   make devpost     render devpost/*.md {{summary.*}} tokens -> devpost/rendered/ (checked by make verify)
#   make qnx-lanes   reproduce every committed QNX lane (QNX 8.0 x86_64 guest, QEMU TCG); needs the QNX SDP 8.0
#   make qnx-open-vs-secure   same hostile actions on the open and the secure image (part of qnx-lanes)
#   make qnx-build / qnx-image / qnx-run   need the QNX SDP 8.0 (docs/SETUP_QNX.md); QNX_ARCH defaults to x86_64

SHELL        := /bin/bash
.SHELLFLAGS  := -eu -o pipefail -c
.DEFAULT_GOAL := help

ROOT      := $(abspath .)
VENV      ?= .venv
PY        ?= $(VENV)/bin/python
PYRUN     := PYTHONPATH=$(ROOT) $(PY)
UV        ?= uv
PYVER     ?= 3.12
BUILD_DIR ?= $(ROOT)/build/host
# make predefines CC=cc, so `?=` would never apply; use clang unless the user/env set CC.
ifeq ($(origin CC),default)
CC := clang
endif
# Sanitizers: make test-c SAN=address,undefined  (passed through to sub-builds)
SAN       ?=
SEED      ?= 1
QNX_SDP   ?= $(HOME)/qnx800
# Every committed QNX log is from the x86_64 guest (QEMU TCG); aarch64le only cross-builds (no QEMU-virt BSP installed).
QNX_ARCH  ?= x86_64
OS        := $(shell uname -s)

# Lock file: universal by default; Linux CI/Docker use the CPU-only torch lock.
LOCK      ?= requirements.lock
TORCH_BACKEND ?=

SUBMAKE_VARS := BUILD_DIR=$(BUILD_DIR) CC=$(CC) SAN=$(SAN)

# $(call need,<path>,<owner/what>) -> fail clearly if a file/dir is missing
define need
	@if [ ! -e "$(1)" ]; then \
	  echo "ERROR: '$(1)' does not exist yet ($(2))." >&2; \
	  echo "       This target cannot run until it is provided. Nothing was faked." >&2; \
	  exit 2; fi
endef

.PHONY: live docker-live hazards coverage-matrix recgate recgate-prereg recgate-evidence
.PHONY: help setup lock lock-check assets core core-lib runtime-host test test-c test-py \
        sanitize coverage fuzz train eval eval-smoke demo-host data limits gate-envelope evidence sums ledger judge readme \
        devpost render site verify licence-guard ci badges docker-host docker-demo qnx-check qnx-build qnx-image qnx-run qnx-lanes qnx-open-vs-secure clean distclean

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN{FS=":.*?## "}{printf "  \033[1m%-14s\033[0m %s\n",$$1,$$2}'

# ---------------------------------------------------------------- environment
setup: ## uv venv + pinned deps + Menagerie SO-101 assets
	@command -v $(UV) >/dev/null || { echo "ERROR: uv not found (https://docs.astral.sh/uv/)"; exit 2; }
	@[ -x "$(PY)" ] || $(UV) venv --python $(PYVER) $(VENV)
	$(UV) pip install --python $(PY) -r $(LOCK) $(if $(TORCH_BACKEND),--torch-backend $(TORCH_BACKEND),)
	@$(MAKE) --no-print-directory assets

assets: ## fetch pinned MuJoCo Menagerie SO-101 (sim/fetch_assets.py)
	@if [ -f sim/fetch_assets.py ]; then $(PYRUN) -m sim.fetch_assets; \
	 else echo "NOTE: sim/fetch_assets.py not present yet (SIM owns) — skipping asset fetch"; fi

lock: ## re-pin Python deps (universal + linux-cpu locks)
	$(UV) pip compile pyproject.toml --universal --python-version $(PYVER) -o requirements.lock
	$(UV) pip compile pyproject.toml --torch-backend cpu --python-platform x86_64-manylinux_2_28 \
	  --python-version $(PYVER) -o requirements-linux-cpu.lock

lock-check: ## fail if the locks are stale w.r.t. pyproject.toml
	$(PYRUN) -m tools.lock_check

# ---------------------------------------------------------------- C (host shim)
core: core-lib runtime-host ## build host C libs + binaries into build/host/

core-lib:
	$(call need,core/Makefile,SYS owns core/: expected 'make -C core' to build libls_core into BUILD_DIR)
	@mkdir -p $(BUILD_DIR)
	$(MAKE) -C core $(SUBMAKE_VARS)

runtime-host: core-lib
	$(call need,runtime/Makefile,SYS owns runtime/: expected 'make -C runtime host')
	$(MAKE) -C runtime host $(SUBMAKE_VARS)

# ---------------------------------------------------------------- tests
test: ## C tests + pytest (+ per-test ledger entry, failures included)
	$(PYRUN) -m tools.run_tests --san "$(SAN)" --cc "$(CC)" --build-dir "$(BUILD_DIR)"

test-c: ## C tests only (core + runtime)
	$(PYRUN) -m tools.run_tests --only c --san "$(SAN)" --cc "$(CC)" --build-dir "$(BUILD_DIR)"

test-py: ## pytest only
	$(PYRUN) -m tools.run_tests --only py --build-dir "$(BUILD_DIR)"

sanitize: ## C tests under ASan+UBSan (separate build dir)
	$(MAKE) --no-print-directory test-c SAN=address,undefined BUILD_DIR=$(ROOT)/build/host-san

# Coverage: separate -O0 --coverage build (build/host-cov) so the normal/sanitizer builds are untouched. pytest-cov is
# pinned here rather than in the locks: it is a CI/reporting tool, not a runtime dependency.
COV_PKGS   ?= pytest-cov==6.0.0 coverage==7.6.10
COV_BUILD  ?= $(ROOT)/build/host-cov
# -DLS_COVERAGE (coverage build only): runtime/plat_posix.c flushes counters on SIGTERM and lets a confined policy
# write its .gcda files beneath this build dir (Linux Landlock); never set for the normal/sanitizer builds.
COV_ENV    := CFLAGS="-O0 -g --coverage -DLS_COVERAGE" LDFLAGS="--coverage"
coverage: ## [HOST] Python (pytest-cov) + C (llvm-cov) line coverage -> build/coverage/ (EVIDENCE=1 -> evidence/ci/)
	@$(PY) -c "import pytest_cov" 2>/dev/null || $(UV) pip install --python $(PY) $(COV_PKGS)
	rm -rf $(COV_BUILD) build/coverage && mkdir -p build/coverage
	$(COV_ENV) $(MAKE) --no-print-directory -C runtime host BUILD_DIR=$(COV_BUILD) CC=$(CC)
	$(COV_ENV) $(MAKE) --no-print-directory -C core test BUILD_DIR=$(COV_BUILD) CC=$(CC)
	$(COV_ENV) $(MAKE) --no-print-directory -C runtime test BUILD_DIR=$(COV_BUILD) CC=$(CC)
	@# a failing test still yields a report (collected below), but the target fails and EVIDENCE=1 is refused
	rc=0; BUILD_DIR=$(COV_BUILD) PYTHONPATH= $(PY) -P -m pytest -q -p no:cacheprovider --cov \
	  --cov-report=json:build/coverage/py-raw.json --cov-report=html:build/coverage/py-html \
	  --cov-report=term:skip-covered || rc=$$?; \
	$(PYRUN) -m tools.coverage collect --build-dir $(COV_BUILD); \
	if [ $$rc != 0 ]; then echo "ERROR: pytest failed (rc=$$rc) under coverage; report written, not committed" >&2; exit $$rc; fi
	@if [ "$(EVIDENCE)" = 1 ]; then $(PYRUN) -m tools.coverage evidence && $(PYRUN) -m tools.sha256sums write evidence/ci \
	  && $(PYRUN) -m tools.readme_numbers; fi

FUZZ_SECONDS ?= 60
fuzz: ## libFuzzer on the STS parser (needs LLVM clang with libFuzzer; Apple clang lacks it)
	@h=""; for f in fuzz/fuzz_sts.c tests/c/fuzz_sts.c core/fuzz_sts.c; do [ -f $$f ] && h=$$f && break; done; \
	if [ -z "$$h" ]; then echo "ERROR: no STS fuzz harness (fuzz/fuzz_sts.c) yet — SYS owns; add fuzz/fuzz_sts.c" >&2; exit 2; fi; \
	mkdir -p build/fuzz build/fuzz/corpus; \
	$(CC) -std=c11 -g -O1 -ffp-contract=off -fsanitize=fuzzer,address,undefined -Icore $$h core/sts_proto.c -o build/fuzz/fuzz_sts; \
	seeds=""; [ -d fuzz/corpus ] && seeds=fuzz/corpus; \
	./build/fuzz/fuzz_sts -max_total_time=$(FUZZ_SECONDS) -print_final_stats=1 build/fuzz/corpus $$seeds

# ---------------------------------------------------------------- ML / eval (owners: ML, EVAL)
train: ## train the policy ensemble (ML)
	$(call need,ml/train.py,ML owns ml/)
	$(PYRUN) -m ml.train

eval: ## full host evaluation (EVAL)
	$(call need,evalx/run.py,EVAL owns evalx/)
	$(PYRUN) -m evalx.run

eval-smoke: ## short host regression/eval smoke run (CI)
	$(call need,evalx/run.py,EVAL owns evalx/)
	$(PYRUN) -m evalx.run --smoke

DATA_NPZ := ml/data/demos_nominal_400.npz
$(DATA_NPZ):
	$(PYRUN) -m ml.datagen --n 400 --dist nominal --sigma 0.01 --seed0 100000 --out $(DATA_NPZ)

data: $(DATA_NPZ) ## seeded expert demonstrations -> ml/data/demos_nominal_400.npz (input of `make limits` / train)

limits: data ## regenerate core/so101_limits.h (gate workspace box + chunk limits) from ml/data/*.npz
	$(MAKE) -C core limits

gate-envelope: ## [HOST] audit v1's sent rows against the legacy vs data-derived gate envelope -> build/gate_envelope.json
	$(PYRUN) -m tools.gate_envelope --oracle

render: ## offscreen MuJoCo clips (FRONT)
	$(call need,render/make_clips.py,FRONT owns render/)
	$(PYRUN) -m render.make_clips

# ---------------------------------------------------------------- end-to-end host demo
DEMO_CONFIG ?= tools/demo_host.yaml
EVIDENCE ?= 0
demo-host: core ## multi-process host run over real sockets -> build/demo/ (EVIDENCE=1 -> evidence/demo/)
	$(PYRUN) -m tools.demo_host --config $(DEMO_CONFIG) --seed $(SEED) \
	  $(if $(filter 1,$(EVIDENCE)),--set out_dir=$(ROOT)/evidence/demo,)

live: core ## the whole site, live, on one URL: http://127.0.0.1:8765 (builds web/dist first if missing; LIVE_HOST, LIVE_PORT)
	@[ -f web/dist/index.html ] || LOCKSTEP_SKIP_RENDER=1 bash web/build.sh
	$(PYRUN) -m tools.live_server --host $(or $(LIVE_HOST),127.0.0.1) --port $(or $(LIVE_PORT),$(PORT),8765)

# ---------------------------------------------------------------- evidence & docs
evidence: ## regenerate evidence (EVAL) then sums, ledger, JUDGE.md, README numbers
	$(call need,evalx/evidence.py,EVAL owns evalx/: expected 'python -m evalx.evidence' to write evidence/)
	$(PYRUN) -m evalx.evidence
	@$(MAKE) --no-print-directory coverage-matrix ledger sums hazards judge readme devpost

sums: ## (re)write SHA256SUMS for every evidence leaf dir
	$(PYRUN) -m tools.sha256sums write evidence

ledger: ## append latest test run (build/test-results) to evidence/ci/test_ledger.jsonl
	$(PYRUN) -m tools.test_ledger append

coverage-matrix: ## scenario coverage of the release gate (kinds, pairs, holes) -> evidence/eval/coverage.json
	$(PYRUN) -m evalx.coverage

hazards: ## generate docs/HAZARDS.md (hazard table) from the host and QNX fault matrices
	$(PYRUN) -m tools.hazards

judge: ## generate docs/JUDGE.md (deterministic)
	$(PYRUN) -m tools.judge_md

readme: ## fill README headline numbers + badges (docs/badges/*.svg) from evidence/
	$(PYRUN) -m tools.readme_numbers

badges: readme ## alias: README badges are regenerated by `make readme` (tools/badges.py)

devpost: ## render devpost/*.md {{summary.*}} tokens from evidence/summary.json -> devpost/rendered/
	$(PYRUN) -m tools.render_devpost

recgate-prereg: ## lock evalx/preregistration_v2.yaml -> evidence/eval/prereg_v2.lock.json (P0 recoverability gate)
	$(PYRUN) -m evalx.recgate prereg

recgate: core ## [HOST] pre-registered recoverability gate end to end (cached steps; long: ~15 min with 10 workers)
	$(PYRUN) -m evalx.recgate all
	@$(MAKE) --no-print-directory sums

recgate-evidence: ## rewrite evidence/{eval/recgate,recgate_summary,frontier,breakeven}.json from build/evalx/recgate/
	$(PYRUN) -m evalx.recgate evidence
	@$(MAKE) --no-print-directory sums

verify: ## re-check evidence: hash chains, SHA256SUMS, recomputed stats, QNX log scrub
	$(PYRUN) -m tools.verify evidence

licence-guard: ## no QNX SDP artefacts in repo/evidence; no timing keys in QNX logs
	bash tools/licence_guard.sh

site: ## build static site from web/ (FRONT): render clips, stage evidence + GLB, vite build -> web/dist (FRONT-3)
	$(call need,web/build.sh,FRONT owns web/)
	bash web/build.sh

ci: ## run the local equivalent of .github/workflows/ci.yml (no libFuzzer on macOS)
	$(MAKE) --no-print-directory core
	$(MAKE) --no-print-directory test
	$(MAKE) --no-print-directory sanitize
	bash tools/licence_guard.sh
	$(MAKE) --no-print-directory verify
	$(PYRUN) -m tools.judge_md --check
	$(PYRUN) -m tools.readme_numbers --check
	$(PYRUN) -m tools.render_devpost --check

# ---------------------------------------------------------------- Docker (host only, no QNX)
DOCKER       ?= docker
DOCKER_IMAGE ?= lockstep-host
docker-host: ## build the host-only image (docker/host.Dockerfile; no QNX SDP inside)
	@command -v $(DOCKER) >/dev/null || { echo "ERROR: docker not found" >&2; exit 2; }
	$(DOCKER) build -f docker/host.Dockerfile -t $(DOCKER_IMAGE) .

docker-demo: docker-host ## one command, no QNX, no setup: demo-host + test + verify + summary in a container
	$(DOCKER) run --rm $(DOCKER_IMAGE)

docker-live: docker-host ## the live server in a container on http://127.0.0.1:8765 (open the site's Live run)
	$(DOCKER) run --rm -p 127.0.0.1:8765:8765 $(DOCKER_IMAGE) make live LIVE_HOST=0.0.0.0

# ---------------------------------------------------------------- QNX (SYS owns qnx/)
qnx-check:
	@if [ ! -d "$(QNX_SDP)" ]; then \
	  echo "QNX SDP 8.0 not found at $(QNX_SDP)." >&2; \
	  echo "  Install it with your own free QNX Everywhere licence: see docs/SETUP_QNX.md" >&2; \
	  echo "  (or set QNX_SDP=/path/to/qnx800). Host targets (make test/demo-host/verify) work without it." >&2; \
	  exit 2; fi

qnx-build: qnx-check ## cross-compile rt-core/policy/console for QNX (QNX_ARCH=x86_64 default)
	$(call need,qnx/build.sh,SYS owns qnx/)
	QNX_SDP=$(QNX_SDP) QNX_ARCH=$(QNX_ARCH) bash qnx/build.sh

qnx-image: qnx-check ## build the secure IFS image (mkqnximage --secpol)
	$(call need,qnx/mkimage.sh,SYS owns qnx/)
	QNX_SDP=$(QNX_SDP) QNX_ARCH=$(QNX_ARCH) bash qnx/mkimage.sh

qnx-run: qnx-check ## boot the image in QEMU and run the target lane; then scrub-check logs
	$(call need,qnx/run_qemu.sh,SYS owns qnx/)
	QNX_SDP=$(QNX_SDP) QNX_ARCH=$(QNX_ARCH) bash qnx/run_qemu.sh
	bash tools/licence_guard.sh

qnx-lanes: qnx-check ## reproduce every committed QNX lane in evidence/qnx/ (x86_64 guest, QEMU TCG; qnx/lanes.sh)
	$(call need,qnx/lanes.sh,SYS owns qnx/)
	QNX_SDP=$(QNX_SDP) bash qnx/lanes.sh

qnx-open-vs-secure: qnx-check ## same hostile actions on the open and the secure image -> evidence/qnx/open_vs_secure.json
	$(call need,qnx/open_vs_secure.sh,SYS owns qnx/)
	QNX_SDP=$(QNX_SDP) bash qnx/open_vs_secure.sh
	bash tools/licence_guard.sh

# ---------------------------------------------------------------- housekeeping
clean: ## remove build outputs
	rm -rf build
	@[ -f core/Makefile ] && $(MAKE) -C core clean || true
	@[ -f runtime/Makefile ] && $(MAKE) -C runtime clean || true

distclean: clean ## also remove venv and third_party assets
	rm -rf $(VENV) third_party
