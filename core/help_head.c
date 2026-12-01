#include "help_head.h"

#include <string.h>

static uint32_t rd32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static int finite_f(float f) {
  uint32_t u; memcpy(&u, &f, 4);
  return ((u >> 23) & 0xFFu) != 0xFFu;
}
static int finite_d(double d) {
  uint64_t u; memcpy(&u, &d, 8);
  return ((u >> 52) & 0x7FFu) != 0x7FFu;
}
static int all_finite(const float *p, size_t n) {
  for (size_t i = 0; i < n; i++) if (!finite_f(p[i])) return 0;
  return 1;
}

const char *ls_hh_strerror(int rc) {
  switch (rc) {
    case LS_HH_OK: return "ok";
    case LS_HH_E_SHORT: return "truncated";
    case LS_HH_E_MAGIC: return "bad magic";
    case LS_HH_E_SHAPE: return "bad shape";
    case LS_HH_E_ALIGN: return "misaligned buffer";
    case LS_HH_E_NONFINITE: return "non-finite value";
    case LS_HH_E_STD: return "non-positive std";
    case LS_HH_E_TRAILING: return "trailing bytes";
    case LS_HH_E_MODE: return "bad mode";
    default: return "unknown";
  }
}

int ls_hh_load(ls_hh_t *h, const void *buf, size_t len) {
  const uint8_t *p = (const uint8_t *)buf;
  if (((uintptr_t)p & 3u) != 0) return LS_HH_E_ALIGN;
  memset(h, 0, sizeof *h);
  size_t off = 0;
#define NEED(nb) do { if (off > len || (size_t)(nb) > len - off) return LS_HH_E_SHORT; } while (0)
  NEED(16u);
  const int v3 = memcmp(p, "LSHELP03", 8) == 0;
  const int v2 = v3 || memcmp(p, "LSHELP02", 8) == 0;   /* LSHELP03 = LSHELP02 layout + u32 mode + u32 window */
  if (!v2 && memcmp(p, "LSHELP01", 8) != 0) return LS_HH_E_MAGIC;
  off = 8;
  h->n_in = rd32(p + off); h->n_layers = rd32(p + off + 4); off += 8;
  if (h->n_layers < 1 || h->n_layers > LS_HH_MAX_LAYERS) return LS_HH_E_SHAPE;
  NEED(4u * (h->n_layers + 1u) + 8u);
  for (uint32_t l = 0; l <= h->n_layers; l++) {
    h->dims[l] = rd32(p + off); off += 4;
    if (h->dims[l] < 1 || h->dims[l] > LS_HH_MAX_DIM) return LS_HH_E_SHAPE;
  }
  uint32_t xd = rd32(p + off); h->use_time = rd32(p + off + 4); off += 8;
  if (xd != LS_HH_X_DIM || h->use_time > 1u || h->dims[0] != h->n_in || h->dims[h->n_layers] != 1u ||
      h->n_in != LS_HH_X_DIM + 1u + h->use_time)
    return LS_HH_E_SHAPE;
  NEED(4u * (2u * LS_HH_X_DIM + 2u * (size_t)h->n_in));
  h->x_mean = (const float *)(const void *)(p + off); off += 4u * LS_HH_X_DIM;
  h->x_std = (const float *)(const void *)(p + off); off += 4u * LS_HH_X_DIM;
  h->mu = (const float *)(const void *)(p + off); off += 4u * h->n_in;
  h->sd = (const float *)(const void *)(p + off); off += 4u * h->n_in;
  if (!all_finite(h->x_mean, LS_HH_X_DIM) || !all_finite(h->x_std, LS_HH_X_DIM) || !all_finite(h->mu, h->n_in) ||
      !all_finite(h->sd, h->n_in))
    return LS_HH_E_NONFINITE;
  for (uint32_t i = 0; i < LS_HH_X_DIM; i++) if (!(h->x_std[i] > 0.0f)) return LS_HH_E_STD;
  for (uint32_t i = 0; i < h->n_in; i++) if (!(h->sd[i] > 0.0f)) return LS_HH_E_STD;
  for (uint32_t l = 0; l < h->n_layers; l++) {
    size_t nw = (size_t)h->dims[l + 1] * h->dims[l], nb = h->dims[l + 1];
    NEED(4u * (nw + nb));
    h->W[l] = (const float *)(const void *)(p + off); off += 4u * nw;
    h->b[l] = (const float *)(const void *)(p + off); off += 4u * nb;
    if (!all_finite(h->W[l], nw) || !all_finite(h->b[l], nb)) return LS_HH_E_NONFINITE;
  }
  NEED(16u);
  memcpy(&h->threshold, p + off, 8); memcpy(&h->t_scale, p + off + 8, 8); off += 16;
  if (!finite_d(h->threshold) || !finite_d(h->t_scale) || !(h->t_scale > 0.0)) return LS_HH_E_NONFINITE;
  h->deadline = -1.0;
  if (v2) {
    NEED(8u);
    memcpy(&h->deadline, p + off, 8); off += 8;
    if (!finite_d(h->deadline) || !(h->deadline >= 0.0)) return LS_HH_E_NONFINITE;
  }
  h->mode = LS_HH_MODE_OR;
  h->window = 0;
  if (v3) {
    NEED(8u);
    h->mode = rd32(p + off); h->window = rd32(p + off + 4); off += 8;
    if (h->mode > LS_HH_MODE_AND || h->window > 100000u) return LS_HH_E_MODE;
  }
#undef NEED
  if (off != len) return LS_HH_E_TRAILING;
  return LS_HH_OK;
}

uint32_t ls_hh_features(const ls_hh_t *h, const float x[LS_HH_X_DIM], int64_t t, double sw, float *f) {
  uint32_t k = 0;
  for (uint32_t i = 0; i < LS_HH_X_DIM; i++) f[k++] = (x[i] - h->x_mean[i]) / h->x_std[i];
  if (h->use_time) f[k++] = (float)t / (float)h->t_scale;
  f[k++] = (float)(sw / (1.0 + sw));
  return k;
}

float ls_hh_forward(const ls_hh_t *h, const float *f) {
  float a[LS_HH_MAX_DIM], b2[LS_HH_MAX_DIM];
  float *cur = a, *nxt = b2;
  for (uint32_t i = 0; i < h->n_in; i++) a[i] = (f[i] - h->mu[i]) / h->sd[i];
  for (uint32_t l = 0; l < h->n_layers; l++) {
    const uint32_t ni = h->dims[l], no = h->dims[l + 1];
    const float *W = h->W[l], *b = h->b[l];
    for (uint32_t o = 0; o < no; o++) {
      float y = b[o];
      const float *w = W + (size_t)o * ni;
      for (uint32_t i = 0; i < ni; i++) y = y + w[i] * cur[i];
      nxt[o] = (l + 1 < h->n_layers) ? (y > 0.0f ? y : 0.0f) : y;
    }
    float *tmp = cur; cur = nxt; nxt = tmp;
  }
  return cur[0];
}

float ls_hh_score(const ls_hh_t *h, const float x[LS_HH_X_DIM], int64_t t, double sw) {
  float f[LS_HH_MAX_DIM];
  ls_hh_features(h, x, t, sw, f);
  return ls_hh_forward(h, f);
}

void ls_hh_task_reset(ls_hh_task_t *tk) { memset(tk, 0, sizeof *tk); }

int64_t ls_hh_task_tick(ls_hh_task_t *tk, int64_t tick, const float target[3]) {
  if (!tk->have || memcmp(tk->target, target, sizeof tk->target) != 0) {
    memcpy(tk->target, target, sizeof tk->target);
    tk->start = tick;
    tk->have = 1;
  }
  return tick - tk->start;
}

int ls_hh_deadline_due(const ls_hh_t *h, int64_t t) {
  return h->deadline >= 0.0 && (double)t >= h->deadline;
}

int ls_hh_gate_state(const ls_hh_t *h, int64_t t) {
  if (h->mode != LS_HH_MODE_AND || !(h->deadline >= 0.0)) return LS_HH_GATE_NONE;
  const double td = (double)t;
  if (td < h->deadline) return LS_HH_GATE_BEFORE;
  if (td <= h->deadline + (double)h->window) return LS_HH_GATE_OPEN;
  return LS_HH_GATE_PAST;
}

int ls_hh_and_decide(const ls_hh_t *h, int64_t t, float logit, int *done) {
  if (*done) return LS_HH_ACT_NONE;
  const int g = ls_hh_gate_state(h, t);
  if (g == LS_HH_GATE_OPEN && (double)logit > h->threshold) { *done = 1; return LS_HH_ACT_ASK; }
  if (g == LS_HH_GATE_PAST) { *done = 1; return LS_HH_ACT_NEEDS_RESET; }
  return LS_HH_ACT_NONE;
}
