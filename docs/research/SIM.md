# SIM research notes and design record (owner: SIM)

Scope: `sim/`, which holds the MuJoCo SO-101 plant, the scripted oracle, the STS bus emulator, the control side-channel and recording. All numbers below come from commands listed in the last section. They are [HOST] numbers: macOS arm64, MuJoCo 4.0.1.

## 1. Plant: MuJoCo Menagerie `robotstudio_so101`

**Source.** [mujoco_menagerie/robotstudio_so101](https://github.com/google-deepmind/mujoco_menagerie/tree/main/robotstudio_so101), Apache-2.0.
- Pinned to commit `79a68d43c43bf2a2b281495be4c0fe7759506db2` by `sim/fetch_assets.py`, which does a sparse, blob-filtered git clone into `third_party/menagerie/` (gitignored).
- Per its [README](https://github.com/google-deepmind/mujoco_menagerie/blob/main/robotstudio_so101/README.md), it is derived from TheRobotStudio `so101_new_calib.xml`. Changes in that derivation: implicitfast integrator, default forcerange, primitive collision geoms for the gripper, camera mount.

**Actuator semantics (verified by compiling the model, `python -m sim.scene`).**
- Six `<position>` actuators, class `sts3215`: `kp=998.22`, `kv=2.731` (biasprm = [0, -kp, -kv]), `forcerange ±2.94 N·m`.
- Joint damping 0.60, frictionloss 0.052, armature 0.028. There is no activation dynamics (dyntype none).
- The XML comment says the gains are *not* a 1:1 map of LeRobot servo gains. They come from the motor-model derivation in [Gregory119/RBE501-RL-arm-project](https://github.com/Gregory119/RBE501-RL-arm-project/blob/main/gymnasium_env/README.md), assuming servo P-gain 16:
  - kp = K_m·G_p·(180/π)/R
  - kv = K_m·K_b/R
- **Consequence for the gripper.** The grip force is limited by the 2.94 N·m forcerange: the jaw saturates and squeezes at roughly 30–40 N at the pads.

**MuJoCo Playground SO-101.** [mujoco_playground](https://github.com/google-deepmind/mujoco_playground) has `SO101PickCube` (PPO, sim2real), teleop and sysid tasks.
- Its sysid-tuned constants differ a lot from Menagerie's (e.g. shoulder_pan armature 0.1088 vs 0.028).
- We keep Menagerie's values so the plant matches the public asset. Using sysid constants would be a one-line change in `sim/scene.py`.

**Our scene (`sim/scene.py`, built with `MjSpec` on top of `so101.xml`):**
- **Timestep.** Forced to 0.002 s (Menagerie default is 0.005). A 20 Hz tick is 25 substeps (CONTRACTS §1).
- **Table.** A table box with its top at z = 0.
- **Cube.** A free box, condim 4, colour red.
- **Target.** A mocap target body: a non-colliding green disc of radius 3.5 cm.
- **Camera and sensing site.** An overview camera, and a `tcp` site at (0, 0, −0.085) in the gripper frame, between the jaws.
- **Actuator groups.** Each actuator is put in its own group *i*. A torque-off servo is then implemented with `m.opt.disableactuator |= 1<<i`: the joint is passive, with gravity, joint damping and friction only.
  - Source: [XML reference, option/actuatorgroupdisable](https://mujoco.readthedocs.io/en/stable/XMLreference.html#option-actuatorgroupdisable).
  - Chosen over zeroing gains because it changes only one integer that is already stored in the snapshot.
- **Gripper geometry facts the oracle uses** (measured from the compiled model):
  - Jaws open along +x of the `gripper` body frame. The fixed-jaw inner face is at x ≈ −0.0098 m.
  - The tips sit about 16 mm below the `tcp` site.
  - Tip distance: 16 mm at q=0, 40 mm at 0.3, 91 mm at 1.0.
- **Pointing-down workspace is shallow.** Measured with `Oracle.ik` over a grid:
  - Errors are 0 mm for r ∈ [0.10, 0.27] m at z = 0.02–0.06.
  - At z = 0.10 only r ≈ 0.16–0.20 m is reachable.
  - This is why carry height is 0.07 m (0.05 m near the base), and why cube and target radii are sampled in [0.15, 0.25] m.

## 2. Units (`sim/units.py`, CONTRACTS §1)
- **Position.** ticks = rint(q·4096/2π) + 2048, clamped to 0..4095.
  - Round-trip error is ≤ ½ tick (0.77 mrad). Every tick is exactly invertible (`tests/py/test_sim_units.py`).
  - The gripper uses the same linear map; its joint range maps to ticks 1934..3186.
- **Speed.** ticks/s, sign-magnitude, sign bit 15.
- **Load.** ‰ of forcerange, sign bit 10.
- These sign bits match LeRobot's `STS_SMS_SERIES_ENCODINGS_TABLE` at [lerobot@d0bb6ba tables.py](https://github.com/huggingface/lerobot/blob/d0bb6ba102bcd294a08f7bd94111378873e1edc9/src/lerobot/motors/feetech/tables.py). LeRobot `main` has since replaced this file with a rustypot-backed bus, so we cite the pinned commit.

## 3. Feetech STS framing (`sim/sts.py`, independent of `core/`)
Primary source: Feetech's own SDK [FTServo_Python](https://github.com/ftservo/FTServo_Python) (`scservo_def.py`, `protocol_packet_handler.py`, `group_sync_read.py`, `sms_sts.py`).
- **Packet format.** `FF FF ID LEN INSTR P.. CHK`, with LEN = nparams + 2 and CHK = ~(ID+LEN+INSTR+ΣP) & 0xFF. Status packets have the same shape with ERR in place of INSTR.
- **Instructions.** PING 0x01, READ 0x02, WRITE 0x03, REG_WRITE 0x04, ACTION 0x05, SYNC_READ 0x82, SYNC_WRITE 0x83. Broadcast ID 0xFE gets no status reply.
- **SYNC_READ.** Request params are `addr len id1..idN`. Every servo answers with its own status packet; the SDK parser does not depend on reply order. Our emulator answers in request order.
- **Byte order.** STS is little-endian (`sms_sts.py` protocol_end = 0). SCS is big-endian. Waveshare's [ST memory map](https://docs.waveshare.com/Memory_Map_Explanation/ST_Servo_Memory_Map_Explanation) agrees.
- **Registers** (LeRobot table, address/size):
  - Model_Number 3/2: 777 for STS3215 in LeRobot. This is UNVERIFIED against a Feetech primary source.
  - ID 5, Torque_Enable 40 (0x28), Goal_Position 42 (0x2A).
  - Present_Position 56 (0x38), Present_Velocity 58 (0x3A), Present_Load 60 (0x3C).
  - Status 65 (0x41), Moving 66.
- **Golden vectors.** Checksums were computed by hand in `tests/py/test_sim_sts.py`. `PING id1 = FF FF 01 02 01 FB` is the canonical vendor example.
  - The vectors are exported to `sim/sts_golden_vectors.json` (`python -m sim.sts`) so SYS can cross-check `core/sts_proto.c`.
- **Decoder.** It resynchronises on `FF FF` after garbage or a bad CHK. `FF FF FF` slides by one, because ID 0xFF is invalid.

## 4. Emulator semantics (`sim/bus_emulator.py`, CONTRACTS §2/§3)
- **Connections.** TCP server on 127.0.0.1:5555. One bus client at a time; a new client is accepted when the previous one closes.
- **Ticks.** Physics advances by exactly one tick only on `SYNC_WRITE` to 0x2A (goal). PING, READ, WRITE, SYNC_READ and other SYNC_WRITEs leave time unchanged (tested).
- **Torque enable.** Writing 0 disables that servo's actuator group, so the joint is passive. Writing 1 re-enables it. Goals written while torque is off are stored but ignored.
  - **Design choice:** on enable, the goal is set to the present position ("enable-at-present", no lurch). Real STS servos may move to the stored goal; rt-core's HOLD writes present positions anyway.
- **Present registers.** Computed from the sim: position from `q_reported`, which respects `servo_no_reply`; speed from qvel; load from `actuator_force / forcerange` (0 when torque is off).
- **Faults on the bus:**
  - `drop_bytes n` drops the next n outgoing bytes.
  - `corrupt_chk n` flips the CHK of the next n status packets.
  - `servo_no_reply` and `tracker_dropout` suppress replies.
  - `tracker_invalid` replies with `valid=0`.
- **Control side-channel.** JSON lines on 5556. Ops: reset, state, snapshot, restore, fault, perturb, success, record, stop_record, shutdown.
  - Extras: `stats` (rx/tx/fault counters), `hello`, `drop_snapshot`.
- **QEMU.** Use `-chardev socket,id=ser0,host=127.0.0.1,port=5555,reconnect-ms=1000 -serial chardev:ser0`. QEMU is the client; omitting `server` means client mode.
  - `reconnect=` (seconds) was removed in QEMU 10.2; use `reconnect-ms`. See [qemu-options.hx](https://gitlab.com/qemu-project/qemu/-/blob/master/qemu-options.hx) and [removed-features](https://gitlab.com/qemu-project/qemu/-/blob/master/docs/about/removed-features.rst).
  - On aarch64 `virt` the second PL011 exists only with a second `-serial` and `secure=off` ([virt.rst](https://gitlab.com/qemu-project/qemu/-/blob/master/docs/system/arm/virt.rst)).
  - The emulator does nothing QEMU-specific: it reads raw bytes.
- **Ordering.** Broadcast SYNC_WRITE has no reply. A client that then uses the control channel on *another* socket must first do a round-trip on the bus (`BusClient.sync()`, a PING), or the two can race. A real rt-core always issues the next SYNC_READ, which serialises naturally.

## 5. Determinism and snapshots
- **Documentation basis.** The MuJoCo docs define the *integration state* (`mjSTATE_INTEGRATION` = FULLPHYSICS | USER | WARMSTART) as the full input to forward dynamics: two mjData with equal integration state produce identical output ([Simulation › State](https://mujoco.readthedocs.io/en/stable/programming/simulation.html#integration-state)). Bit-exact reproducibility is promised only on the same version and architecture ([Computation › Reproducibility](https://mujoco.readthedocs.io/en/stable/computation/index.html#reproducibility)).
- **Warmstart.** `qacc_warmstart` is written in `mj_advance`, not in `mj_forward` ([engine_forward.c](https://github.com/google-deepmind/mujoco/blob/main/src/engine/engine_forward.c)). After restore we only call `mj_kinematics`.
- **Snapshot contents:**
  1. `mj_getState(..., mjSTATE_INTEGRATION)`. In 4.0.1 this also includes HISTORY and PLASTIC.
  2. A copy-on-write record of every model field that reset or perturbations change. That covers cube size/mass/friction, and the fields recomputed by `mj_setConst`: invweight0, `dof_M0`, `bvh_aabb`, `stat.meaninertia`, and others. It also includes `opt.disableactuator`.
  3. All Python state: PCG64 RNG state, tick, pending event schedule, active perturbations/faults, tracker history (for latency), reported q, torque mask.
- **Tests** (`tests/py/test_sim_env.py`):
  - Same seed and card give byte-identical trajectories.
  - snapshot → run 60 ticks → restore → run 60 ticks is byte-identical (qpos, qvel, obs, world poses). This holds when restoring in place *and into a different env instance* reset with another cube. It is tested at 4 points, including mid-push and mid-fault.
  - A guard test asserts that every `MjModel` ndarray matches after a cross-instance restore. This caught `bvh_aabb`/`dof_M0` missing from an early version.
- **Copy cost.** `mj_copyData` would also work but copies far more. A deepcopy of `MjModel` costs about 7.5 ms, which is why we use the field record instead.

## 6. Oracle (`sim/oracle.py`)
- **IK.** Weighted damped least squares, Δq = Jᵀ(JJᵀ+λ²I)⁻¹We, with λ = 0.03 and rotation weight 0.35 (Buss, [IK survey 2004/2009](https://mathweb.ucsd.edu/~sbuss/ResearchWeb/ikmethods/iksurvey.pdf); also Wampler 1986, Nakamura & Hanafusa 1986). It uses the five arm joints, `mj_jacSite` on `tcp`, and a 6-D error: position plus the gripper frame pointing down with the jaw axis aligned to a cube face (yaw chosen mod π/2 closest to the wrist's natural yaw).
- **Motion.**
  - Waypoints are rate-limited and interpolated in *cylindrical* coordinates about the base. Straight Cartesian lines between opposite sides of the base got stuck in the unreachable region near it.
  - If the waypoint IK error is above 5 mm (arm stretched out of the pointing-down workspace), the oracle solves for the final goal from the current and ready-pose seeds and moves there in joint space, limited to 0.12 rad/tick.
- **Phases and recovery.** approach → descend → grasp → lift → transport → place → release → retreat → done. Every tick it re-classifies the situation:
  - cube in hand (geometric check in the gripper frame plus gripper angle) → transport;
  - lost in hand for ≥ 2–3 ticks → re-approach and regrasp;
  - cube moved under the descending gripper → re-approach;
  - cube already on target → retreat;
  - tracker invalid → freeze and keep the gripper command.
- **Release.** Before retreating it backs the fixed jaw 6 mm off the cube face; before this fix the cube was dragged on lift.
- **Observation-only.** It uses q, tracker pose and target, so it can serve as the takeover/ghost oracle over the bus.
- **DART.** Laskey et al. 2017, [arXiv:1703.09327](https://arxiv.org/abs/1703.09327): inject noise into the supervisor's *executed* actions while recording the clean labels, so demonstrations cover recovery states. `Oracle(env, noise_std=σ)`; `act_with_label` returns `(executed, label)`.

## 7. Measured oracle success [HOST]
Command: `PYTHONPATH=. .venv/bin/python -m sim.oracle --n 500 --dist {nominal|perturbed} --out sim/results/oracle_<dist>.json`. Seeds are 0..499 and the episode cap is 400 ticks. Success requires all of: cube within 3.5 cm of the target, resting, no gripper contact, TCP ≥ 5 cm above the cube, and the oracle in `done`.

| distribution | n | success | rate | median ticks to success | failures |
|---|---|---|---|---|---|
| nominal | 500 | 500 | 100.0 % | 57 | none |
| perturbed (1–3 random events: pushes, friction drop, nudge, tracker dropout/latency) | 500 | 492 | 98.4 % | 58 | 6 cube_not_in_target, 2 cube_fell_off_table |
| nominal + DART noise σ=0.01 rad on executed targets | 200 | 197 | 98.5 % | 65 | 2 cube_not_in_target, 1 cube_not_on_table |
| nominal + DART noise σ=0.02 rad | 200 | 155 | 77.5 % | 111 | 43 cube_not_in_target (mostly time-outs: 400-tick cap), 2 arm_not_retreated |

- **Perturbed failures.** All 8 involve a `push` event (seeds 47, 121, 293, 297, 307, 317, 489, 496). The ones inspected (47, 121) are physical: a 0.3–1 N push for 2–4 ticks launches a 20–80 g cube off the table or beyond the arm's reach (r > 0.33 m).
- **DART noise level.** Noise above 0.01 rad slows the expert sharply, because phase gates such as yaw alignment < 0.08 rad and position < 12 mm keep being missed. Results: σ = 0.02 gives 77.5 %; σ = 0.03 gave 4/10 on a 10-seed check only. For data collection use σ ≤ 0.01, or keep only successful noisy episodes. That filter is ML's choice. Per-seed rows are in `sim/results/*.json`.

## 8. Randomisation (nominal)
| Parameter | Distribution |
|---|---|
| Cube and target positions | r ∈ U[0.15, 0.25] m, azimuth ∈ U[−0.75, 0.75] rad; at least 0.10 m apart |
| Cube yaw | U[−π, π] |
| Cube half-size | U[12, 16] mm |
| Cube mass | U[20, 80] g |
| Friction jitter | U[0.8, 1.2] × card `friction_scale`, applied to the cube and the gripper pads |
| Initial arm pose | HOME_Q ± U[−0.05, 0.05] rad |
| Tracker noise | σ = 0.3 mm |

- **Why the friction jitter also touches the gripper pads.** The pads have `priority=1`, so their friction alone governs pad–cube contacts.
- **Card overrides.** Any of these can be overridden in `card.sim.init`.
- **Fixed RNG draw order.** Draws always happen in the same order, so an override does not shift the stream.

## Commands
```
PYTHONPATH=. .venv/bin/python -m sim.fetch_assets
PYTHONPATH=. .venv/bin/python -m sim.scene
PYTHONPATH=. .venv/bin/python -m sim.oracle --n 500 --dist nominal --out sim/results/oracle_nominal.json
PYTHONPATH=. .venv/bin/python -m sim.oracle --n 500 --dist perturbed --out sim/results/oracle_perturbed.json
PYTHONPATH=. .venv/bin/python -m sim.bus_emulator --seed 0          # 5555 bus, 5556 control
PYTHONPATH=. .venv/bin/python -m sim.recorder --bodies evidence/bodies.json
PYTHONPATH=. .venv/bin/python -m sim.sts --golden sim/sts_golden_vectors.json
.venv/bin/python -P -m pytest -q -o pythonpath=. tests/py/test_sim_*.py
```
