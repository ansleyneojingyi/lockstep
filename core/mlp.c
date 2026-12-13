#include "mlp.h"

#include <string.h>

static int finite_f(float f) {
  uint32_t u; memcpy(&u, &f, 4);
  return ((u >> 23) & 0xFFu) != 0xFFu;
}
static int all_finite(const float *p, size_t n) {
  for (size_t i = 0; i < n; i++) if (!finite_f(p[i])) return 0;
  return 1;
}
static uint32_t rd32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int ls_mlp_load(ls_mlp_t *m, const void *buf, size_t len) {
  const uint32_t one = 1u;
  if (*(const uint8_t *)&one != 1u) return LS_MLP_E_ENDIAN;
  const uint8_t *p = (const uint8_t *)buf;
  if (((uintptr_t)p & 3u) != 0) return LS_MLP_E_ALIGN;
  memset(m, 0, sizeof *m);
  size_t off = 0;
#define NEED(nb) do { if ((nb) > len - off || off > len) return LS_MLP_E_SHORT; } while (0)
  NEED(16u);
  if (memcmp(p, "LSMLP001", 8) != 0) return LS_MLP_E_MAGIC;
  off = 8;
  m->n_members = rd32(p + off); m->n_layers = rd32(p + off + 4); off += 8;
  if (m->n_members < 1 || m->n_members > LS_MLP_MAX_MEMBERS || m->n_layers < 1 || m->n_layers > LS_MLP_MAX_LAYERS)
    return LS_MLP_E_SHAPE;
  NEED(4u * (m->n_layers + 1u) + 8u);
  for (uint32_t l = 0; l <= m->n_layers; l++) {
    m->dims[l] = rd32(p + off); off += 4;
    if (m->dims[l] < 1 || m->dims[l] > LS_MLP_MAX_DIM) return LS_MLP_E_SHAPE;
  }
  m->in_dim = rd32(p + off); m->out_dim = rd32(p + off + 4); off += 8;
  if (m->in_dim != m->dims[0] || m->out_dim != m->dims[m->n_layers]) return LS_MLP_E_SHAPE;
  NEED(4u * (2u * (size_t)m->in_dim + 2u * (size_t)m->out_dim));
  m->in_mean = (const float *)(const void *)(p + off); off += 4u * m->in_dim;
  m->in_std = (const float *)(const void *)(p + off); off += 4u * m->in_dim;
  m->out_mean = (const float *)(const void *)(p + off); off += 4u * m->out_dim;
  m->out_std = (const float *)(const void *)(p + off); off += 4u * m->out_dim;
  if (!all_finite(m->in_mean, m->in_dim) || !all_finite(m->in_std, m->in_dim) ||
      !all_finite(m->out_mean, m->out_dim) || !all_finite(m->out_std, m->out_dim))
    return LS_MLP_E_NONFINITE;
  for (uint32_t i = 0; i < m->in_dim; i++) if (!(m->in_std[i] > 0.0f)) return LS_MLP_E_STD;
  for (uint32_t i = 0; i < m->out_dim; i++) if (!(m->out_std[i] > 0.0f)) return LS_MLP_E_STD;
  for (uint32_t e = 0; e < m->n_members; e++) {
    for (uint32_t l = 0; l < m->n_layers; l++) {
      size_t nw = (size_t)m->dims[l + 1] * m->dims[l], nb = m->dims[l + 1];
      NEED(4u * (nw + nb));
      m->W[e][l] = (const float *)(const void *)(p + off); off += 4u * nw;
      m->b[e][l] = (const float *)(const void *)(p + off); off += 4u * nb;
      if (!all_finite(m->W[e][l], nw) || !all_finite(m->b[e][l], nb)) return LS_MLP_E_NONFINITE;
    }
  }
#undef NEED
  if (off != len) return LS_MLP_E_TRAILING;
  return LS_MLP_OK;
}

int ls_mlp_check_contract(const ls_mlp_t *m) {
  return (m->in_dim == LS_IN_DIM && m->out_dim == LS_OUT_DIM) ? 0 : LS_MLP_E_SHAPE;
}

int ls_mlp_forward(const ls_mlp_t *m, const float *x, float *members, float *mean, float *score) {
  float h0[LS_MLP_MAX_DIM], h1[LS_MLP_MAX_DIM];
  float acc_mean[LS_MLP_MAX_DIM];
  float outs[LS_MLP_MAX_MEMBERS][LS_MLP_MAX_DIM > LS_OUT_DIM * 4 ? LS_OUT_DIM * 4 : LS_MLP_MAX_DIM];
  const uint32_t K = m->out_dim, M = m->n_members;
  if (K > LS_ARRAY_LEN(outs[0])) return LS_MLP_E_SHAPE;
  for (uint32_t e = 0; e < M; e++) {
    for (uint32_t i = 0; i < m->in_dim; i++) h0[i] = (x[i] - m->in_mean[i]) / m->in_std[i];
    float *cur = h0, *nxt = h1;
    for (uint32_t l = 0; l < m->n_layers; l++) {
      const uint32_t ni = m->dims[l], no = m->dims[l + 1];
      const float *W = m->W[e][l], *b = m->b[e][l];
      for (uint32_t o = 0; o < no; o++) {
        float y = b[o];
        const float *w = W + (size_t)o * ni;
        for (uint32_t i = 0; i < ni; i++) y = y + w[i] * cur[i];
        if (l + 1u < m->n_layers) y = (y > 0.0f) ? y : 0.0f;
        nxt[o] = y;
      }
      float *t = cur; cur = nxt; nxt = t;
    }
    for (uint32_t k = 0; k < K; k++) {
      outs[e][k] = cur[k] * m->out_std[k] + m->out_mean[k];
      if (members) members[(size_t)e * K + k] = outs[e][k];
    }
  }
  float fm = (float)M, sacc = 0.0f;
  for (uint32_t k = 0; k < K; k++) {
    float s = 0.0f;
    for (uint32_t e = 0; e < M; e++) s = s + outs[e][k];
    float mu = s / fm;
    acc_mean[k] = mu;
    float v = 0.0f;
    for (uint32_t e = 0; e < M; e++) { float d = outs[e][k] - mu; v = v + d * d; }
    v = v / fm;
    sacc = sacc + v / (m->out_std[k] * m->out_std[k]);
  }
  if (mean) memcpy(mean, acc_mean, sizeof(float) * K);
  if (score) *score = sacc / (float)K;
  return LS_MLP_OK;
}

void ls_mlp_obs_to_input(const ls_obs_t *o, float in[LS_IN_DIM]) {
  int k = 0;
  for (int j = 0; j < LS_NJ; j++) in[k++] = o->q[j];
  for (int j = 0; j < LS_NJ; j++) in[k++] = o->qd[j];
  for (int j = 0; j < 3; j++) in[k++] = o->cube[j];
  const float w = o->cube[3], x = o->cube[4], y = o->cube[5], z = o->cube[6];
  /* column 0 */
  in[k++] = 1.0f - 2.0f * (y * y + z * z);
  in[k++] = 2.0f * (x * y + w * z);
  in[k++] = 2.0f * (x * z - w * y);
  /* column 1 */
  in[k++] = 2.0f * (x * y - w * z);
  in[k++] = 1.0f - 2.0f * (x * x + z * z);
  in[k++] = 2.0f * (y * z + w * x);
  for (int j = 0; j < 3; j++) in[k++] = o->target[j];
  in[k++] = o->cube_valid ? 1.0f : 0.0f;
}

const char *ls_mlp_strerror(int e) {
  switch (e) {
    case LS_MLP_OK: return "ok";
    case LS_MLP_E_SHORT: return "file too short";
    case LS_MLP_E_MAGIC: return "bad magic (expected LSMLP001)";
    case LS_MLP_E_SHAPE: return "bad shape";
    case LS_MLP_E_ALIGN: return "buffer not 4-byte aligned";
    case LS_MLP_E_NONFINITE: return "non-finite value";
    case LS_MLP_E_STD: return "non-positive std";
    case LS_MLP_E_TRAILING: return "trailing bytes";
    case LS_MLP_E_ENDIAN: return "big-endian host unsupported";
    default: return "unknown";
  }
}
