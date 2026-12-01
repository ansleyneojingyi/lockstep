/* rt_core — Lockstep real-time core (SYS).
 *
 * Owns the STS bus. Each logical tick: sense (SYNC_READ + tracker + target) -> publish ls_obs_t -> serve
 * policy / console / ghost messages -> ls_gate_step(TICK) -> SYNC_WRITE goals (the emulator advances one tick).
 * Boot (INSTANT-ON): the very first bus write is the HOLD frame, and only after it are the service paths
 * created, so no client can exist before HOLD is asserted.
 *
 *   rt_core [--bus SPEC] [--run-dir DIR] [--log FILE] [--period-ms N] [--sync] [--max-ticks N]
 *           [--lease-ms N] [--auto-arm] [--bus-timeout-ms N] [--bus-retries N] [--bus-wait-ms N]
 *           [--ws xmin xmax ymin ymax zmin zmax] [--base x y z] [--status-file FILE] [--quiet]
 *           [--respawn] [--weights F.lsw] [-- POLICY_ARGV...]        (argv after -- is spawned as the confined policy)
 */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "chain.h"
#include "gate.h"
#include "plat.h"
#include "sha256.h"
#include "sts_link.h"

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define MAX_CLIENTS 64
#define MAX_WAITERS 64

typedef struct { uint8_t used; uint32_t client; uint32_t epoch; int32_t pid; } pol_t;
typedef struct { uint8_t used; ls_rcvid_t rcvid; uint32_t client; uint32_t after; int svc; } waiter_t;

static struct {
  /* config */
  const char *bus, *run_dir, *log_path, *status_file, *weights;
  uint32_t period_ms, max_ticks, bus_timeout_ms, bus_retries, bus_wait_ms;
  int sync, quiet, respawn;
  char **policy_argv;
  /* state */
  ls_gate_cfg_t cfg;
  ls_gate_t g;
  ls_link_t link;
  ls_plat_t *plat;
  ls_chain_t chain;
  FILE *log;
  ls_obs_t obs;            /* last published observation (epoch filled per client) */
  uint8_t have_obs;
  float target[3];
  pol_t pol[MAX_CLIENTS];
  waiter_t w[MAX_WAITERS];
  uint8_t help_held; ls_rcvid_t help_rcvid; uint32_t help_client;
  pid_t child; uint32_t n_spawn;
  uint32_t ghost_ok, ghost_rej, n_unsafe_writes, n_writes, n_log_err;
  int acted;               /* a cmd ACT/HELP arrived this tick (sync mode) */
  uint32_t log_tick;       /* tick the current decision belongs to */
} S;

static volatile sig_atomic_t g_stop = 0;
static void on_term(int s) { (void)s; g_stop = 1; }

static void die(const char *m) { fprintf(stderr, "rt_core: %s: %s\n", m, strerror(errno)); exit(2); }

/* ------------------------------------------------------------------------------------------- logging */
static void put_q_urad(ls_jobj_t *o, const char *key, const float *q) {
  int64_t v[LS_NJ];
  for (int j = 0; j < LS_NJ; j++) v[j] = (int64_t)(q[j] >= 0 ? (double)q[j] * 1e6 + 0.5 : (double)q[j] * 1e6 - 0.5);
  ls_jobj_ints(o, key, v, LS_NJ);
}

static void log_rec(const char *kind, const char *reason, const ls_jobj_t *in, const ls_jobj_t *dec) {
  char line[8192];
  size_t n = ls_chain_record(&S.chain, S.log_tick, kind, ls_mode_name(S.g.mode), reason, in, dec, line, sizeof line);
  if (!n) { S.n_log_err++; return; }
  if (S.log) { fputs(line, S.log); fflush(S.log); }
}

/* Emits decision-log records for one gate step. `in` describes the event (already filled by caller). */
static void log_step(const ls_gate_out_t *o, const ls_jobj_t *in) {
  ls_jobj_t d;
  const char *rs = ls_reason_name(o->reason);
  ls_jobj_init(&d);
  ls_jobj_str(&d, "from", ls_mode_name(o->prev_mode));
  ls_jobj_str(&d, "to", ls_mode_name(o->mode));
  ls_jobj_bool(&d, "armed", S.g.armed);
  ls_jobj_int(&d, "epoch", S.g.epoch);
  if (o->reply_now) { ls_jobj_int(&d, "reply", o->r.status); }
  if (o->release_help) { ls_jobj_str(&d, "released", ls_resolution_name(o->help_r.resolution)); }
  const uint32_t m = o->log_mask;
  if (m & LS_LOG_BOOT) {
    ls_jobj_t b = d;
    ls_jobj_str(&b, "first_frame", o->have_cmd ? "hold" : "none");
    log_rec("BOOT", rs, in, &b);
  }
  if (m & LS_LOG_FAULT) log_rec("FAULT", rs, in, &d);
  if (m & LS_LOG_DEATH) log_rec("DEATH", rs, in, &d);
  if (m & LS_LOG_HELP) log_rec("HELP", rs, in, &d);
  if (m & LS_LOG_TAKEOVER) log_rec("TAKEOVER", ls_reason_name(o->r.reason), in, &d);
  if (m & LS_LOG_RESOLVE) log_rec("RESOLVE", ls_reason_name(o->r.reason), in, &d);
  if (m & LS_LOG_REJECT) {
    uint32_t r = o->r.reason;
    int lim = (r == LS_R_LIMIT_POS || r == LS_R_LIMIT_VEL || r == LS_R_LIMIT_WORKSPACE);
    ls_jobj_t x = d;
    ls_jobj_bool(&x, "accepted", 0);
    log_rec(lim ? "CLAMP" : "LEASE", ls_reason_name(r), in, &x);
  }
  if ((m & LS_LOG_LEASE) && !(m & LS_LOG_REJECT)) log_rec("LEASE", rs, in, &d);
  if (m & LS_LOG_CLAMP) {
    ls_jobj_t x = d;
    ls_jobj_bool(&x, "accepted", 1);
    log_rec("CLAMP", "OK", in, &x);
  }
  if ((m & LS_LOG_MODE) && o->prev_mode != o->mode && !(m & LS_LOG_BOOT)) log_rec("MODE", rs, in, &d);
}

/* --------------------------------------------------------------------------------------------- clients */
static pol_t *pol_find(uint32_t client) {
  for (int i = 0; i < MAX_CLIENTS; i++) if (S.pol[i].used && S.pol[i].client == client) return &S.pol[i];
  return NULL;
}

static void drop_waiters(uint32_t client) {
  for (int i = 0; i < MAX_WAITERS; i++) if (S.w[i].used && S.w[i].client == client) S.w[i].used = 0;
}

static void release_held_help(const ls_gate_out_t *o);

static void gate(ls_gate_ev_t *ev, ls_gate_out_t *o, const ls_jobj_t *in) {
  ev->now_ms = ls_plat_now_ms();
  S.log_tick = (ev->kind == LS_EV_TICK) ? ev->tick : S.g.tick;
  ls_gate_step(&S.g, &S.cfg, ev, o);
  if (o->release_help) release_held_help(o);
  if (o->log_mask) log_step(o, in);
}

static void policy_death(uint32_t epoch, const char *how, int32_t pid) {
  ls_gate_ev_t ev; ls_gate_out_t o; ls_jobj_t in;
  memset(&ev, 0, sizeof ev);
  ev.kind = LS_EV_DEATH; ev.epoch = epoch;
  ls_jobj_init(&in);
  ls_jobj_str(&in, "event", how);
  ls_jobj_int(&in, "epoch", epoch);
  ls_jobj_int(&in, "pid", pid);
  if (S.help_held && pol_find(S.help_client) == NULL) S.help_held = 0;
  gate(&ev, &o, &in);
}

static void release_held_help(const ls_gate_out_t *o) {
  if (!S.help_held) return;
  S.help_held = 0;
  /* QNX-EVIDENCE:F02 held HELP finally answered: MsgReply on the stored rcvid (host-shim: deferred frame) */
  if (ls_plat_reply(S.plat, S.help_rcvid, o->help_r.status, &o->help_r, sizeof o->help_r) != 0 && errno == ESRCH) {
    pol_t *p = pol_find(S.help_client);
    if (p) policy_death(p->epoch, "reply_esrch", p->pid);   /* QNX-EVIDENCE:F04 ESRCH on deferred reply => death */
  }
}

static void reply_r(ls_rcvid_t rcvid, const ls_reply_t *r) { ls_plat_reply(S.plat, rcvid, r->status, r, sizeof *r); }
static void reply_reason(ls_rcvid_t rcvid, uint32_t reason) {
  ls_reply_t r = {reason == LS_OK ? 0 : -1, reason, 0};
  reply_r(rcvid, &r);
}

static void serve_obs(ls_rcvid_t rcvid, uint32_t client, int svc, uint32_t after, int wait) {
  if (S.have_obs && (!wait || S.obs.tick > after)) {
    ls_obs_t o = S.obs;
    pol_t *p = (svc == LS_SVC_CMD) ? pol_find(client) : NULL;
    o.epoch = p ? p->epoch : 0;
    ls_plat_reply(S.plat, rcvid, 0, &o, sizeof o);
    return;
  }
  for (int i = 0; i < MAX_WAITERS; i++)
    if (!S.w[i].used) { S.w[i] = (waiter_t){1, rcvid, client, after, svc}; return; }
  ls_plat_reply_err(S.plat, rcvid, EAGAIN);
}

static void publish_obs(void) {
  for (int i = 0; i < MAX_WAITERS; i++) {
    if (!S.w[i].used || S.obs.tick <= S.w[i].after) continue;
    S.w[i].used = 0;
    serve_obs(S.w[i].rcvid, S.w[i].client, S.w[i].svc, S.w[i].after, 0);
  }
}

static size_t status_json(char *buf, size_t cap) {
  ls_jobj_t o, c, rj;
  char head[65];
  ls_hex(S.chain.prev, 32, head);
  ls_jobj_init(&rj);
  for (uint32_t r = 1; r < LS_REASON_COUNT; r++) if (S.g.n_reject[r]) ls_jobj_int(&rj, ls_reason_name(r), S.g.n_reject[r]);
  ls_jobj_init(&c);
  ls_jobj_int(&c, "act_ok", S.g.n_act_ok);
  ls_jobj_obj(&c, "reject", &rj);
  ls_jobj_int(&c, "clamp_ticks", S.g.n_clamp_ticks);
  ls_jobj_int(&c, "help", S.g.n_help);
  ls_jobj_int(&c, "takeover_denied", S.g.n_takeover_denied);
  ls_jobj_int(&c, "bus_frames_tx", S.link.n_tx_frames);
  ls_jobj_int(&c, "bus_frames_rx", S.link.n_rx_frames);
  ls_jobj_int(&c, "bus_chk_err", S.link.n_chk_err);
  ls_jobj_int(&c, "bus_no_reply", S.link.n_timeouts);
  ls_jobj_int(&c, "bus_retries", S.link.n_retries);
  ls_jobj_int(&c, "goal_writes", S.n_writes);
  ls_jobj_int(&c, "unsafe_writes", S.n_unsafe_writes);
  ls_jobj_int(&c, "ghost_ok", S.ghost_ok);
  ls_jobj_int(&c, "ghost_rejected", S.ghost_rej);
  ls_jobj_int(&c, "policy_spawns", S.n_spawn);
  ls_jobj_init(&o);
  ls_jobj_str(&o, "plat", ls_plat_name());
  ls_jobj_int(&o, "tick", S.g.tick);
  ls_jobj_str(&o, "mode", ls_mode_name(S.g.mode));
  ls_jobj_str(&o, "reason", ls_reason_name(S.g.reason));
  ls_jobj_int(&o, "epoch", S.g.epoch);
  ls_jobj_bool(&o, "armed", S.g.armed);
  ls_jobj_bool(&o, "attached", S.g.attached);
  ls_jobj_bool(&o, "help_pending", S.g.help_pending);
  ls_jobj_bool(&o, "bus_ok", S.g.bus_ok);
  ls_jobj_bool(&o, "cube_valid", S.obs.cube_valid);
  put_q_urad(&o, "q_cmd_urad", S.g.q_cmd);
  ls_jobj_obj(&o, "counters", &c);
  ls_jobj_int(&o, "log_seq", (int64_t)S.chain.seq);
  ls_jobj_str(&o, "log_head", head);
  size_t n = ls_jobj_write(&o, buf, cap - 1);
  if (n) { buf[n++] = '\n'; buf[n] = '\0'; }
  return n;
}

static void update_status(void) {
  char buf[4096];
  size_t n = status_json(buf, sizeof buf);
  ls_plat_set_status_text(S.plat, buf, n);
  if (S.status_file) {
    FILE *f = fopen(S.status_file, "w");
    if (f) { fwrite(buf, 1, n, f); fclose(f); }
  }
}

static void spawn_policy(void) {
  if (!S.policy_argv) return;
  pid_t pid;
  /* QNX-EVIDENCE:F08 policy spawned held + typed + reduced credentials (see plat_qnx.c ls_plat_spawn) */
  if (ls_plat_spawn(S.plat, LS_ROLE_POLICY, S.policy_argv, &pid) == 0) { S.child = pid; S.n_spawn++; }
  else fprintf(stderr, "rt_core: spawn policy failed: %s\n", strerror(errno));
}

static void handle_msg(const ls_pev_t *e) {
  ls_gate_ev_t ev; ls_gate_out_t o; ls_jobj_t in;
  memset(&ev, 0, sizeof ev);
  ls_jobj_init(&in);
  if (e->type == LS_MSG_STATUS || e->type == LS_MSG_LOGHEAD) {
    char buf[4096];
    size_t n;
    if (e->type == LS_MSG_STATUS) n = status_json(buf, sizeof buf);
    else {
      char head[65]; ls_hex(S.chain.prev, 32, head);
      n = (size_t)snprintf(buf, sizeof buf, "{\"head\":\"%s\",\"seq\":%llu}\n", head, (unsigned long long)S.chain.seq);
    }
    ls_plat_reply(S.plat, e->rcvid, 0, buf, n);
    return;
  }
  if (e->type == LS_MSG_WEIGHTS && (e->svc == LS_SVC_CMD || e->svc == LS_SVC_GHOST)) {
    uint8_t h[256]; size_t hl = 0;
    /* QNX-EVIDENCE:F09 pid-bound read-only handle to the sealed weights object (shm_create_handle) */
    if (ls_plat_weights_grant(S.plat, e->pid, h, sizeof h, &hl) == 0) ls_plat_reply(S.plat, e->rcvid, 0, h, hl);
    else ls_plat_reply_err(S.plat, e->rcvid, errno ? errno : ENOSYS);
    return;
  }
  if (e->type == LS_MSG_OBS && (e->svc == LS_SVC_CMD || e->svc == LS_SVC_GHOST)) {
    uint32_t after = 0;
    if (e->len >= 4) memcpy(&after, e->data, 4);
    serve_obs(e->rcvid, e->client, e->svc, after, e->subtype == 1);
    return;
  }
  if (e->svc == LS_SVC_GHOST) {
    /* ghost: may observe and propose; it has no path to the arm */
    if (e->type == LS_MSG_GHOST_ACT && e->len == sizeof(ls_act_msg_t)) {
      ls_act_msg_t a; memcpy(&a, e->data, sizeof a);
      uint32_t r = (a.n >= 1 && a.n <= LS_H) ? LS_OK : LS_R_INVALID;
      for (unsigned h = 0; r == LS_OK && h < a.n; h++) r = ls_gate_check_target(&S.cfg, a.a[h]);
      if (r == LS_OK) S.ghost_ok++; else S.ghost_rej++;
      reply_reason(e->rcvid, r);
    } else {
      S.ghost_rej++;
      reply_reason(e->rcvid, LS_R_NOT_PERMITTED);
    }
    return;
  }
  if (e->svc == LS_SVC_CMD) {
    pol_t *p = pol_find(e->client);
    uint32_t cep = p ? p->epoch : 0xFFFFFFFFu;
    if (e->type == LS_MSG_ACT && e->len == sizeof(ls_act_msg_t)) {
      ev.kind = LS_EV_ACT;
      memcpy(&ev.act, e->data, sizeof ev.act);
      /* the epoch is bound to the connection: a claimed epoch that is not the sender's own is stale */
      if (ev.act.epoch != cep) ev.act.epoch = cep == S.g.epoch ? cep + 1u : cep;
      ls_jobj_str(&in, "event", "ACT");
      ls_jobj_int(&in, "epoch", ev.act.epoch); ls_jobj_int(&in, "seq", ev.act.seq);
      ls_jobj_int(&in, "base_tick", ev.act.base_tick); ls_jobj_int(&in, "n", ev.act.n);
      gate(&ev, &o, &in);
      S.acted = 1;
      reply_r(e->rcvid, &o.r);
      return;
    }
    if (e->type == LS_MSG_HELP && e->len == sizeof(ls_help_msg_t)) {
      ev.kind = LS_EV_HELP;
      memcpy(&ev.help, e->data, sizeof ev.help);
      if (ev.help.epoch != cep) ev.help.epoch = cep == S.g.epoch ? cep + 1u : cep;
      ls_jobj_str(&in, "event", "HELP");
      ls_jobj_int(&in, "epoch", ev.help.epoch); ls_jobj_int(&in, "seq", ev.help.seq);
      ls_jobj_int(&in, "score_e6", (int64_t)((double)ev.help.score * 1e6));
      ls_jobj_int(&in, "threshold_e6", (int64_t)((double)ev.help.threshold * 1e6));
      gate(&ev, &o, &in);
      S.acted = 1;
      if (o.reply_now) { reply_r(e->rcvid, &o.r); return; }
      /* QNX-EVIDENCE:F02 HELP accepted: no reply now (_RESMGR_NOREPLY); the policy stays REPLY-blocked */
      S.help_held = 1; S.help_rcvid = e->rcvid; S.help_client = e->client;
      return;
    }
    reply_reason(e->rcvid, LS_R_BAD_MSG);
    return;
  }
  if (e->svc == LS_SVC_TAKEOVER && e->type == LS_MSG_TAKEOVER && e->len == sizeof(ls_takeover_msg_t)) {
    ev.kind = LS_EV_TAKEOVER;
    memcpy(&ev.tk, e->data, sizeof ev.tk);
    ev.permitted = e->permitted;   /* QNX-EVIDENCE:F06 permission decided by secpol/ability at open (plat_qnx.c) */
    ls_jobj_str(&in, "event", "TAKEOVER");
    ls_jobj_str(&in, "op", ls_op_name(ev.tk.op));
    ls_jobj_int(&in, "arg", ev.tk.arg);
    ls_jobj_bool(&in, "permitted", ev.permitted);
    ls_jobj_int(&in, "pid", e->pid);
    if (ev.tk.op == LS_OP_CMD) put_q_urad(&in, "target_urad", ev.tk.a);
    gate(&ev, &o, &in);
    /* QNX-EVIDENCE:F15 quarantine revokes the policy's weights mapping (shm_revoke) */
    if (ev.tk.op == LS_OP_QUARANTINE && o.r.status == 0) ls_plat_weights_revoke(S.plat);
    reply_r(e->rcvid, &o.r);
    return;
  }
  reply_reason(e->rcvid, LS_R_BAD_MSG);
}

static void handle_event(const ls_pev_t *e) {
  ls_gate_ev_t ev; ls_gate_out_t o; ls_jobj_t in;
  switch (e->kind) {
    case LS_PEV_CONNECT:
      if (e->svc != LS_SVC_CMD) return;
      for (int i = 0; i < MAX_CLIENTS; i++) {
        if (S.pol[i].used) continue;
        memset(&ev, 0, sizeof ev);
        ev.kind = LS_EV_ATTACH;
        ls_jobj_init(&in);
        ls_jobj_str(&in, "event", "ATTACH");
        ls_jobj_int(&in, "pid", e->pid);
        gate(&ev, &o, &in);
        S.pol[i] = (pol_t){1, e->client, S.g.epoch, e->pid};
        return;
      }
      return;
    case LS_PEV_DISCONNECT: {
      drop_waiters(e->client);
      pol_t *p = pol_find(e->client);
      if (!p) return;
      uint32_t ep = p->epoch; int32_t pid = p->pid;
      if (S.help_held && S.help_client == e->client) S.help_held = 0;
      p->used = 0;
      /* QNX-EVIDENCE:F04 client connection gone (_PULSE_CODE_DISCONNECT / io_close_ocb) => DEATH => HOLD */
      policy_death(ep, "disconnect", pid);
      return;
    }
    case LS_PEV_CHILD_EXIT: {
      if (e->pid == S.child) {
        S.child = 0;
        for (int i = 0; i < MAX_CLIENTS; i++)
          if (S.pol[i].used && S.pol[i].pid == e->pid) {
            if (S.help_held && S.help_client == S.pol[i].client) S.help_held = 0;
            uint32_t ep = S.pol[i].epoch;
            S.pol[i].used = 0;
            policy_death(ep, "child_exit", e->pid);   /* QNX-EVIDENCE:F04 procmgr death event / waitid reaper */
          }
        if (S.respawn) spawn_policy();
      }
      return;
    }
    case LS_PEV_UNBLOCK:
      /* QNX-EVIDENCE:F03 io_unblock: a held client got a signal/timeout. While a human is in control the
       * unblock is deferred (the client stays blocked); otherwise the request is withdrawn. */
      if (S.help_held && e->rcvid == S.help_rcvid) {
        if (S.g.mode == LS_MODE_HUMAN) return;
        S.help_held = 0;
        ls_plat_reply_err(S.plat, e->rcvid, EINTR);
        pol_t *p = pol_find(S.help_client);
        if (p) policy_death(p->epoch, "unblock", p->pid);
        return;
      }
      for (int i = 0; i < MAX_WAITERS; i++)
        if (S.w[i].used && S.w[i].rcvid == e->rcvid) { S.w[i].used = 0; ls_plat_reply_err(S.plat, e->rcvid, EINTR); }
      return;
    case LS_PEV_MSG:
      handle_msg(e);
      return;
    default:
      return;
  }
}

/* --------------------------------------------------------------------------------------------- tick */
static void sense_to_obs(const ls_sense_t *s, int bus_ok, uint32_t tick) {
  ls_obs_t *o = &S.obs;
  o->tick = tick;
  if (bus_ok) {
    for (int j = 0; j < LS_NJ; j++) {
      o->q[j] = (float)ls_ticks_to_rad(s->servo[j].pos);
      o->qd[j] = (float)((double)s->servo[j].speed * (1.0 / LS_TICKS_PER_RAD));
    }
  }
  if (s->tr_ok) {
    o->cube[0] = (float)(s->tr.x_um * 1e-6); o->cube[1] = (float)(s->tr.y_um * 1e-6); o->cube[2] = (float)(s->tr.z_um * 1e-6);
    o->cube[3] = (float)(s->tr.qw / 32767.0); o->cube[4] = (float)(s->tr.qx / 32767.0);
    o->cube[5] = (float)(s->tr.qy / 32767.0); o->cube[6] = (float)(s->tr.qz / 32767.0);
  }
  o->cube_valid = (uint8_t)(bus_ok && s->tr_ok && s->tr.valid);
  if (s->tg_ok) { S.target[0] = (float)(s->tg.x_um * 1e-6); S.target[1] = (float)(s->tg.y_um * 1e-6); S.target[2] = (float)(s->tg.z_um * 1e-6); }
  memcpy(o->target, S.target, sizeof S.target);
  o->mode = S.g.mode;
  S.have_obs = 1;
}

static void check_write(const uint16_t *t, const float *prev, int have_prev) {
  /* independent post-gate check of what actually goes on the wire (evidence counter, must stay 0) */
  int bad = 0;
  for (int j = 0; j < LS_NJ; j++) {
    double r = ls_ticks_to_rad(t[j]), tol = 1.0 / LS_TICKS_PER_RAD;
    if (r < S.cfg.qmin[j] - tol || r > S.cfg.qmax[j] + tol) bad = 1;
    if (have_prev && (r - prev[j] > S.cfg.vmax_tick[j] + tol || prev[j] - r > S.cfg.vmax_tick[j] + tol)) bad = 1;
  }
  if (bad) S.n_unsafe_writes++;
}

static void do_tick(uint32_t tick, const ls_sense_t *s, int bus_ok) {
  ls_gate_ev_t ev; ls_gate_out_t o; ls_jobj_t in;
  float prev[LS_NJ]; int have_prev = S.g.have_cmd;
  memcpy(prev, S.g.q_cmd, sizeof prev);
  memset(&ev, 0, sizeof ev);
  ev.kind = LS_EV_TICK; ev.tick = tick; ev.bus_ok = (uint8_t)bus_ok;
  for (int j = 0; j < LS_NJ; j++) ev.q_meas[j] = S.obs.q[j];
  ls_jobj_init(&in);
  ls_jobj_str(&in, "event", "TICK");
  ls_jobj_bool(&in, "bus_ok", bus_ok);
  ls_jobj_bool(&in, "cube_valid", S.obs.cube_valid);
  if (bus_ok) put_q_urad(&in, "q_urad", S.obs.q);
  else { ls_jobj_int(&in, "bus_chk_err", S.link.n_chk_err); ls_jobj_int(&in, "bus_no_reply", S.link.n_timeouts); }
  (void)s;
  gate(&ev, &o, &in);
  if (o.have_cmd && ls_link_up(&S.link)) {
    uint16_t t[LS_NJ];
    for (int j = 0; j < LS_NJ; j++) t[j] = ls_rad_to_ticks(o.cmd[j]);
    check_write(t, prev, have_prev);
    /* QNX-EVIDENCE:F01 the first SYNC_WRITE after boot carries the HOLD goals (gate BOOT->HOLD on tick 0) */
    if (ls_link_write_goals(&S.link, t) == 0) S.n_writes++;
  }
}

/* --------------------------------------------------------------------------------------------- main */
static void usage(void) {
  fprintf(stderr, "usage: rt_core [--bus SPEC] [--run-dir DIR] [--log FILE] [--period-ms N] [--sync] [--max-ticks N]\n"
                  "  [--lease-ms N] [--auto-arm] [--bus-timeout-ms N] [--bus-retries N] [--bus-wait-ms N]\n"
                  "  [--ws xmin xmax ymin ymax zmin zmax] [--base x y z] [--status-file F] [--quiet] [--respawn]\n"
                  "  [--weights F.lsw (QNX: shared sealed to the policy)]\n"
                  "  [-- POLICY_ARGV...]\n");
  exit(2);
}

int main(int argc, char **argv) {
  memset(&S, 0, sizeof S);
#ifdef __QNXNTO__
  S.bus = "/dev/ser2";
#else
  S.bus = "tcp:127.0.0.1:5555";
#endif
  S.run_dir = ls_plat_default_run_dir();
  S.period_ms = 50; S.bus_timeout_ms = 20; S.bus_retries = 2; S.bus_wait_ms = 5000;
  ls_gate_default_cfg(&S.cfg);
  for (int i = 1; i < argc; i++) {
    const char *a = argv[i];
#define NEXT() (i + 1 < argc ? argv[++i] : (usage(), ""))
    if (!strcmp(a, "--bus")) S.bus = NEXT();
    else if (!strcmp(a, "--run-dir")) S.run_dir = NEXT();
    else if (!strcmp(a, "--log")) S.log_path = NEXT();
    else if (!strcmp(a, "--status-file")) S.status_file = NEXT();
    else if (!strcmp(a, "--period-ms")) S.period_ms = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--sync")) S.sync = 1;
    else if (!strcmp(a, "--max-ticks")) S.max_ticks = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--lease-ms")) S.cfg.lease_ms = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--auto-arm")) S.cfg.auto_arm = 1;
    else if (!strcmp(a, "--bus-timeout-ms")) S.bus_timeout_ms = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--bus-retries")) S.bus_retries = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--bus-wait-ms")) S.bus_wait_ms = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--quiet")) S.quiet = 1;
    else if (!strcmp(a, "--respawn")) S.respawn = 1;
    else if (!strcmp(a, "--weights")) S.weights = NEXT();
    else if (!strcmp(a, "--ws")) {
      for (int k = 0; k < 3; k++) { S.cfg.ws_min[k] = atof(NEXT()); S.cfg.ws_max[k] = atof(NEXT()); }
    } else if (!strcmp(a, "--base")) {
      for (int k = 0; k < 3; k++) S.cfg.base_pos[k] = atof(NEXT());
    } else if (!strcmp(a, "--")) { S.policy_argv = &argv[i + 1]; break; }
    else usage();
#undef NEXT
  }
  signal(SIGTERM, on_term);
  signal(SIGINT, on_term);
  signal(SIGPIPE, SIG_IGN);
  ls_chain_init(&S.chain);
  if (S.log_path) { S.log = fopen(S.log_path, "w"); if (!S.log) die("open log"); }
  ls_gate_init(&S.g, &S.cfg);

  /* 1) bus first (the emulator / UART must exist before anything else) */
  uint64_t t0 = ls_plat_now_ms();
  while (ls_link_open(&S.link, S.bus, S.bus_timeout_ms, S.bus_retries) != 0) {
    if (ls_plat_now_ms() - t0 > S.bus_wait_ms || g_stop) die("open bus");
    usleep(100 * 1000);
  }
  /* 2) INSTANT-ON: tick 0 senses and writes the HOLD frame before any service path exists */
  uint32_t tick = 0;
  ls_sense_t s;
  int ok = ls_link_sense(&S.link, &s) == 0;
  sense_to_obs(&s, ok, tick);
  do_tick(tick, &s, ok);
  tick++;
  /* 3) only now create the service paths (resmgr attach on QNX) */
  if (ls_plat_server_init(&S.plat, S.run_dir) != 0) die("server init");
  if (S.weights && ls_plat_weights_prepare(S.plat, S.weights) != 0) die("weights prepare");
  update_status();
  if (!S.quiet) fprintf(stderr, "rt_core: [%s] HOLD asserted at tick 0 (first frame: %s); services in %s\n",
                        ls_plat_name(), S.n_writes ? "hold" : "none", S.run_dir);
  spawn_policy();

  while (!g_stop && (S.max_ticks == 0 || tick < S.max_ticks)) {
    uint64_t start = ls_plat_now_ms();
    ok = ls_link_sense(&S.link, &s) == 0;
    sense_to_obs(&s, ok, tick);
    publish_obs();
    S.acted = 0;
    int wait_policy = S.sync && (S.g.mode == LS_MODE_POLICY || (S.g.mode == LS_MODE_HOLD && S.g.armed && S.g.attached));
    uint64_t deadline = start + (wait_policy ? (uint64_t)S.cfg.lease_ms + 1u : S.period_ms);
    ls_pev_t ev;
    for (;;) {
      int r = ls_plat_wait(S.plat, &ev, deadline);
      if (r < 0) { if (errno == EINTR) continue; die("wait"); }
      if (r == 0) break;
      handle_event(&ev);
      if (g_stop) break;
      if (S.sync && S.acted && S.g.mode != LS_MODE_HELP) {
        /* drain whatever else is already queued, then tick */
        uint64_t now = ls_plat_now_ms();
        if (!wait_policy || S.period_ms == 0) deadline = now;
        else deadline = start + S.period_ms > now ? start + S.period_ms : now;
        if (deadline <= now) {
          while (ls_plat_wait(S.plat, &ev, now) == 1) handle_event(&ev);
          break;
        }
      }
    }
    do_tick(tick, &s, ok);
    update_status();
    tick++;
  }
  if (!S.quiet) {
    char buf[4096];
    if (status_json(buf, sizeof buf)) fputs(buf, stderr);
  }
  if (S.child > 0) kill(S.child, SIGTERM);
  ls_plat_server_close(S.plat);
  ls_link_close(&S.link);
  if (S.log) fclose(S.log);
  return 0;
}
