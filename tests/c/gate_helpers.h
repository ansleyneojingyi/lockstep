/* Shared helpers for gate tests. */
#ifndef LS_GATE_HELPERS_H
#define LS_GATE_HELPERS_H
#include "gate.h"
#include <string.h>

/* safe pose inside the data-derived workspace box (core/so101_limits.h): the sim home pose (sim/env.py HOME_Q) */
static const float Q0[LS_NJ] = {0.0f, -0.544f, 0.592f, 1.522f, 0.0f, 0.3f};

static inline ls_gate_out_t ev_tick(ls_gate_t *g, const ls_gate_cfg_t *c, uint64_t now, int bus_ok) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_TICK; e.now_ms = now; e.tick = g->tick; e.bus_ok = (uint8_t)bus_ok;
  memcpy(e.q_meas, Q0, sizeof Q0);
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
static inline ls_gate_out_t ev_simple(ls_gate_t *g, const ls_gate_cfg_t *c, uint32_t kind, uint64_t now) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = kind; e.now_ms = now; e.epoch = g->epoch;
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
static inline ls_gate_out_t ev_death(ls_gate_t *g, const ls_gate_cfg_t *c, uint32_t epoch) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_DEATH; e.epoch = epoch;
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
/* chunk: n entries, all = Q0 + delta (on joint 0), base_tick */
static inline ls_gate_out_t ev_act(ls_gate_t *g, const ls_gate_cfg_t *c, uint64_t now, uint32_t epoch, uint32_t seq,
                            uint32_t base, uint16_t n, float d0) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_ACT; e.now_ms = now;
  e.act.epoch = epoch; e.act.seq = seq; e.act.base_tick = base; e.act.n = n;
  for (int h = 0; h < LS_H; h++) { memcpy(e.act.a[h], Q0, sizeof Q0); e.act.a[h][0] += d0; }
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
static inline ls_gate_out_t ev_act_raw(ls_gate_t *g, const ls_gate_cfg_t *c, uint64_t now, const ls_act_msg_t *a) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_ACT; e.now_ms = now; e.act = *a;
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
static inline ls_gate_out_t ev_help(ls_gate_t *g, const ls_gate_cfg_t *c, uint64_t now, uint32_t epoch, uint32_t seq) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_HELP; e.now_ms = now;
  e.help.epoch = epoch; e.help.seq = seq; e.help.tick = g->tick; e.help.score = 2.0f; e.help.threshold = 1.0f;
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
static inline ls_gate_out_t ev_tk(ls_gate_t *g, const ls_gate_cfg_t *c, uint64_t now, int permitted, uint32_t op, uint32_t arg,
                           const float *a) {
  ls_gate_ev_t e; memset(&e, 0, sizeof e);
  e.kind = LS_EV_TAKEOVER; e.now_ms = now; e.permitted = (uint8_t)permitted; e.tk.op = op; e.tk.arg = arg;
  if (a) memcpy(e.tk.a, a, sizeof e.tk.a); else memcpy(e.tk.a, Q0, sizeof Q0);
  ls_gate_out_t o; ls_gate_step(g, c, &e, &o); return o;
}
#endif
