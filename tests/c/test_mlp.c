/* .lsw loader + ensemble forward + help score tests. */
#include "ls_test.h"
#include "mlp.h"
#include <math.h>

static uint32_t buf32[200000];
static size_t nb;                         /* bytes used */
static void w32(uint32_t v) { buf32[nb / 4] = v; nb += 4; }
static void wf(float f) { memcpy(&buf32[nb / 4], &f, 4); nb += 4; }
static uint32_t rng = 12345u;
static float frand(void) { rng = rng * 1664525u + 1013904223u; return ((float)(rng >> 8) / 16777216.0f) * 2.0f - 1.0f; }

static void build(uint32_t M, uint32_t L, const uint32_t *dims, float wscale) {
  nb = 0;
  memcpy(buf32, "LSMLP001", 8); nb = 8;
  w32(M); w32(L);
  for (uint32_t l = 0; l <= L; l++) w32(dims[l]);
  w32(dims[0]); w32(dims[L]);
  for (uint32_t i = 0; i < dims[0]; i++) wf(0.1f * frand());
  for (uint32_t i = 0; i < dims[0]; i++) wf(1.0f + 0.5f * (frand() + 1.0f));
  for (uint32_t i = 0; i < dims[L]; i++) wf(0.2f * frand());
  for (uint32_t i = 0; i < dims[L]; i++) wf(0.3f + 0.2f * (frand() + 1.0f));
  for (uint32_t m = 0; m < M; m++)
    for (uint32_t l = 0; l < L; l++) {
      for (uint32_t k = 0; k < dims[l + 1] * dims[l]; k++) wf(wscale * frand());
      for (uint32_t k = 0; k < dims[l + 1]; k++) wf(0.1f * frand());
    }
}

/* double-precision reference (independent code path) */
static void ref_forward(const ls_mlp_t *m, const float *x, double *mean, double *score) {
  static double outs[LS_MLP_MAX_MEMBERS][LS_MLP_MAX_DIM];
  for (uint32_t e = 0; e < m->n_members; e++) {
    double h[LS_MLP_MAX_DIM], y[LS_MLP_MAX_DIM];
    for (uint32_t i = 0; i < m->in_dim; i++) h[i] = ((double)x[i] - m->in_mean[i]) / m->in_std[i];
    for (uint32_t l = 0; l < m->n_layers; l++) {
      for (uint32_t o = 0; o < m->dims[l + 1]; o++) {
        double s = m->b[e][l][o];
        for (uint32_t i = 0; i < m->dims[l]; i++) s += (double)m->W[e][l][o * m->dims[l] + i] * h[i];
        y[o] = (l + 1 < m->n_layers && s < 0) ? 0 : s;
      }
      memcpy(h, y, sizeof(double) * m->dims[l + 1]);
    }
    for (uint32_t k = 0; k < m->out_dim; k++) outs[e][k] = h[k] * m->out_std[k] + m->out_mean[k];
  }
  double sc = 0;
  for (uint32_t k = 0; k < m->out_dim; k++) {
    double mu = 0, v = 0;
    for (uint32_t e = 0; e < m->n_members; e++) mu += outs[e][k];
    mu /= m->n_members;
    for (uint32_t e = 0; e < m->n_members; e++) v += (outs[e][k] - mu) * (outs[e][k] - mu);
    v /= m->n_members;
    mean[k] = mu;
    sc += v / ((double)m->out_std[k] * m->out_std[k]);
  }
  *score = sc / m->out_dim;
}

/* REQ-MLP-002 REQ-MLP-003 forward pass and help score vs an independent double reference */
TEST(test_mlp_forward_matches_reference) {
  const uint32_t dims[4] = {LS_IN_DIM, 64, 64, LS_OUT_DIM};
  build(5, 3, dims, 0.3f);
  ls_mlp_t m;
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, nb), LS_MLP_OK);
  CHECK_EQ_INT(ls_mlp_check_contract(&m), 0);
  float x[LS_IN_DIM], mean[LS_OUT_DIM], members[5 * LS_OUT_DIM], score;
  double rmean[LS_OUT_DIM], rscore;
  double maxe = 0;
  for (int trial = 0; trial < 50; trial++) {
    for (int i = 0; i < LS_IN_DIM; i++) x[i] = 2.0f * frand();
    CHECK_EQ_INT(ls_mlp_forward(&m, x, members, mean, &score), LS_MLP_OK);
    ref_forward(&m, x, rmean, &rscore);
    for (int k = 0; k < LS_OUT_DIM; k++) { double e = fabs(mean[k] - rmean[k]); if (e > maxe) maxe = e; }
    CHECK(fabs(score - rscore) <= 1e-4 * fabs(rscore) + 1e-7);
    /* mean equals the sequential mean of returned members exactly */
    for (int k = 0; k < LS_OUT_DIM; k++) {
      float s = 0; for (int e = 0; e < 5; e++) s = s + members[e * LS_OUT_DIM + k];
      CHECK(mean[k] == s / 5.0f);
    }
    /* determinism */
    float mean2[LS_OUT_DIM], score2;
    ls_mlp_forward(&m, x, NULL, mean2, &score2);
    CHECK(memcmp(mean, mean2, sizeof mean) == 0 && memcmp(&score, &score2, 4) == 0);
  }
  printf("max |mean - ref| = %.3e\n", maxe);
  CHECK(maxe < 1e-4);
}

/* REQ-MLP-003 score definition on hand-computable ensembles */
TEST(test_mlp_score_definition) {
  /* 2 members, 1->1, W=0, b=+1/-1, out_std=2, out_mean=3: a = {5, 1}, var = 4, score = 4/4 = 1 */
  nb = 0; memcpy(buf32, "LSMLP001", 8); nb = 8;
  w32(2); w32(1); w32(1); w32(1); w32(1); w32(1);
  wf(0); wf(1); wf(3); wf(2);
  wf(0); wf(1); wf(0); wf(-1);
  ls_mlp_t m; float x = 0.5f, mean, score, mem[2];
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, nb), LS_MLP_OK);
  CHECK_EQ_INT(ls_mlp_check_contract(&m), LS_MLP_E_SHAPE);
  ls_mlp_forward(&m, &x, mem, &mean, &score);
  CHECK(mem[0] == 5.0f && mem[1] == 1.0f && mean == 3.0f && score == 1.0f);
  /* identical members -> score exactly 0 */
  buf32[(nb / 4) - 1] = buf32[(nb / 4) - 3];
  { float one = 1.0f; memcpy(&buf32[nb / 4 - 1], &one, 4); }
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, nb), LS_MLP_OK);
  ls_mlp_forward(&m, &x, mem, &mean, &score);
  CHECK(score == 0.0f && mean == 5.0f);
}

/* REQ-MLP-001 malformed files are rejected */
TEST(test_mlp_rejects_malformed) {
  const uint32_t dims[3] = {LS_IN_DIM, 16, LS_OUT_DIM};
  ls_mlp_t m;
  build(3, 2, dims, 0.3f);
  size_t good = nb;
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_OK);
  for (size_t cut = 0; cut < good; cut += (cut < 64 ? 1 : 97)) CHECK(ls_mlp_load(&m, buf32, cut) != LS_MLP_OK);
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good + 4), LS_MLP_E_TRAILING);
  CHECK_EQ_INT(ls_mlp_load(&m, (const uint8_t *)buf32 + 2, good - 4), LS_MLP_E_ALIGN);
  uint32_t save = buf32[0]; buf32[0] ^= 1u;
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_MAGIC); buf32[0] = save;
  save = buf32[2]; buf32[2] = 0; CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_SHAPE); buf32[2] = save;
  save = buf32[2]; buf32[2] = 17; CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_SHAPE); buf32[2] = save;
  save = buf32[7]; buf32[7] = 99; CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_SHAPE); buf32[7] = save;  /* in_dim mismatch */
  size_t hdr = 8 + 8 + 4 * 3 + 8;
  size_t in_std0 = (hdr + 4 * LS_IN_DIM) / 4;
  save = buf32[in_std0]; { float z = 0.0f; memcpy(&buf32[in_std0], &z, 4); }
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_STD); buf32[in_std0] = save;
  save = buf32[good / 4 - 1]; buf32[good / 4 - 1] = 0x7FC00000u;  /* NaN in last bias */
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_NONFINITE); buf32[good / 4 - 1] = save;
  save = buf32[good / 4 - 1]; buf32[good / 4 - 1] = 0x7F800000u;  /* +inf */
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_E_NONFINITE); buf32[good / 4 - 1] = save;
  CHECK_EQ_INT(ls_mlp_load(&m, buf32, good), LS_MLP_OK);
}

/* obs -> 25-d input layout (CONTRACTS §5) */
TEST(test_mlp_obs_to_input) {
  ls_obs_t o; memset(&o, 0, sizeof o);
  for (int j = 0; j < 6; j++) { o.q[j] = (float)j; o.qd[j] = 10.0f + (float)j; }
  o.cube[0] = 0.1f; o.cube[1] = 0.2f; o.cube[2] = 0.3f;
  /* 90 deg about z: w = x... use exact (w,z) = (0,1): R = diag(-1,-1,1) */
  o.cube[3] = 0.0f; o.cube[6] = 1.0f;
  o.target[0] = 7; o.target[1] = 8; o.target[2] = 9; o.cube_valid = 1;
  float in[LS_IN_DIM]; ls_mlp_obs_to_input(&o, in);
  CHECK(in[0] == 0 && in[5] == 5 && in[6] == 10 && in[11] == 15);
  CHECK(in[12] == 0.1f && in[13] == 0.2f && in[14] == 0.3f);
  CHECK(in[15] == -1 && in[16] == 0 && in[17] == 0);       /* R[:,0] */
  CHECK(in[18] == 0 && in[19] == -1 && in[20] == 0);       /* R[:,1] */
  CHECK(in[21] == 7 && in[22] == 8 && in[23] == 9 && in[24] == 1);
  o.cube[3] = 1.0f; o.cube[6] = 0.0f; o.cube_valid = 0;
  ls_mlp_obs_to_input(&o, in);
  CHECK(in[15] == 1 && in[16] == 0 && in[17] == 0 && in[18] == 0 && in[19] == 1 && in[20] == 0 && in[24] == 0);
}

int main(void) {
  RUN(test_mlp_forward_matches_reference);
  RUN(test_mlp_score_definition);
  RUN(test_mlp_rejects_malformed);
  RUN(test_mlp_obs_to_input);
  TEST_DONE();
}
