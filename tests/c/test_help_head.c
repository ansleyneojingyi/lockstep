/* core/help_head.c tests (HELP-IQ): .lsh parsing (good + malformed; LSHELP01/02/03), hand-computed forward, task clock,
 * LSHELP03 AND-mode gate decisions (deadline AND recoverable, NEEDS_RESET).
 * Bit-exact parity against the numpy reference on real episodes: tests/py/test_helpiq_parity.py. */
#include "help_head.h"
#include "ls_test.h"

#include <stdint.h>
#include <string.h>

/* buffer builder (little-endian host assumed, as in test_mlp.c) */
static union { uint8_t b[8192]; uint64_t align; } BUF;
static size_t N;
static void put(const void *p, size_t n) { memcpy(BUF.b + N, p, n); N += n; }
static void put_u32(uint32_t v) { put(&v, 4); }
static void put_f(float v) { put(&v, 4); }
static void put_d(double v) { put(&v, 8); }

/* n_in = 27 (use_time), dims 27-2-1. Hidden unit 0 = relu(z[25]) (time), unit 1 = relu(-z[26]); out = 2*h0 - h1 + 0.5 */
static size_t build(int use_time, double thr) {
  N = 0;
  uint32_t n_in = 25u + 1u + (uint32_t)use_time;
  put("LSHELP01", 8);
  put_u32(n_in); put_u32(2);
  put_u32(n_in); put_u32(2); put_u32(1);
  put_u32(25); put_u32((uint32_t)use_time);
  for (int i = 0; i < 25; i++) put_f(1.0f);            /* x_mean */
  for (int i = 0; i < 25; i++) put_f(2.0f);            /* x_std */
  for (uint32_t i = 0; i < n_in; i++) put_f(0.0f);     /* mu */
  for (uint32_t i = 0; i < n_in; i++) put_f(1.0f);     /* sd */
  for (uint32_t o = 0; o < 2; o++)
    for (uint32_t i = 0; i < n_in; i++)
      put_f((o == 0 && i == n_in - 2u) ? 1.0f : ((o == 1 && i == n_in - 1u) ? -1.0f : 0.0f));
  put_f(0.0f); put_f(0.0f);
  put_f(2.0f); put_f(-1.0f); put_f(0.5f);
  put_d(thr); put_d(400.0);
  return N;
}

TEST(test_load_ok) {
  ls_hh_t h;
  size_t n = build(1, 0.25);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK_EQ_INT(h.n_in, 27);
  CHECK_EQ_INT(h.use_time, 1);
  CHECK(h.threshold == 0.25);
  n = build(0, 0.0);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK_EQ_INT(h.n_in, 26);
}

TEST(test_load_bad) {
  ls_hh_t h;
  size_t n = build(1, 0.25);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n - 1), LS_HH_E_SHORT);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, 10), LS_HH_E_SHORT);
  BUF.b[n] = 0; BUF.b[n + 1] = 0; BUF.b[n + 2] = 0; BUF.b[n + 3] = 0;
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n + 4), LS_HH_E_TRAILING);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b + 1, n), LS_HH_E_ALIGN);
  BUF.b[0] = 'X';
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_MAGIC);
  n = build(1, 0.25);
  float bad = 0.0f; memcpy(BUF.b + 8 + 8 + 12 + 8 + 4 * 25, &bad, 4);     /* x_std[0] = 0 */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_STD);
  n = build(1, 0.25);
  uint32_t three = 3; memcpy(BUF.b + 8 + 8 + 8, &three, 4);              /* dims[last] = 3 */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_SHAPE);
  n = build(1, 0.25);
  uint64_t nan = 0x7FF8000000000000ull; memcpy(BUF.b + n - 16, &nan, 8);  /* threshold NaN */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_NONFINITE);
}

TEST(test_forward) {
  ls_hh_t h;
  size_t n = build(1, 0.25);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  float x[25], f[64];
  for (int i = 0; i < 25; i++) x[i] = 3.0f;          /* (3-1)/2 = 1 */
  CHECK_EQ_INT(ls_hh_features(&h, x, 200, 1.0, f), 27);
  CHECK(f[0] == 1.0f && f[24] == 1.0f);
  CHECK(f[25] == 0.5f);                              /* 200/400 */
  CHECK(f[26] == 0.5f);                              /* 1/(1+1) */
  /* h0 = relu(0.5) = 0.5, h1 = relu(-0.5) = 0 -> out = 1.0 + 0.5 = 1.5 */
  CHECK(ls_hh_forward(&h, f) == 1.5f);
  CHECK(ls_hh_score(&h, x, 200, 1.0) == 1.5f);
  /* t = 0 and sw = 0: h0 = 0, h1 = 0 -> 0.5 */
  CHECK(ls_hh_score(&h, x, 0, 0.0) == 0.5f);
}

TEST(test_task_clock) {
  ls_hh_task_t tk;
  ls_hh_task_reset(&tk);
  float a[3] = {0.1f, 0.2f, 0.0f}, b[3] = {0.1f, -0.2f, 0.0f};
  CHECK_EQ_INT(ls_hh_task_tick(&tk, 1000, a), 0);
  CHECK_EQ_INT(ls_hh_task_tick(&tk, 1007, a), 7);
  CHECK_EQ_INT(ls_hh_task_tick(&tk, 1400, b), 0);   /* new target = new task */
  CHECK_EQ_INT(ls_hh_task_tick(&tk, 1410, b), 10);
}

/* LSHELP02 = LSHELP01 + f64 deadline; LSHELP03 = LSHELP02 + u32 mode + u32 window */
static size_t build_v(int ver, double thr, double deadline, uint32_t mode, uint32_t win) {
  size_t n = build(1, thr);
  memcpy(BUF.b, ver == 3 ? "LSHELP03" : "LSHELP02", 8);
  put_d(deadline);
  if (ver == 3) { put_u32(mode); put_u32(win); }
  return N + 0 * n;
}

TEST(test_load_v2_v3) {
  ls_hh_t h;
  size_t n = build(1, 0.25);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK(h.deadline == -1.0);
  CHECK_EQ_INT(h.mode, LS_HH_MODE_OR);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 500), LS_HH_GATE_NONE);
  n = build_v(2, 0.25, 275.0, 0, 0);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK(h.deadline == 275.0);
  CHECK_EQ_INT(h.mode, LS_HH_MODE_OR);
  CHECK_EQ_INT(h.window, 0);
  CHECK(ls_hh_deadline_due(&h, 275) && !ls_hh_deadline_due(&h, 274));
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n + 8), LS_HH_E_TRAILING);    /* LSHELP02 has no mode/window */
  n = build_v(3, 1.5, 141.0, LS_HH_MODE_AND, 40);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK(h.deadline == 141.0);
  CHECK_EQ_INT(h.mode, LS_HH_MODE_AND);
  CHECK_EQ_INT(h.window, 40);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n - 4), LS_HH_E_SHORT);       /* truncated mode/window */
  n = build_v(3, 1.5, 141.0, 0, 0);                                  /* LSHELP03 mode 0 == LSHELP02 */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK_EQ_INT(h.mode, LS_HH_MODE_OR);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 150), LS_HH_GATE_NONE);
  n = build_v(3, 1.5, 141.0, 2, 40);                                 /* unknown mode */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_MODE);
  n = build_v(3, 1.5, -1.0, 1, 40);                                  /* AND needs a deadline */
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_E_NONFINITE);
}

TEST(test_and_gate) {
  ls_hh_t h;
  size_t n = build_v(3, 1.0, 100.0, LS_HH_MODE_AND, 40);
  CHECK_EQ_INT(ls_hh_load(&h, BUF.b, n), LS_HH_OK);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 99), LS_HH_GATE_BEFORE);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 100), LS_HH_GATE_OPEN);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 140), LS_HH_GATE_OPEN);
  CHECK_EQ_INT(ls_hh_gate_state(&h, 141), LS_HH_GATE_PAST);
  int done = 0;
  CHECK_EQ_INT(ls_hh_and_decide(&h, 50, 9.0f, &done), LS_HH_ACT_NONE);   /* head high before D: no ask */
  CHECK_EQ_INT(ls_hh_and_decide(&h, 100, 1.0f, &done), LS_HH_ACT_NONE);  /* logit == thr: not > */
  CHECK_EQ_INT(ls_hh_and_decide(&h, 120, 1.5f, &done), LS_HH_ACT_ASK);   /* first tick in window above thr */
  CHECK_EQ_INT(done, 1);
  CHECK_EQ_INT(ls_hh_and_decide(&h, 121, 9.0f, &done), LS_HH_ACT_NONE);  /* once per task */
  CHECK_EQ_INT(ls_hh_and_decide(&h, 200, 0.0f, &done), LS_HH_ACT_NONE);
  done = 0;                                                               /* new task: vetoed all window */
  for (int64_t t = 100; t <= 140; t++) CHECK_EQ_INT(ls_hh_and_decide(&h, t, 0.5f, &done), LS_HH_ACT_NONE);
  CHECK_EQ_INT(ls_hh_and_decide(&h, 141, 9.0f, &done), LS_HH_ACT_NEEDS_RESET);
  CHECK_EQ_INT(ls_hh_and_decide(&h, 142, 9.0f, &done), LS_HH_ACT_NONE);
  done = 0;                                                               /* first eligible tick already past */
  CHECK_EQ_INT(ls_hh_and_decide(&h, 300, 9.0f, &done), LS_HH_ACT_NEEDS_RESET);
}

int main(void) {
  RUN(test_load_ok);
  RUN(test_load_v2_v3);
  RUN(test_and_gate);
  RUN(test_load_bad);
  RUN(test_forward);
  RUN(test_task_clock);
  TEST_DONE();
}
