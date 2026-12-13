# Setting up the QNX 8.0 lane (about 30–45 min)

The host lane (`make setup test demo-host verify`) needs nothing from QNX. Only the QNX 8.0 target lane needs the
QNX Software Development Platform (SDP) 8.0, which comes with a personal, free, non-commercial **QNX Everywhere**
licence. Every step that needs a login is yours to do; no script in this repo asks for or stores credentials.

**What the committed QNX evidence is.** Every log under `evidence/qnx/` comes from a QNX 8.0 **x86_64** guest
under QEMU **TCG** (pure emulation). On an Apple Silicon Mac, HVF cannot accelerate an x86_64 guest, so TCG is the
only option; on an x86_64 Linux host the same image also runs with KVM. aarch64 (`aarch64le`) is
**cross-compiled only**: no aarch64 image has been booted, because the QEMU-virt startup (`startup-qemu-virt`) is
not part of the installed SDP. We publish functional pass/fail and event order only, never timing.

## 1. Docker (macOS only)
QNX's build tools for macOS run in a Linux container (`qnx/docker_build.sh`, a lean variant of QNX's
[docker-mac](https://gitlab.com/qnx/projects/docker-mac)). Start **Docker Desktop** and wait for "Engine running".
On Linux, the SDP runs natively and Docker is not needed.

## 2. Get the free QNX licence (QNX Everywhere)
1. Go to **https://www.qnx.com/getqnx**. Sign in, or create a free **myQNX** account (the licence is personal and
   non-commercial).
2. Request the **QNX Everywhere / SDP 8.0 non-commercial licence**. It can take up to about an hour to appear in
   your account (myQNX → *My Licenses*).

## 3. Install the SDP 8.0
1. From myQNX **Downloads**, install **QNX Software Center (QSC)** for your host OS.
2. Open QSC → sign in → **Add licence / Deploy licence** (choose the QNX Everywhere licence).
3. QSC → **Install New Packages** → **QNX Software Development Platform 8.0** (latest 8.0.x) into the default
   folder **`~/qnx800`**.
4. Make sure the **x86_64** target, *mkqnximage* and the *QNX Security Policy tools* are included (the aarch64le
   target is optional: it is only used for the cross-compile check).
5. Check:
   ```bash
   ls ~/qnx800 && ls ~/.qnx/license
   ```
   Both should list files. A different install path works with `QNX_SDP=/path/to/qnx800`.

## 4. Build and run the lane
```bash
make qnx-build      # qcc cross-compile of rt-core, policy, console, probes (QNX_ARCH=x86_64 is the default)
make qnx-image      # secure IFS image: mkqnximage --secpol with the merged policy in qnx/secpol/
make qnx-run        # boot it in QEMU (TCG) and run the target lane; logs are scrubbed and licence-checked
make qnx-lanes      # reproduce every committed lane in evidence/qnx/ (secure, open/secpolgenerate, faults, codelab)
```
`QEMU_ACCEL=kvm` selects KVM on an x86_64 Linux host; the default (and the only option on an Apple Silicon Mac)
is TCG. Details, findings made on the target and the per-feature evidence: `docs/QNX_BUILD.md`.
Never commit an image, a `.kev` trace or anything from `~/qnx800`: `make licence-guard` fails if you do.

## 5. Licence questions (optional)
If you plan to publish logs or run QNX in CI, you can ask **licensing@qnx.com** from the email address of your
myQNX account, for example:
> I'm using the free non-commercial QNX Everywhere licence. May I (a) publish functional pass/fail logs (no
> timing or performance numbers) produced on QNX 8.0 in QEMU in a public GitHub repository, and (b) run QNX in
> QEMU on my own machine as a self-hosted CI runner?
