/* core/temporal_ens.c tests (RT-ML): no-libm exp vs correctly rounded references, numpy summation order,
 * ACT temporal ensembling semantics (ml/rollout.py) and the windowed help decision. Python parity on closed-loop
 * rollouts lives in tests/py/test_rtml_parity.py. */
#include "ls_test.h"
#include "temporal_ens.h"

/* (x, exp(x)) with exp(x) correctly rounded to binary64 (Python decimal, 60 digits; generated, see report) */
static const double EXP_TAB[][2] = {
  {0x0.0p+0, 0x1.0000000000000p+0},
  {0x1.0000000000000p-1, 0x1.a61298e1e069cp+0},
  {0x1.0000000000000p+0, 0x1.5bf0a8b145769p+1},
  {0x1.8000000000000p+0, 0x1.1ed3fe64fc541p+2},
  {0x1.0000000000000p+1, 0x1.d8e64b8d4ddaep+2},
  {0x1.4000000000000p+1, 0x1.85d6fd931e0bbp+3},
  {0x1.8000000000000p+1, 0x1.415e5bf6fb106p+4},
  {0x1.c000000000000p+1, 0x1.08ec721396bdbp+5},
  {0x1.0000000000000p+2, 0x1.b4c902e273a58p+5},
  {0x1.2000000000000p+2, 0x1.68118ade1deaap+6},
  {-0x1.0000000000000p-1, 0x1.368b2fc6f960ap-1},
  {-0x1.0000000000000p+0, 0x1.78b56362cef38p-2},
  {-0x1.8000000000000p+0, 0x1.c8f87724b5c1dp-3},
  {-0x1.0000000000000p+1, 0x1.152aaa3bf81ccp-3},
  {-0x1.4000000000000p+1, 0x1.50385c094f425p-4},
  {-0x1.8000000000000p+1, 0x1.97db0ccceb0afp-5},
  {-0x1.c000000000000p+1, 0x1.eec1018e4ff66p-6},
  {-0x1.0000000000000p+2, 0x1.2c155b8213cf4p-6},
  {-0x1.2000000000000p+2, 0x1.6c0504695c417p-7},
  {-0x1.47ae147ae147bp-7, 0x1.fae7cfd2b9cfep-1},
  {-0x1.47ae147ae147bp-6, 0x1.f5dc99badec5bp-1},
  {-0x1.eb851eb851eb8p-6, 0x1.f0de3caa47bcfp-1},
  {-0x1.47ae147ae147bp-5, 0x1.ebec97e700b8dp-1},
  {-0x1.999999999999ap-5, 0x1.e7078b0a726a6p-1},
  {-0x1.eb851eb851eb8p-5, 0x1.e22ef6008dd87p-1},
  {-0x1.1eb851eb851ecp-4, 0x1.dd62b906fa24cp-1},
  {-0x1.47ae147ae147bp-4, 0x1.d8a2b4ac44685p-1},
  {-0x1.70a3d70a3d70ap-4, 0x1.d3eec9cf11a26p-1},
  {-0x1.999999999999ap-4, 0x1.cf46d99d52b3ap-1},
  {-0x1.999999999999ap-3, 0x1.a330ad6166159p-1},
  {-0x1.3333333333334p-2, 0x1.7b4c869c37c05p-1},
  {-0x1.999999999999ap-2, 0x1.57343067270eep-1},
  {-0x1.0000000000000p-1, 0x1.368b2fc6f960ap-1},
  {-0x1.3333333333334p-1, 0x1.18fdd6b9604e3p-1},
  {-0x1.6666666666667p-1, 0x1.fc80db9dd5541p-2},
  {-0x1.999999999999ap-1, 0x1.cc1ce4581db88p-2},
  {-0x1.ccccccccccccdp-1, 0x1.a053cc0086e1ep-2},
  {0x1.0000000000000p+0, 0x1.5bf0a8b145769p+1},
  {-0x1.0000000000000p+0, 0x1.78b56362cef38p-2},
  {0x1.4000000000000p+3, 0x1.5829dcf950560p+14},
  {-0x1.4000000000000p+3, 0x1.7cd79b5647c9bp-15},
  {0x1.62e42fefa39efp-1, 0x1.0000000000000p+1},
  {-0x1.5e00000000000p+9, 0x1.14f2b0fb9307fp-1010},
  {0x1.5e00000000000p+9, 0x1.d945df4f8ec8ep+1009},
  {0x1.62d0e56041893p-2, 0x1.6a03146cf6eadp+0},
  {-0x1.62eb1c432ca58p-2, 0x1.6a0773cd678a4p-1},
  {0x1.edd2f1a9fbe77p+6, 0x1.1428e1cbc0143p+178},
  {-0x1.2c00000000000p+5, 0x1.dd5c566301ec8p-55},
};

static int bits_eq(double a, double b) { return memcmp(&a, &b, sizeof a) == 0; }

TEST(test_exp_correctly_rounded) {
  for (size_t i = 0; i < LS_ARRAY_LEN(EXP_TAB); i++) {
    double y = ls_te_exp(EXP_TAB[i][0]);
    if (!bits_eq(y, EXP_TAB[i][1])) fprintf(stderr, "exp(%a) = %a, want %a\n", EXP_TAB[i][0], y, EXP_TAB[i][1]);
    CHECK(bits_eq(y, EXP_TAB[i][1]));
  }
}

TEST(test_np_sum_order) {
  /* n < 8: sequential from 0.0 */
  double a3[3] = {1.0, 1e16, -1e16};
  CHECK(ls_te_np_sum(a3, 3) == 0.0);          /* (0+1+1e16)-1e16 = 0 (1 is absorbed) */
  /* n = 9: ((r0+r1)+(r2+r3))+((r4+r5)+(r6+r7)) + a8 */
  double a9[9] = {1e16, 1.0, -1e16, 1.0, 0, 0, 0, 0, 0};
  double want = ((1e16 + 1.0) + (-1e16 + 1.0)) + ((0.0 + 0.0) + (0.0 + 0.0));
  want += 0.0;
  CHECK(bits_eq(ls_te_np_sum(a9, 9), want));
  double seq = 0.0;
  for (int i = 0; i < 9; i++) seq += a9[i];
  CHECK(!bits_eq(want, seq));   /* pairwise (0) and sequential (1) orders differ on this input */
  CHECK(ls_te_np_sum(a9, 0) == 0.0);
}

static void fill_chunk(float c[LS_H * LS_NJ], float base) {
  for (int h = 0; h < LS_H; h++)
    for (int j = 0; j < LS_NJ; j++) c[h * LS_NJ + j] = base + 0.01f * (float)h + 0.1f * (float)j;
}

TEST(test_te_single_and_weights) {
  ls_te_t te;
  CHECK_EQ_INT(ls_te_init(&te, -0.5, LS_TE_MODE_TE), 0);
  CHECK(bits_eq(te.w[0], 1.0));
  CHECK(bits_eq(te.w[1], 0x1.a61298e1e069cp+0));   /* exp(0.5): newest weighted most */
  float c0[LS_H * LS_NJ], c1[LS_H * LS_NJ];
  fill_chunk(c0, 1.0f);
  fill_chunk(c1, 2.0f);
  double a[LS_NJ];
  CHECK_EQ_INT(ls_te_action(&te, 5, a), 0);
  CHECK_EQ_INT(ls_te_add(&te, 5, c0), 1);
  CHECK_EQ_INT(ls_te_action(&te, 5, a), 1);
  for (int j = 0; j < LS_NJ; j++) CHECK(bits_eq(a[j], (double)c0[j]));   /* w0*p/w0 == p exactly (w0 = 1) */
  CHECK_EQ_INT(ls_te_add(&te, 6, c1), 2);
  CHECK_EQ_INT(ls_te_action(&te, 6, a), 2);
  for (int j = 0; j < LS_NJ; j++) {
    double w1 = te.w[1];
    double want = (1.0 * (double)c0[1 * LS_NJ + j] + w1 * (double)c1[j]) / (0.0 + 1.0 + w1);
    CHECK(bits_eq(a[j], want));
    CHECK(a[j] > 1.5 + 0.1 * j);   /* closer to the newer chunk */
  }
  /* plan: row 0 == action; rows defined for all H with the newest chunk */
  double plan[LS_H][LS_NJ];
  uint8_t have[LS_H];
  CHECK_EQ_INT(ls_te_plan(&te, 6, INT64_MAX, plan, have), LS_H);
  for (int j = 0; j < LS_NJ; j++) CHECK(bits_eq(plan[0][j], a[j]));
  /* plan from chunks with base <= 5 only: tau = 6..14 covered, tau = 15 not */
  CHECK_EQ_INT(ls_te_plan(&te, 6, 5, plan, have), LS_H - 1);
  CHECK(have[LS_H - 1] == 0 && have[0] == 1);
  for (int j = 0; j < LS_NJ; j++) CHECK(bits_eq(plan[0][j], (double)c0[LS_NJ + j]));
}

TEST(test_te_expiry_and_latest) {
  ls_te_t te;
  float c[LS_H * LS_NJ];
  ls_te_init(&te, -0.5, LS_TE_MODE_TE);
  for (int t = 0; t < 30; t++) {
    fill_chunk(c, (float)t);
    uint32_t n = ls_te_add(&te, t, c);
    CHECK_EQ_INT(n, t < LS_H ? t + 1 : LS_H);
  }
  /* gap of exactly H ticks: every old chunk expires */
  fill_chunk(c, 100.0f);
  CHECK_EQ_INT(ls_te_add(&te, 29 + LS_H, c), 1);
  /* non-monotonic tick: buffer restarts */
  CHECK_EQ_INT(ls_te_add(&te, 3, c), 1);
  ls_te_reset(&te);
  CHECK_EQ_INT(te.n, 0);

  ls_te_t lt;
  CHECK_EQ_INT(ls_te_init(&lt, 0.01, LS_TE_MODE_LATEST), 0);
  float c0[LS_H * LS_NJ], c1[LS_H * LS_NJ];
  fill_chunk(c0, 1.0f);
  fill_chunk(c1, 2.0f);
  ls_te_add(&lt, 0, c0);
  ls_te_add(&lt, 1, c1);
  double a[LS_NJ];
  CHECK_EQ_INT(ls_te_action(&lt, 1, a), 2);
  for (int j = 0; j < LS_NJ; j++) CHECK(bits_eq(a[j], (double)c1[j]));
  CHECK_EQ_INT(ls_te_init(&lt, 1e9, LS_TE_MODE_TE), -1);
  CHECK_EQ_INT(ls_te_init(&lt, 0.0, 7), -1);
}

TEST(test_help_window_refractory) {
  ls_help_t h;
  CHECK_EQ_INT(ls_help_init(&h, 0.5, 3, 20), 0);
  double sw;
  CHECK_EQ_INT(ls_help_step(&h, 0, 0.9f, &sw), 1);           /* 1-tick mean 0.9 > 0.5, t >= -1 */
  CHECK(bits_eq(sw, (double)0.9f));
  CHECK_EQ_INT(h.refr_until, 20);
  CHECK_EQ_INT(ls_help_step(&h, 1, 0.9f, &sw), 0);           /* refractory */
  ls_help_reset_scores(&h);
  for (int t = 2; t < 20; t++) CHECK_EQ_INT(ls_help_step(&h, t, 0.1f, &sw), 0);
  CHECK_EQ_INT(ls_help_step(&h, 20, 1.0f, &sw), 0);          /* (0.1+0.1+1.0)/3 = 0.4 */
  CHECK(bits_eq(sw, ((double)0.1f + (double)0.1f + (double)1.0f) / 3.0));
  CHECK_EQ_INT(ls_help_step(&h, 21, 1.0f, &sw), 1);          /* (0.1+1+1)/3 = 0.7 */
  CHECK_EQ_INT(h.refr_until, 41);
  ls_help_set_refr_until(&h, 100);
  CHECK_EQ_INT(ls_help_step(&h, 99, 5.0f, &sw), 0);
  CHECK_EQ_INT(ls_help_step(&h, 100, 5.0f, &sw), 1);
  ls_help_t never;
  ls_help_init(&never, -1.0, 3, 20);
  CHECK_EQ_INT(ls_help_step(&never, 0, 1e30f, &sw), 0);
  CHECK_EQ_INT(ls_help_init(&never, 0.5, 0, 20), -1);
  CHECK_EQ_INT(ls_help_init(&never, 0.5, LS_HELP_MAX_WINDOW + 1, 20), -1);
}

int main(void) {
  RUN(test_exp_correctly_rounded);
  RUN(test_np_sum_order);
  RUN(test_te_single_and_weights);
  RUN(test_te_expiry_and_latest);
  RUN(test_help_window_refractory);
  TEST_DONE();
}
