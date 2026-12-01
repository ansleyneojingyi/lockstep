# QNX notice

- **QNX** and related marks are trademarks of BlackBerry Limited. Lockstep is an independent hackathon
  project and is not affiliated with, sponsored or endorsed by QNX or BlackBerry.
- **Nothing from the QNX Software Development Platform is in this repository**: no SDP headers or
  libraries, no QNX binaries, no IFS/disk images, no raw kernel-event traces. Building or running the QNX
  lane (`make qnx-*`) requires each user's own QNX licence (for example the free, non-commercial
  *QNX Everywhere* licence) and a local SDP 8.0 install; see `docs/SETUP_QNX.md`.
- **No QNX performance data is published.** QNX target logs committed under `evidence/qnx/` are functional
  pass/fail records only, scrubbed of all timing (no wall-clock fields, durations, latencies, tick timings).
  `tools/licence_guard.sh` enforces this in CI and fails the build otherwise.
- Our own source code that *targets* QNX APIs (for example files under `runtime/` and `qnx/`) is original
  work licensed under Apache-2.0 (`LICENSE`). It compiles only against an SDP you obtain yourself.
- Figures are labelled **[HOST]** (host-shim build of the same C, on macOS/Linux) or **[QNX]**
  (QNX 8.0 x86_64 guest under QEMU TCG; aarch64 is cross-built only). Lockstep makes no safety, certification or compliance claim.
