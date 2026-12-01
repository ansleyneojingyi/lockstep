# DEVOPS research notes (build, CI, reproducibility, judge-facing evidence)

What we adopted, from where, and where we deliberately deviate. Read 2026-12-01.

## 1. Supply chain / provenance — SLSA "lite"
- **SLSA v1.0 Build track** (<https://slsa.dev/spec/v1.0/levels>): L1 = provenance exists; L2 = hosted build
  platform signs it; L3 = hardened builder. GitHub **artifact attestations**
  (`actions/attest-build-provenance`, Sigstore-backed, <https://github.blog/enterprise-software/devsecops/enhance-build-security-and-reach-slsa-level-3-with-github-artifact-attestations/>)
  give L2 out of the box. *Adopted:* `ci.yml` job `provenance` attests the host-binary tarball on pushes
  to `main`; verify with `gh attestation verify <file> -R <owner>/<repo>`. The action is now a wrapper over
  `actions/attest`; we pin v4.2.2 by SHA.
- **Pin actions by full commit SHA** (GitHub security hardening guide; OpenSSF Scorecard "Pinned-Dependencies").
  *Adopted:* every `uses:` is `owner/repo@<40-hex> # vX.Y.Z`, SHAs resolved with `gh api repos/<r>/commits/<tag>`.
  Least-privilege `permissions:` per workflow/job (`contents: read` default).
- *Cut (plan §5):* in-toto layouts, Ed25519 signing of evidence, JCS. Evidence integrity is instead
  `SHA256SUMS` per directory + the hash-chained decision logs + `make verify`.

## 2. Reproducible builds
- **reproducible-builds.org** (<https://reproducible-builds.org/docs/>): fixed timestamps via
  `SOURCE_DATE_EPOCH`, sorted archive members, normalised owner/mtime. *Adopted* for the release tarball
  (`tar --sort=name --mtime=@$SOURCE_DATE_EPOCH --owner=0 --group=0 --numeric-owner`).
- **Deterministic numerics** (CONTRACTS §1): `-ffp-contract=off`, no libm in the MLP, ReLU only — so
  host↔QNX parity is checkable bit-for-bit. CI builds with clang on Linux; the Mac uses Apple clang.
- **Python pins**: `uv pip compile` (<https://docs.astral.sh/uv/pip/compile/>). Two locks:
  `requirements.lock` (`--universal`, every platform) and `requirements-linux-cpu.lock`
  (`--torch-backend cpu --python-platform x86_64-manylinux_2_28`) so CI/Docker do not pull ~3 GB of CUDA
  wheels. `make lock-check` re-resolves and diffs. uv itself pinned to 0.6.14 (the version that wrote the
  locks) in CI and Docker.
- **Assets**: MuJoCo Menagerie pinned to a commit in `sim/fetch_assets.py` (SIM) via sparse, blob-filtered
  clone; CI caches it keyed on that file's hash. MuJoCo wheel pinned (4.0.1) in the locks.
- **Container**: `docker/host.Dockerfile` pins `ubuntu:24.04` and `ghcr.io/astral-sh/uv:0.6.14` **by digest**
  (resolved from the registries' manifest API), installs deps from the lock before copying sources
  (layer caching).

## 3. CI practice
- **uv on GitHub Actions** (<https://docs.astral.sh/uv/guides/integration/github/>): `astral-sh/setup-uv`
  with `enable-cache: true` and `cache-dependency-glob` on the lock file (uv's own cache, pruned by the action).
- **Headless MuJoCo** (<https://mujoco.readthedocs.io/en/stable/programming/index.html#using-mujoco-in-python>,
  dm_control README, TorchRL MuJoCo install notes): `MUJOCO_GL=egl` needs a GPU/vendor ICD; on CPU-only
  hosted runners use `MUJOCO_GL=osmesa` + `PYOPENGL_PLATFORM=osmesa` with `libosmesa6`. *Adopted.*
- **Sanitizers + fuzzing**: ASan+UBSan matrix leg for C tests; libFuzzer (`-fsanitize=fuzzer,address,undefined`)
  on the STS parser, 60 s per push, 30 min nightly; crashes uploaded as artifacts (OSS-Fuzz/ClusterFuzzLite
  practice of short PR fuzzing + longer batch fuzzing). Apple clang ships no libFuzzer runtime
  (verified: link fails with missing `libclang_rt.fuzzer_osx.a`), so fuzzing is CI-only.
- **Every CI job == a make target** so a judge can reproduce locally without `act`.

## 4. Judge-facing evidence (Telltale / Four-Eyes-style)
- Pattern seen in strong hackathon/assurance repos: a single generated index mapping each judging
  criterion to concrete `file:line` locations and committed artefacts, with an explicit list of what is
  *not* proven. Assurance-case practice (GSN / "claims-arguments-evidence", e.g. UL 4600 style) and
  requirements traceability matrices (DO-178C / ISO 26262 bidirectional traceability) motivate the
  REQ-ID → test → result chain. We borrow the *structure*, and make **no** compliance claim.
- *Adopted:* `docs/requirements.yaml` (criteria, QNX features F01–F15, REQ-IDs from CONTRACTS §4 etc.) →
  `tools/judge_md.py` → `docs/JUDGE.md`: criterion table, feature table (`QNX-EVIDENCE:Fnn` tags →
  file:line), traceability with latest outcome per test, proven/not-proven ledger, evidence inventory with
  sha256, licence note, 2-minute path. Deterministic (no dates/abs paths, sorted); CI fails on drift
  (`git diff --exit-code docs/JUDGE.md README.md`).
- **Per-commit test ledger incl. failures**: `make test` records every test id + outcome (no durations)
  keyed by commit + source-tree hash; `make ledger` appends to `evidence/ci/test_ledger.jsonl` and never
  deletes failing history. Rationale: showing red-then-green history is more credible than a single green.
- **README numbers are generated** from `evidence/summary.json` (`tools/readme_numbers.py`), each with its
  [HOST]/[QNX] label and raw source; `make verify` re-derives them (Wilson 95% and exact McNemar recomputed,
  cross-checked against `scipy.stats.binomtest` in tests).

## 5. Licence & honesty guard
- QNX SDP licence terms + CONTRACTS §11: no SDP files/binaries/images; no QNX timing. `tools/licence_guard.sh`
  fails on IFS/disk images, `.kev` traces, `qnx800/` trees, QNX ELF binaries, SDP-style headers, any
  executable inside `evidence/`, and timing keys/values in `evidence/qnx/**` (token rule, see
  change request DEVOPS-4). Runs in CI as its own job and inside `make verify`.

## 6. Cloud fallback
- AWS nested virtualization on virtual instances (Feb 2026; C8i/M8i/R8i, extended to C7i etc. Jun 2026):
  <https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/amazon-ec2-nested-virtualization.html>,
  <https://aws.amazon.com/about-aws/whats-new/2026/02/amazon-ec2-nested-virtualization-on-virtual>.
  GCP: <https://cloud.google.com/compute/docs/instances/nested-virtualization/enabling>.
- Key finding: KVM only accelerates same-arch guests; our QNX image is aarch64, so x86 nested virt helps
  only for an x86_64 QNX image; otherwise TCG (functional, slow — acceptable since no timing is published)
  or `c7g.metal` (aarch64 KVM). Details and costs in `docs/CLOUD.md`.
- Pricing sources (third-party aggregators, verify before use): c8i.xlarge ≈ $0.187/h
  (<https://compute.doit.com/spot/us-east-1/c8i.xlarge>), c7g.metal ≈ $2.32/h
  (<https://instances.vantage.sh/aws/ec2/c7g.metal>).

## 7. Found problems (filed)
- Repo-root package `py/` shadows pytest's internal `py` module → pytest crashes under `PYTHONPATH=.`
  (change request DEVOPS-1).
- Hackathon judging criteria used for the JUDGE.md criterion table: technological implementation, design,
  potential impact, quality of idea (press release for the QNX Global Hackathon), plus the
  "best use of QNX-specific technologies" category. Re-check against qnx.devpost.com rules page by hand.
