# SYS research log (core/, runtime/, qnx/)

Sources I used and why. QNX API facts were checked against the QNX 8.0 doc pages (fetched 2026-12-01 by a
research sub-agent). Items marked **UNVERIFIED** could not be confirmed from a fetched page. Update 2026-12-01: `runtime/plat_qnx.c`
now compiles with qcc 12.2 (`-Wall -Wextra -Werror`, aarch64le + x86_64) against the installed SDP headers, and
runs on a QNX 8.0 x86_64 guest (docs/QNX_BUILD.md). Entries marked **COMPILED** or **RAN [QNX]** below were
confirmed that way. LR = `https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/`.

## 1. QNX 8.0 APIs used by `runtime/plat_qnx.c`

| API / constant | Doc | Used for | Notes (8.0 specifics) |
|---|---|---|---|
| `ChannelCreate(_NTO_CHF_FIXED_PRIORITY\|_NTO_CHF_UNBLOCK\|_NTO_CHF_DISCONNECT)` | LR `c/channelcreate.html` | resmgr command channel | a channel without `_NTO_CHF_PRIVATE` is public and needs `PROCMGR_AID_PUBLIC_CHANNEL` |
| `ChannelCreatePulsePool(_NTO_CHF_PRIVATE, &nto_channel_config)` | same page (own page 404) | control-loop channel | `num_pulses`; pool exhaustion without `_NTO_CHO_CUSTOM_EVENT` sends SIGKILL to the owner |
| `ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0)` | LR `c/connectattach.html` | coid for self-pulses | first arg is `reserved` (no `nd`) in 8.0 |
| `MsgReceivePulse`, `MsgSendPulse` | LR `m/msgreceivepulse.html`, `m/msgsendpulse.html` | control thread wakeups | code in `_PULSE_CODE_MINAVAIL.._MAXAVAIL` |
| `MsgReply(v)`, `MsgError` | LR `m/msgreply.html`, `m/msgerror.html` | (held) replies | take `rcvid_t` in 8.0; ESRCH when the client died while held. **RAN [QNX]**: a negative MsgReply status makes the client's MsgSend return −1, so Lockstep sends status 0 and carries its own status in the reply header |
| `MsgInfo` + `_NTO_MI_UNBLOCK_REQ` | LR `m/msginfo.html`, `m/_msg_info.html` | io_unblock decision | `struct _msg_info` has `pid, scoid, flags, …` |
| `MsgRegisterEvent(&ev, SYSMGR_COID)`, `SIGEV_MAKE_UPDATEABLE` | LR `m/msgregisterevent.html`, `s/sigevent.html` | death notification | events are registered-only by default; updateable ⇒ kernel writes the dead pid into the pulse value |
| `procmgr_event_notify_add(PROCMGR_EVENT_PROCESS_DEATH, &ev)` | LR `p/procmgr_event_notify_add.html` | death → HOLD | doc example is exactly our sequence |
| `timer_create(CLOCK_MONOTONIC, SIGEV_PULSE_INIT…)` | LR `t/timer_create.html` | tick deadline pulse | "the event doesn't need to be registered"; `timer_settime(TIMER_ABSTIME)` page not fetched (**UNVERIFIED**, POSIX) |
| `dispatch_create_channel`, `resmgr_attach`, `iofunc_func_init`, `iofunc_attr_init`, `resmgr_context_alloc/block/handler` | LR `d/dispatch_create_channel.html`, `r/resmgr_attach.html` | `/dev/lockstep/*` | io func members have no `io_` prefix (`.msg`, `.read`, `.unblock`, `.close_ocb`) |
| `_IO_MSG`, `resmgr_msgget`, `_IOMGR_PRIVATE_BASE` | resmgr guide `messages_HANDLING_io_msg.html` | message transport | no default `_IO_MSG` handler; `resmgr_msgget` offsets are from message start; mgrid is 16-bit (`_IOMGR_PRIVATE_BASE..MAX`) (**RAN [QNX]**) |
| `io_read` pattern (`iofunc_read_verify`, `_IO_READ_GET_NBYTES`) | resmgr guide `read_write_Sample_IO_READ.html` | `cat /dev/lockstep/status` | |
| `iofunc_ocb_attach` / `iofunc_ocb_detach` with a caller-allocated extended OCB | resmgr guide (extending the OCB) | per-client id + permission | prototype takes `iofunc_ocb_t *` (pass `&ocb->hdr`) (**COMPILED**; open/close **RAN [QNX]**) |
| `ConnectClientInfoAble(scoid, NULL, 0, &able, 1)` | LR `c/connectclientinfoable.html` | ability check at open | `.flags` set to 1 if the client has it |
| `procmgr_ability_create("lockstep/takeover", …)` | LR `p/procmgr_ability_create.html` | custom ability | needs `PROCMGR_AID_ABLE_CREATE`; **RAN [QNX]** (root) |
| `procmgr_ability(pid, DENY\|LOCK\|AID…, PROCMGR_AID_EOL)` | LR `p/procmgr_ability.html`, security guide `abilities_reference.html` | lock policy abilities | AIDs are not bit flags; `PROCMGR_AID_FORK` exists (**COMPILED**) |
| `posix_spawnattr_setxflags(POSIX_SPAWN_HOLD\|SETCRED\|SETTYPEID\|SETSCHED…)` | LR `p/posix_spawnattr_setxflags.html` | held, typed spawn | setxflags overwrites all flags: read with getxflags first |
| `secpol_posix_spawnattr_settypeid(NULL, &attr, "policy_t", SECPOL_TYPE_NAME)` | LR `s/secpol_posix_spawnattr_settypeid.html` | type at spawn | no-op if no policy loaded; `-lsecpol` links (**COMPILED**) |
| `kill(pid, SIGCONT)` | posix_spawn docs (HOLD ≈ SIGSTOP) | release held child | |
| `SCHED_SPORADIC` (`sched_ss_low_priority`, `sched_ss_repl_period`, `sched_ss_init_budget`, `sched_ss_max_repl`) | LR `s/sched_param.html` | policy CPU budget | budget < period; prio > low prio |
| `secpol_get_permission(NULL,"lockstep",perm,0)`, `secpol_check_permission(&info, server_type, perm)` | LR `s/secpol_check_permission.html` | custom class per path | otype is the server's own type; header: `uint32_t secpol_type_id(void)` (**COMPILED**) |
| `shm_open(SHM_ANON)`, `shm_ctl(SHMCTL_ANON\|SHMCTL_REVOCABLE)`, `SHMCTL_SEAL`, `shm_create_handle`, `shm_open_handle`, `shm_revoke` | LR `s/shm_ctl.html`, `s/shm_create_handle.html`, `s/shm_revoke.html` | sealed weights, quarantine | seal freezes layout not contents; handle single-use, pid-bound. **RAN [QNX]**: ANON\|REVOCABLE → write → SEAL → `shm_create_handle` → policy `shm_open_handle`+`mmap` (`"weights":"shm"`) |
| `waitid(P_ALL, 0, &si, WEXITED\|WNOHANG)` | LR `w/waitid.html` | third death path | `si_pid == 0` ⇒ nothing exited |
| `devc-serpl011 -e -F -u2 0x09040000,40` | BSP docs (utility page 404) | `/dev/ser2` | aarch64 untested (BSP missing); x86_64 equivalent `devc-ser8250 -E -F -u2 0x2f8,3` **RAN [QNX]** |
| `mkqnximage`, `secpolcompile`, `secpolpush`, `secpolgenerate` | utilities `m/mkqnximage.html`; security guide | image + policy | 8.0 page lists `--policy`, not `--secpol` ⇒ mkimage.sh detects |
| docker-mac | https://gitlab.com/qnx/projects/docker-mac | qcc on macOS | needs "QNX SDP Host Tools (Linux 64-bit)" |

QEMU `virt` UART facts verified locally [HOST] (QEMU 11.1.3 `dumpdtb` + `dtc`): `pl011@9000000` SPI 1 (intid 33),
`pl011@9040000` SPI 8 (intid 40). QEMU commit (June 2024, ≥ 9.1) adds the second UART only with 2× `-serial`.

## 2. STS / Feetech protocol
* Packet format and checksum: identical to ROBOTIS Dynamixel Protocol 1.0 — https://emanual.robotis.com/docs/en/dxl/protocol1/
  (golden vectors in `tests/c/test_sts.c` are its worked examples: PING, READ, WRITE, SYNC_WRITE, status).
* Feetech STS3215 register map + sign-magnitude speed/load (bit 15 / bit 10): LeRobot Feetech tables
  (https://github.com/huggingface/lerobot, `motors/feetech/tables.py`) and FTServo SDK
  (https://github.com/ftservo/FTServo_Arduino). Same values as SIM's `sim/units.py`.
* Cross-check: SIM's independently written `sim/sts_golden_vectors.json` decodes/re-encodes byte-identically in C
  (`tests/py/test_sys_core.py::test_sts_matches_sim_golden_vectors`).
* `rad↔ticks` matches `sim/units.py` exactly (round-half-even like `numpy.rint`; tested on 28 192 values incl. ties).

## 3. Architecture / safety-pattern background
* Simplex architecture (verified safety controller + complex controller + decision module): L. Sha, "Using
  Simplicity to Control Complexity", IEEE Software 18(4), 2001, https://doi.org/10.1109/MS.2001.936213.
  `core/gate.c` is the decision module; HOLD is the safety controller; the learned policy is the complex one.
  We never claim it is verified or safe.
* Runtime assurance / leases: watchdog + epoch/sequence numbers are the standard pattern for detecting stale or
  replayed commands (cf. ASTM F3269-17 run-time assurance; lease-based control in distributed systems).
* Coding rules followed (MISRA-C:2012-inspired subset, JPL "Power of 10", Holzmann 2006,
  https://spinroot.com/gerard/pdf/P10.pdf; SEI CERT C): no dynamic allocation in `core/`, no recursion in
  production code, no VLAs (`-Wvla`), bounded loops, all inputs range-checked (`.lsw` loader validates shape,
  finiteness, alignment, trailing bytes), `-Wall -Wextra -Werror -Wshadow -Wstrict-prototypes`, fixed-width
  types, explicit operation order + `-ffp-contract=off` for bit-reproducible floats, libm-free trig in the gate.
  Deviations: `ls_obs_t` padding is copied raw between processes on one host (same ABI), and the runtime (not
  core) uses `malloc` once at start-up.
* Verification approach: exhaustive bounded enumeration of the gate (17 event kinds, all sequences to depth 6
  = 27 154 763 steps, ~3 s) with safety invariants — the cheap model-checking style recommended for small state
  machines; plus ASan/UBSan builds and a libFuzzer harness for the parser.

## 4. Host-shim confinement
* macOS Seatbelt `sandbox_init(profile, 0, &err)` (deprecated but functional; tested here: after it, `connect()`
  to a new AF_UNIX or TCP socket fails with EPERM and the token file read is denied, existing sockets keep
  working). Profile language reference: Apple sandbox profile (SBPL) as used by `sandbox-exec`.
* Linux: seccomp-bpf filter (`connect` → EPERM) after `PR_SET_NO_NEW_PRIVS`:
  https://www.kernel.org/doc/html/latest/userspace-api/seccomp_filter.html (written, not yet run on Linux).
* Honest limit: on the host all processes share one uid; the token file is protected only by confinement.

## 5. Kinematics
* SO-101 MJCF: MuJoCo Menagerie `robotstudio_so101/so101.xml` (Apache-2.0),
  https://github.com/google-deepmind/mujoco_menagerie/tree/main/robotstudio_so101. `core/gen_kin.py` extracts body
  pos/quat, joint ranges and the `gripperframe` site; FK agrees with MuJoCo `site_xpos` to < 1e-9 m on 300 random
  configurations (`test_fk_matches_mujoco`).

## 6. Build environment notes (QNX 8.0 on Apple Silicon)
* SDP 8.0 host tools are Linux x86_64 only → linux/amd64 container (`qnx/docker/Dockerfile`), derived from
  https://gitlab.com/qnx/projects/docker-mac. BSD socket functions live in `libsocket` (`-lsocket`).
* mkqnximage (`~/qnx800/host/common/bin/mkqnximage`): `--secpol=no|develop|open|secure` and `--policy=<file>`
  both exist in 8.0; local snippets are any file in `local/snippets/`, concatenated per group in glob order
  (`ifs_start.10.custom` runs before `ifs_start.~30.builtin` = startup.sh); `startup_postpci.custom` is included
  in startup.sh before the console devc line. aarch64 `--type=qemu` needs `startup-qemu-virt` (BSP package).

## 7. QNX-SEC additions (secure image, io_unblock, kernel trace) — pages fetched 2026-12-01
UG = `https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/`,
SG = `https://www.qnx.com/developers/docs/8.0/com.qnx.doc.security.system/topic/manual/`.

| API / tool | Doc | Used for | Notes |
|---|---|---|---|
| secpol language: `type`, `class`, `ability`, `derive_type`, `allow T self:ability {…}`, `channel_connect:<type>`, `allow_attach`, `allow X Y:<class> <perm>`, `nonroot` | SG `secpol_language.html` | `qnx/secpol/lockstep.pol` | "by default only channels of type `default` are connectable". secpolgenerate reported the ability form `channel_connect:rtcore_t` as needed even with `allow X rtcore_t:channel connect` present, so lockstep.pol uses the ability form. Abilities listed without `nonroot` are root-only (the spawned policy is uid 1100). **COMPILED** (secpolcompile) |
| `secpolgenerate` (`-t`, config `option unrestricted`, `/dev/secpolgenerate/{policy,errors,unused}`) | UG `s/secpolgenerate.html` | open-image policy collection | the `policy` file is a DELTA against the base policy (header: "rules representing the result of actions that would have failed with the existing policy"). **RAN [QNX]** |
| `secpol_posix_spawnattr_settypeid(NULL,&attr,"policy",0)` (derived) | `secpol/secpol.h`, LR `s/secpol_posix_spawnattr_settypeid.html` | spawn type decided by `derive_type rtcore_t policy policy_t;` | **RAN [QNX]**: the generator's console line named the boot-spawned child `uid:1100 type:policy_t` |
| `procmgr_ability_create(name, flags)` | LR `p/procmgr_ability_create.html` | custom ability `lockstep/takeover` | flags = domains that hold the ability **by default**. The first version passed ROOT\|NONROOT, which gave it to every process (seen on the open image: every opener had it). Now `procmgr_ability_lookup()` then `create(name, 0)`. If it already exists, create returns its id and does not change permissions |
| `TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_REPLY, NULL, &ns, NULL)` | LR `t/timertimeout.html` | `qnx/probe/ls_probe.c help_hold` | one-shot, consumed by the next kernel call; with `_NTO_CHF_UNBLOCK` "the kernel sends an unblock pulse to the server, and it's up to the server to do a MsgReply*() or MsgError()" — the client error is whatever the server sends (EINTR here). **RAN [QNX]** |
| `TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, code, str)` | LR `t/traceevent.html` | `ls:help_send`, `ls:takeover_*` markers in `ls_plat_send` | code in `_NTO_TRACE_USERFIRST.._USERLAST` (0..0x3ff); no PROCMGR_AID_TRACE needed for user events |
| `tracelogger -r -k N -f F` (ring mode, flush on SIGINT) | UG `t/tracelogger.html` | per-incident ring | needs instrumented procnto (mkqnximage uses `procnto-smp-instr`). A 64-buffer ring wrapped before the flush (help_send was lost), so the lane uses `-k 1024` |
| `traceprinter -p fmt` | UG `t/traceprinter.html` | on-target rendering | format without `%c`/`%t` gives lines without timestamps (`CPU:00 THREAD :THREPLY pid:… tid:1`); user string events print `STR:"…"`. CONTROL/TIME records are grepped out on the target |
| mkqnximage snippet order | `~/qnx800/host/common/mkqnximage` (bash globs) | `ifs_start.70.custom` | under a UTF-8 locale bash collation ignores `~`, so `ifs_start.~30.builtin` (startup.sh) sorted BEFORE `ifs_start.50/60` — mkimage.sh now forces `LC_ALL=C` |
