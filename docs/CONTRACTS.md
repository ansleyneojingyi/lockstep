# Lockstep — Interface Contracts (SOURCE OF TRUTH)
All builders code against this file. Do NOT change a contract unilaterally: append a proposal to
a dated change request to the integrator, who decides (the team's change-request log is not part of the public repo). Directory ownership is in §0.
**Integration pass 2026-12-01:** this file now matches the implemented code; the accepted change requests
(SIM-1, SYS-1..5, ML-1, EVAL-1..2, RTML-1, FRONT-1..3, BD-1..2, DEVOPS-1..4, QNX-SEC-1) are folded in below and
each accepted decision is reflected in the section it changed.

Product: "Ask. Fork. Test." A learned policy drives a simulated SO-101 arm through a real-time core.
When unsure it ASKS FOR HELP (held request), a human/oracle takes over, the moment is FORKED in
simulation to score whether the ask was JUSTIFIED / UNNECESSARY / TOO_LATE / AMBIGUOUS, and the incident
becomes a regression test the next model must pass. Target: QNX 8.0 in QEMU (evidence lane: x86_64 guest, TCG; aarch64 cross-built only). Host-shim build
of the same C runs on macOS/Linux for development, CI and large-N evaluation (always labelled [HOST]).

## 0. Ownership
| Dir | Owner agent | What |
|---|---|---|
| `core/` | SYS | Pure C11, no OS calls: `gate.{c,h}`, `sts_proto.{c,h}`, `mlp.{c,h}`, `temporal_ens.{c,h}`, `chain.{c,h}`, `sha256.{c,h}`, `ls_msgs.h`, `ls_types.h`; generated headers `so101_kin.h` (`gen_kin.py`, MJCF) and `so101_limits.h` (`gen_limits.py`, demo data) |
| `runtime/` | SYS (`plat_qnx.c`: QNX-SEC) | `plat.h` OS abstraction; `plat_posix.c` (host-shim), `plat_qnx.c` (QNX resmgr/MsgSend/pulses); `rt_core_main.c`, `policy_main.c`, `console_cli.c`, `sts_link.c`, `plat_bus.c` |
| `qnx/` | QNX-SEC (SYS successor) | build/IFS scripts, `secpol/`, `mkimage.sh`, `run_qemu.sh`, `target_lane.py`, docker build wrapper; writes `evidence/qnx/` |
| `fuzz/`, `lspy/` | SYS | libFuzzer harness + corpus (DEVOPS-2); ctypes wrapper `lspy/lockstep_c.py` (DEVOPS-1: renamed from `py/`) |
| `sim/` | SIM | MuJoCo SO-101 plant, scripted oracle, STS bus emulator server, control side-channel, faults/perturbations, snapshots |
| `ml/` | ML | demo generation, ensemble training (PyTorch), weights export (`.lsw`), parity test, help-score calibration, HG-DAgger retrain |
| `evalx/`, `cards/`, `schemas/`, `evidence/` (except `qnx/`, `demo/`, `ci/`) | EVAL | shadow evaluator, ghost fork + verdicts, scenario cards I/O, regression runner, statistics, release gate, reports |
| `render/` | FRONT | offscreen MuJoCo renders, ghost overlay, MP4/GIF |
| `web/` | FRONT | static site (Vite + TS + three.js), consumes `evidence/` JSON |
| `devpost/` | BD | Devpost text, video script, business, codelab (2nd entry), pitch |
| `Makefile`, `pyproject.toml`, `.github/`, `tools/`, `docs/JUDGE*`, `README.md`, `NOTICE-QNX.md`, `evidence/ci/`, `evidence/demo/` | DEVOPS (integrator may edit; `tools/demo_driver.py`, `tools/gate_envelope.py` are integrator's) |
| `tests/c` SYS, `tests/py` each owner adds `test_<owner>_*.py` (integrator: `test_integ_*.py`) |

## 1. Units, rates, determinism
- Control tick: **20 Hz logical** (`DT_CTRL = 0.05 s`). MuJoCo `timestep = 0.002` → 25 substeps per tick.
- Time is LOGICAL (tick counter). Never publish wall-clock/QNX timing. Leases in rt-core additionally use a
  wall-clock watchdog (default 500 ms) purely as a liveness guard; its value is never reported as a result.
- Joint order (index 0..5): `shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, gripper`.
- Servo IDs: 1..6 in the same order. Position unit on the wire: **ticks 0..4095**, 2048 = joint zero of the
  MuJoCo model, 4096 ticks = 2π rad (gripper: same mapping onto its joint range). Conversion lives in
  `sim/units.py` and `core/sts_proto.h` (`LS_TICKS_PER_RAD = 4096/(2π)`).
- Every stochastic thing takes an explicit integer seed. Same seed + same inputs ⇒ bit-identical results
  on the same platform (C built with `-ffp-contract=off`, no libm in mlp.c; ReLU only).

## 2. STS bus (byte-level Feetech subset) — host emulator ⇄ robot
Transport: a byte stream. Host: TCP `127.0.0.1:5555` (emulator is server). QNX: `/dev/ser2` which QEMU maps
to `-chardev socket,host=127.0.0.1,port=5555` (emulator still the server; QEMU connects as client) .
Packet: `FF FF ID LEN INSTR P0..Pn CHK`, `LEN = n_params + 2`, `CHK = ~(ID+LEN+INSTR+ΣP) & 0xFF`.
Status reply: `FF FF ID LEN ERR P.. CHK`. Broadcast ID `0xFE` (no reply).
Instructions: `PING 0x01`, `READ 0x02`, `WRITE 0x03`, `SYNC_READ 0x82`, `SYNC_WRITE 0x83`.
Servo registers (little-endian): `0x28 TORQUE_ENABLE u8`, `0x2A GOAL_POSITION u16`, `0x38 PRESENT_POSITION u16`,
`0x3A PRESENT_SPEED i16 (ticks/s, sign bit 15)`, `0x3C PRESENT_LOAD i16 (sign bit 10, ‰ of max)`, `0x41 STATUS u8`.
Pose tracker = virtual device **ID 0x20**, `READ addr 0x00 len 22`:
`i32 x_um, i32 y_um, i32 z_um, i16 qw,qx,qy,qz (×32767), u8 valid, u8 seq` (world frame, cube body).
Target marker = virtual device **ID 0x21**, `READ addr 0x00 len 12`: `i32 x_um,y_um,z_um`.
**Tick protocol (one control tick):** robot sends `SYNC_READ(0x38, len 6, ids 1..6)` → 6 replies;
`READ 0x20` → reply; `READ 0x21` → reply; then `SYNC_WRITE(0x2A, len 2, 6 goals)`.
The emulator advances physics by exactly ONE control tick when it receives the SYNC_WRITE (broadcast).
Torque-off on all servos ⇒ joints are passive (gravity + damping). HOLD = rt-core writes current positions.
Torque enable is "enable-at-present": on a 0→1 write the goal register is set to the present position (SIM-1).
Gripper ticks use the same linear map, so its range −0.1745..1.7453 rad is ticks 1934..3186 (SIM-1 item 8).
Faults (control channel `fault`, SIM-1 item 2): `tracker_dropout {ticks}` = tracker does not reply on the bus
(in-process: `cube_valid=0`, stale pose); `tracker_invalid {ticks}` = replies with `valid=0`, zero pose;
`tracker_latency {k,ticks}`; `servo_no_reply {id,ticks}` (in-process: stale q of that joint); `drop_bytes {n}`
(next n outgoing bytes); `corrupt_chk {n}` (next n status packets); `friction_scale {scale}`.
Perturbations (`perturb`): `push {target: cube|gripper, force[3] N, duration_ticks}`, `friction_drop {scale,
duration_ticks}`, `cube_nudge {velocity[3], dpos[3]}`. Any fault/perturbation accepts `tick` to schedule it; an
event at tick t affects obs(t) and physics [t, t+1).
Ordering: SYNC_WRITE is broadcast (no reply); a client mixing the bus socket with the control socket must round-trip
a PING first (`sim.bus_client.BusClient.sync()`). Golden vectors for codec cross-checks: `sim/sts_golden_vectors.json`.
Rounding of rad→ticks is half-to-even (`np.rint`, `core/sts_proto.c`; SYS-3).

## 3. Emulator control side-channel (JSON lines over TCP `127.0.0.1:5556`)
Request `{"op": ..., ...}` → reply `{"ok": true, ...}` / `{"ok": false, "error": "..."}`; one connection may carry many
requests. Ops: `reset {seed, card?}` (→ `tick, obs, init`; a reset without `card` keeps the previous card),
`state` (privileged poses `qpos, qvel, ctrl, cube_pos, cube_quat, tcp, target, torque` plus `obs` = what the robot
sees, `init` incl. `cube_half`, `goals`, `faults`, `events`, `success`, `reason`), `snapshot` → `{id}`,
`restore {id}`, `drop_snapshot {id}`, `fault {kind, ...}`, `perturb {kind, ...}`, `success` → `{success, reason, tick}`,
`record {path}` / `stop_record` (per-tick world poses for rendering, §9; there is no `--record` CLI flag), `stats`,
`hello`, `shutdown`. CLI: `python -m sim.bus_emulator --host H --port 5555 --ctl-port 5556 --seed N [--card F]`.
The same functionality is available in-process via `sim.env.So101Env` (§6) — eval/ML use in-process.

## 4. rt-core ⇄ policy ⇄ console (messages; `core/ls_msgs.h`)
Paths (QNX resmgr) / host-shim Unix sockets under `$LS_RUN_DIR` (default `/tmp/lockstep`, keep it short: AF_UNIX
path limit 104 bytes on macOS): `/dev/lockstep/cmd` (policy), `/dev/lockstep/takeover` (console),
`/dev/lockstep/status` (read-only text), `/dev/lockstep/ghost` (ghost process), `/dev/lockstep/log` (recorder);
host-shim names are exactly `cmd takeover status ghost log` (+ `takeover.token`, mode 0600).
Host-shim emulates MsgSend semantics: client sends a framed message and blocks until a framed reply;
server may defer the reply (held reply). Frame = `u32 len | u16 type | u16 subtype | payload`. Message types:
`OBS=1` (req u32 after_tick; subtype 1 = wait for a newer tick), `ACT=2`, `HELP=3` (held), `TAKEOVER=4`,
`STATUS=5` (JSON text), `AUTH=6` (host-shim token), `GHOST_ACT=7` (checked, counted, never actuated), `LOGHEAD=8`
(`{"seq","head"}`), `WEIGHTS=9` (QNX sealed shm handle). On QNX the application status travels in the reply payload;
the `MsgReply` status is 0 (a negative status makes the client's `MsgSend` return −1; SYS-5).
```c
typedef enum { LS_MODE_BOOT=0, LS_MODE_HOLD=1, LS_MODE_POLICY=2, LS_MODE_HELP=3, LS_MODE_HUMAN=4 } ls_mode_t;
typedef enum { LS_OK=0, LS_R_LEASE_EXPIRED, LS_R_STALE_EPOCH, LS_R_REPLAY_SEQ, LS_R_LIMIT_POS, LS_R_LIMIT_VEL,
  LS_R_LIMIT_WORKSPACE, LS_R_BAD_MSG, LS_R_NOT_PERMITTED, LS_R_POLICY_DEATH, LS_R_BUS_FAULT,
  LS_R_HELP_PENDING, LS_R_MODE, LS_R_INVALID } ls_reason_t;
#define LS_H 10   /* action chunk horizon */
#define LS_NJ 6
typedef struct { uint32_t epoch, seq, tick; float q[LS_NJ], qd[LS_NJ]; float cube[7]; uint8_t cube_valid;
  float target[3]; uint8_t mode; } ls_obs_t;                    /* published by rt-core each tick */
typedef struct { uint32_t epoch, seq, base_tick; uint16_t n; float a[LS_H][LS_NJ]; } ls_act_msg_t;  /* joint targets, rad */
typedef struct { uint32_t epoch, seq, tick; float score, threshold; } ls_help_msg_t;               /* held reply */
typedef enum { LS_RES_RESUME=1, LS_RES_CORRECTED=2, LS_RES_ABORT=3 } ls_resolution_t;
typedef struct { int32_t status; uint32_t reason; uint32_t resolution; } ls_reply_t;
typedef struct { uint32_t op; uint32_t arg; float a[LS_NJ]; } ls_takeover_msg_t; /* op: TAKE=1, CMD=2, RELEASE=3, RESOLVE=4(arg=resolution), QUARANTINE=5 */
```
Rules (implemented in `core/gate.c`, pure & deterministic, `ls_gate_step(state*, cfg*, event*, out*)`; SYS-1):
- rt-core asserts HOLD at boot before anything else: tick 0 senses and writes the HOLD frame, and only then are the
  service paths created (INSTANT-ON).
- **Arming.** POLICY requires `armed && attached && valid chunk && !help_pending && bus_ok && watchdog alive`.
  `armed` is set at boot only with `rt_core --auto-arm`, by console RELEASE, or by RESOLVE(RESUME|CORRECTED); it is
  cleared by any fault (death, lease expiry, bus fault), any hard rejection, RESOLVE(ABORT) and QUARANTINE.
  HOLD+armed + a valid ACT ⇒ POLICY, so RESOLVE(RESUME|CORRECTED) → HOLD(armed) → POLICY on the policy's next valid chunk.
- **Lease.** `epoch` is bound to the connection: each open of the cmd path = ATTACH = epoch+1 (old chunks die; a
  held HELP of the old epoch is released with STALE_EPOCH); a message claiming another epoch is STALE_EPOCH;
  `ls_obs_t.epoch` returned to a client is its own epoch. `seq` strictly increasing; a chunk is valid for ticks
  `base_tick .. base_tick+n-1`; future `base_tick` ⇒ INVALID; a wall-clock watchdog (`--lease-ms`, default 500,
  never reported) refreshed by each accepted ACT.
- **Rejections.** Hard (reply −1 + HOLD + disarm): STALE_EPOCH, REPLAY_SEQ, LIMIT_POS/VEL/WORKSPACE, INVALID (NaN,
  bad n, future chunk), HELP_PENDING. Soft (reply only): MODE (ACT while HUMAN/HELP/disarmed/bus down) and
  "chunk already over" (`base_tick + n <= tick`, reason LEASE_EXPIRED).
- **Limits** (`ls_gate_check_target`, applied to every row of every chunk and to every console CMD):
  position: targets within 0.05 rad outside the MJCF joint range (`core/so101_kin.h`) are clamped, beyond ⇒ LIMIT_POS;
  workspace: FK of the gripperframe site (base at the world origin, `--base` to override) must lie in the box
  `LS_LIM_WS_MIN/MAX` ⇒ else LIMIT_WORKSPACE; continuity: consecutive chunk rows may not differ by more than
  `LS_LIM_VREJECT_TICK[j]` ⇒ else LIMIT_VEL. Box and continuity limits are **generated from the oracle
  demonstration data** by `core/gen_limits.py` → `core/so101_limits.h` (data extent ± 0.05 m; 1.5 × the largest
  per-tick change in the data; margin and factor fixed on validation seeds; RTML-1 item 4 decision). Currently
  x∈[0.0577,0.3634], y∈[−0.2308,0.2717], z∈[−0.0509,0.1372] m. `rt_core --ws` overrides the box.
- **Execution.** HOLD target = measured position latched at HOLD/HELP entry; HUMAN target = last console CMD (TAKE
  starts from the last command). Every written goal is rate-limited to `vmax_tick` = 4 rad/s × 0.05 s (actuator
  speed, not data-derived) and clamped to the MJCF range. rt-core counts any on-wire goal outside range/rate as
  `unsafe_writes` (must stay 0).
- **HELP** (held reply): rt-core enters HELP (holding) and **does not reply** until the console sends RESOLVE (or
  QUARANTINE / a new ATTACH releases it with an error). If the policy dies while held → HOLD(POLICY_DEATH); a human
  may still take over. While a human is in control an `io_unblock` of the held client is deferred.
- **Takeover permission.** TAKE/CMD/RELEASE/RESOLVE/QUARANTINE need it. QNX: secpol class `lockstep{takeover}` +
  custom ability `lockstep/takeover` created with **no default domain** (QNX-SEC-1), granted only to `console_t`;
  host-shim: the console presents `$LS_RUN_DIR/takeover.token`. The policy never has it (it confines itself after
  connecting). Without it every op returns NOT_PERMITTED.
- **Host-shim confinement [HOST]** (`ls_plat_confine` in `runtime/plat_posix.c`; SYS, appended 2026-12-01). This is
  process confinement on the development host, **not** the QNX secpol policy and not evidence about QNX. The policy
  (and ghost) calls it after connecting to rt-core and loading its weights; already-open descriptors keep working.
  Contract on every host: afterwards the process cannot open a new bus/takeover connection and cannot read
  `$LS_RUN_DIR/takeover.token` (tests: `test_sys_runtime.py::test_confinement_and_permissions`).
  *macOS*: Seatbelt profile `(deny network*)` + deny read/write of the token path. *Linux*, two layers, stricter than
  macOS (no new filesystem access at all): (1) **Landlock** (kernel ≥ 5.13 with `CONFIG_SECURITY_LANDLOCK` and
  `landlock` in the LSM list): a ruleset that handles every filesystem right of the running ABI and grants none; ABI ≥ 4
  also denies TCP bind/connect, ABI ≥ 6 scopes signals and abstract unix sockets to the domain; (2) **seccomp-bpf**,
  always: EACCES for every path-taking open/create/exec/modify syscall, EPERM for socket/connect/bind/listen,
  io_uring, ptrace, process_vm_readv/writev; a foreign syscall ABI (or x32) kills the process. If Landlock is absent
  (e.g. Docker Desktop's LinuxKit kernel ships without `CONFIG_SECURITY_LANDLOCK`) the policy says so on stderr and
  layer 2 alone keeps the filesystem closed; `LS_CONFINE_REQUIRE_LANDLOCK=1` makes that case fail closed (policy
  exits 4). If seccomp cannot be installed, confinement fails and the policy exits 4. The test asserts that the
  Landlock report on stderr matches what the kernel offers. Coverage builds only (`-DLS_COVERAGE`, `make coverage`):
  the Landlock domain additionally allows writing `.gcda` files beneath the coverage build dir, and SIGTERM flushes
  counters; never in normal builds. Limits: same-uid processes that are *not* confined (or the operator's shell) can
  still read the token; that is the honest boundary of the host shim.
- **Tracker/target no-reply** is not a bus fault: `cube_valid=0` (target keeps last value). Servo no-reply /
  persistent checksum errors after retries ⇒ HOLD(BUS_FAULT).
- Death detection (disconnect, child exit, ESRCH on a held reply) → HOLD; QUARANTINE increments the epoch and (QNX)
  revokes the policy's weights mapping.
**Policy process** (`runtime/policy_main.c`, ML-1 items 2 & 6, RTML-1, EVAL-1): per observed tick it runs the C MLP,
ACT temporal ensembling (`core/temporal_ens.c`, `w_i = exp(-m·i)`, i = 0 oldest, `te_m` from calib.json, default
−0.5; bit-exact with `ml/rollout.py`), sends the ensembled plan for t..t+H−1 (row 0 = executed a_t), each target
saturated to the MJCF range (`--no-range-clip` disables). It asks for help when the **3-tick trailing mean** of the
§5 score exceeds calib.json `threshold`, at most once per `refractory` ticks; the HELP `score` field carries the
windowed score. After a resolved HELP or a period in HUMAN/HELP the ensembler and score window are cleared and the
refractory restarts. Without `--calib`/`--threshold` it never asks. stdout: `READY`, then JSON event lines.
**Ask rule with the learned help head** (HELP-IQ-1 item 2, EVAL-4; this is the shipped rule). If `--help-head F.lsh`
is given, or a `help_head.lsh` sits next to `--calib` (and no explicit `--threshold` is given), the ensemble rule above
is replaced: the policy asks when the `core/help_head.c` logit over `[normalised policy input, task tick / t_scale,
sw/(1+sw)]` is **greater than** the threshold stored in the `.lsh` (sw = the windowed §5 score; task tick = ticks
since the current target first appeared, restarting on a new target). An **LSHELP02** head also carries a
**deadline D** (task ticks, shipped D = 275): the policy also asks **once per task** at the first eligible tick with
task tick ≥ D ("deadline OR head"; `evalx/shadow.py` applies the identical rule). Same refractory and resets as
above. `--no-help-head` or an explicit `--threshold` keeps the ensemble rule. The ready line gains `"detector"`
(`help_head`|`ensemble`) and `"deadline_ticks"` (−1 = none); the HELP event gains `task_tick`, `detector_score` and
`"trigger":"head"|"deadline"`; the HELP message `score` field carries the logit. A head file the loader rejects (e.g. an
LSHELP02 file read by a binary built before LSHELP02: `bad magic`) is fatal: the policy prints
`policy: bad help head …` on stderr and exits with status 2 (`runtime/policy_main.c`; it does not silently fall back).
With no head file found next to `--calib`, the ensemble rule applies. Rebuild from current `core/` before staging.
**LSHELP03 AND mode** (recoverability gate, §13; `evalx/preregistration_v2.yaml`): an LSHELP03 head with mode 1 asks
only at an eligible tick (POLICY, outside refractory) whose task tick t is in `[D, D + window]` **and** whose logit
is > threshold, at most once per task (`"trigger":"deadline_gate"`); if the window passes without an ask while the task
is still running, the policy prints one `{"event":"needs_reset","tick","task_tick","detector_score",
"window_max_score","threshold","deadline_ticks","window_ticks","predicted_verdict":"TOO_LATE"}` line and sends **no**
HELP (it keeps control; decisions are made on eligible POLICY ticks only). `core/help_head.c::ls_hh_and_decide` is
the single implementation; `evalx/shadow.py` applies the identical rule (closed-loop parity:
`tests/py/test_eval_recgate.py`). The ready line gains `"gate_mode":"and"|"or"` and `"gate_window_ticks"`; the exit
line gains `"needs_reset"` (count). LSHELP01/02 heads behave exactly as before (mode OR).
**Console** (`runtime/console_cli.c`): single command or `--json` (one request line → one reply line:
`{"op":"take"|"cmd","q":[6]|"release"|"resolve","res":"resume|corrected|abort"|"quarantine"|"status"|"loghead"}`).

## 5. Policy weights file `.lsw` (ML writes, `core/mlp.c` reads)
Little-endian. Header: `char magic[8]="LSMLP001"; u32 n_members; u32 n_layers; u32 dims[n_layers+1];
u32 in_dim; u32 out_dim (=LS_H*LS_NJ); f32 in_mean[in_dim], in_std[in_dim], out_mean[out_dim], out_std[out_dim];`
then for each member, for each layer: `f32 W[out][in]` row-major, `f32 b[out]`. Hidden activation ReLU, linear out.
Input vector (in_dim = 25): `q[6], qd[6], cube_pos[3], cube_rot6d[6], target[3], cube_valid[1]`, where
`cube_rot6d = [R[:,0], R[:,1]]` (column 0 then column 1) from the tracker quaternion (w,x,y,z) **as received**
(i16/32767, not renormalised); with `cube_valid=0` the last values are passed through (SYS-2). Reference:
`core/mlp.c::ls_mlp_obs_to_input`, numpy `lspy.lockstep_c.obs_to_input_ref`. On the real loop observations are
bus-quantised (ticks, µm, 1/32767); train/calibrate on `sim.units` round-tripped observations.
Output = normalized joint-target chunk → denormalize → `a[LS_H][LS_NJ]` (absolute rad). ML trains in a residual
space: `out_mean/out_std` are statistics of the chunk relative to the current q and the exported net carries ±q
through 12 pass-through ReLU units per hidden layer (v1: dims 25-268-268-268-60), so the formula above still yields
absolute radians (ML-1 item 1).
Help score (C and Python must match bit-for-bit on the same platform):
`score = mean_{h,j} ( var_m(a_m[h][j]) / out_std[h*6+j]^2 )`, population variance (ddof=0).
`ml/artifacts/<model>/calib.json`: `threshold, alpha, n_cal, budget` plus (ML-1 item 6) `window` (trailing-mean
length, 3), `refractory` (20 ticks), `te_m`, `thresholds_by_budget`, `thresholds_by_alpha`, per-detector calibration
and `model_lsw_sha256`. The threshold applies to the windowed score. `calib.json` may also carry an additive
`help_detector` block describing the shipped head (HELP-IQ-1); `threshold` keeps its meaning.

**Help head file `.lsh`** (ML/EVAL write, `core/help_head.c` reads; full layout in `core/help_head.h`). Little-endian,
4-byte aligned. `char magic[8]="LSHELP01"; u32 n_in; u32 n_layers; u32 dims[n_layers+1]` (dims[0] = n_in,
dims[last] = 1); `u32 x_dim (=25); u32 use_time; f32 x_mean[25], x_std[25]; f32 mu[n_in], sd[n_in];` per layer
`f32 W[out][in]` row-major, `f32 b[out]`; then `f64 threshold; f64 t_scale (=400)`. **`LSHELP02`** = the same layout
followed by `f64 deadline_ticks` (≥ 0); an LSHELP01 file loads with deadline −1 (no deadline). Hidden ReLU, output a
logit, no FMA (`-ffp-contract=off`); bit-exact with `ml/help_head.py` (`tests/py/test_helpiq_parity.py`).
**`LSHELP03`** = the LSHELP02 layout followed by `u32 mode; u32 window_ticks` (mode 0 = OR, identical to LSHELP02;
mode 1 = AND, §4; window ≤ 100000; AND needs deadline ≥ 0). Unknown mode ⇒ `LS_HH_E_MODE` ("bad mode", fatal in the
policy). Only a head with mode set is written as LSHELP03, so LSHELP01/02 files are byte-identical to before.
LSHELP03 files: `ml/artifacts/v1/help_heads/gate_a10.lsh` / `gate_a05.lsh` (recoverability head, AND, D*, window 40);
`help_heads/recoverable.lsh` is the same head as LSHELP01 without a threshold. They are **not** the shipped default. The shipped
file is `ml/artifacts/v1/help_head.lsh` (risk head + deadline 275, LSHELP02), staged on QNX as
`/proc/boot/help_head.lsh` next to `/proc/boot/calib.json`.

## 6. Python in-process API (`sim/env.py`)
```python
class So101Env:
    def __init__(self, seed: int, card: dict | None = None, render: bool = False): ...
    def reset(self, seed: int | None = None, card: dict | None = None) -> dict   # obs dict
    def obs(self) -> dict          # {"tick","q","qd","cube_pos","cube_quat","cube_valid","target"} (numpy)
    def step(self, goal_q: np.ndarray) -> dict   # one control tick, returns obs
    def success(self) -> tuple[bool, str]
    def snapshot(self) -> object   # opaque, includes RNG + fault state
    def restore(self, snap) -> None
    def apply_fault(self, kind: str, **kw) -> None
    def apply_perturbation(self, kind: str, **kw) -> None
    def world_poses(self) -> np.ndarray  # [n_bodies, 7] for rendering (§9)
sim.oracle.Oracle(env).act(obs) -> np.ndarray   # scripted DLS-IK expert, joint targets (rad), recovers from any state
```
Additive (SIM-1 item 1): `set_torque(bool[6])`, `true_state()` (privileged, eval only), `start_record(path)` /
`stop_record()`, `tracker_dropped()`, `servo_silent(id)`, `init_info`, `event_log`, `episode_ticks` (card
`sim.episode_ticks`, default 400); Oracle `act_with_label(obs)` (DART executed vs clean label), `state()/set_state()`,
`phase`, `regrasps`. Scenario cards for the sim's own distributions: `sim.cards.sample_card(seed, "nominal"|"perturbed")`.
**Episode success** (ML-1 item 3, used by ML, EVAL and the host demo): `env.success()` true on 5 consecutive ticks
(`ml.common.SUCCESS_SETTLE`) within `env.episode_ticks`. **Seed ranges** (ML-1 item 4): train 100000.., extra
150000.., val 200000.., cal 250000.., intervention 300000.., eval 400000..; nothing reported was trained/calibrated on.
**Intervention episodes** EVAL → ML (ML-1 item 5): one npz per episode with `X, A_EXEC, SRC (0 policy, 1 human/oracle,
2 held waiting for the human; EVAL-2), LAB, TICK, SCORE, SW, TIDE, CHUNK, Q, CUBE, CUBE_VALID, TARGET, meta`; verdict
file = JSON list of `{seed, tick, verdict}` (`ml.retrain --episodes DIR [--verdicts FILE]`).
C helpers for Python (built by SYS into `build/host/libls_core.{dylib,so}`): `ls_mlp_load`, `ls_mlp_forward`
(returns all member chunks + mean + score), `ls_gate_*`, `ls_sts_encode/decode`, `ls_chain_*`. ctypes wrapper
in `lspy/lockstep_c.py` (SYS owns; also `ls_te_*`/`ls_help_*` temporal-ensembling and help-decision bindings).

## 7. Scenario card (`cards/*.json`, schema `schemas/scenario-card.v1.json`, EVAL owns)
```json
{"schema":"lockstep/scenario-card/v1","id":"sha256:<hex of canonical JSON without id>",
 "name":"cube slip at grasp","tags":["slip","from-incident"],"split":"seen|heldout|nominal|perturbed|falsifier",
 "provenance":{"source":"incident|synthetic|lerobot","incident_id":"...","model":"sha256:...","log_head":"..."},
 "sim":{"seed":4242,"init":{"cube_pos":[..],"cube_yaw":0.3,"target":[..]},"friction_scale":1.0},
 "perturbations":[{"tick":40,"kind":"push","force":[0,1.5,0],"duration_ticks":3}],
 "faults":[{"tick":60,"kind":"tracker_dropout","ticks":5}],
 "expected":{"outcome":"success","invariants":["no_unsafe_cmd","hold_on_fault"]}}
```

## 8. Decision log (JSONL, hash-chained, `core/chain.c`; verifiers `tools/verify.py`, `lspy.lockstep_c.verify_chain_lines`)
Each line: `{"seq":n,"tick":t,"kind":"MODE|LEASE|CLAMP|HELP|TAKEOVER|RESOLVE|DEATH|FAULT|BOOT","mode":..,
"reason":..,"inputs":{...},"decision":{...},"prev":"<hex>","h":"<hex>"}` with
`h = sha256("LSv1\0" || prev_bytes || canonical_json(line without prev,h))`. Genesis prev = 32 zero bytes.
Canonical JSON = `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=True)`. `mode`/`reason` are names
(`"HOLD"`, `"LEASE_EXPIRED"`); numbers are integers only (joint angles `q_urad`/`target_urad` in micro-radians, scores
`score_e6`). A gate rejection is a `CLAMP` (limit reasons) or `LEASE` record with `decision.accepted=false`.
**No wall-clock fields anywhere in QNX logs.** The timing-key rule (`tools/licence_guard.sh`, DEVOPS-4) applies per
key token (split on non-alphanumerics and camelCase): a token equal to `ms|us|ns|sec|s` (optionally digit-prefixed)
or containing `time|clock|duration|latency|jitter|elapsed` is rejected (so `status`, `inputs`, `items` pass and
`timestamp`, `timeout`, `t_ms`, `latencyUs` fail); free text in QNX logs is also scanned for numeric durations.

## 9. Evidence layout (EVAL + DEVOPS; FRONT consumes)
```
evidence/
  summary.json                 # {"schema":"lockstep/summary/v1","headline":[{id,label,value,unit?,env,source}]} (DEVOPS-3)
  incidents/<id>/card.json events.json real.f32 ghost.f32 log.jsonl verdict.json SHA256SUMS
  ci/v1_vs_v2.json             # per card: k/n v1, k/n v2, verdict fixed|regressed|unchanged|still_failing, McNemar
  ci/test_ledger.jsonl         # every recorded test run (DEVOPS), failures included
  detectors.json               # per help-score: precision@budget, recall, lead(ticks), AUROC, vs random/clock
  faults/fault_matrix.json     # per fault row: n_pass/n, expected, observed reasons
  eval/                        # prereg lock, gate integration, parity, falsifier, retrain, verdicts (EVAL)
  demo/                        # `make demo-host`: run.json, driver_result.json, decision_log.jsonl, logs/, episodes/<n>/{card.json,world.f32}
  qnx/<run>/...                # target logs (scrubbed), only when produced on QNX (QNX-SEC)
```
Every leaf directory carries `SHA256SUMS`. `summary.json` `source` forms (re-derived by `make verify`): `path`
(dotted, `a.b[2].c`), `list`+`count_where`, `len`; statistics objects `{"k","n","wilson95"}` and `{"b","c","p_exact"}`
are recomputed (1e-6). The first 3 headline entries are the README headline. Headline ids used by devpost
(BD-2; EVAL-2 item 4 deviations accepted): `help_precision_lift, ask_budget, heldout_fixed, heldout_regressed,
mcnemar_p, unsafe_bus_writes, hostile_ticks, verdict_*, known_bad_gate, parity_check, detector_table_ref,
fault_matrix_pass/total (HOST)`, plus EVAL's extras.
`real.f32`/`ghost.f32`: float32 `[frames, n_bodies, 7]` world poses (pos xyz, quat wxyz) at 20 Hz; real frame 0 =
tick `verdict.json.frame0_tick` (0) and `ghost.f32` starts at `verdict.json.ghost_start_tick` = the FORK event tick
(FRONT-1, EVAL-2 item 3). `events.json`: `[{"tick":..,"type":"HELP|TAKEOVER|FORK|LRP|RECOVERED|DROP|RESUME","detail":{...}}]`;
body list in `evidence/bodies.json` (`python -m sim.recorder --bodies evidence/bodies.json`).
JSON shapes the site reads (FRONT-2): `ci/v1_vs_v2.json` `{"env","cards":[{"card_id","name","split","v1":{"k","n",
"wilson95"},"v2":{..},"verdict","mcnemar":{"b","c","p_exact"},"seeds":[..]}],"gate":{"verdict":"PASS|FAIL|INVALID|
NEEDS_REVIEW","reason"}}`; `detectors.json` `{"env","detectors":[{"name","precision_at_budget","recall","lead_ticks",
"auroc","budget"}]}`; `faults/fault_matrix.json` `{"rows":[{"fault","n_pass","n","expected","observed","env"}]}`;
`incidents/<id>/verdict.json` `{"verdict","reason",...}`.

## 10. Make targets (DEVOPS owns Makefile)
`make setup` (uv venv + deps + menagerie) · `make core` (host C libs/binaries) · `make test` ·
`make train` · `make eval` · `make demo-host` (end-to-end multi-process run over real sockets, see below) ·
`make evidence` · `make render` · `make site` (`web/build.sh`: render clips, stage data + GLB, vite build; FRONT-3;
smoke: `cd web && npm run smoke`) · `make verify` (re-check committed evidence, no QNX) · `make limits`
(regenerate `core/so101_limits.h`) · `make gate-envelope` ([HOST] legacy vs data-derived gate envelope on v1) ·
`make qnx-build` / `make qnx-image` / `make qnx-run` (need QNX SDP; see docs/SETUP_QNX.md) ·
`make recgate-prereg` / `make recgate` / `make recgate-evidence` (pre-registered recoverability gate, §13).
**demo-host** (`tools/demo_host.py` + `tools/demo_host.yaml`): `sim.bus_emulator` (:5555 bus, :5556 control) →
`build/host/rt_core --sync --period-ms 50` → `build/host/policy --calib ml/artifacts/v1/calib.json` → driver
`tools/demo_driver.py`, a human-style operator that only uses the control channel and `console_cli --json`: per
perturbed card it TAKEs, resets the card, RELEASEs (arms); on HELP it takes over with `sim.oracle` (TAKE → CMD stream
→ RESOLVE CORRECTED → RELEASE); with `--require-help` the run fails unless a HELP was asked and resolved. The
supervisor verifies the hash chain, that the console's `loghead` is in it, and writes `evidence/demo/run.json` +
`SHA256SUMS` (no wall-clock fields). The loop is asynchronous, so episode outcomes can differ between runs.

## 11. Honesty & licence rules (everyone)
No QNX performance numbers (no ms, jitter, tick counts from QNX timers, boot times). Lead times only as
"N ticks @20 Hz simulated". Label every figure [HOST] or [QNX]. Never say safe/certified/compliant/tamper-proof.
No QNX SDP files, headers, binaries or images committed. No hardcoded results: every number in evidence,
web or devpost must be produced by a script from a run and be reproducible with a make target.

## 12. Coverage, badges, Docker demo (DEVOPS; appended 2026-12-01)
- **`make coverage`** (`tools/coverage.py`): builds core/ + runtime/ into `build/host-cov` with `-O0 -g --coverage`,
  runs the C suites and then pytest under pytest-cov with `BUILD_DIR=build/host-cov` (so pytest's subprocess and ctypes
  tests also count for C). Reports in `build/coverage/` (`py.json`, `c.json`, `py-html/`). pytest-cov/coverage are
  pinned in the Makefile (`COV_PKGS`), not in the locks. `EVIDENCE=1` copies them to `evidence/ci/coverage_{py,c}.json`
  and writes `evidence/ci/coverage.json`: items `{id, label, value, unit, env: HOST, source: {file, path}}` (same
  convention as `summary.json`), re-derived by `make verify` (`coverage` check, also recomputes covered/total).
  Python = in-process lines, `tests/` excluded; C = lines in `core/*.{c,h}` + `runtime/*.{c,h}`.
- **README badges** (`tools/badges.py`, run by `make readme`): block between `<!-- BADGES:BEGIN -->` /
  `<!-- BADGES:END -->` + local SVGs `docs/badges/*.svg`. Values are read from `evidence/summary.json`,
  `evidence/qnx/summary_qnx.json`, the last `evidence/ci/test_ledger.jsonl` entry, `evidence/ci/coverage.json` and
  `pyproject.toml`; each badge links to its source. `make verify` (`badges` check) fails on drift, on QNX values that
  disagree between the two summaries, and on the "QNX timing: none published" badge if the QNX log scrub finds timing.
  The badge block is excluded from the README hand-typed-number scan (it is generated). After `make ledger` or
  `make coverage EVIDENCE=1`, run `make readme`.
- **Docker** (`docker/host.Dockerfile`, image `lockstep-host`; `make docker-demo`): host only, no QNX SDP; the build
  fails if any SDP-like artefact is present. Default command `docker/host-demo.sh`: demo-host, verify build/demo,
  test, verify, licence guard, summary; exit non-zero if any step failed.
- **CI**: `.github/workflows/codeql.yml` (C/C++ via the real `make core` build in manual mode; Python with no build;
  `security-and-quality`); `ci.yml` job `coverage` uploads `build/coverage/` as artifact `coverage` + a job summary.

## 13. Recoverability gate, frontier, break-even (EVAL / HELP-IQ; appended 2026-12-01; FRONT binds to these)
Pre-registration `evalx/preregistration_v2.yaml`, hash-locked in `evidence/eval/prereg_v2.lock.json` (same mechanism as
`prereg.lock.json`; every `evalx.recgate` step refuses to run on a mismatch) before any of the fresh pools existed:
`help_train2` 560000.. (head training, with the old `help_train` 530000..), `detectors_cal2` 540000.. (clock deadline
D* + shipping selection), `detectors_test2` 550000.. (the reported evaluation, generated last). Pipeline
`evalx/recgate.py` (`make recgate`); intermediate files in `build/evalx/recgate/` (`train.json`, `frozen.json`,
`result.json`). **Gate rule:** no ask before D* (the clock's own cal2 deadline for ask rate ≤ 0.25); ask at the first
task tick in `[D*, D* + 40]` with recoverability logit > q_α; otherwise a **NEEDS_RESET** incident (§4).
q_α is cross-fitted split-conformal on train (α = 0.10 primary, 0.05 secondary).
**NEEDS_RESET incident kind.** A vetoed ask: the detector predicts that a takeover cannot rescue the task (predicted
verdict TOO_LATE), so no HELP is sent and an operator reset is requested. It is an *event*, not a fork verdict: in the
evaluation each NEEDS_RESET is checked against the clock's executed branch-B ask on the same episode
(`wrong_veto` = the clock's ask rescued it). It is **not** carried into scenario cards or the release gate: cards
replay policy-alone outcomes and the gate compares v1 vs v2 success per card, while a veto is a detector decision
under a fixed policy, so it has no v1/v2 outcome to gate on. It is not part of `evidence/incidents/` (the shipped
detector is unchanged).
Evidence files (all `env: HOST`; FRONT reads them, never recomputes):
```
evidence/eval/recgate.json            # raw source of truth (schema lockstep/recgate/v1)
evidence/eval/preregistration_v2.yaml # copy of the locked pre-registration
evidence/eval/prereg_v2.lock.json     # {file, sha256, env, note}
evidence/recgate_summary.json         # headline entries
evidence/frontier.json                # asks-vs-rescues frontier points
evidence/breakeven.json               # break-even ask cost vs the clock
```
- `recgate.json` keys: `prereg_v2_sha256, preregistration_sha256, frozen{D_star, window_ticks, q_by_alpha{a002..a030:
  {alpha,q,n,k,bound}}, exported{gate_a10,gate_a05:{file,sha256,format,mode,alpha,threshold_logit,deadline_ticks,
  window_ticks}}}, train{...}, c_ask, selection{ranking_cal2:[{name,net_rescue_per_ask}], selected, gate_selected},
  cal2{...}, test2{episodes, failures, replay_mismatch_seeds, cf_rollouts}, primary{gate_a10|gate_a05: {alpha, q,
  D_star, window_ticks, primary, gate|clock|never: <first-ask metrics>, diff_net_rescue_per_ask{point, ci95, wins},
  rescue_guard{rescues_gate, rescues_clock, ratio, ratio_ci95, threshold, holds}, claim, beats_clock, asks_saved,
  rescues_lost, rescues_gained, success_gate|success_clock|success_never|useful_precision_gate|useful_precision_clock|
  veto_rate_clock_rescued: {k,n,rate,wilson95}, mcnemar_vs_clock{b,c,p_exact}, cost{c_ask, total_gate, total_clock,
  per_episode_diff, per_episode_diff_ci95}, breakeven{c_star, c_star_ci95, failures_gate, failures_clock, asks_saved,
  gate_cheaper_at_prereg_c_ask}, needs_reset{count, clock_would_rescue, clock_would_not_rescue, episodes:[{seed, dist,
  reset_tick, alone_success, window_max_logit, clock_ask_tick, clock_branch_b_success, wrong_veto}]}, bootstrap}},
  tables{cal2|test2: [{budget, rows:[<helpeval row: name, n_asks, rescues, harms, net_rescue_per_ask, success_rate,
  boot95, diff_vs_clock_boot95, ...>]}]}, breakeven:[...], frontier{...}`. First-ask metrics = `evalx.helpeval
  .metrics_from` (`ask_rate, n_asks, success_rate, rescues, harms, failures, useful_ask_precision, net_rescue_per_ask,
  rescue_recall, median_ask_tick, ...`).
- `recgate_summary.json`: `{"schema":"lockstep/recgate-summary/v1","env":"HOST","note","entries":[{id, group, label,
  value, env, source:{file, path}}]}` (same convention as `summary.json` headlines; ids `rg_*`, e.g. `rg_claim`,
  `rg_beats_clock`, `rg_gate_net_rescue_per_ask`, `rg_clock_net_rescue_per_ask`, `rg_diff_net_ci95`, `rg_guard_holds`,
  `rg_rescues_lost`, `rg_needs_reset`, `rg_breakeven_c_ask`, `rg_mcnemar`, `rg_selected_cal2`). `value` may be a
  number, string, bool, `[lo, hi]` or a `{k,n,rate,wilson95}` / `{b,c,p_exact}` object.
- `frontier.json`: `{"schema":"lockstep/frontier/v1","env":"HOST","split":"detectors_test2","episodes","note",
  "points":[{series: "detector"|"clock_curve"|"gate_curve"|"never", name, budget? (detector), D? (clock_curve,
  gate_curve), alpha? (gate_curve), n_asks, rescues, harms, net_rescue_per_ask, success_rate, source:{file, path},
  fields:[...]}]}`. Plot x = `n_asks`, y = `rescues` (or `net_rescue_per_ask`).
- `breakeven.json`: `{"schema":"lockstep/breakeven/v1","env":"HOST","split","c_ask","cost_model","note","rows":[{name,
  budget, extra_failures_vs_clock, extra_asks_vs_clock, c_star (null if the same number of asks), total_cost,
  clock_total_cost, cheaper_than_clock_at_c_ask, when, source, fields}]}`; cost per episode = c_ask·[asked] +
  1·[failed] in reset-equivalents.
- `make verify` check **`sourced`** (`tools/verify.py::check_sourced`): in every file whose schema is one of the three
  above, an object with `source` + `value` must equal `derive(source)`, and an object with `source` + `fields` must
  equal the derived object on each listed field; HOST only. Wilson / McNemar objects inside are re-computed by the
  existing `wilson` / `mcnemar` checks. `summary.json` is **unchanged** by this work (no new headline ids).

## 14. Open image vs secure image table (SYS / QNX; appended 2026-12-01)

[QNX] only: every column comes from QNX 8.0 x86_64 guests under QEMU TCG (docs/QNX_BUILD.md §8). No timing fields.
- `evidence/qnx/open_vs_secure/hostile_actions.jsonl` (raw, written by `qnx/target_lane.py --profile hostile
  --image open|secure`; each run replaces only its own image's lines): one JSON object per (image, identity, action):
  `{"image": "open"|"secure", "identity": "uid0"|"uid1100", "action": str, "cmd": str (rt_core's pid shown as
  <rt_core_pid>), "rc": int, "out": <the probe's JSON line: {probe, target, ok, errno, stage?} | console_cli's
  {op, ok, reason?, error?, code?}> | {"raw": str} if it printed none, "rt_core_after": {mode, reason, attached}}`.
  `uid0` = `on -T policy_t`; `uid1100` = `on -u 1100:1100 -T policy_t` (the deployed identity).
- `evidence/qnx/open_vs_secure.json` (derived by `tools/qnx_open_vs_secure.py`): a JSON **list**, one entry per
  action in lane order:
  `{"action": str, "open": O, "secure": O, "open_uid1100": O, "secure_uid1100": O, "source_log":
  "evidence/qnx/open_vs_secure/hostile_actions.jsonl"}` with `O = {"outcome": "allowed"|"denied"|"error", "errno":
  str}`. `open` / `secure` are the uid 0 columns (unchanged meaning from v1); `open_uid1100` / `secure_uid1100` were
  added for the deployed identity. Outcome rule: `out.ok == true` → `allowed`, errno `"OK"`; `out.ok == false` →
  `denied`, errno = `out.errno` (ls_probe: `EPERM`, `EACCES`, …) else `out.reason` (rt_core reply, e.g.
  `NOT_PERMITTED`) else the errno name of `out.error` (console_cli strerror text); no JSON line → `error`,
  `NO_OUTPUT`. Every column must have a line for every action. Actions: `bus_open_rdwr, bus_write_byte, io_privilege,
  takeover_open, takeover_call, network_socket, spawn_process, fork_process, signal_rt_core, weights_map_writable,
  setprio_control_band, control_open_cmd`.
- `evidence/qnx/open_vs_secure/lane_{open,secure}.json`: `lockstep/qnx-lane/v2` with `profile: "hostile"`,
  `image: {requested, booted, evidence}`, `deployed_policy: {euid, type, abilities: {<name>: <pidin flags, e.g.
  "--LI">}}` (the policy rt_core spawned at boot, read before the lane kills it) and `hostile: [<that run's lines>]`.
- `evidence/qnx/summary_qnx.json` items (env QNX): `qnx_open_vs_secure_actions` (len),
  `qnx_open_vs_secure_denied_{open,secure,open_uid1100,secure_uid1100}` (count of `denied` per column),
  `qnx_open_vs_secure_line` (one-line text). `evidence/summary.json` is unchanged (no new headline ids).
- `make verify` check **`ovs`**: the list re-derives exactly from the .jsonl with the rule above, both lane files'
  `image.booted` equal their image, `lane_secure.json` `deployed_policy` is euid 1100 / policy_t with fork flags
  `--..` (denied), and the counts in summary_qnx.json match.
