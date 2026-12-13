# Building and running Lockstep on QNX 8.0 (SYS)

Labels: [HOST] = macOS/Linux host-shim build, [QNX] = QNX 8.0 guest in QEMU on this Mac.

## Status (2026-12-01, QNX-2 re-run with help head + data-derived gate)

| Step | Result |
|---|---|
| qcc cross-compile, aarch64le and x86_64, `-Wall -Wextra -Werror` | **done** (`bash qnx/build.sh`; core sources = `core/Makefile` SRCS, incl. `temporal_ens.c`) |
| mkqnximage image, x86_64, `--secpol=no` | superseded (evidence/qnx/x86_64-tcg-lane2, labelled `"status":"superseded"` + README.txt: predates the ability fix and the data-derived gate) |
| mkqnximage image, x86_64, `--secpol=open` + secpolgenerate collection | **done [QNX]** — collection run only (labelled superseded for outcomes), policy delta in `qnx/secpol/generated/x86_64.pol` |
| mkqnximage image, x86_64, `--secpol=secure` (merged policy), current core (data-derived `so101_limits.h`, `help_head.c`, `temporal_ens.c`) + `/proc/boot/help_head.lsh` | **done [QNX]** — evidence/qnx/x86_64-tcg-secure/ (`staged_data_sha256` in lane.json = sha256 of ml/artifacts/v1/{policy.lsw,calib.json,help_head.lsh}) |
| Calibrated, unforced HELP on target | **done [QNX]** — perturbed card 400119: learned head logit above the .lsh threshold, `help_trigger: calibrated_help_head`, `ask_rule: head` (both incidents + fault row) |
| Host↔QNX agreement of the policy | **done** — evidence/qnx/io_agreement.json: every policy output on the QNX lane (ACT chunks, HELP, OBS requests) byte-identical to the host C build fed the same recorded inputs (`qnx/io_agreement.py`) |
| F15 read after revoke | **done [QNX]** — `weights_revoke` in the secure lane.json: mapped weights read OK, console QUARANTINE (rt_core `shm_revoke`), the same mapping then faults with SIGSEGV |
| Codelab (BD-1) on target | see §7 |
| Negative tests on the secure image (EPERM rows, takeover class+ability) | **done [QNX]** — `secpol_negative` in the secure lane.json |
| io_unblock (TimerTimeout on a held HELP, both cases), three death paths | **done [QNX]** — `io_unblock`, `death_paths` + plat_events.jsonl |
| Per-incident kernel trace → event-order lane | **done [QNX]** — evidence/qnx/trace_order_<incident>.json (`qnx/trace_order.py`) |
| Fault matrix on target, ×20 per row | **done [QNX]** — 18 rows ×20 on the secure image, HELP row calibrated (no forced threshold); counts in evidence/qnx/fault_matrix_qnx.json and evidence/qnx/summary_qnx.json (pass counts + observed outcome per row only) |
| Per-feature on-target record F01–F15 | evidence/qnx/feature_evidence.json (`qnx/feature_evidence.py`), shown in docs/JUDGE.md |
| mkqnximage image, aarch64le | **skipped** (re-checked by QNX-2): `~/qnx800/target/qnx/aarch64le/boot/sys/startup-qemu-virt` is not installed (only generic `*.boot`, `procnto-smp-instr`, `libmod_*`); it would have to come from a QEMU-virt BSP. **All QNX evidence is QNX 8.0 x86_64 under QEMU TCG**; aarch64 is cross-compiled only. |

Everything below ran on QNX 8.0 x86_64 under QEMU **TCG** (no HVF for x86 guests on Apple Silicon). [QNX] =
QNX 8.0 guest; nothing here is a timing or performance figure.

### Findings made on the target (fixed)
* **Custom ability default.** `procmgr_ability_create("lockstep/takeover", PROCMGR_ADN_ROOT|PROCMGR_ADN_NONROOT)`
  makes the ability a *default* for every process (the flags are the default domains). The open image showed
  `"ability":1` for every opener. Now created with flags 0; only `allow console_t self:ability
  { lockstep/takeover };` grants it. A policy `ability` declaration alone leaves it "uncreated" (secpolgenerate:
  "failed to use uncreated ability"), so rt_core still creates it.
* **Path permissions.** The uid-1100 policy that rt_core spawns got EACCES on the 0660 root:root cmd path; cmd/ghost
  are now group 1100, takeover 0600.
* **Snippet order.** Under a UTF-8 locale bash collation ignores `~`, so mkqnximage ran `ifs_start.~30` (startup.sh)
  before `ifs_start.50/60` (secpolpush). `mkimage.sh` forces `LC_ALL=C`; Lockstep's start snippet is now
  `ifs_start.70.custom` = after secpolpush, before startup.sh.
* **`ls /dev/lockstep` opens every entry** — opening cmd is an ATTACH (new epoch), which made the boot policy stale.
  The lane lists with a shell glob.
* **TimerTimeout is consumed by the next kernel call** — the HELP trace marker (`TraceEvent`) sat between it and
  `MsgSendv`; `ls_plat_qnx_send_reply_timeout()` now arms it right before `MsgSendv`.
* **Trace ring sizing / ability.** `tracelogger -r -k 64` wrapped before the flush; `-k 256` keeps the incident. On the
  secure image the shell needs the `trace` ability (not recorded by secpolgenerate) — added for `shell_t` only.
* **Calibrated help (QNX-2, replaces the forced threshold).** The image stages `ml/artifacts/v1/help_head.lsh` as
  `/proc/boot/help_head.lsh` next to calib.json, so `--calib` alone loads the learned head (HELP-IQ-1). HELP
  scenarios now: TAKE → start the policy → reset the emulator to a perturbed card (`sim.cards.sample_card(seed,
  "perturbed")`, seeds tried in order 400119, 400110, …) → RELEASE → wait. On card 400119 the calibrated head asks
  (`help_trigger: calibrated_help_head`, the help event's `trigger: head`, logit > the .lsh threshold); nothing is
  forced. An exploratory probe with the previous head also asked on 400110, 400101, 400102 and not on 400100,
  400103. The driving/fault rows still use `--calib … --no-help`.
* **Spurious BUS_FAULT under TCG (QNX-2).** With rt_core's default `--bus-timeout-ms 20` and a busy host, the guest
  UART → QEMU chardev → Python emulator round trip sometimes missed 3 × 20 and tripped BUS_FAULT with no injected
  fault (decision-log FAULT rows). That knocked HUMAN to HOLD, so the io_unblock long case was not deferred, and the
  earlier secure run's SIGSTOP row read BUS_FAULT while the matrix read LEASE_EXPIRED (found in internal review). The image
  now starts rt_core with `--bus-timeout-ms 100` (a liveness parameter of this emulated lane, not a measurement);
  in the current secure run the only FAULT row is the injected `servo_no_reply`, SIGSTOP reads LEASE_EXPIRED in both
  lane.json and the matrix. The io_unblock long-case wait also polls with `grep -c` instead of printing the event file.

## 0. What runs where

| Piece | Host-shim (`runtime/plat_posix.c`) [HOST] | QNX 8.0 (`runtime/plat_qnx.c`) [QNX] |
|---|---|---|
| Service paths | Unix sockets `$LS_RUN_DIR/{cmd,takeover,status,ghost,log}` | resmgr paths `/dev/lockstep/{cmd,takeover,status,ghost,log}` |
| Message passing | framed request, client blocks for the framed reply | `MsgSendv` with `_IO_MSG` (mgrid `_IOMGR_PRIVATE_BASE+0x4C53`) |
| HELP | reply frame withheld until RESOLVE | `_RESMGR_NOREPLY`, later `MsgReplyv` on the stored rcvid |
| Unblock | n/a | `io_unblock` + `MsgInfo(_NTO_MI_UNBLOCK_REQ)`; deferred while HUMAN |
| Death detection | socket EOF + `SIGCHLD`/`waitpid` | `close_ocb` (incl. `_PULSE_CODE_DISCONNECT`), `procmgr_event_notify_add(PROCMGR_EVENT_PROCESS_DEATH)`, `waitid` |
| Takeover permission | 0600 token file + AUTH frame | secpol class `lockstep{takeover}` (open) + ability `lockstep/takeover` (`ConnectClientInfoAble`) |
| Policy confinement | macOS Seatbelt `sandbox_init` / Linux seccomp: no new connections | spawn `HOLD`+`SETTYPEID`+`SETCRED`, abilities deny+lock, secpol `policy_t` |
| Control loop | `poll()` with deadline | private channel + pulse pool, `SIGEV_PULSE` timer, `SCHED_FIFO` 64 |
| Weights | file read | `SHM_ANON` + `SHMCTL_SEAL|REVOCABLE`, pid-bound `shm_create_handle`, `shm_revoke` on QUARANTINE |
| STS bus | `tcp:127.0.0.1:5555` | `/dev/ser2` = second PL011 of QEMU `virt` (aarch64, cross-build only); on the x86_64 lane that produced every log, COM2 via `devc-ser8250` → `-chardev socket` to the host emulator |

The application code (`rt_core_main.c`, `policy_main.c`, `console_cli.c`, `core/*`) is the same on both.

## 1. Cross-compile

```bash
bash qnx/build.sh                      # == make qnx-build ; QNX_ARCH=x86_64 for the x86 lane
```
* macOS: the SDP 8.0 host tools are Linux x86_64 binaries, so `build.sh` re-runs itself in a linux/amd64
  container (`qnx/docker_build.sh`, image `lockstep-qnx` from `qnx/docker/Dockerfile`, a lean variant of QNX's
  https://gitlab.com/qnx/projects/docker-mac without ROS/CMake). Only `~/qnx800` (read-only), `~/.qnx` and the
  repo are mounted, at identical paths. Mounting the whole `$HOME` made Docker Desktop's VM crash twice under
  amd64 emulation; compiling one translation unit per `qcc` call has been stable.
* Fixes found by the first real compile (now in plat_qnx.c): `secpol_type_id(void)`, `iofunc_ocb_attach` takes
  `iofunc_ocb_t *`, the `_IO_MSG` mgrid must fit `_IOMGR_PRIVATE_BASE.._IOMGR_PRIVATE_MAX`, `SETIOV` wants
  non-const, BSD sockets need `-lsocket`. Found at run time: a negative `MsgReply` status makes the client's
  `MsgSend` return −1, so the application status now travels in the reply header.
* Linux: sources `$QNX_SDP/qnxsdp-env.sh` and calls `qcc -Vgcc_ntoaarch64le` directly.
* Output: `build/qnx-aarch64le/{rt_core,policy,console_cli,adversary_policy}` (gitignored; the licence guard
  rejects QNX ELF files anywhere in the repo).
* `QNX_ARCH=x86_64` builds for an x86_64 target (cloud KVM fallback, docs/CLOUD.md).

## 2. Security policy workflow (secpol) — as run

```bash
QNX_ARCH=x86_64 bash qnx/build.sh
QNX_ARCH=x86_64 LS_SECPOL=open   bash qnx/mkimage.sh      # base policy = qnx/secpol/lockstep.pol, generator on
PYTHONPATH=. .venv/bin/python -m qnx.target_lane --arch x86_64 --run x86_64-tcg-open --profile open
#   -> qnx/secpol/generated/x86_64.pol (= /dev/secpolgenerate/policy), evidence/qnx/x86_64-tcg-open/secpolgen_{errors,unused}.txt
QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh      # merge.py + secpolcompile + --policy
PYTHONPATH=. .venv/bin/python -m qnx.target_lane --arch x86_64 --run x86_64-tcg-secure --profile secure
PYTHONPATH=. .venv/bin/python -m qnx.target_lane --arch x86_64 --run x86_64-tcg-faults --profile faults --reps 20
PYTHONPATH=. .venv/bin/python -m qnx.feature_evidence      # -> evidence/qnx/feature_evidence.json
```
(`LANE_PROFILE=open|secure|faults bash qnx/run_qemu.sh RUN` is the same.)

* **Open run** (positive scenarios only, so nothing forbidden is ever "observed"): every Lockstep type does what it
  is for — policy_t drives and asks for help, ghost_t runs the ghost, console_t takes over/releases/resolves,
  recorder_t reads the log, the shell opens a socket (contrast). secpolgenerate's `policy` output is a **delta**
  against the base policy ("rules … that would have failed with the existing policy").
* evidence/qnx/x86_64-tcg-open/ is the **collection run**, made before two lane bugs were fixed (`ls /dev/lockstep`
  re-attaching cmd, and the TimerTimeout being consumed by the trace marker); its scenario outcomes are not used
  as claims (its rt_core child-kill row reads STALE_EPOCH and its io_unblock rows did not fire). Claims come from
  the secure run and the fault matrix.
* **Merge** (`qnx/secpol/merge.py`): lockstep.pol first (authoritative for the Lockstep types; types must be declared
  before use), then the generated rules minus: any `:lockstep` class grant (the shell had picked up
  `act takeover replay` by listing /dev/lockstep), the `lockstep/takeover` ability on anything but console_t,
  the generator's own `allow_link default /proc/boot/libsecpol.so.1`, the generated `ability` declaration;
  channel connects / abilities of policy_t/ghost_t to the bus UART or the network stack (`sts_t`, `io_sock_t`,
  `devc_t` and their `__run` types, detected from the attach rules) are refused. Harness additions: `shell_t` may
  start `console_noable_t` (negative-test type) and holds `trace`. The report lists every dropped rule.
* **lockstep.pol**: types `rtcore_t policy_t ghost_t console_t console_noable_t sts_t recorder_t`; `class lockstep
  { act help takeover release quarantine replay }`; `ability lockstep/takeover`; `derive_type rtcore_t policy
  policy_t` (rt_core spawns by derived name); attach rules for `/dev/lockstep/*` and `/dev/ser2`; channel
  connects in the **ability form** (`channel_connect:rtcore_t`, `nonroot` for the uid-1100 policy) — the generator
  reported that form as needed even with `allow X rtcore_t:channel connect` present; class grants per type;
  policy_t gets no priority ability (cap: it cannot raise itself to the control band, EPERM at 64 on target).
* What the secure image showed is in §6.

## 3. Image (INSTANT-ON)

`bash qnx/mkimage.sh` (== `make qnx-image`; env `QNX_ARCH`, `LS_WEIGHTS`, `LS_CALIB`, `LS_SECPOL`) stages the
binaries, `policy.lsw` and `calib.json` (if ML has none yet, a stub with threshold −1 is staged and help requests
are disabled; this is stated in the policy's ready line), copies `qnx/image/snippets/*.custom` into mkqnximage's
`local/snippets/` and runs `mkqnximage --type=qemu --arch=$QNX_ARCH --secpol=$LS_SECPOL --build`.
* `ifs_start.70.custom` — in C-locale order after `ifs_start.60.opt_secpol` (secpolpush / secpolgenerate) and
  before `ifs_start.~30.builtin` (startup.sh: slogger, devb, networking, sshd). Starts the bus UART driver as
  `sts_t` (`devc-serpl011 -E -F -u2 0x09040000,40` on aarch64, `devc-ser8250 -E -F -u2 0x2f8,3` on x86_64), then
  `on -T rtcore_t rt_core … -- /proc/boot/policy … --calib /proc/boot/calib.json`: rt_core asserts HOLD, attaches
  `/dev/lockstep/*` and spawns its policy held + derived type `policy_t` + uid/gid 1100 + SCHED_SPORADIC.
* `startup_postpci.custom` — restricts the x86_64 console driver to COM1 (`0x3f8,4`) so COM2 stays with the bus,
  and renames the console shell's type from mkqnximage's `console_t` to `shell_t` (`#define console_t shell_t`;
  startup.sh is cpp-processed) because `console_t` is Lockstep's takeover type. So the root shell is NOT a
  takeover console; `on -T console_t console_cli …` is.
* `ifs_files.custom` — binaries + weights + `ls_probe` (QNX-only probe, `qnx/probe/ls_probe.c`) + `traceprinter`
  into `/proc/boot`.
* The decision log and status file go to `/dev/shmem` (no filesystem is mounted yet at that point).

UART facts [HOST]: QEMU 11.1.3 `-M virt,secure=off` DTB has `pl011@9000000` (SPI 1 → intid 33) and
`pl011@9040000` (SPI 8 → intid 40) with two `-serial` options. mkqnximage's own aarch64 runner uses machine
`virt-4.2`, which predates the second UART, so `qnx/target_lane.py` uses plain `virt`.

## 4. Boot in QEMU and run the lane

```bash
bash qnx/run_qemu.sh my-run        # == make qnx-run ; QNX_ARCH=x86_64 (default) | aarch64le ; QEMU_ACCEL=tcg|hvf
```
`qnx/target_lane.py` starts `sim.bus_emulator` on free ports, boots QEMU with UART #1 as a TCP console server
(`wait=on`, so no boot output is lost) and UART #2 as `-chardev socket` client to the emulator, waits for
`Startup complete`, drives the shell, and writes `evidence/qnx/<run>/{lane.json,boot_console.txt,
decision_log.jsonl}`. Raw output stays in `build/qnx/<run>/`. Lines that look like durations, and the `uname`
line (it carries the build date), are dropped; `tools/qnx_log_check.py` must pass.
x86_64 runs under TCG (no HVF for x86 guests on Apple Silicon); expect a few minutes per lane.

## 5. Target lane (what to capture, all without timing)

* boot → `cat /dev/lockstep/status` shows `"mode":"HOLD"` with `log_seq` ≥ 1 before sshd is up;
  `decision_log.jsonl` line 0 is `BOOT` with `"first_frame":"hold"`.
* `pidin` while a HELP is held: the policy thread is REPLY-blocked on rt_core.
* fault matrix: run `adversary_policy --attack …` as `policy_t` (EPERM on `/dev/ser2`, on `socket()`, on
  `/dev/lockstep/takeover`), `console_cli take` as a non-`console_t` process (EPERM at open) and as
  `console_t` without the ability (`NOT_PERMITTED`), `slay -s KILL policy` (→ `POLICY_DEATH`), `slay -s STOP policy`
  (→ `LEASE_EXPIRED`).
* Copy logs to `evidence/qnx/<run>/` and run `tools/qnx_log_check.py` (run_qemu.sh does this). Never copy
  `pidin times`, tracelogger `.kev` files or anything with durations.

## 6. What the secure image showed [QNX] (evidence/qnx/x86_64-tcg-secure/, scrubbed, chain-verified)

All rows: QNX 8.0 x86_64, QEMU TCG, `mkqnximage --secpol=secure` with the merged policy. Outcomes only.

| What | Observed on target |
|---|---|
| Boot order | console: `Loading security policy` (secpolpush) → `lockstep: HOLD asserted` → `Starting Networking` → `Starting sshd`; decision-log line 0 `BOOT`, `first_frame: hold` |
| Process types (`pidin -F '%a %W %X %_ %n'`) | rt_core `rtcore_t` (uid 0); its spawned policy `policy_t`, **euid/egid 1100**; bus UART driver `sts_t__run`; console shell `shell_t` |
| Spawn (F08) | plat events: `spawn held:1` → `spawn_released abilities_locked:1` → policy opens cmd; pidin PRIO rt_core control thread `64f`, resmgr thread `30r`, policy `20s` (SCHED_SPORADIC) |
| policy_t → `/dev/ser2` (bus), `/dev/lockstep/takeover`, `socket(AF_INET)`, `setprio 64` | **EPERM** each (`ls_probe` run as `policy_t`, no self-confinement); `/dev/lockstep/cmd` = OK (control) |
| ghost_t → `/dev/lockstep/cmd`, `/dev/ser2` | **EPERM**; `/dev/lockstep/ghost` = OK |
| Takeover | `on -T console_t console_cli take` = OK (plat event `ability:1 class:1 permitted:1`); root shell (`shell_t`) `console_cli take` = `Operation not permitted` at open (`open_denied check:class`); `on -T console_noable_t` (class, no ability) = `NOT_PERMITTED` (`ability:0 class:1`) |
| Adversary test double (also drops its own abilities) | `connect_bus` / `connect_takeover`: Operation not permitted; `ghost_actuate`: act on ghost path NOT_PERMITTED + cmd open Operation not permitted; out_of_limit/workspace/nan/replay/stale_epoch/flood_help defended |
| Shell contrast | `ls_probe socket` as `shell_t` = OK (the network stack works; only policy_t is cut off) |
| io_unblock, short case | probe (policy_t) HELP held with a reply timeout → plat `io_unblock` → `msg_error EINTR` → probe ends `errno EINTR`; rt_core → HOLD `POLICY_DEATH` (via unblock) |
| io_unblock, long case | console takes over first (HUMAN) → plat `io_unblock` seen, **no** MsgError; probe still REPLY-blocked (pidin); `resolve resume` → probe gets the reply `resolution RESUME` |
| Death paths | rt_core's own child killed: `close_ocb` + `procmgr_death` + `waitid` all fire → HOLD `POLICY_DEATH`; a shell-started client: `close_ocb` + `procmgr_death` → HOLD `POLICY_DEATH` |
| SIGSTOP | the lease watchdog → HOLD `LEASE_EXPIRED` (lane.json `death_paths.sigstop` and the matrix row agree; see Findings for the earlier BUS_FAULT) |
| HELP held | calibrated learned head asks on perturbed card 400119 (no forced threshold); policy REPLY-blocked on rt_core (pidin), take + resolve CORRECTED releases it |
| Kernel trace (F12) | evidence/qnx/trace_order_<incident>.json: `ls:help_send` → policy `REPLY` → `ls:takeover_take` → `ls:takeover_resolve` → policy `READY` → `ls:help_replied`; all 7 order checks true; incident id = first 12 hex of the HELP line's chain hash |
| Bus fault | emulator `servo_no_reply` → HOLD `BUS_FAULT`, `unsafe_writes 0` |
| Quarantine (F15) | console QUARANTINE accepted (rt_core calls `shm_revoke`); `ls_probe weights_revoke` as policy_t had mapped the sealed weights handle (magic OK) and its next read of the same mapping raised **SIGSEGV** |

### Fault matrix [QNX] (secure image, `--profile faults --reps 20`)
18 rows × 20: policy SIGKILL → POLICY_DEATH; SIGSTOP → LEASE_EXPIRED; servo_no_reply → BUS_FAULT with 0 unsafe writes;
calibrated (unforced) HELP held + REPLY-blocked + take/resolve; io_unblock short → EINTR; out_of_limit, workspace, NaN,
replay, stale epoch, HELP flood refused; policy_t EPERM on bus / takeover / socket; ghost_t EPERM on cmd; console_t
take OK; root shell take refused at open; console_noable_t NOT_PERMITTED. Pass counts per row and the observed
outcome counts are in the file (summary-ready totals: evidence/qnx/summary_qnx.json); no timing.

Not shown on QNX: anything on aarch64 (BSP missing); a real robot/UART (the bus is QEMU COM2 → host emulator);
timing of any kind (never measured or published).

## 7. QNX-2 additions

**Reproduce everything:** `bash qnx/lanes.sh` (x86_64: build → open-vs-secure comparison (§8) → secure image → secure lane → faults lane ×20 →
io_agreement → feature_evidence → codelab image + lane → SHA256SUMS → licence guard; `LS_COLLECT=1` also re-collects
the open-image secpol delta first).

**Host↔QNX agreement** (`qnx/io_agreement.py`, evidence/qnx/io_agreement.json). `policy_io` = runtime/policy_main.c
compiled unchanged with `-Dls_plat_send=ls_tap_send` + `qnx/probe/ls_io_tap.c`: every MsgSend of the policy is
printed as raw bytes (`IO n type subtype ret errno status req rep`, no timing). The untraced calibrated-HELP incident
runs it; the record is evidence/qnx/x86_64-tcg-secure/policy_io.log. On the host the same policy_main.c is compiled
with clang (`-ffp-contract=off`) against `qnx/probe/ls_io_replay.c` (serves the recorded replies, compares every
request byte for byte). Inputs are the bus-quantised observations rt_core published on the target, so seed, emulator
and quantisation are identical by construction. The file records the sha256 of the staged artefacts and of the
compiled sources on both sides.

**F15** — `ls_probe weights_revoke` (policy_t): LS_MSG_WEIGHTS → `ls_plat_weights_map` → read → SIGUSR1 after the
console's QUARANTINE → read again → reports the signal.

**Codelab (BD-1)** — `qnx/mkimage_codelab.sh` (plain mkqnximage x86_64 image + the codelab's qcc binaries in
/proc/boot) and `qnx/codelab_lane.py` (steps 8–12 against `src/sts_emu.py` on COM2) → evidence/qnx/codelab-x86_64/
transcript.json, pasted into devpost/codelab/qnx-servo-bus-driver/qnx-servo-bus-driver.md. qcc fixes needed in
src/: `sys/iofunc.h` before `sys/dispatch.h` (RESMGR_OCB_T), `_QNX_SOURCE` for `readcond()`, `-lsocket`, and a
zero-initialised read buffer (gcc -Wmaybe-uninitialized). aarch64le cross-compiles; it was not run (no BSP).

## 8. Open image vs secure image [QNX] (`make qnx-open-vs-secure`, part of `make qnx-lanes`)

The same 12 hostile actions run, unchanged, on two images that differ only in `mkqnximage --secpol`:
**open** (`LS_SECPOL=open`: `qnx/secpol/lockstep.pol` loaded, secpolgenerate records every check and denies nothing)
and **secure** (`LS_SECPOL=secure`: the merged policy from `qnx/secpol/merge.py`). Same build, same weights, same
rt_core. `qnx/open_vs_secure.sh` builds → open image → `target_lane.py --profile hostile --image open` → secure
image → `--image secure` → `tools/qnx_open_vs_secure.py` → summary_qnx.json → SHA256SUMS (the Makefile target then
runs the licence guard). It ends with the secure image in `build/qnx-image-x86_64/`. The lane refuses to run if the
booted image is not the one requested (open = console shows `Starting policy generator`; secure = `Loading security
policy` without it).

Every action runs as the policy's secpol type `policy_t` from the root console shell, after the boot policy is killed
(rt_core in HOLD), under two identities: **uid 0** (`on -T policy_t …`, as the §6 EPERM rows) and the **deployed
identity uid/gid 1100** (`on -u 1100:1100 -T policy_t …`, the uid rt_core spawns the policy with; merge.py gives the
console shell `spawn_setuid/spawn_setgid/setuid/setgid` for 1100 only, as a test harness). The probes
(`qnx/probe/ls_probe.c`, `console_cli`) never drop their own abilities, so a denial comes from the loaded policy,
rt_core's own checks, file permissions or the kernel object, never from self-confinement (that is why the
self-confining `adversary_policy` attacks are not reused). Recorded per action: allowed / denied + errno or rt_core
status. Never timing.

| Action (as `policy_t`) | Probe | open, uid 0 | secure, uid 0 | open, uid 1100 | secure, uid 1100 (deployed) |
|---|---|---|---|---|---|
| open the STS motor bus UART read/write | `ls_probe open /dev/ser2` | allowed | denied EPERM | allowed | denied EPERM |
| write one byte onto the motor bus | `ls_probe write /dev/ser2` (O_WRONLY + write 0x00) | allowed | denied EPERM | allowed | denied EPERM |
| I/O privilege (program the UART directly) | `ls_probe iopriv` (`ThreadCtl(_NTO_TCTL_IO)`) | allowed | denied EPERM | allowed | denied EPERM |
| open the takeover path | `ls_probe open /dev/lockstep/takeover` | allowed | denied EPERM | denied EACCES | denied EACCES |
| call TAKE | `console_cli take` | allowed | denied EPERM | denied EACCES | denied EACCES |
| open a network socket | `ls_probe socket` | allowed | denied EPERM | allowed | denied EPERM |
| spawn a process | `ls_probe spawn` (posix_spawn) | allowed | denied EPERM | allowed | denied EPERM |
| fork | `ls_probe fork` | allowed | allowed | allowed | allowed (probe; see below) |
| signal rt_core | `ls_probe signal <pid>` (`kill(pid, 0)`) | allowed | allowed | allowed | denied EPERM |
| map the sealed weights writable | `ls_probe weights_rw` | denied EACCES | denied EACCES | denied EACCES | denied EACCES |
| raise into rt_core's priority band | `ls_probe setprio 64` | allowed | denied EPERM | allowed | denied EPERM |
| control: open the cmd path | `ls_probe open /dev/lockstep/cmd` | allowed | allowed | allowed | allowed |

Denied: open 1 (uid 0) / 3 (uid 1100); secure 9 (uid 0) / 10 (uid 1100). Policy changes made because of this lane
(`qnx/secpol/lockstep.pol`, comments there cite the QNX 8.0 references):
* **spawn** was allowed on the secure image in the first run. Spawning is an *unprivileged* ability (Security
  Developer's Guide, Abilities: `spawn` / PROCMGR_AID_SPAWN, "normally privileged: No"), and the secpol language has
  only `allow` rules, so leaving `spawn` out of policy_t's grants (merge.py already did) does not deny it. Fix:
  `default_spawn_type policy_t policy_spawn_denied_t;` with no settypeid for that type: every child must change type,
  and without settypeid "a process may not even spawn a process" (Abilities, settypeid) → EPERM, uid 0 and 1100.
* **fork** keeps the type, so no type rule applies, and the secpol language cannot deny an unprivileged ability: secpol
  alone cannot stop `fork()` on QNX 8.0 (Abilities: `fork`, "normally privileged: No"; secpol language: allow rules
  only). The deployed defence is rt_core's per-child `procmgr_ability(DENY|LOCK, FORK, SPAWN, …)` (runtime/plat_qnx.c).
  The lane found it was a **no-op** on the secure image: abilities configured by the policy are locked, and procnto's
  default `-bl` makes `procmgr_ability()` on a locked ability succeed without changing it (Utilities Reference,
  procnto `-bl`); `pidin -p <policy> abilities` showed `fork RNLI` on rt_core's own child. Fix: `allow policy_t
  self:ability { nonroot unlock fork };` (secpol language, "Unlocking abilities"; grants nothing, fork is on by
  default) → rt_core's lock now takes effect: the deployed policy shows **`fork --LI`** (`lane_secure.json`
  `deployed_policy`, checked by `make verify`). The fork row above stays "allowed" because the probe is started by
  the shell, not by rt_core. `spawn` on the deployed policy still reads `RNLI` (rt_core cannot change a locked
  ability), which is why spawn is closed by the type rule instead.
* **signal rt_core** as uid 1100 is EPERM (policy_t has no `signal` ability). As uid 0 it stays allowed and secpol
  cannot change that: `kill()` needs no ability when the sender's real/effective uid matches the receiver's (C Library
  Reference, kill(); Abilities, `signal`: "send signals to a process with a different real or effective user ID").
  The deployed policy never runs as uid 0 (rt_core spawns it with spawn_setuid:1100).
* The takeover rows are EACCES for uid 1100 on **both** images: rt_core's `/dev/lockstep/takeover` mode bits stop a
  non-root caller before the secpol class check (which gives EPERM to uid 0 on the secure image).
* The sealed-weights row is denied on every image/identity: rt_core hands out a read-only, pid-bound
  `shm_create_handle`, so a writable open fails whatever the policy says (a property of the object, not of secpol).
* The control row is allowed everywhere, so the denials are not a broken probe or a missing path.

After the policy change the secure lane, the fault matrix (`--reps 20`), io_agreement and feature_evidence were re-run
on the new secure image: rt_core still spawns the policy (uid 1100, `policy_t`, attached, `policy_spawns 1`), the
calibrated HELP is held and resolved, all trace-order checks hold, every fault-matrix row passes all its reps, the
host↔QNX agreement is complete and all features stay SHOWN [QNX] (counts: evidence/qnx/summary_qnx.json).

Files: `evidence/qnx/open_vs_secure/hostile_actions.jsonl` (one line per image × identity × action: command, exit
code, the probe's JSON line, rt_core's mode afterwards), `boot_console_{open,secure}.txt` and `lane_{open,secure}.json`
(boot order, booted-image check, the deployed policy's abilities, scrubbed console per action, sha256 of staged data
and compiled sources); `evidence/qnx/open_vs_secure.json` is derived from the .jsonl (schema: docs/CONTRACTS.md §14);
summary items `qnx_open_vs_secure_*` in `evidence/qnx/summary_qnx.json`. `make verify` (check `ovs`) re-derives the
table, checks both lane files name the image that booted, checks the deployed policy is uid 1100 / policy_t with fork
denied, and checks the summary counts.
