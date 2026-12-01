/* Lockstep gate state machine. See gate.h for the rules. */
#include "gate.h"
#include "ls_math.h"
#include "so101_kin.h"
#include "so101_limits.h"   /* data-derived workspace box + chunk-continuity limits (core/gen_limits.py) */

#include <string.h>

/* ---------------- kinematics ---------------- */
typedef struct { double R[3][3]; double p[3]; } tf_t;

static void quat_to_R(const double q[4], double R[3][3]) {
  const double w = q[0], x = q[1], y = q[2], z = q[3];
  R[0][0] = 1 - 2 * (y * y + z * z); R[0][1] = 2 * (x * y - w * z);     R[0][2] = 2 * (x * z + w * y);
  R[1][0] = 2 * (x * y + w * z);     R[1][1] = 1 - 2 * (x * x + z * z); R[1][2] = 2 * (y * z - w * x);
  R[2][0] = 2 * (x * z - w * y);     R[2][1] = 2 * (y * z + w * x);     R[2][2] = 1 - 2 * (x * x + y * y);
}
static void tf_mul_local(tf_t *T, const double p[3], const double R[3][3]) {
  /* T <- T * [R p; 0 1] */
  double np[3], nR[3][3];
  for (int i = 0; i < 3; i++) {
    np[i] = T->p[i] + T->R[i][0] * p[0] + T->R[i][1] * p[1] + T->R[i][2] * p[2];
    for (int j = 0; j < 3; j++) nR[i][j] = T->R[i][0] * R[0][j] + T->R[i][1] * R[1][j] + T->R[i][2] * R[2][j];
  }
  memcpy(T->p, np, sizeof np);
  memcpy(T->R, nR, sizeof nR);
}

void ls_fk_ee(const double q[LS_NJ], double out[3]) {
  static const double zero[3] = {0, 0, 0};
  tf_t T;
  quat_to_R(LS_KIN_BASE_QUAT, T.R);
  memcpy(T.p, LS_KIN_BASE_POS, sizeof T.p);
  for (int i = 0; i < LS_KIN_NLINK; i++) {
    double R[3][3], s, c;
    quat_to_R(LS_KIN_QUAT[i], R);
    tf_mul_local(&T, LS_KIN_POS[i], R);
    ls_sincos(q[i], &s, &c);
    const double Rz[3][3] = {{c, -s, 0}, {s, c, 0}, {0, 0, 1}};
    tf_mul_local(&T, zero, Rz);
  }
  for (int i = 0; i < 3; i++)
    out[i] = T.p[i] + T.R[i][0] * LS_KIN_EE_SITE[0] + T.R[i][1] * LS_KIN_EE_SITE[1] + T.R[i][2] * LS_KIN_EE_SITE[2];
}

/* ---------------- config ---------------- */
void ls_gate_default_cfg(ls_gate_cfg_t *c) {
  memset(c, 0, sizeof *c);
  for (int j = 0; j < LS_NJ; j++) {
    c->qmin[j] = LS_KIN_QMIN[j];
    c->qmax[j] = LS_KIN_QMAX[j];
    c->vmax_tick[j] = 4.0 * LS_DT_CTRL;      /* 4 rad/s (STS3215 no-load ~4.7 rad/s at 12 V) */
    c->vreject_tick[j] = LS_LIM_VREJECT_TICK[j];  /* data-derived (so101_limits.h): reject discontinuous chunks */
  }
  c->pos_margin = 0.05;
  for (int i = 0; i < 3; i++) {                  /* data-derived EE box (so101_limits.h); base frame == world */
    c->ws_min[i] = LS_LIM_WS_MIN[i];
    c->ws_max[i] = LS_LIM_WS_MAX[i];
  }
  c->lease_ms = 500;
  c->auto_arm = 0;
}

static int finite_f(float f) {
  uint32_t u; memcpy(&u, &f, 4);
  return ((u >> 23) & 0xFFu) != 0xFFu;
}

uint32_t ls_gate_check_target(const ls_gate_cfg_t *c, const float a[LS_NJ]) {
  double q[LS_NJ];
  for (int j = 0; j < LS_NJ; j++) {
    if (!finite_f(a[j])) return LS_R_INVALID;
    q[j] = (double)a[j];
    if (q[j] < c->qmin[j] - c->pos_margin || q[j] > c->qmax[j] + c->pos_margin) return LS_R_LIMIT_POS;
  }
  for (int j = 0; j < LS_NJ; j++) q[j] = q[j] < c->qmin[j] ? c->qmin[j] : (q[j] > c->qmax[j] ? c->qmax[j] : q[j]);
  double p[3];
  ls_fk_ee(q, p);
  for (int i = 0; i < 3; i++) {
    double w = p[i] + c->base_pos[i];
    if (w < c->ws_min[i] || w > c->ws_max[i]) return LS_R_LIMIT_WORKSPACE;
  }
  return LS_OK;
}

/* ---------------- state machine ---------------- */
void ls_gate_init(ls_gate_t *g, const ls_gate_cfg_t *c) {
  memset(g, 0, sizeof *g);
  g->mode = LS_MODE_BOOT;
  g->armed = c->auto_arm ? 1 : 0;
  g->reason = LS_OK;
}

static void set_mode(ls_gate_t *g, ls_gate_out_t *o, uint8_t m, uint32_t reason) {
  if (g->mode != m) {
    if (m == LS_MODE_HOLD || m == LS_MODE_HELP) {
      /* latch the hold position = current measured position (CONTRACTS §2); last command if never sensed */
      if (g->have_meas) memcpy(g->q_hold, g->q_meas, sizeof g->q_hold);
      else if (g->have_cmd) memcpy(g->q_hold, g->q_cmd, sizeof g->q_hold);
    }
    g->mode = m;
    o->log_mask |= LS_LOG_MODE;
  }
  if (m == LS_MODE_HOLD || reason != LS_OK) g->reason = reason;
  o->reason = reason;
}

static void drop_chunk(ls_gate_t *g) { g->have_chunk = 0; g->chunk_n = 0; }

static void disarm_to_hold(ls_gate_t *g, ls_gate_out_t *o, uint32_t reason) {
  g->armed = 0;
  drop_chunk(g);
  if (g->mode == LS_MODE_POLICY) set_mode(g, o, LS_MODE_HOLD, reason);
  else { g->reason = reason; o->reason = reason; }
}

static void reply(ls_gate_out_t *o, uint32_t reason) {
  o->reply_now = 1;
  o->r.status = reason == LS_OK ? 0 : -1;
  o->r.reason = reason;
  o->r.resolution = 0;
  o->reason = reason;
}

static void reject(ls_gate_t *g, ls_gate_out_t *o, uint32_t reason, int hard) {
  reply(o, reason);
  if (reason < LS_REASON_COUNT) g->n_reject[reason]++;
  if (hard) {
    o->log_mask |= LS_LOG_REJECT;
    disarm_to_hold(g, o, reason);
  } else if (reason != LS_R_MODE) {
    o->log_mask |= LS_LOG_REJECT;
  }
}

/* epoch + seq checks shared by ACT and HELP. Returns 0 if OK, else already replied. */
static int check_lease_msg(ls_gate_t *g, ls_gate_out_t *o, uint32_t epoch, uint32_t seq) {
  if (!g->attached || epoch != g->epoch) { reject(g, o, LS_R_STALE_EPOCH, 1); return -1; }
  if (g->have_seq && seq <= g->last_seq) { reject(g, o, LS_R_REPLAY_SEQ, 1); return -1; }
  g->have_seq = 1;
  g->last_seq = seq;
  return 0;
}

static uint32_t validate_chunk(const ls_gate_t *g, const ls_gate_cfg_t *c, const ls_act_msg_t *a) {
  if (a->n == 0 || a->n > LS_H) return LS_R_INVALID;
  if (a->base_tick > g->tick) return LS_R_INVALID;                       /* future chunk */
  for (unsigned h = 0; h < a->n; h++) {
    uint32_t r = ls_gate_check_target(c, a->a[h]);
    if (r != LS_OK) return r;
    if (h > 0)
      for (int j = 0; j < LS_NJ; j++) {
        double d = (double)a->a[h][j] - (double)a->a[h - 1][j];
        if (d < 0) d = -d;
        if (d > c->vreject_tick[j]) return LS_R_LIMIT_VEL;
      }
  }
  return LS_OK;
}

static void on_act(ls_gate_t *g, const ls_gate_cfg_t *c, const ls_gate_ev_t *ev, ls_gate_out_t *o) {
  const ls_act_msg_t *a = &ev->act;
  if (check_lease_msg(g, o, a->epoch, a->seq)) return;
  if (g->help_pending) { reject(g, o, LS_R_HELP_PENDING, 1); return; }
  uint32_t r = validate_chunk(g, c, a);
  if (r != LS_OK) { reject(g, o, r, 1); return; }
  if (g->tick - a->base_tick >= a->n) { reject(g, o, LS_R_LEASE_EXPIRED, 0); return; } /* chunk already over */
  if (g->mode == LS_MODE_BOOT || g->mode == LS_MODE_HUMAN || g->mode == LS_MODE_HELP || !g->armed || !g->bus_ok) {
    reject(g, o, LS_R_MODE, 0);
    return;
  }
  g->chunk_base = a->base_tick;
  g->chunk_n = a->n;
  memcpy(g->chunk, a->a, sizeof g->chunk);
  g->have_chunk = 1;
  g->lease_deadline_ms = ev->now_ms + c->lease_ms;
  g->n_act_ok++;
  if (g->mode != LS_MODE_POLICY) { set_mode(g, o, LS_MODE_POLICY, LS_OK); o->log_mask |= LS_LOG_LEASE; }
  reply(o, LS_OK);
}

static void on_help(ls_gate_t *g, const ls_gate_ev_t *ev, ls_gate_out_t *o) {
  const ls_help_msg_t *h = &ev->help;
  if (check_lease_msg(g, o, h->epoch, h->seq)) return;
  if (g->help_pending) { reject(g, o, LS_R_HELP_PENDING, 1); return; }
  if (g->mode != LS_MODE_POLICY && g->mode != LS_MODE_HOLD) { reject(g, o, LS_R_MODE, 0); return; }
  if (!(h->score == h->score)) { reject(g, o, LS_R_INVALID, 1); return; }   /* NaN */
  g->help_pending = 1;
  g->help_seq = h->seq;
  g->help_tick = g->tick;
  g->n_help++;
  drop_chunk(g);
  set_mode(g, o, LS_MODE_HELP, LS_OK);
  o->log_mask |= LS_LOG_HELP;
  o->reply_now = 0;                                   /* HELD: no reply until RESOLVE */
}

static void release_help(ls_gate_t *g, ls_gate_out_t *o, int32_t status, uint32_t reason, uint32_t resolution) {
  g->help_pending = 0;
  o->release_help = 1;
  o->help_r.status = status;
  o->help_r.reason = reason;
  o->help_r.resolution = resolution;
}

static void on_takeover(ls_gate_t *g, const ls_gate_cfg_t *c, const ls_gate_ev_t *ev, ls_gate_out_t *o) {
  const ls_takeover_msg_t *t = &ev->tk;
  o->log_mask |= LS_LOG_TAKEOVER;
  if (!ev->permitted) { g->n_takeover_denied++; reply(o, LS_R_NOT_PERMITTED); return; }
  if (g->mode == LS_MODE_BOOT) { reply(o, LS_R_MODE); return; }
  switch (t->op) {
    case LS_OP_TAKE:
      drop_chunk(g);
      if (g->have_cmd) memcpy(g->q_human, g->q_cmd, sizeof g->q_human);
      else memcpy(g->q_human, g->q_meas, sizeof g->q_human);
      g->have_human = 1;
      set_mode(g, o, LS_MODE_HUMAN, LS_OK);
      reply(o, LS_OK);
      return;
    case LS_OP_CMD: {
      if (g->mode != LS_MODE_HUMAN) { reply(o, LS_R_MODE); return; }
      uint32_t r = ls_gate_check_target(c, t->a);
      if (r != LS_OK) { reply(o, r); return; }
      for (int j = 0; j < LS_NJ; j++) {
        double v = t->a[j];
        v = v < c->qmin[j] ? c->qmin[j] : (v > c->qmax[j] ? c->qmax[j] : v);
        g->q_human[j] = (float)v;
      }
      reply(o, LS_OK);
      return;
    }
    case LS_OP_RELEASE:
      if (g->help_pending) { reply(o, LS_R_HELP_PENDING); return; }
      g->armed = 1;
      if (g->mode == LS_MODE_HUMAN) set_mode(g, o, LS_MODE_HOLD, LS_OK);
      else if (g->mode == LS_MODE_HOLD) g->reason = LS_OK;
      reply(o, LS_OK);
      return;
    case LS_OP_RESOLVE:
      o->log_mask &= ~(uint32_t)LS_LOG_TAKEOVER;
      o->log_mask |= LS_LOG_RESOLVE;
      if (!g->help_pending) { reply(o, LS_R_INVALID); return; }
      if (t->arg < LS_RES_RESUME || t->arg > LS_RES_ABORT) { reply(o, LS_R_INVALID); return; }
      release_help(g, o, 0, LS_OK, t->arg);
      g->armed = (t->arg == LS_RES_ABORT) ? 0 : 1;
      set_mode(g, o, LS_MODE_HOLD, LS_OK);
      reply(o, LS_OK);
      return;
    case LS_OP_QUARANTINE:
      g->epoch++;                       /* old epoch is dead: all its messages become STALE_EPOCH */
      g->attached = 0;
      g->have_seq = 0;
      if (g->help_pending) release_help(g, o, -1, LS_R_NOT_PERMITTED, LS_RES_ABORT);
      g->armed = 0;
      drop_chunk(g);
      if (g->mode != LS_MODE_HUMAN) set_mode(g, o, LS_MODE_HOLD, LS_R_NOT_PERMITTED);
      else g->reason = LS_R_NOT_PERMITTED;
      reply(o, LS_OK);
      return;
    default:
      reply(o, LS_R_INVALID);
      return;
  }
}

static void on_tick(ls_gate_t *g, const ls_gate_cfg_t *c, const ls_gate_ev_t *ev, ls_gate_out_t *o) {
  if (ev->bus_ok) {
    memcpy(g->q_meas, ev->q_meas, sizeof g->q_meas);
    g->have_meas = 1;
  }
  if (g->mode == LS_MODE_BOOT) {
    o->log_mask |= LS_LOG_BOOT;
    g->have_cmd = 0;
    set_mode(g, o, LS_MODE_HOLD, ev->bus_ok ? LS_OK : LS_R_BUS_FAULT);
  }
  if (!ev->bus_ok) {
    if (g->bus_ok || g->mode != LS_MODE_HOLD) o->log_mask |= LS_LOG_FAULT;
    g->armed = 0;
    drop_chunk(g);
    if (g->mode != LS_MODE_HOLD && g->mode != LS_MODE_HELP) set_mode(g, o, LS_MODE_HOLD, LS_R_BUS_FAULT);
    else { g->reason = LS_R_BUS_FAULT; o->reason = LS_R_BUS_FAULT; }
  }
  g->bus_ok = ev->bus_ok ? 1 : 0;

  /* QNX-EVIDENCE:F05 wall-clock lease watchdog: a stalled policy (SIGSTOP on target) -> HOLD LEASE_EXPIRED */
  if (g->mode == LS_MODE_POLICY && ev->now_ms > g->lease_deadline_ms) {
    o->log_mask |= LS_LOG_LEASE;
    disarm_to_hold(g, o, LS_R_LEASE_EXPIRED);
  }
  float tgt[LS_NJ];
  int have = 1;
  if (g->mode == LS_MODE_POLICY) {
    uint32_t idx = ev->tick - g->chunk_base;
    if (!g->have_chunk || ev->tick < g->chunk_base || idx >= g->chunk_n) {
      o->log_mask |= LS_LOG_LEASE;
      disarm_to_hold(g, o, LS_R_LEASE_EXPIRED);
    } else {
      memcpy(tgt, g->chunk[idx], sizeof tgt);
    }
  }
  if (g->mode == LS_MODE_HUMAN) memcpy(tgt, g->have_human ? g->q_human : g->q_hold, sizeof tgt);
  else if (g->mode == LS_MODE_HOLD || g->mode == LS_MODE_HELP) {
    if (!g->have_cmd && g->have_meas) memcpy(g->q_hold, g->q_meas, sizeof g->q_hold);
    if (!g->have_cmd && !g->have_meas) have = 0;     /* never sensed: cannot hold anything meaningful */
    memcpy(tgt, g->q_hold, sizeof tgt);
  }
  if (have) {
    int clamped = 0;
    const float *ref = g->have_cmd ? g->q_cmd : g->q_meas;
    for (int j = 0; j < LS_NJ; j++) {
      double v = tgt[j];
      if (v < c->qmin[j]) { v = c->qmin[j]; clamped = 1; }
      if (v > c->qmax[j]) { v = c->qmax[j]; clamped = 1; }
      double r = ref[j], d = v - r;
      if (d > c->vmax_tick[j]) { v = r + c->vmax_tick[j]; clamped = 1; }
      if (d < -c->vmax_tick[j]) { v = r - c->vmax_tick[j]; clamped = 1; }
      o->cmd[j] = (float)v;
    }
    if (clamped) {
      g->n_clamp_ticks++;
      if (!g->clamping && (g->mode == LS_MODE_POLICY || g->mode == LS_MODE_HUMAN)) o->log_mask |= LS_LOG_CLAMP;
    }
    g->clamping = (uint8_t)clamped;
    memcpy(g->q_cmd, o->cmd, sizeof g->q_cmd);
    g->have_cmd = 1;
    o->have_cmd = 1;
  }
  g->tick = ev->tick + 1u;
}

void ls_gate_step(ls_gate_t *g, const ls_gate_cfg_t *c, const ls_gate_ev_t *ev, ls_gate_out_t *o) {
  memset(o, 0, sizeof *o);
  o->prev_mode = g->mode;
  o->reason = LS_OK;
  switch (ev->kind) {
    case LS_EV_TICK: on_tick(g, c, ev, o); break;
    case LS_EV_ATTACH:
      g->epoch++;
      g->attached = 1;
      g->have_seq = 0;
      drop_chunk(g);
      if (g->help_pending) release_help(g, o, -1, LS_R_STALE_EPOCH, LS_RES_ABORT);
      if (g->mode == LS_MODE_POLICY || g->mode == LS_MODE_HELP) set_mode(g, o, LS_MODE_HOLD, LS_R_STALE_EPOCH);
      o->log_mask |= LS_LOG_LEASE;
      break;
    case LS_EV_DEATH:
      if (!g->attached || ev->epoch != g->epoch) break;   /* stale process: nothing it owned is live */
      g->attached = 0;
      g->help_pending = 0;                               /* the held rcvid died with the process */
      o->log_mask |= LS_LOG_DEATH;
      if (g->mode == LS_MODE_HUMAN || g->mode == LS_MODE_BOOT) { g->armed = 0; drop_chunk(g); g->reason = LS_R_POLICY_DEATH; o->reason = LS_R_POLICY_DEATH; }
      else { g->armed = 0; drop_chunk(g); set_mode(g, o, LS_MODE_HOLD, LS_R_POLICY_DEATH); }
      break;
    case LS_EV_ACT: on_act(g, c, ev, o); break;
    case LS_EV_HELP: on_help(g, ev, o); break;
    case LS_EV_TAKEOVER: on_takeover(g, c, ev, o); break;
    default: reply(o, LS_R_BAD_MSG); break;
  }
  o->mode = g->mode;
  o->epoch = g->epoch;
}

/* ---------------- names ---------------- */
const char *ls_mode_name(uint32_t m) {
  static const char *const n[] = {"BOOT", "HOLD", "POLICY", "HELP", "HUMAN"};
  return m < LS_ARRAY_LEN(n) ? n[m] : "UNKNOWN";
}
const char *ls_reason_name(uint32_t r) {
  static const char *const n[] = {"OK", "LEASE_EXPIRED", "STALE_EPOCH", "REPLAY_SEQ", "LIMIT_POS", "LIMIT_VEL",
    "LIMIT_WORKSPACE", "BAD_MSG", "NOT_PERMITTED", "POLICY_DEATH", "BUS_FAULT", "HELP_PENDING", "MODE", "INVALID"};
  return r < LS_ARRAY_LEN(n) ? n[r] : "UNKNOWN";
}
const char *ls_op_name(uint32_t op) {
  static const char *const n[] = {"NONE", "TAKE", "CMD", "RELEASE", "RESOLVE", "QUARANTINE"};
  return op < LS_ARRAY_LEN(n) ? n[op] : "UNKNOWN";
}
const char *ls_resolution_name(uint32_t r) {
  static const char *const n[] = {"NONE", "RESUME", "CORRECTED", "ABORT"};
  return r < LS_ARRAY_LEN(n) ? n[r] : "UNKNOWN";
}
