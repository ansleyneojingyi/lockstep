<!--
Devpost submission text for the SECOND entry (category Low-level Software). Owner: BD.
Rendered by `make devpost` into devpost/rendered/sts_resmgr_devpost.md; paste the RENDERED file.
This entry is about the driver and the codelab, not about Lockstep. It has no {{summary.*}} tokens: every output
quoted below is copied verbatim from a real run and checked by tests/py/test_bd_codelab.py:
  [HOST] lines come from `./check.sh` (devpost/codelab/qnx-servo-bus-driver/src), run by `make test`;
  [QNX] lines come from evidence/qnx/codelab-x86_64/transcript.json (qnx/codelab_lane.py, QNX 8.0 x86_64 guest, QEMU TCG).
Placeholders the repo owner fills at submission: https://github.com/ansleyneojingyi/sts-resmgr (the public sts-resmgr repo pushed from
build/sts-resmgr-repo, see tools/make_sts_repo.sh), https://github.com/qnx/codelabs/pull/143 (the qnx/codelabs pull request),
{{link.sts_video}} (the video). No QNX timing or performance figures anywhere (QNX Everywhere licence §4.6(i)).
-->

# Project name
sts-resmgr: Feetech STS serial-bus servo driver as a QNX 8.0 resource manager, with a byte-level emulator and codelab

# Elevator pitch (≤ 140 characters)
Low-cost robot arms run on Feetech STS servos. sts-resmgr makes the bus files on QNX 8.0, and a codelab teaches it with no robot needed.

<!-- 136 characters; recount after any edit -->

# Category
Low-level Software

# Built with
c, qnx-8.0, qnx-resource-manager, qcc, devctl, posix-termios, qemu, python

# Try it out
- Repository (Apache-2.0): https://github.com/ansleyneojingyi/sts-resmgr
- Codelab pull request to qnx/codelabs: https://github.com/qnx/codelabs/pull/143
- No hardware, no QNX needed for the first half: `cd src && ./check.sh` (host compiler and Python 3 only)

# Codelab
https://github.com/qnx/codelabs/pull/143

---

# About the project

**Labels: [HOST] = run on macOS (Apple Silicon) with the host compiler; [QNX] = run on QNX 8.0, an x86_64 guest in QEMU (TCG, software emulation). There is no real servo in any of it: the bus is our byte-level emulator. The aarch64 build is cross-compiled only, not booted.**

## Inspiration
The cheapest robot arms people actually build today (the open-source SO-100 and SO-101 among them) are six Feetech STS3215 servos on one half-duplex serial line. Every one of them is driven from Python on Linux. There is no QNX driver for this bus, so anyone who wants a QNX-based controller for one of these arms starts by reverse-reading a Python SDK. We wrote the driver, and then the tutorial we wished we had had.

## What it does
**sts-rm** is a QNX 8.0 resource manager that turns a Feetech STS bus into files:

```text
/dev/sts/servo1   cat it to read the servo; echo "goal 2600" to move it; or devctl()
/dev/sts/servo2
...
/dev/sts/bus      the driver's own counters: packets, timeouts, retries, checksum errors
```

Any QNX program, including a shell one-liner, can now read and move a servo. On the target [QNX]:

```text
# cat /dev/sts/servo1
id=1 pos=2048 speed=0 load=0 err=0x00
# echo goal 2600 > /dev/sts/servo1
# cat /dev/sts/servo1
id=1 pos=2088 speed=800 load=552 err=0x00
```

It comes with three other pieces:

- **sts_emu.py**, a byte-level emulator of six STS servos (Python 3 standard library). It is a TCP server; QEMU connects a guest UART to it, so the QNX driver reads and writes real serial bytes. It is deterministic (no wall clock) and can inject faults on request: a flipped checksum on every Nth reply, garbage bytes on the line, or a servo that never answers.
- **stsctl**, the same protocol code as a command-line tool that runs on the host *and* on QNX (`scan`, `hexping`, `read`, `goal`), plus **servo_wave**, a small `devctl()` client.
- **A 14-step codelab** for qnx/codelabs, "Drive a robot arm's servo bus from QNX 8.0, no robot needed": the protocol byte by byte, a checksum exercise with a checker, fault injection with "predict, then try", building with `qcc`, the resource manager, a `devctl()` exercise, deliberately breaking the bus, troubleshooting, and a closing "what you learned" step.

## How we built it
- **Protocol (`sts.c`, `sts.h`).** Packet builder and a streaming parser for the Feetech protocol (`FF FF id len instr params checksum`). The parser resynchronises on line noise byte by byte instead of dropping the whole buffer, and counts checksum errors and resync bytes. Unit-tested on the host.
- **Bus (`bus.c`).** Opens `/dev/serN` raw with `termios`, and reads with QNX's `readcond()`, which gives a serial read a minimum byte count and a timeout in one call. Every transaction retries on a lost or corrupted reply and gives up with `ETIMEDOUT` after three attempts. The same file can use a TCP socket with `poll()` instead (`-b tcp:HOST:PORT`) for targets without a spare UART.
- **Resource manager (`sts_rm.c`).** `iofunc`/`dispatch` based, one node per servo that answered the start-up scan plus `/dev/sts/bus`. `io_read` renders the servo's state as one line of text, `io_write` parses `goal N` / `torque 0|1`, `io_devctl` handles `DCMD_STS_GET_STATE`, `_SET_GOAL` and `_SET_TORQUE` (`sts_devctl.h`). A bus error reaches the client as the `errno` of its own `read()`, exactly as from a kernel driver. Single-threaded on purpose: only one bus transaction is ever in flight, so the bus needs no lock.
- **Build.** Plain `make` on the host; `make qnx` with `qcc -Wall -Wextra -Werror` for x86_64 and aarch64le (`-Vgcc_ntox86_64`, `-Vgcc_ntoaarch64le`) [QNX].
- **Target lane.** A script boots a stock `mkqnximage` image (default options plus our three binaries) in QEMU with the emulator on COM2, types every QNX command of the codelab into the console and records the output. The codelab quotes those outputs verbatim; a test fails if the codelab quotes a host output that a fresh run of the checker does not produce.

## What we proved, and where
| Claim | Evidence |
|---|---|
| The host part works from a fresh copy: `./check.sh` prints 14 PASS lines and `ALL CHECKS PASSED` [HOST] | `src/check.sh`; re-run by the test suite on every `make test` |
| The driver builds warning-free with `qcc` for both architectures [QNX] | `make qnx`, `-Wall -Wextra -Werror`; the captured compiler lines are in the transcript |
| On QNX 8.0 the driver finds all six emulated servos on `/dev/ser2` and publishes `/dev/sts/servo1` … `servo6` and `/dev/sts/bus` [QNX] | transcript: `6 servo(s) answered`, `sts-rm: 6 servo(s) on /dev/ser2` |
| A `devctl()` client moves a servo through three goals [QNX] | transcript: `goal 2448 -> pos 2448 after 4 reads` |
| A corrupted reply is detected and retried [QNX] | transcript: `tx=11 rx=10 timeouts=0 retries=1 chk_errors=1 resync_bytes=0 stray=0` |
| An unplugged servo gives the client an error, not a hang [QNX] | transcript: `cat: /dev/sts/servo3: Connection timed out` |
| Killing the driver under an open client kills only the driver [QNX] | transcript: `servo_wave: GET_STATE: No such process`, then `target still answering` |

The transcript is `evidence/qnx-x86_64/transcript.json` in the sts-resmgr repository. All counts above are our own pass/fail and packet counters, not timings; we publish no QNX timing or performance figures.

## Challenges we ran into
- **QEMU's plain `-serial tcp:` does not reconnect.** For the "break the bus" step the emulator has to restart with a fault option. We found (and the codelab now says) that with `-serial tcp:` every later `cat` times out, while `-chardev socket,…,reconnect-ms=1000` reconnects by itself and the driver keeps the same `/dev/ser2`.
- **One-wire echo.** Some USB adapters for this bus echo your own request back, and the echo looks like a reply with the wrong length. Our emulator does not echo; the troubleshooting section says how to handle it on real hardware, and that this driver does not do it yet.
- **Getting every output real.** We did not want a tutorial with invented console output. Every host output comes from a real run of the checker, every QNX output from the target lane, and a test keeps them in sync.

## Accomplishments that we're proud of
- We found no existing QNX driver for the Feetech STS servo bus and no servo-bus codelab for QNX, so this fills a real gap for the low-cost arms people build.
- A reader needs no robot and no serial adapter: the emulator stands in, byte for byte, including the faults.
- "Driver dies, client survives": the step that shows what a user-space driver on a microkernel buys you, on a real QNX target.

## What we learned
- A resource manager makes a device scriptable for free: `cat` and `echo` became our first test client.
- `readcond()` removes most of the timeout code a serial driver usually needs.
- Writing the checker before the prose kept the tutorial honest.

## What's next
- Run it on a real SO-101 arm with a Raspberry Pi 5 on QNX 8.0 (aarch64; the build is ready, the boot is not done).
- Sync-read of all six servos in one transaction, and echo cancellation for one-wire adapters.
- A secpol policy so that only one process type may open `/dev/sts/*` (the pattern our other entry, Lockstep, uses for its own arm path).

## How it relates to our other entry
Lockstep (Robotics & Medical) is a learned-robot evaluation loop whose real-time core contains its own STS packet code. sts-resmgr is a separate, general-purpose driver, emulator and tutorial that anyone can use without Lockstep. The two share the protocol knowledge, not the code or the claims.
