/* Scenario tests of the gate rules (CONTRACTS §4). */
#include "ls_test.h"
#include "gate_helpers.h"

static ls_gate_cfg_t C;
static ls_gate_t G;
static uint64_t T;

static void boot(int auto_arm) {
  ls_gate_default_cfg(&C); C.auto_arm = (uint8_t)auto_arm;
  ls_gate_init(&G, &C); T = 1000;
}
static ls_gate_out_t tick(void) { T += 50; return ev_tick(&G, &C, T, 1); }
/* attach + first valid chunk -> POLICY */
static void to_policy(void) {
  ev_simple(&G, &C, LS_EV_ATTACH, T);
  ls_gate_out_t o = ev_act(&G, &C, T, G.epoch, 1, G.tick, LS_H, 0.0f);
  (void)o;
}

/* REQ-GATE-001 */
TEST(test_gate_boot_hold) {
  boot(1);
  CHECK_EQ_INT(G.mode, LS_MODE_BOOT);
  /* an ACT before the first tick is refused (no epoch yet) */
  ls_gate_out_t o = ev_act(&G, &C, T, 0, 1, 0, 1, 0);
  CHECK(o.reply_now && o.r.status != 0);
  o = tick();
  CHECK_EQ_INT(o.mode, LS_MODE_HOLD);
  CHECK(o.log_mask & LS_LOG_BOOT);
  CHECK(o.have_cmd);
  for (int j = 0; j < LS_NJ; j++) CHECK(o.cmd[j] == Q0[j]);   /* first frame holds current positions */
  /* boot with dead bus: HOLD, BUS_FAULT, nothing written */
  boot(1);
  T += 50; o = ev_tick(&G, &C, T, 0);
  CHECK_EQ_INT(o.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_BUS_FAULT); CHECK(!o.have_cmd);
}

TEST(test_gate_arming) {
  boot(0);
  tick();
  ev_simple(&G, &C, LS_EV_ATTACH, T);
  ls_gate_out_t o = ev_act(&G, &C, T, G.epoch, 1, G.tick, LS_H, 0);
  CHECK_EQ_INT(o.r.reason, LS_R_MODE); CHECK_EQ_INT(G.mode, LS_MODE_HOLD);     /* not armed */
  o = ev_tk(&G, &C, T, 1, LS_OP_RELEASE, 0, NULL);
  CHECK_EQ_INT(o.r.status, 0); CHECK(G.armed);
  o = ev_act(&G, &C, T, G.epoch, 2, G.tick, LS_H, 0.01f);
  CHECK_EQ_INT(o.r.status, 0); CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  o = tick();
  CHECK(o.have_cmd && o.cmd[0] == Q0[0] + 0.01f);
}

/* REQ-GATE-002 REQ-GATE-012 */
TEST(test_gate_stale_epoch) {
  boot(1); tick(); to_policy();
  CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  uint32_t old = G.epoch;
  ev_simple(&G, &C, LS_EV_ATTACH, T);              /* policy restart */
  CHECK_EQ_INT(G.epoch, old + 1); CHECK_EQ_INT(G.mode, LS_MODE_HOLD);
  ls_gate_out_t o = ev_act(&G, &C, T, old, 100, G.tick, LS_H, 0);
  CHECK_EQ_INT(o.r.reason, LS_R_STALE_EPOCH); CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK(!G.armed);
  /* from POLICY: stale chunk -> HOLD */
  boot(1); tick(); to_policy();
  o = ev_act(&G, &C, T, G.epoch + 7, 5, G.tick, LS_H, 0);
  CHECK_EQ_INT(o.r.reason, LS_R_STALE_EPOCH); CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_STALE_EPOCH);
}

/* REQ-GATE-003 */
TEST(test_gate_replay_seq) {
  boot(1); tick(); to_policy();
  ls_gate_out_t o = ev_act(&G, &C, T, G.epoch, 1, G.tick, LS_H, 0);   /* same seq again */
  CHECK_EQ_INT(o.r.reason, LS_R_REPLAY_SEQ); CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK(!G.armed);
}

/* REQ-GATE-004 */
TEST(test_gate_old_chunk_and_exhaustion) {
  boot(1); tick(); to_policy();
  for (int i = 0; i < LS_H; i++) { ls_gate_out_t o = tick(); CHECK(o.mode == LS_MODE_POLICY || i == LS_H - 1); }
  /* chunk of H entries executed; next tick has nothing -> HOLD LEASE_EXPIRED (watchdog not yet fired) */
  CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  ls_gate_out_t o = tick();
  CHECK_EQ_INT(o.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_LEASE_EXPIRED);
  /* chunk whose base_tick < tick - H is rejected */
  boot(1); tick(); to_policy();
  for (int i = 0; i < 12; i++) { ev_act(&G, &C, T, G.epoch, 10 + (uint32_t)i, G.tick, LS_H, 0); tick(); }
  o = ev_act(&G, &C, T, G.epoch, 50, G.tick - LS_H, LS_H, 0);
  CHECK_EQ_INT(o.r.reason, LS_R_LEASE_EXPIRED); CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  o = ev_act(&G, &C, T, G.epoch, 51, G.tick + 1, LS_H, 0);        /* future */
  CHECK_EQ_INT(o.r.reason, LS_R_INVALID); CHECK_EQ_INT(G.mode, LS_MODE_HOLD);
}

/* REQ-GATE-005 */
TEST(test_gate_watchdog) {
  boot(1); tick(); to_policy();
  tick();
  T += C.lease_ms + 1;
  ls_gate_out_t o = ev_tick(&G, &C, T, 1);
  CHECK_EQ_INT(o.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_LEASE_EXPIRED); CHECK(o.log_mask & LS_LOG_LEASE);
  CHECK(!G.armed);
}

/* REQ-GATE-006 REQ-GATE-007 REQ-GATE-008 */
TEST(test_gate_limits) {
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  ls_act_msg_t a; memset(&a, 0, sizeof a);
  a.epoch = G.epoch; a.seq = 1; a.base_tick = G.tick; a.n = 2;
  memcpy(a.a[0], Q0, sizeof Q0); memcpy(a.a[1], Q0, sizeof Q0);
  a.a[1][2] = (float)(C.qmax[2] + 0.2);
  ls_gate_out_t o = ev_act_raw(&G, &C, T, &a);
  CHECK_EQ_INT(o.r.reason, LS_R_LIMIT_POS);
  /* small overshoot within margin is accepted and clamped at execution */
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  a.epoch = G.epoch; a.base_tick = G.tick; a.n = 1;
  memcpy(a.a[0], Q0, sizeof Q0); a.a[0][5] = (float)(C.qmax[5] + 0.01);  /* gripper, keeps EE fixed */
  o = ev_act_raw(&G, &C, T, &a);
  CHECK_EQ_INT(o.r.status, 0);
  /* velocity inside chunk */
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  a.epoch = G.epoch; a.base_tick = G.tick; a.n = 2; a.seq = 1;
  memcpy(a.a[0], Q0, sizeof Q0); memcpy(a.a[1], Q0, sizeof Q0); a.a[1][0] += (float)(C.vreject_tick[0] + 0.05);
  o = ev_act_raw(&G, &C, T, &a);
  CHECK_EQ_INT(o.r.reason, LS_R_LIMIT_VEL);
  /* executed rate limit: target far from current is approached at vmax per tick */
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  o = ev_act(&G, &C, T, G.epoch, 1, G.tick, LS_H, 0.5f);
  CHECK_EQ_INT(o.r.status, 0);
  o = tick();
  CHECK(o.cmd[0] > Q0[0] && (double)o.cmd[0] - Q0[0] <= C.vmax_tick[0] + 1e-6);
  CHECK(o.log_mask & LS_LOG_CLAMP);
  /* workspace: reaching below the table (shoulder_lift/elbow folded down) */
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  float low[LS_NJ] = {0.0f, 1.5f, 0.0f, 0.0f, 0.0f, 0.0f};
  double p[3], qd[LS_NJ]; for (int j = 0; j < LS_NJ; j++) qd[j] = low[j];
  ls_fk_ee(qd, p);
  CHECK(p[2] < C.ws_min[2]);
  CHECK_EQ_INT(ls_gate_check_target(&C, low), LS_R_LIMIT_WORKSPACE);
  memset(&a, 0, sizeof a); a.epoch = G.epoch; a.seq = 1; a.base_tick = G.tick; a.n = 1; memcpy(a.a[0], low, sizeof low);
  o = ev_act_raw(&G, &C, T, &a);
  CHECK_EQ_INT(o.r.reason, LS_R_LIMIT_WORKSPACE);
  /* NaN */
  boot(1); tick(); ev_simple(&G, &C, LS_EV_ATTACH, T);
  memset(&a, 0, sizeof a); a.epoch = G.epoch; a.seq = 1; a.base_tick = G.tick; a.n = 1; memcpy(a.a[0], Q0, sizeof Q0);
  { uint32_t nan = 0x7FC00000u; memcpy(&a.a[0][3], &nan, 4); }
  o = ev_act_raw(&G, &C, T, &a);
  CHECK_EQ_INT(o.r.reason, LS_R_INVALID);
}

/* REQ-GATE-009 */
TEST(test_gate_help_held_reply) {
  boot(1); tick(); to_policy();
  ls_gate_out_t o = ev_help(&G, &C, T, G.epoch, 2);
  CHECK(!o.reply_now); CHECK_EQ_INT(G.mode, LS_MODE_HELP); CHECK(G.help_pending);
  /* while held: commands hold, ACTs refused, second HELP refused */
  o = tick(); CHECK_EQ_INT(o.mode, LS_MODE_HELP);
  o = ev_act(&G, &C, T, G.epoch, 3, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.reason, LS_R_HELP_PENDING);
  o = ev_help(&G, &C, T, G.epoch, 4); CHECK(o.reply_now); CHECK_EQ_INT(o.r.reason, LS_R_HELP_PENDING);
  CHECK(G.help_pending);
  /* RELEASE without resolve is refused; RESOLVE needs permission */
  o = ev_tk(&G, &C, T, 1, LS_OP_RELEASE, 0, NULL); CHECK_EQ_INT(o.r.reason, LS_R_HELP_PENDING);
  o = ev_tk(&G, &C, T, 0, LS_OP_RESOLVE, LS_RES_RESUME, NULL); CHECK_EQ_INT(o.r.reason, LS_R_NOT_PERMITTED); CHECK(!o.release_help);
  /* human takes over, commands, resolves CORRECTED */
  o = ev_tk(&G, &C, T, 1, LS_OP_TAKE, 0, NULL); CHECK_EQ_INT(G.mode, LS_MODE_HUMAN);
  float tgt[LS_NJ]; memcpy(tgt, Q0, sizeof tgt); tgt[0] += 0.05f;
  o = ev_tk(&G, &C, T, 1, LS_OP_CMD, 0, tgt); CHECK_EQ_INT(o.r.status, 0);
  o = tick(); CHECK(o.cmd[0] == tgt[0]);
  o = ev_tk(&G, &C, T, 1, LS_OP_RESOLVE, LS_RES_CORRECTED, NULL);
  CHECK(o.release_help && o.help_r.status == 0 && o.help_r.resolution == LS_RES_CORRECTED);
  CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK(G.armed); CHECK(!G.help_pending);
  o = ev_act(&G, &C, T, G.epoch, 5, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.status, 0); CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  /* ABORT disarms */
  o = ev_help(&G, &C, T, G.epoch, 6); CHECK(!o.reply_now);
  o = ev_tk(&G, &C, T, 1, LS_OP_RESOLVE, LS_RES_ABORT, NULL);
  CHECK(o.release_help && o.help_r.resolution == LS_RES_ABORT); CHECK(!G.armed);
}

/* REQ-GATE-010 */
TEST(test_gate_death_while_held) {
  boot(1); tick(); to_policy();
  ev_help(&G, &C, T, G.epoch, 2);
  ls_gate_out_t o = ev_death(&G, &C, G.epoch);
  CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_POLICY_DEATH); CHECK(!G.help_pending);
  CHECK(o.log_mask & LS_LOG_DEATH);
  o = tick(); CHECK_EQ_INT(o.mode, LS_MODE_HOLD);
  o = ev_tk(&G, &C, T, 1, LS_OP_TAKE, 0, NULL); CHECK_EQ_INT(o.r.status, 0); CHECK_EQ_INT(G.mode, LS_MODE_HUMAN);
  /* death of a stale epoch is ignored */
  boot(1); tick(); to_policy();
  o = ev_death(&G, &C, G.epoch - 1); CHECK_EQ_INT(G.mode, LS_MODE_POLICY);
  /* death in POLICY -> HOLD */
  o = ev_death(&G, &C, G.epoch); CHECK_EQ_INT(G.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_POLICY_DEATH);
  /* new policy cannot drive until a human re-arms */
  ev_simple(&G, &C, LS_EV_ATTACH, T);
  o = ev_act(&G, &C, T, G.epoch, 1, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.reason, LS_R_MODE);
}

/* REQ-GATE-011 */
TEST(test_gate_takeover_permission) {
  boot(1); tick(); to_policy();
  ls_gate_t before = G;
  for (uint32_t op = 0; op <= 6; op++) {
    ls_gate_out_t o = ev_tk(&G, &C, T, 0, op, LS_RES_RESUME, NULL);
    CHECK_EQ_INT(o.r.reason, LS_R_NOT_PERMITTED);
  }
  before.n_takeover_denied = G.n_takeover_denied;
  CHECK(memcmp(&before, &G, sizeof G) == 0);       /* denied ops change nothing but the counter */
  ls_gate_out_t o = ev_tk(&G, &C, T, 1, LS_OP_TAKE, 0, NULL);
  CHECK_EQ_INT(o.r.status, 0); CHECK_EQ_INT(G.mode, LS_MODE_HUMAN);
  o = ev_act(&G, &C, T, G.epoch, 9, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.reason, LS_R_MODE);
  CHECK_EQ_INT(G.mode, LS_MODE_HUMAN);
  o = ev_tk(&G, &C, T, 1, LS_OP_QUARANTINE, 0, NULL);
  CHECK_EQ_INT(G.mode, LS_MODE_HUMAN); CHECK(!G.attached);
  o = ev_act(&G, &C, T, G.epoch - 1, 10, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.reason, LS_R_STALE_EPOCH);
}

TEST(test_gate_bus_fault) {
  boot(1); tick(); to_policy();
  T += 50; ls_gate_out_t o = ev_tick(&G, &C, T, 0);
  CHECK_EQ_INT(o.mode, LS_MODE_HOLD); CHECK_EQ_INT(G.reason, LS_R_BUS_FAULT); CHECK(o.log_mask & LS_LOG_FAULT);
  CHECK(!G.armed);
  o = tick(); CHECK_EQ_INT(o.mode, LS_MODE_HOLD);
  o = ev_act(&G, &C, T, G.epoch, 7, G.tick, LS_H, 0); CHECK_EQ_INT(o.r.reason, LS_R_MODE);
}

/* REQ-GATE-013 */
TEST(test_gate_deterministic) {
  ls_gate_out_t outs[2][40];
  ls_gate_t fin[2];
  for (int run = 0; run < 2; run++) {
    boot(1);
    for (int i = 0; i < 40; i++) {
      if (i == 1) ev_simple(&G, &C, LS_EV_ATTACH, T);
      if (i % 3 == 1) ev_act(&G, &C, T, G.epoch, (uint32_t)i, G.tick, LS_H, 0.001f * (float)i);
      if (i == 20) ev_help(&G, &C, T, G.epoch, 100);
      if (i == 25) ev_tk(&G, &C, T, 1, LS_OP_RESOLVE, LS_RES_RESUME, NULL);
      outs[run][i] = tick();
    }
    fin[run] = G;
  }
  CHECK(memcmp(outs[0], outs[1], sizeof outs[0]) == 0);
  CHECK(memcmp(&fin[0], &fin[1], sizeof fin[0]) == 0);
}

int main(void) {
  RUN(test_gate_boot_hold);
  RUN(test_gate_arming);
  RUN(test_gate_stale_epoch);
  RUN(test_gate_replay_seq);
  RUN(test_gate_old_chunk_and_exhaustion);
  RUN(test_gate_watchdog);
  RUN(test_gate_limits);
  RUN(test_gate_help_held_reply);
  RUN(test_gate_death_while_held);
  RUN(test_gate_takeover_permission);
  RUN(test_gate_bus_fault);
  RUN(test_gate_deterministic);
  TEST_DONE();
}
