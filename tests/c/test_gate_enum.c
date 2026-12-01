/* Exhaustive bounded enumeration of the gate state machine (REQ-GATE-013 and safety invariants).
 * Every event sequence of length <= depth over a 17-symbol alphabet is executed from boot and
 * the invariants below are checked after every step. Depth: env LS_ENUM_DEPTH (default 6). */
#include "ls_test.h"
#include "gate_helpers.h"

enum { E_TICK, E_TICK_LATE, E_TICK_BUSFAULT, E_ATTACH, E_DEATH, E_ACT_OK, E_ACT_STALE, E_ACT_REPLAY, E_ACT_LIMIT,
       E_HELP, E_TAKE, E_TK_DENIED, E_RELEASE, E_RESOLVE_RESUME, E_RESOLVE_ABORT, E_QUARANTINE, E_CMD, E_N };
static const char *const EN[E_N] = {"TICK", "TICK_LATE", "TICK_BUSFAULT", "ATTACH", "DEATH", "ACT_OK", "ACT_STALE",
  "ACT_REPLAY", "ACT_LIMIT", "HELP", "TAKE", "TK_DENIED", "RELEASE", "RESOLVE_RESUME", "RESOLVE_ABORT", "QUARANTINE", "CMD"};

static ls_gate_cfg_t C;
static unsigned long long n_steps, n_viol, mode_seen[LS_MODE_COUNT];
static int path[16];
static uint32_t seqctr;

static void violation(const char *what, int depth) {
  if (n_viol++ < 10) {
    fprintf(stderr, "INVARIANT VIOLATED: %s after:", what);
    for (int i = 0; i <= depth; i++) fprintf(stderr, " %s", EN[path[i]]);
    fprintf(stderr, "\n");
  }
}

static ls_gate_out_t apply(ls_gate_t *g, int e, uint64_t *now) {
  switch (e) {
    case E_TICK: *now += 50; return ev_tick(g, &C, *now, 1);
    case E_TICK_LATE: *now += C.lease_ms + 1; return ev_tick(g, &C, *now, 1);
    case E_TICK_BUSFAULT: *now += 50; return ev_tick(g, &C, *now, 0);
    case E_ATTACH: return ev_simple(g, &C, LS_EV_ATTACH, *now);
    case E_DEATH: return ev_death(g, &C, g->epoch);
    case E_ACT_OK: return ev_act(g, &C, *now, g->epoch, ++seqctr, g->tick, LS_H, 0.01f);
    case E_ACT_STALE: return ev_act(g, &C, *now, g->epoch + 1, ++seqctr, g->tick, LS_H, 0.0f);
    case E_ACT_REPLAY: return ev_act(g, &C, *now, g->epoch, g->last_seq, g->tick, LS_H, 0.0f);
    case E_ACT_LIMIT: return ev_act(g, &C, *now, g->epoch, ++seqctr, g->tick, LS_H, 3.0f);
    case E_HELP: return ev_help(g, &C, *now, g->epoch, ++seqctr);
    case E_TAKE: return ev_tk(g, &C, *now, 1, LS_OP_TAKE, 0, NULL);
    case E_TK_DENIED: return ev_tk(g, &C, *now, 0, LS_OP_TAKE, 0, NULL);
    case E_RELEASE: return ev_tk(g, &C, *now, 1, LS_OP_RELEASE, 0, NULL);
    case E_RESOLVE_RESUME: return ev_tk(g, &C, *now, 1, LS_OP_RESOLVE, LS_RES_RESUME, NULL);
    case E_RESOLVE_ABORT: return ev_tk(g, &C, *now, 1, LS_OP_RESOLVE, LS_RES_ABORT, NULL);
    case E_QUARANTINE: return ev_tk(g, &C, *now, 1, LS_OP_QUARANTINE, 0, NULL);
    default: { float t[LS_NJ]; memcpy(t, Q0, sizeof t); t[1] += 0.02f; return ev_tk(g, &C, *now, 1, LS_OP_CMD, 0, t); }
  }
}

static void check(const ls_gate_t *P, const ls_gate_t *G, int e, const ls_gate_out_t *o, int d) {
  if (G->mode < LS_MODE_COUNT) mode_seen[G->mode]++;
  if (G->help_pending && G->mode == LS_MODE_POLICY) violation("POLICY while HELP pending", d);
  if (G->mode == LS_MODE_HELP && !G->help_pending) violation("HELP mode without pending help", d);
  if (G->mode == LS_MODE_POLICY && !(G->armed && G->attached && G->have_chunk && G->bus_ok))
    violation("POLICY without armed+attached+chunk+bus", d);
  if (e == E_DEATH && P->attached && !(G->mode == LS_MODE_HOLD || G->mode == LS_MODE_HUMAN || (P->mode == LS_MODE_BOOT && G->mode == LS_MODE_BOOT))) violation("death not HOLD/HUMAN", d);
  if (e == E_DEATH && P->attached && (G->attached || G->armed || G->help_pending)) violation("death left lease state", d);
  if (e == E_DEATH && P->attached && P->mode != LS_MODE_HUMAN && P->mode != LS_MODE_BOOT && G->reason != LS_R_POLICY_DEATH) violation("death reason", d);
  if (e == E_ACT_STALE && (o->r.status == 0 || o->r.reason != LS_R_STALE_EPOCH || G->mode == LS_MODE_POLICY))
    violation("stale epoch accepted", d);
  if (e == E_ACT_REPLAY && P->have_seq && P->attached && (o->r.status == 0 || G->mode == LS_MODE_POLICY))
    violation("replay accepted", d);
  if (e == E_ACT_LIMIT && (o->r.status == 0 || G->have_chunk != 0 || G->mode == LS_MODE_POLICY))
    violation("limit violation accepted", d);
  if (o->have_cmd) {
    for (int j = 0; j < LS_NJ; j++) {
      if (o->cmd[j] < (float)C.qmin[j] || o->cmd[j] > (float)C.qmax[j]) violation("cmd outside position limits", d);
      if (P->have_cmd) {
        double dd = (double)o->cmd[j] - (double)P->q_cmd[j];
        if (dd > C.vmax_tick[j] + 1e-6 || dd < -C.vmax_tick[j] - 1e-6) violation("cmd exceeds rate limit", d);
      }
    }
  }
  if (e == E_TK_DENIED) {
    ls_gate_t a = *P; a.n_takeover_denied = G->n_takeover_denied;
    if (memcmp(&a, G, sizeof a) != 0 || o->r.reason != LS_R_NOT_PERMITTED) violation("denied takeover changed state", d);
  }
  if (e == E_TICK_BUSFAULT && P->mode != LS_MODE_BOOT && !(G->mode == LS_MODE_HOLD || G->mode == LS_MODE_HELP))
    violation("bus fault not HOLD", d);
  if (e == E_TICK_BUSFAULT && G->armed) violation("bus fault left armed", d);
  if (e == E_TICK_LATE && G->mode == LS_MODE_POLICY) violation("watchdog expiry left POLICY", d);
  if (P->mode == LS_MODE_BOOT && e > E_TICK_BUSFAULT && G->mode != LS_MODE_BOOT) violation("left BOOT without tick", d);
  if (P->mode == LS_MODE_BOOT && e <= E_TICK_BUSFAULT && G->mode != LS_MODE_HOLD) violation("first tick not HOLD", d);
  if (o->release_help && !P->help_pending) violation("released a non-existent held reply", d);
  if (!o->reply_now && (e >= E_ACT_OK && e != E_HELP)) violation("ACT/TAKEOVER without reply", d);
  if (!o->reply_now && e == E_HELP && !G->help_pending) violation("HELP held without pending", d);
  if (G->tick < P->tick) violation("tick went backwards", d);
  if (G->mode == LS_MODE_POLICY && P->mode != LS_MODE_POLICY && e != E_ACT_OK && !(e == E_ACT_REPLAY && !P->have_seq)) violation("POLICY entered without a valid ACT", d);
}

static void dfs(const ls_gate_t *g, uint64_t now, int d, int maxd) {
  for (int e = 0; e < E_N; e++) {
    ls_gate_t G = *g; uint64_t t = now; path[d] = e;
    ls_gate_out_t o = apply(&G, e, &t);
    n_steps++;
    check(g, &G, e, &o, d);
    if (d + 1 < maxd) dfs(&G, t, d + 1, maxd);
  }
}

/* REQ-GATE-013 REQ-GATE-001 REQ-GATE-002 REQ-GATE-003 REQ-GATE-005 REQ-GATE-009 REQ-GATE-010 REQ-GATE-011 REQ-STS-005 */
TEST(test_gate_enum_invariants) {
  int depth = 6;
  const char *s = getenv("LS_ENUM_DEPTH");
  if (s && atoi(s) > 0 && atoi(s) <= 12) depth = atoi(s);
  ls_gate_default_cfg(&C); C.auto_arm = 1;
  ls_gate_t g; ls_gate_init(&g, &C);
  dfs(&g, 1000, 0, depth);
  /* also from an un-armed boot */
  C.auto_arm = 0; ls_gate_init(&g, &C);
  dfs(&g, 1000, 0, depth > 5 ? 5 : depth);
  printf("enumerated %llu steps (depth %d, %d events); modes reached: BOOT %llu HOLD %llu POLICY %llu HELP %llu HUMAN %llu; violations %llu\n",
         n_steps, depth, E_N, mode_seen[0], mode_seen[1], mode_seen[2], mode_seen[3], mode_seen[4], n_viol);
  CHECK_EQ_INT(n_viol, 0);
  for (int m = 0; m < LS_MODE_COUNT; m++) CHECK(mode_seen[m] > 0);
}

int main(void) {
  RUN(test_gate_enum_invariants);
  TEST_DONE();
}
