/* Lockstep gate: deterministic mode / lease / limit / workspace state machine (CONTRACTS §4).
 * Pure C11: no OS calls, no allocation, no libm. Wall-clock enters only as an input (now_ms) used for the
 * liveness watchdog; it is never logged or reported.
 *
 * Modes: BOOT -> HOLD on the first tick. HOLD = hold the latched position. POLICY = execute the current
 * chunk. HELP = hold while a policy HELP request is held (no reply). HUMAN = console has taken over.
 *
 * Arming: POLICY requires armed && attached && valid chunk && !help_pending && watchdog alive.
 *   armed is set at boot iff cfg.auto_arm, by console RELEASE, or RESOLVE(RESUME|CORRECTED); it is cleared by
 *   any fault (death, lease expiry, bus fault), hard rejection, RESOLVE(ABORT) and QUARANTINE.
 *   HOLD + armed + valid ACT -> POLICY.
 * Rejections: soft (reply only, no state change): MODE (e.g. ACT while HUMAN / disarmed), chunk already
 *   over (base_tick + n <= tick -> LEASE_EXPIRED);
 *   hard (reply + HOLD + disarm): STALE_EPOCH, REPLAY_SEQ, LIMIT_POS/VEL/WORKSPACE, INVALID, HELP_PENDING.
 *   (HOLD only from POLICY; HUMAN keeps control, HELP keeps holding.)
 */
#ifndef LS_GATE_H
#define LS_GATE_H

#include "ls_msgs.h"

typedef struct {
  double qmin[LS_NJ], qmax[LS_NJ];  /* position limits, rad */
  double pos_margin;                /* targets within [qmin-m, qmax+m] are clamped, beyond -> LIMIT_POS */
  double vmax_tick[LS_NJ];          /* executed rate limit, rad per tick */
  double vreject_tick[LS_NJ];       /* reject chunk if consecutive entries differ by more (rad per tick) */
  double ws_min[3], ws_max[3];      /* end-effector (gripperframe) box, world frame, m */
  double base_pos[3];               /* robot base position in world, m (base orientation = MJCF base quat) */
  uint32_t lease_ms;                /* liveness watchdog (wall clock), refreshed by each accepted ACT */
  uint8_t auto_arm;                 /* armed at boot */
} ls_gate_cfg_t;

typedef struct {
  uint8_t mode, armed, attached, help_pending, bus_ok, have_meas, have_cmd, have_human, have_chunk, clamping;
  uint8_t have_seq;
  uint32_t reason;                  /* latched reason of the last transition into HOLD (or last fault) */
  uint32_t epoch;                   /* current policy epoch; 0 = no policy has attached yet */
  uint32_t last_seq;
  uint32_t tick;                    /* next tick to be actuated (== tick of the obs currently published) */
  uint64_t lease_deadline_ms;
  uint32_t chunk_base; uint16_t chunk_n; float chunk[LS_H][LS_NJ];
  float q_meas[LS_NJ], q_hold[LS_NJ], q_cmd[LS_NJ], q_human[LS_NJ];
  uint32_t help_seq, help_tick;
  /* counters (status only) */
  uint32_t n_act_ok, n_reject[LS_REASON_COUNT], n_clamp_ticks, n_help, n_takeover_denied;
} ls_gate_t;

typedef enum { LS_EV_TICK = 1, LS_EV_ATTACH, LS_EV_DEATH, LS_EV_ACT, LS_EV_HELP, LS_EV_TAKEOVER } ls_ev_kind_t;

typedef struct {
  uint32_t kind;
  uint64_t now_ms;                  /* monotonic wall clock (watchdog only) */
  /* TICK */
  uint32_t tick; uint8_t bus_ok; float q_meas[LS_NJ];
  /* DEATH */
  uint32_t epoch;
  /* TAKEOVER */
  uint8_t permitted; ls_takeover_msg_t tk;
  /* ACT / HELP */
  ls_act_msg_t act; ls_help_msg_t help;
} ls_gate_ev_t;

enum { LS_LOG_MODE = 1u << 0, LS_LOG_LEASE = 1u << 1, LS_LOG_CLAMP = 1u << 2, LS_LOG_HELP = 1u << 3,
       LS_LOG_TAKEOVER = 1u << 4, LS_LOG_RESOLVE = 1u << 5, LS_LOG_DEATH = 1u << 6, LS_LOG_FAULT = 1u << 7,
       LS_LOG_BOOT = 1u << 8, LS_LOG_REJECT = 1u << 9 };

typedef struct {
  /* reply to the sender of this event (ACT/HELP/TAKEOVER) */
  uint8_t reply_now;                /* 1: reply now with r; 0: HELP accepted and held (no reply) */
  ls_reply_t r;
  /* release of a previously held HELP (RESOLVE, QUARANTINE, ATTACH supersede) */
  uint8_t release_help; ls_reply_t help_r;
  /* actuation (TICK only) */
  uint8_t have_cmd; float cmd[LS_NJ];
  uint8_t prev_mode, mode;
  uint32_t log_mask;
  uint32_t reason;                  /* reason associated with this step's decision */
  uint32_t epoch;
} ls_gate_out_t;

void ls_gate_default_cfg(ls_gate_cfg_t *c);
void ls_gate_init(ls_gate_t *g, const ls_gate_cfg_t *c);
void ls_gate_step(ls_gate_t *g, const ls_gate_cfg_t *c, const ls_gate_ev_t *ev, ls_gate_out_t *out);

/* SO-101 forward kinematics (gripperframe site, base frame + cfg base_pos). Deterministic, libm-free. */
void ls_fk_ee(const double q[LS_NJ], double out[3]);
/* Returns 0 if in limits / workspace, else the reason code. Does not modify anything. */
uint32_t ls_gate_check_target(const ls_gate_cfg_t *c, const float a[LS_NJ]);

const char *ls_mode_name(uint32_t m);
const char *ls_reason_name(uint32_t r);
const char *ls_op_name(uint32_t op);
const char *ls_resolution_name(uint32_t r);

#endif /* LS_GATE_H */
